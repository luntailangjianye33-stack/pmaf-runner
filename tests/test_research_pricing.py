import tempfile
import unittest
from pathlib import Path
from pmaf.research_budget import ResearchBudget
from pmaf.research_pricing import PricedBudget,cost
from pmaf.providers.protocol import build_request,Reply


class PricingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.budget=ResearchBudget(Path(self.tmp.name),19000*1000000)
        self.p=PricedBudget(self.budget)
        self.w=build_request('OpenAI','gpt-6.1-sol',[
            {'role':'system','content':'test'},{'role':'user','content':'test'}],1024,{})
    def test_known_tokens_are_conservatively_charged(self):
        self.assertEqual(cost(self.w,1000,100),660000)
        self.p.reserve('a',self.w)
        self.p.settle('a',Reply(b'{}','',{'input_tokens':1000,'output_tokens':100},None,None,None))
        self.assertEqual(self.budget.committed(),660000)
    def test_unknown_usage_retains_reservation(self):
        self.p.reserve('a',self.w); before=self.budget.committed()
        self.p.settle('a',Reply(b'{}','',{'input_tokens':None,'output_tokens':None},None,None,None))
        self.assertEqual(self.budget.committed(),before)
