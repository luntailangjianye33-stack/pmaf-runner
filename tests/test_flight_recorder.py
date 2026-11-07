import json
import tempfile
import unittest
from pathlib import Path
from pmaf.flight_recorder import FlightRecorder
from pmaf.providers.http import HttpTransport, TransportFailure
from pmaf.providers.protocol import build_request
from unittest.mock import patch


class FlightRecorderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.rec=FlightRecorder(self.root, identity=dict(experiment_id='e', question_id='q',
            model_config_id='m', repetition=1, dataset_manifest_sha256='a'*64),
            secrets=['test-secret-value'])

    def test_order_redaction_and_artifacts(self):
        self.rec.append('model_request', data={'authorization':'Bearer key',
            'text':'test-secret-value', 'input_tokens':5})
        checkpoint=self.rec.append('code_execution', data={'exit_code':0},
            artifacts={'code':'print(1+1)', 'stdout':'2'})
        self.assertEqual(self.rec.verify(checkpoint), checkpoint)
        text=(self.root/'events/00000001.json').read_text()
        self.assertNotIn('test-secret-value',text)
        self.assertNotIn('Bearer key',text)
        self.assertEqual(json.loads(text)['data']['input_tokens'],5)

    def test_edit_detected(self):
        self.rec.append('run_start',data={})
        path=self.root/'events/00000001.json'
        obj=json.loads(path.read_text()); obj['kind']='run_end'
        path.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):self.rec.verify()

    def test_truncation_detected_against_checkpoint(self):
        self.rec.append('run_start',data={})
        checkpoint=self.rec.append('run_end',data={})
        (self.root/'events/00000002.json').unlink()
        with self.assertRaises(ValueError):self.rec.verify(checkpoint)

    def test_failed_operation_remains_observable(self):
        def fail(): raise ValueError('test-secret-value')
        with self.assertRaisesRegex(RuntimeError,'Recorded operation failed'):
            self.rec.invoke('tool',request={'tool':'download'},operation=fail,
                summarize=lambda x:x,correlation_id='call1')
        self.assertEqual(self.rec.verify()['sequence'],2)
        self.assertNotIn('test-secret-value',(self.root/'events/00000002.json').read_text())

    def test_successful_operation(self):
        self.assertEqual(self.rec.invoke('model',request={'prompt':'p'},operation=lambda: 'answer',
            summarize=lambda x:{'answer':x},correlation_id='call1'),'answer')
        self.assertEqual(self.rec.verify()['sequence'],2)

    def test_http_transport_records_request_and_response_without_key(self):
        wire=build_request('OpenAI','fixture-model',
            [{'role':'system','content':'s'},{'role':'user','content':'u'}],100,{})
        with patch('http.client.HTTPSConnection') as connection:
            response=connection.return_value.getresponse.return_value
            response.status=200;response.getheader.return_value='request1'
            response.read1.side_effect=[b'{"answer":"2", "echo":"NEW-KEY"}',b'']
            HttpTransport(enable_paid_calls=True,recorder=self.rec).send(wire,api_key='NEW-KEY',timeout=2)
        self.assertEqual(self.rec.verify()['sequence'],2)
        for p in self.root.rglob('*'):
            if p.is_file():self.assertNotIn(b'NEW-KEY',p.read_bytes())

    def test_http_failure_records_no_secret_exception(self):
        wire=build_request('OpenAI','fixture-model',
            [{'role':'system','content':'s'},{'role':'user','content':'u'}],100,{})
        with patch('http.client.HTTPSConnection') as connection:
            connection.return_value.request.side_effect=TimeoutError('NEW-KEY')
            with self.assertRaises(TransportFailure):
                HttpTransport(enable_paid_calls=True,recorder=self.rec).send(wire,api_key='NEW-KEY',timeout=2)
        self.assertEqual(self.rec.verify()['sequence'],2)
