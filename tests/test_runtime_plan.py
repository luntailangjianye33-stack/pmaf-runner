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

    def test_november_6_formats_use_only_final_value_and_preserve_the_archive(self):
        from pmaf.runtime_plan import NOVEMBER_6_EXPERIMENT
        self.fixture.files['experiment.json']['experiment_id']=NOVEMBER_6_EXPERIMENT
        question=self.fixture.files['questions.json'][0]
        for kind, wording in [
            ('point_conditional_mean','Return one JSON object with a prediction field containing a finite number in the stated unit.'),
            ('binary_probability','Return one JSON object with a probability field between 0 and 1.')]:
            question.update(forecast_format=kind,prompt='Forecast the release. '+wording)
            self.save()
            assignment=build_plan(self.fixture.root)['assignments'][0]
            path=self.fixture.root/'questions.json'
            original=path.read_bytes()
            payload=json.loads(prompt_for(self.fixture.root,assignment))
            self.assertNotIn(wording,payload['question']['prompt'])
            self.assertIn('in the final action value',payload['question']['prompt'])
            self.assertIn('action="final"',payload['response_protocol'])
            self.assertIn('one sentence stating the main reason',payload['response_protocol'])
            self.assertEqual(original,path.read_bytes())

    def test_november_6_cannot_start_with_default_or_explicit_legacy_mode(self):
        from unittest.mock import patch
        from pmaf.live_runtime import Runtime
        from pmaf.runtime_plan import NOVEMBER_6_EXPERIMENT
        from pmaf.accounts import digest
        for limits in ({},{'narrated':False}):
            activation=self.fixture.root/'activation.json'
            activation.write_bytes(json_bytes({'limits_sha256':digest(json_bytes(limits))}))
            with patch('pmaf.live_runtime.verify_activation',return_value={'experiment_id':NOVEMBER_6_EXPERIMENT}), self.assertRaisesRegex(ValueError,'requires narrated'):
                Runtime(dict(dataset=self.fixture.root,state=self.fixture.root/'state',activation=activation,limits=limits))

    def test_single_repetition_assigns_each_question_once(self):
        self.fixture.files['experiment.json'].update(repetitions_planned=1,total_answers_planned=1)
        self.save()
        plan=build_plan(self.fixture.root)
        self.assertEqual([a['repetition'] for a in plan['assignments']], [1])

    def test_narrated_runtime_rejects_activated_three_repetition_dataset(self):
        from pmaf.live_runtime import Runtime
        from pmaf.accounts import digest
        self.fixture.files['experiment.json'].update(formal_freeze=True,dispatch_enabled=True)
        self.save()
        root=self.fixture.root
        manifest=json.loads((root/'manifest.json').read_bytes())
        manifest.update(formal_freeze=True,dispatch_enabled=True)
        (root/'manifest.json').write_bytes(json_bytes(manifest))
        limits={'narrated':True}
        activation=root/'activation.json'
        activation.write_bytes(json_bytes(dict(dataset_manifest_sha256=digest((root/'manifest.json').read_bytes()),
            acceptance_passed=True,frozen_at_utc=manifest['content_frozen_at_utc'],limits_sha256=digest(json_bytes(limits)))))
        with self.assertRaisesRegex(ValueError,'one assignment'):
            Runtime(dict(dataset=root,state=root/'state',activation=activation,limits=limits))

    def test_invalid_timing_and_count_are_rejected(self):
        self.fixture.files['experiment.json']['total_answers_planned']=4
        self.save()
        with self.assertRaisesRegex(ValueError,'Total answer'): build_plan(self.fixture.root)
        self.fixture.files['experiment.json']['total_answers_planned']=3
        self.fixture.files['questions.json'][0]['time']['submission_deadline_utc']='2026-11-09T12:00:00Z'
        self.save()
        with self.assertRaisesRegex(ValueError,'timeline'): build_plan(self.fixture.root)
