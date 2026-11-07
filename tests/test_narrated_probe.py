import json
import sys
import tempfile
import unittest
from pathlib import Path
from pmaf.accounts import digest
from pmaf.research_audit import ResearchAudit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from check_research_end_to_end import verify_narrated, probe_submission_check


class NarratedProbeTests(unittest.TestCase):
    def test_only_linked_delivered_calculation_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            audit = ResearchAudit(Path(folder), identity=dict(experiment_id='test', question_id='q',
                model_config_id='test', repetition=1, dataset_manifest_sha256='a'*64),
                opening='2026-11-01T00:00:00Z', closing='2026-11-01T02:00:00Z',
                clock=lambda:'2026-11-01T01:00:00Z')
            def deliver(kind, request, body, urls=()):
                event=audit.record(kind,request=request,payload=body,content_type='text/plain',source_urls=urls)
                audit.review(event,classification='allowed',reviewer='fixture',reason='test data')
                audit.deliver(event,model_text=body.decode())
                return event
            page=b'<html>test payload</html>'
            url='https://www.iana.org/help/example-domains?trk=public_post_comment-text'
            query={'query':'IANA example domains','backend':'fixture'}
            search=deliver('search',query,url.encode(),[url])
            unrelated=deliver('search',query,b'other',['https://example.org/'])
            fetch=deliver('fetch',{'url':url},page)
            value=int(digest(page)[:6],16)
            calc=deliver('calculation',dict(code='fixture',environment='python-stdlib',inputs=[fetch]),
                json.dumps(dict(exit_code=0,stdout=f'Integer value: {value}',resources=dict(cpu_usec=123))).encode())
            response=dict(value=value,sources=[search,fetch,calc],rationale='Digest',uncertainty='Page version')
            self.assertTrue(verify_narrated(audit,response))
            self.assertIn('official',probe_submission_check(audit,dict(response,sources=[])))
            self.assertIsNone(probe_submission_check(audit,dict(response,value=value+1)))
            self.assertFalse(verify_narrated(audit,dict(response,value=value+1)))
            self.assertFalse(verify_narrated(audit,dict(response,sources=[unrelated,fetch,calc])))
            late=deliver('search',query,url.encode(),[url])
            self.assertFalse(verify_narrated(audit,dict(response,sources=[late,fetch,calc])))
            self.assertFalse(verify_narrated(audit,dict(response,sources=[search,calc])))
            self.assertFalse(verify_narrated(audit,dict(response,value=value+1)))
            verbose=deliver('calculation',dict(code='fixture',environment='python-stdlib',inputs=[fetch]),
                json.dumps(dict(exit_code=0,stdout=f'{digest(page)}\n{value}\n',resources=dict(cpu_usec=123))).encode())
            self.assertTrue(verify_narrated(audit,dict(response,sources=[search,fetch,verbose])))
