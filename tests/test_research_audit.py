import json
import tempfile
import unittest
from pathlib import Path
from pmaf.research_audit import ResearchAudit, check_url


class ResearchAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.time = '2026-11-02T10:00:00+00:00'
        self.audit = ResearchAudit(self.tmp.name,
            identity=dict(experiment_id='e', question_id='q', model_config_id='m',
                          repetition=1, dataset_manifest_sha256='a'*64),
            opening=self.time, closing='2026-11-02T12:00:00+00:00',
            clock=lambda: self.time)

    def event(self):
        return self.audit.record('fetch', request={'url': 'https://ec.europa.eu/test'},
                                 payload=b'official data', content_type='text/plain')

    def test_quarantine_then_exact_delivery(self):
        event = self.event()
        with self.assertRaises(FileNotFoundError):
            self.audit.deliver(event, model_text='official data')
        self.audit.review(event, classification='allowed', reviewer='reviewer', reason='Official observation')
        self.assertEqual(self.audit.deliver(event, model_text='official data'), 'official data')
        with self.assertRaises(ValueError):
            self.audit.deliver(event, model_text='invented excerpt')

    def test_blocked_domains_and_private_urls(self):
        for url in ('https://api.kalshi.com/x', 'https://polymarket.com/',
                    'https://localhost/x', 'https://127.0.0.1/x', 'https://u:p@example.org/'):
            with self.assertRaises(ValueError): check_url(url)

    def test_republished_market_content_is_not_delivered(self):
        event = self.event()
        self.audit.review(event, classification='republication_of_prohibited',
                          reviewer='reviewer', reason='Article reproduces market odds')
        with self.assertRaises(ValueError): self.audit.deliver(event, model_text='official data')

    def test_tamper_and_deadline(self):
        event = self.event()
        (Path(self.tmp.name)/'events'/event/'payload.bin').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.audit.review(event, classification='allowed', reviewer='r', reason='r')
        self.time='2026-11-02T12:00:01+00:00'
        with self.assertRaises(ValueError): self.event()

    def test_record_calculation_code_inputs_and_output(self):
        event=self.audit.record('calculation', request=dict(code='1+1',
            environment='restricted-calculator-v1', inputs=[]), payload=b'2', content_type='text/plain')
        self.audit.review(event, classification='allowed', reviewer='r', reason='No external input')
        self.assertEqual(self.audit.deliver(event, model_text='2'), '2')

    def test_cannot_change_assignment(self):
        with self.assertRaises(ValueError):
            ResearchAudit(self.tmp.name, identity=dict(experiment_id='e', question_id='other',
                model_config_id='m', repetition=1, dataset_manifest_sha256='a'*64),
                opening=self.time, closing='2026-11-02T12:00:00+00:00')

    def test_execute_records_blocked_attempt_without_calling_backend(self):
        called=[]
        with self.assertRaises(RuntimeError):
            self.audit.execute('download',request={'url':'https://kalshi.com/'},
                operation=lambda:called.append(True))
        self.assertEqual(called,[])
        self.assertEqual(len(list(Path(self.tmp.name).glob('attempts/*/finish.json'))),1)
        self.assertEqual(self.audit.recorder.verify()['sequence'],2)

    def test_binary_download_and_extraction_provenance(self):
        source=self.audit.execute('download', request={'url':'https://ec.europa.eu/table.xlsx'},
            operation=lambda:(b'fake workbook bytes','application/octet-stream',[]))
        self.audit.review(source,classification='allowed',reviewer='r',reason='Official table')
        derived=self.audit.record('extraction',request={'source_event_id':source,'extractor':'fixture-v1'},
            payload=b'cell A1: 2',content_type='text/plain')
        self.audit.review(derived,classification='allowed',reviewer='r',reason='Matched cell')
        self.assertEqual(self.audit.deliver(derived,model_text='cell A1: 2'),'cell A1: 2')
