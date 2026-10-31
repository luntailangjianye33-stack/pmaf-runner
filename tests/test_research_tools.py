import tempfile
import unittest
from pathlib import Path
from pmaf.research_audit import ResearchAudit
from pmaf.research_tools import ResearchTools


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.audit=ResearchAudit(Path(self.temp.name),identity=dict(experiment_id='x',
            question_id='q',model_config_id='m',repetition=1,dataset_manifest_sha256='a'*64),
            opening='2026-11-01T00:00:00Z',closing='2026-11-01T02:00:00Z',
            clock=lambda:'2026-11-01T01:00:00Z')

    def test_only_approved_bytes_enter_calculation(self):
        event=self.audit.record('fetch',request={'url':'https://example.com/'},
            payload=b'12',content_type='text/plain')
        self.audit.review(event,classification='allowed',reviewer='test',reason='fixture')
        seen=[]
        def calc(code,inputs,**kw):
            seen.append(inputs); return b'{"stdout":"24"}'
        result=ResearchTools(self.audit,calculator=calc)('calculation',
            dict(code='print(24)',environment='python-stdlib',inputs=[event]))
        self.assertEqual(seen,[{event:'12'}]); self.assertIn(b'24',result[0])

    def test_withheld_input_never_executes(self):
        event=self.audit.record('fetch',request={'url':'https://example.com/'},
            payload=b'odds',content_type='text/plain')
        self.audit.review(event,classification='prediction_market',reviewer='test',reason='odds')
        def calc(*a,**k): self.fail('must not execute')
        with self.assertRaises(ValueError):
            ResearchTools(self.audit,calculator=calc)('calculation',
                dict(code='print(1)',environment='python-stdlib',inputs=[event]))

    def test_download_preserves_exact_body(self):
        def fetch(url,**kw): return b'original','text/plain',[url]
        result=ResearchTools(self.audit,fetch=fetch)('download',{'url':'https://example.com/'})
        self.assertEqual(result,(b'original','text/plain',['https://example.com/']))
