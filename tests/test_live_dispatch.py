import tempfile
import unittest
from pathlib import Path
from pmaf.live_dispatch import dispatch_tick
from pmaf.store import immutable
from pmaf.accounts import json_bytes


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.a={'run_id':'a'*64,'time':{'presentation_utc':'2026-11-02T10:00:00Z',
            'submission_deadline_utc':'2026-11-02T12:00:00Z'}}
        self.plan={'assignments':[self.a]}; self.calls=[]
    def execute(self,a):
        self.calls.append(a); return {'received_at_utc':'2026-11-02T10:01:00Z','value':0.5}
    def tick(self,stamp):
        return dispatch_tick(self.plan,self.root,self.execute,clock=lambda:stamp)
    def test_no_early_send_then_one_submission_across_restart(self):
        self.assertEqual(self.tick('2026-11-02T09:59:59Z')['waiting'],1)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.tick('2026-11-02T10:00:00Z')['received'],1)
        self.assertEqual(self.tick('2026-11-02T10:10:00Z')['existing'],1)
        self.assertEqual(len(self.calls),1)
    def test_no_late_send(self):
        self.assertEqual(self.tick('2026-11-02T12:00:00Z')['missed'],1)
        self.assertEqual(self.calls,[])
    def test_held_receipt_remains_visible_after_restart(self):
        immutable(self.root/'assignments'/('a'*64)/'dispatch_receipt.json',
                  json_bytes({'status':'held','error_type':'ValueError'}))
        counts=self.tick('2026-11-02T12:00:00Z')
        self.assertEqual(counts['held'],1)
        self.assertEqual(counts['existing'],0)
        self.assertEqual(self.calls,[])
    def test_dispatch_tolerance_preserved(self):
        self.assertEqual(self.tick('2026-11-02T10:01:01Z')['missed'],1)
        self.assertEqual(self.calls,[])
    def test_interrupted_claim_held_without_resend(self):
        immutable(self.root/'assignments'/('a'*64)/'claim.json',json_bytes({'attempt':1}))
        self.assertEqual(self.tick('2026-11-02T10:01:00Z')['held'],1)
        self.assertEqual(self.calls,[])
    def test_restarted_worker_collects_last_checkpoint_without_provider_call(self):
        from pmaf.session_workspace import SessionWorkspace
        folder=self.root/'assignments'/self.a['run_id']
        immutable(folder/'claim.json',json_bytes({'attempt':1}))
        immutable(folder/'run/started.json',json_bytes({'limits':{'narrated':True}}))
        SessionWorkspace(folder/'run').commit('event', {'notes/recovered.md':'b2s='})
        self.assertEqual(self.tick('2026-11-02T12:01:00Z')['held'],1)
        self.assertEqual((folder/'run/notes/recovered.md').read_bytes(),b'ok')
        self.assertFalse(self.calls)

    def test_late_result_not_saved_as_received(self):
        def late(a): return {'received_at_utc':'2026-11-02T12:00:01Z'}
        result=dispatch_tick(self.plan,self.root,late,clock=lambda:'2026-11-02T10:00:00Z')
        self.assertEqual(result['held'],1)
        self.assertFalse((self.root/'assignments'/('a'*64)/'submission.json').exists())

    def test_next_opening_can_start_while_prior_response_is_running(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        gate=threading.Event();started=threading.Event();calls=[];pending={}
        b={'run_id':'b'*64,'time':{'presentation_utc':'2026-11-02T10:30:00Z','submission_deadline_utc':'2026-11-02T12:30:00Z'}}
        plan={'assignments':[self.a,b]}
        def execute(a):
            calls.append(a['run_id'])
            if a['run_id']=='a'*64: started.set();gate.wait(5)
            return {'received_at_utc':'2026-11-02T10:31:00Z','value':.5}
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                r=dispatch_tick(plan,self.root,execute,clock=lambda:'2026-11-02T10:00:00Z',executor=pool,pending=pending)
                self.assertEqual(r['running'],1);self.assertTrue(started.wait(2))
                r=dispatch_tick(plan,self.root,execute,clock=lambda:'2026-11-02T10:30:00Z',executor=pool,pending=pending)
                pending['b'*64].result(2)
                self.assertEqual(calls.count('a'*64),1);self.assertIn('b'*64,calls)
            finally: gate.set()
