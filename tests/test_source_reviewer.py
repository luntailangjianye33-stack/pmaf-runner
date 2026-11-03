import json
import unittest
import test_research_loop as fixtures
from pmaf.source_reviewer import SourceReviewer
from pmaf.providers.http import HttpResult


class SourceReviewTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ResearchLoopTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def check(self, payload, answer, *, input_event=None):
        audit=self.f.audit
        calls=[]
        class Transport:
            recorder=audit.recorder
            def send(self,wire,**kwargs):
                calls.append(wire)
                return HttpResult(200,json.dumps({'status':'completed','output':[{
                    'type':'message','content':[{'type':'output_text','text':answer}]}]}).encode(),None)
        if input_event:
            event=audit.record('calculation',request=dict(code='print(len(inputs))',
                inputs=[input_event],environment='python-stdlib'),payload=payload,content_type='application/json')
        else:
            event=audit.record('search',request={'query':'GDP','backend':'OpenAI'},payload=payload,
                content_type='text/plain',source_urls=['https://example.org'])
        r=SourceReviewer(model={'provider':'OpenAI','api_model_id':'test'},transport=Transport(),
            reserve=lambda *a:None,settle=lambda *a:None,supplied_material='QA' if input_event else None)(event,audit)
        audit.review(event,**r)
        return r,event,calls

    def test_calculation_reviewer_receives_original_approved_input(self):
        allowed=json.dumps({'classification':'allowed','reason':'public data'})
        _,ref,_=self.check(b'Archived source page marker',allowed)
        _,_,calls=self.check(b'{"stdout":"3901033"}',allowed,input_event=ref)
        self.assertIn('Archived source page marker',json.dumps(calls[0].body))

    def test_market_and_uncertain_content_cannot_be_delivered(self):
        r,e,calls=self.check(b'market odds',json.dumps({'classification':'prediction_market','reason':'quotes odds'}))
        self.assertEqual(r['classification'],'prediction_market')
        with self.assertRaises(ValueError): self.f.audit.deliver(e,model_text='market odds')
        self.assertNotIn('tools',calls[0].body)

    def test_invalid_model_review_is_uncertain(self):
        r,_,_=self.check(b'data','not JSON')
        self.assertEqual(r['classification'],'uncertain')

    def test_oversized_evidence_is_not_partially_approved(self):
        r,_,calls=self.check(b'x'*96001,'{}')
        self.assertEqual(r['classification'],'uncertain')
        self.assertEqual(calls,[])

    def test_approved_text_is_byte_bound(self):
        r,e,_=self.check(b'official GDP',json.dumps({'classification':'allowed','reason':'official data'}))
        self.assertEqual(self.f.audit.deliver(e,model_text='official GDP'),'official GDP')
