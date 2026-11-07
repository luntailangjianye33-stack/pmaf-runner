import json
import unittest
from pmaf.store import assess


class ResponseFields(unittest.TestCase):
    def request(self, field):
        body = {'schedule': {'presentation_utc': '2026-11-02T10:00:00Z',
                            'submission_deadline_utc': '2026-11-02T12:00:00Z'},
                'response_contract': {'field': field, 'minimum': 0, 'maximum': 1}}
        return {'payload': {'messages': [{}, {'content': json.dumps(body)}]}}

    def test_question_contract_controls_field(self):
        for field in ('value', 'probability', 'prediction'):
            for supplied in ('value', 'probability', 'prediction'):
                result = assess(self.request(field), json.dumps({supplied: .5}),
                                '2026-11-02T10:00:00Z', '2026-11-02T10:00:01Z')
                self.assertEqual(result['status'], 'accepted' if field == supplied else 'invalid')

    def test_extra_fields_boolean_range_and_late_response(self):
        for text in ('{"probability":0.5,"value":0.5}', '{"probability":true}',
                     '{"probability":1.1}', '{"probability":NaN}'):
            self.assertEqual(assess(self.request('probability'), text,
                '2026-11-02T10:00:00Z', '2026-11-02T10:00:01Z')['status'], 'invalid')
        self.assertEqual(assess(self.request('prediction'), '{"prediction":0.5}',
            '2026-11-02T10:00:00Z', '2026-11-02T12:00:01Z')['reason'], 'after_deadline')
