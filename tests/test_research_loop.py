import json
import tempfile
import unittest
from pathlib import Path
from pmaf.research_audit import ResearchAudit
from pmaf.research_loop import run_assignment, Limits
from pmaf.providers.http import HttpResult


class ResearchLoopTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.audit=ResearchAudit(self.root/'audit',identity=dict(experiment_id='test',
            question_id='q',model_config_id='m',repetition=1,dataset_manifest_sha256='a'*64),
            opening='2026-11-01T00:00:00+00:00',closing='2026-11-01T02:00:00+00:00',
            clock=lambda:'2026-11-01T01:00:00+00:00')
        self.calls=[]
        self.reservations=[]
        self.usage=[]

    def run_case(self, actions, review='allowed', operation=None, **kwargs):
        forecast_format=kwargs.pop('forecast_format','binary_probability')
        owner=self
        class Transport:
            recorder=owner.audit.recorder
            def send(self,wire,**opts):
                owner.calls.append(wire.body)
                action=actions.pop(0)
                if isinstance(action,Exception): raise action
                return HttpResult(200,json.dumps({'error':None,'status':'completed',
                    'model':'test','output':[{'type':'message','content':[
                    {'type':'output_text','text':json.dumps(action)}]}],
                    'usage':{'input_tokens':5,'output_tokens':3}}).encode(),'test')
        return run_assignment(root=self.root/'run',audit=self.audit,
            model={'provider':'OpenAI','api_model_id':'test'},question_text='Probability?',
            forecast_format=forecast_format,transport=Transport(),
            tool_operation=operation or (lambda k,r:(b'allowed data','text/plain',[])),
            reviewer=lambda e,a:dict(classification=review,reviewer='independent',reason='reviewed'),
            reserve=lambda c,w:self.reservations.append(c),
            settle=lambda c,r:self.usage.append(r.usage),native_search=False,**kwargs)

    def test_valid_forecast_saved_once_and_replay_does_not_send(self):
        result=self.run_case([{'action':'final','value':0.4,'sources':[]}])
        self.assertEqual(result['value'],0.4)
        self.assertEqual(self.run_case([]),result)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.reservations),1)

    def test_prohibited_content_withheld_from_next_model_call(self):
        self.run_case([{'action':'tool','tool':'search','request':{'query':'GDP','backend':'test'}},
                       {'action':'final','value':0.5,'sources':[]}],review='prediction_market',
                      operation=lambda k,r:(b'SECRET_PROHIBITED_ODDS','text/plain',[]))
        self.assertNotIn('SECRET_PROHIBITED_ODDS',json.dumps(self.calls[1]))
        self.assertIn('withheld',json.dumps(self.calls[1]))

    def test_interrupted_call_is_never_automatically_retried(self):
        with self.assertRaises(OSError): self.run_case([OSError('interrupted')])
        with self.assertRaisesRegex(ValueError,'Interrupted'): self.run_case([])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.reservations),1)
        self.assertFalse(self.usage)

    def test_invalid_probability_is_not_submitted(self):
        with self.assertRaises(ValueError):
            self.run_case([{'action':'final','value':1.2,'sources':[]}])
        self.assertFalse((self.root/'run/final.json').exists())

    def test_dataset_point_format_accepts_negative_finite_value(self):
        result=self.run_case([{'action':'final','value':-3.2,'sources':[]}],
                             forecast_format='point_conditional_mean')
        self.assertEqual(result['value'],-3.2)

    def test_tool_quota_blocks_execution(self):
        def forbidden(*args): self.fail('Tool must not execute')
        with self.assertRaisesRegex(ValueError,'Tool limit'):
            self.run_case([{'action':'tool','tool':'search','request':{'query':'GDP','backend':'test'}}],
                          operation=forbidden,limits=Limits(tool_calls=0))

    def test_unknown_citation_is_not_submitted(self):
        with self.assertRaises(ValueError):
            self.run_case([{'action':'final','value':0.4,'sources':['unseen']}])

    def test_failed_tool_is_withheld_and_final_can_still_be_saved(self):
        def failed(*a): raise OSError('source unavailable')
        result=self.run_case([{'action':'tool','tool':'fetch','request':{'url':'https://example.com/'}},
                             {'action':'final','value':0.5,'sources':[]}],operation=failed)
        self.assertEqual(result['value'],0.5)
        self.assertIn('failed_or_blocked',json.dumps(self.calls[1]))


if __name__=='__main__': unittest.main()
