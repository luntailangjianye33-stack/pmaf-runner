import tempfile
import unittest
from pathlib import Path
from pmaf.accounts import json_bytes
from pmaf.configuration import read_json
from pmaf.live_preflight import check_target
from pmaf.live_collection import collect_target


class ResolutionMetadataTests(unittest.TestCase):
    def test_ecfin_question_metadata_allows_preopening_check(self):
        from pmaf.accounts import digest
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'policy.pdf').write_bytes(b'calendar')
            (root/'manifest.json').write_bytes(json_bytes({'files':{'policy.pdf':digest(b'calendar')}}))
            target = dict(target_id='t', publisher='European Commission, DG ECFIN',
                planned_time_evidence={'url':'https://example.org/calendar','path':'policy.pdf'},
                source_url='https://example.org/statistics',series_key={'geo':'EU27'},reference_period='2026-11')
            questions = [dict(target_id='t',question_id='q',resolution={
                'kind':'reviewed_official_release_table','entrypoint':'https://example.org/index'})]
            data = dict(version='2.0', **{'class':'dataset'},id=['geo','time'],size=[1,1],
                dimension={'geo':{'category':{'index':{'EU27':0}}},
                           'time':{'category':{'index':{'2026-10':0}}}},value={'0':1})
            def fetch(url, **kwargs):
                return (b'calendar' if url.endswith('calendar') else
                        json_bytes(data) if url.endswith('statistics') else b'index'), 'application/octet-stream', [url]
            self.assertIsNone(check_target(root,root/'state',target,questions,'a'*64,
                fetch=fetch,clock=lambda:'2026-11-20T09:55:00Z'))
            self.assertEqual(read_json(root/'state/preflight/q/decision.json')['status'],'PASS')
            self.assertNotIn('resolution',target)

    def test_collection_reads_question_metadata_without_changing_frozen_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            target=dict(target_id='t',publisher='European Commission, DG ECFIN')
            (root/'questions.json').write_bytes(json_bytes([dict(target_id='t',resolution={
                'kind':'reviewed_official_release_table','entrypoint':'https://example.org/index'})]))
            self.assertEqual(collect_target(root,root/'state',target,'a'*64,
                fetch=lambda url,**kw:(b'index','text/html',[url])), 'review_required')
            self.assertNotIn('resolution',target)

    def test_conflicting_question_metadata_holds_before_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            questions=[dict(target_id='t',question_id=str(i),resolution={
                'entrypoint':f'https://example.org/{i}'}) for i in range(2)]
            reason=check_target(tmp,tmp,{'target_id':'t'},questions,'a'*64,
                fetch=lambda *a,**kw:self.fail('conflicting metadata must not fetch'))
            self.assertEqual(reason,'source_check_failed:ValueError')
