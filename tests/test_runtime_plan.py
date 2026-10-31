import json
import unittest
import test_baseline_submission as baseline_fixture
from pmaf.runtime_plan import build_plan, prompt_for
from pmaf.accounts import json_bytes


class RuntimePlan(unittest.TestCase):
    def setUp(self):
        self.fixture=baseline_fixture.BaselineSubmission()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f=self.fixture.files
        f['questions.json'][0].update(blockers=[],prompt='Predict the value.')
        f['experiment.json'].update(selected_questions=1,models_planned=1,total_answers_planned=3)
        f['models.selected.json']={'models':[{'config_id':'m','provider':'OpenAI','api_model_id':'test'}]}
        self.save()

    def save(self):
        self.fixture.save()
        p=self.fixture.root/'manifest.json'
        m=json.loads(p.read_bytes());m['content_frozen_at_utc']=m['frozen_at_utc']
        p.write_bytes(json_bytes(m))

    def test_plan_is_deterministic_and_contains_actual_material(self):
        a=build_plan(self.fixture.root)
        self.assertEqual(a,build_plan(self.fixture.root))
        self.assertEqual(len({x['run_id'] for x in a['assignments']}),3)
        self.assertFalse(a['dispatch_enabled'])
        prompt=json.loads(prompt_for(self.fixture.root,a['assignments'][0]))
        self.assertEqual(prompt['provided_material']['target']['history'][0]['value'],3)

    def test_modified_material_is_rejected_before_prompt(self):
        a=build_plan(self.fixture.root)
        (self.fixture.root/'m.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'Material changed'):
            prompt_for(self.fixture.root,a['assignments'][0])

    def test_invalid_timing_and_count_are_rejected(self):
        self.fixture.files['experiment.json']['total_answers_planned']=4
        self.save()
        with self.assertRaisesRegex(ValueError,'Total answer'): build_plan(self.fixture.root)
        self.fixture.files['experiment.json']['total_answers_planned']=3
        self.fixture.files['questions.json'][0]['time']['submission_deadline_utc']='2026-11-09T12:00:00Z'
        self.save()
        with self.assertRaisesRegex(ValueError,'timeline'): build_plan(self.fixture.root)
