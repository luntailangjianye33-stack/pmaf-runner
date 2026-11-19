import json
import unittest
from unittest.mock import patch
import test_research_loop as fixtures
from pmaf.review_policy import fingerprint, make_reviewer, verify_binding
from pmaf.research_loop import run_assignment
from pmaf.providers.http import HttpResult


class CommonReviewTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ResearchLoopTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_binding_rejects_old_or_changed_acceptance(self):
        binding = {'source_review_policy_sha256': fingerprint()}
        verify_binding(binding, binding, [binding])
        for config, activation, report in [({},binding,[binding]),
                (binding,{},[binding]), (binding,binding,[{}]), (binding,binding,[])]:
            with self.assertRaises(ValueError): verify_binding(config,activation,report)

    def test_forecaster_identity_never_selects_default_reviewer(self):
        class StopAfterSelection(Exception): pass
        for model in [{'provider':'OpenAI','api_model_id':'target-a'},
                      {'provider':'Anthropic','api_model_id':'target-b'}]:
            transport = type('Transport',(),{'recorder':self.f.audit.recorder})()
            with patch('pmaf.review_policy.make_reviewer',side_effect=StopAfterSelection) as factory:
                with self.assertRaises(StopAfterSelection):
                    run_assignment(root=self.f.root/'run',audit=self.f.audit,model=model,
                        question_text='Question',forecast_format='point',transport=transport,
                        tool_operation=None,reserve=None,settle=None)
                self.assertNotIn('model',factory.call_args.kwargs)
                self.assertIsNone(factory.call_args.kwargs['supplied_material'])

    def test_fixed_model_and_blind_request_with_audited_policy(self):
        audit = self.f.audit
        calls = []
        class Transport:
            recorder = audit.recorder
            def send(self, wire, **kwargs):
                calls.append(wire)
                return HttpResult(200,json.dumps({'status':'completed','output':[{
                    'type':'message','content':[{'type':'output_text','text':json.dumps({
                        'classification':'allowed','reason':'observed official statistic'})}]}]}).encode(),None)
        event = audit.record('fetch',request={'url':'https://example.org'},payload=b'GDP observed value',
                             content_type='text/plain',source_urls=['https://example.org'])
        reviewer = make_reviewer(transport=Transport(),reserve=lambda *a:None,settle=lambda *a:None)
        decision = reviewer(event,audit)
        self.assertEqual(calls[0].body['model'],'gpt-6.1-sol')
        text = json.dumps(calls[0].body)
        self.assertNotIn('model_config_id',text)
        self.assertNotIn('forecast_answer',text)
        self.assertNotIn('tools',calls[0].body)
        self.assertIn(fingerprint(),decision['reviewer'])
        self.assertEqual(decision['classification'],'allowed')
