import json
import tempfile
import unittest
from pathlib import Path
from pmaf.research_audit import ResearchAudit
from pmaf.research_loop import run_assignment, Limits
from pmaf.providers.http import HttpResult


class ResearchLoopTests(unittest.TestCase):
    def test_narrated_forecast_records_public_notes_and_requires_justification(self):
        from pmaf.research_timeline import timeline
        final = {'action':'final','value':0.4,'sources':[]}
        result = self.run_case([
            {'action':'message','note':'I will inspect the supplied series.'},
            {'action':'tool','tool':'calculation','note':'Estimate the mean.',
             'request':{'code':'print(2)','environment':'python-stdlib','inputs':[]}},
            final, dict(final,rationale='The supplied history suggests modest growth.',
                        uncertainty='Recent months fluctuate.')], limits=Limits(narrated=True))
        self.assertEqual(result['uncertainty'], 'Recent months fluctuate.')
        lines = '\n'.join(timeline(self.audit.recorder.root/'events'))
        for marker in ('Forecaster [decision_summary]', 'Estimate the mean.', 'Runner [model_exposure]',
                       'missing_explanation', 'Submission [final_answer]', result['rationale']):
            self.assertIn(marker, lines)
        self.assertIn('allowed data', json.dumps(self.calls[2]))
        self.assertEqual(self.run_case([],limits=Limits(narrated=True)),result)

    def test_narrated_research_can_correct_four_errors_and_run_eight_tools(self):
        good = dict(action='tool', tool='calculation', note='Check the estimate.',
                    request=dict(code='print(2)', environment='python-stdlib', inputs=[]))
        bad = dict(good, request={})
        final = dict(action='final', value=0.5, sources=[], rationale='Estimate checked.',
                     uncertainty='Short series.')
        result = self.run_case([bad]*4 + [good]*8 + [final], limits=Limits(narrated=True))
        self.assertEqual(result['value'], 0.5)
        self.assertEqual(len(self.reservations), 13)
        events = [json.loads(p.read_text())['data'] for p in
                  sorted((self.audit.recorder.root/'events').glob('*.json'))]
        errors = [e for e in events if e.get('code') == 'tool_format_error']
        self.assertEqual([e['count'] for e in errors], [1, 2, 3, 4])
        self.assertFalse(any(e['disabled'] for e in errors))
        self.assertEqual(len(list((self.audit.root/'events').iterdir())), 8)
        self.assertNotIn('tool_calls_remaining', json.dumps(self.calls[0]))

    def test_offline_search_to_submission_with_two_calculations(self):
        import base64
        import subprocess
        import sys
        from pmaf.research_tools import ResearchTools
        from pmaf.workspace_files import restore_workspace
        from pmaf.research_timeline import timeline

        url = 'https://example.com/series'
        class Tools(ResearchTools):
            def __call__(self, kind, request):
                if kind=='search':
                    return url.encode(),'text/plain',[url]
                return super().__call__(kind,request)

        # Fixture code only. Each invocation has a new temporary directory.
        def calculator(code, inputs, *, workspace, timeout):
            with tempfile.TemporaryDirectory() as temporary:
                path=Path(temporary)
                restore_workspace(path, workspace)
                program='import json\ninputs=json.loads('+repr(json.dumps(inputs))+')\n'+code
                output=subprocess.run([sys.executable,'-I','-c',program],cwd=path,
                                      capture_output=True,text=True,check=True)
                files={f.relative_to(path).as_posix():base64.b64encode(f.read_bytes()).decode()
                       for f in path.rglob('*') if f.is_file()}
                return json.dumps(dict(stdout=output.stdout,exit_code=0,workspace=files)).encode()
        tools=Tools(self.audit,calculator=calculator,fetch=lambda url,**kw:(b'0.4','text/plain',[url]))
        def event(kind):
            return next(p.name for p in (self.audit.root/'events').iterdir()
                        if json.loads((p/'receipt.json').read_bytes())['kind']==kind)
        def command(code,refs):
            return dict(action='tool',tool='calculation',request=dict(code=code,
                        environment='python-stdlib',inputs=refs))
        first="from pathlib import Path\nPath('fit.py').write_text('estimate = '+next(iter(inputs.values())))"
        second=("from pathlib import Path\nexec(Path('fit.py').read_text())\n"
                "Path('notes/fit').mkdir()\n"
                "Path('notes/fit/result.md').write_text(str(estimate))\n"
                "Path('notes/summary.md').write_text('Based on the supplied series.')\nprint(estimate)")
        result=self.run_case([
            dict(action='tool',tool='search',request=dict(query='sample series',backend='test')),
            dict(action='tool',tool='fetch',request=dict(url=url)),
            lambda:command(first,[event('fetch')]), command(second,[]),
            lambda:dict(action='final',value=0.4,sources=[event('fetch')],
                        rationale='Observed series value.',uncertainty='Next release.')
        ],operation=tools,limits=Limits(narrated=True))
        self.assertEqual(result['value'],0.4)
        self.assertEqual((self.root/'run/notes/fit/result.md').read_text(),'0.4')
        self.assertEqual(len(json.loads((self.root/'run/notes-manifest.json').read_bytes())),2)
        history='\n'.join(timeline(self.audit.recorder.root/'events'))
        for marker in ('tool_request','model_exposure','final_answer'):
            self.assertIn(marker,history)

    def test_workspace_and_optional_notes_with_single_submission(self):
        from pmaf.research_tools import ResearchTools
        import base64
        note = 'Compare the revised estimate.'
        files = {'model.py':'cHJpbnQoMik=', 'notes/fit/check.md':
                 base64.b64encode(note.encode()).decode()}
        actions = []
        def calc(code, inputs, *, workspace, timeout):
            self.assertEqual(workspace, files if actions else {})
            actions.append(code)
            return json.dumps(dict(workspace=files,stdout='2',exit_code=0)).encode()
        tools = ResearchTools(self.audit, calculator=calc)
        tool = dict(action='tool',tool='calculation',request=dict(code='print(2)',
                    environment='python-stdlib',inputs=[]))
        final = dict(action='final',value=0.2,sources=[],rationale='Estimate.',
                     uncertainty='Revision.')
        self.run_case([tool,tool,final],operation=tools,limits=Limits(narrated=True))
        self.assertEqual(actions,['print(2)']*2)
        self.assertEqual((self.root/'run/notes/fit/check.md').read_text(),note)
        self.assertFalse((self.root/'run/notes/model.py').exists())
        self.assertEqual(self.run_case([],limits=Limits(narrated=True))['value'],0.2)
        from pmaf.session_workspace import SessionWorkspace
        self.assertEqual(SessionWorkspace(self.root/'other').files(),{})

    def test_notes_recovered_after_hold_without_resending(self):
        from pmaf.research_tools import ResearchTools
        def calc(code,inputs,**opts):
            return b'{"workspace":{"notes/log.md":"b2s="},"stdout":"2","exit_code":0}'
        tool = dict(action='tool',tool='calculation',request=dict(code='print(2)',
                    environment='python-stdlib',inputs=[]))
        with self.assertRaises(OSError):
            self.run_case([tool,OSError('offline')],operation=ResearchTools(self.audit,calculator=calc),
                          limits=Limits(narrated=True))
        self.assertEqual((self.root/'run/notes/log.md').read_bytes(),b'ok')
        with self.assertRaisesRegex(ValueError,'Interrupted'):
            self.run_case([],limits=Limits(narrated=True))
        self.assertEqual(len(self.calls),2)

    def test_budget_and_deadline_stop_without_extra_provider_call(self):
        def reserve(call,wire):
            raise ValueError('Research budget exhausted')
        with self.assertRaisesRegex(ValueError,'budget'):
            self.run_case([],reserve=reserve,limits=Limits(narrated=True))
        self.assertEqual(self.calls,[])
        self.assertTrue((self.root/'run/notes-status.json').exists())

    def test_deadline_after_tool_preserves_prior_notes_and_skips_next_call(self):
        from pmaf.research_tools import ResearchTools
        from unittest.mock import patch
        from pmaf.session_workspace import SessionWorkspace
        commit=SessionWorkspace.commit
        def expire(space, event, files):
            commit(space,event,files)
            self.audit.clock=lambda:'2026-11-01T03:00:00+00:00'
        tool = dict(action='tool',tool='calculation',request=dict(code='print(2)',
                    environment='python-stdlib',inputs=[]))
        def calc(*args,**kw):
            return b'{"workspace":{"notes/log.md":"b2s="},"stdout":"2","exit_code":0}'
        with patch.object(SessionWorkspace,'commit',expire), self.assertRaisesRegex(ValueError,'response window'):
            self.run_case([tool],operation=ResearchTools(self.audit,calculator=calc),limits=Limits(narrated=True))
        self.assertEqual(len(self.calls),1)
        self.assertEqual((self.root/'run/notes/log.md').read_bytes(),b'ok')
        self.assertFalse((self.root/'run/final.json').exists())

    def test_transcript_limit_preserves_empty_notes_without_sending_again(self):
        message = dict(action='message',note='x'*965)
        with self.assertRaisesRegex(ValueError,'Transcript limit'):
            self.run_case([message],limits=Limits(narrated=True,transcript_bytes=1024))
        self.assertEqual(len(self.calls),1)
        self.assertEqual(json.loads((self.root/'run/held.json').read_bytes())['reason'],'transcript_size')

    def test_timeout_allows_model_to_correct_its_calculation(self):
        import subprocess
        actions = []
        def calculate(kind,req):
            actions.append(req['code'])
            if len(actions)==1: raise subprocess.TimeoutExpired('sandbox', 20)
            return b'5','text/plain',[]
        def tool(code):
            return dict(action='tool',tool='calculation',request=dict(code=code,
                        environment='python-stdlib',inputs=[]))
        final = dict(action='final',value=0.5,sources=[],rationale='Estimate.',
                     uncertainty='Revision.')
        self.run_case([tool('slow()'),tool('print(5)'),final],operation=calculate,limits=Limits(narrated=True))
        self.assertEqual(actions,['slow()','print(5)'])
        receipts=[json.loads(f.read_bytes()) for f in (self.audit.root/'attempts').glob('*/finish.json')]
        self.assertTrue(any(r.get('error_type')=='TimeoutExpired' for r in receipts))

    def test_withheld_calculation_does_not_persist_files(self):
        from pmaf.research_tools import ResearchTools
        def calc(*args,**kw):
            return b'{"workspace":{"notes/blocked.md":"bm8="},"stdout":"x","exit_code":0}'
        tool = dict(action='tool',tool='calculation',request=dict(code='print(2)',
                    environment='python-stdlib',inputs=[]))
        final = dict(action='final',value=0.2,sources=[],rationale='Estimate.',
                     uncertainty='Revision.')
        self.run_case([tool,final],review='prediction_market',
                      operation=ResearchTools(self.audit,calculator=calc),limits=Limits(narrated=True))
        self.assertEqual(json.loads((self.root/'run/notes-manifest.json').read_text()),{})
        self.assertFalse((self.root/'run/workspace/latest.json').exists())

    def test_workspace_rejects_host_paths_and_name_collisions(self):
        from pmaf.workspace_files import validated_files
        for files in ({'../outside':''},{'/outside':''},{'c:/test':''},{'notes/a:b':''},
                      {'notes/x':'','Notes/X':''},{'notes/x':'','notes/x/y':''}):
            with self.subTest(files=files), self.assertRaises(ValueError):
                validated_files(files)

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
        provider=kwargs.pop('provider','OpenAI')
        owner=self
        class Transport:
            recorder=owner.audit.recorder
            def send(self,wire,**opts):
                owner.calls.append(wire.body)
                action=actions.pop(0)
                if callable(action): action=action()
                if isinstance(action,Exception): raise action
                if isinstance(action,HttpResult): return action
                return HttpResult(200,json.dumps({'error':None,'status':'completed',
                    'model':'test','output':[{'type':'message','content':[
                    {'type':'output_text','text':json.dumps(action)}]}],
                    'usage':{'input_tokens':5,'output_tokens':3}}).encode(),'test')
        return run_assignment(root=self.root/'run',audit=self.audit,
            model={'provider':provider,'api_model_id':'test'},question_text='Probability?',
            forecast_format=forecast_format,transport=Transport(),
            tool_operation=operation or (lambda k,r:(b'allowed data','text/plain',[])),
            reviewer=lambda e,a:dict(classification=review,reviewer='independent',reason='reviewed'),
            reserve=kwargs.pop('reserve',lambda c,w:self.reservations.append(c)),
            settle=lambda c,r:self.usage.append(r.usage),native_search=False,**kwargs)

    def test_valid_forecast_saved_once_and_replay_does_not_send(self):
        result=self.run_case([{'action':'final','value':0.4,'sources':[]}])
        self.assertEqual(result['value'],0.4)
        self.assertEqual(self.run_case([]),result)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.reservations),1)

    def test_narrated_citation_can_be_corrected_within_original_assignment(self):
        final=dict(action='final',value=0.25,sources=['unknown'],rationale='Based on supplied observations.',
                   uncertainty='Sampling variation.')
        result=self.run_case([final,dict(final,sources=[])], limits=Limits(narrated=True))
        self.assertEqual(result['sources'],[])
        self.assertIn('available_ids',json.dumps(self.calls[-1]))

    def test_pre_submission_warnings_allow_one_valid_final_in_same_assignment(self):
        final=dict(action='final',value=0.25,sources=[],rationale='Statistical evidence.',
                   uncertainty='Sampling variation.')
        messages=iter(['Complete the required procedure.',None])
        result=self.run_case([dict(final,value=1.3),dict(final,value='0.25'),final,final],
            limits=Limits(narrated=True),submission_check=lambda audit,action:next(messages))
        self.assertEqual(result['value'],0.25)
        self.assertIn('Complete the required procedure.',json.dumps(self.calls[-1]))
        events=[json.loads(f.read_bytes()) for f in (self.audit.recorder.root/'events').glob('*.json')]
        self.assertEqual(sum(e['kind']=='final_answer' for e in events),1)
        self.assertEqual([e['data']['code'] for e in events if e['kind']=='error'].count('invalid_final_format'),2)

    def test_minimal_forecast_requires_note_and_accepts_bare_json_without_research(self):
        result=self.run_case([{'probability':0.0}, {'action':'note','markdown':'Used the supplied history.'},
            {'probability':2}, {'probability':0.0,'extra':'review later','sources':['personal bibliography']}],
            limits=Limits(narrated=True),minimal_submission=True)
        self.assertEqual(result['value'],0.0)
        self.assertEqual(result['sources'],[])
        self.assertIn('one sentence stating the main reason',json.dumps(self.calls[1]))
        self.assertIn('Probability outside range',json.dumps(self.calls[3]))
        self.assertEqual([p.read_text() for p in (self.root/'run/notes').glob('*.md')],['Used the supplied history.'])
        self.assertEqual(len(json.loads((self.root/'run/notes-manifest.json').read_bytes())),1)

    def test_minimal_point_forecast_accepts_inline_markdown_and_unusual_value(self):
        result=self.run_case([{'prediction':-340,'markdown':'A downside scenario.'}],
            forecast_format='point',limits=Limits(narrated=True),minimal_submission=True)
        self.assertEqual(result['value'],-340)
        self.assertEqual([p.read_text() for p in (self.root/'run/notes').glob('*.md')],['A downside scenario.'])

    def test_openai_token_exhaustion_has_a_specific_recoverable_reason(self):
        from pmaf.providers.protocol import build_request, parse_reply
        request=build_request('OpenAI','test',[dict(role='system',content='test'),
                                               dict(role='user',content='test')],2048,{})
        partial={'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'},
                 'output':[], 'usage':{'input_tokens':32,'output_tokens':2048}}
        reply=parse_reply(request,HttpResult(200,json.dumps(partial).encode(),'test'))
        self.assertEqual((reply.error,reply.finish_reason),('incomplete_or_refused','max_output_tokens'))

    def test_google_text_tools_disable_native_calls_and_recover(self):
        def response(reason, text=''):
            return HttpResult(200,json.dumps({'candidates':[{'finishReason':reason,
                'content':{'parts':[{'text':text}]}}],
                'usageMetadata':{'promptTokenCount':12,'candidatesTokenCount':20}}).encode(),'test')
        result=self.run_case([response('MALFORMED_FUNCTION_CALL'),
            response('STOP','{"prediction":2,"markdown":"Used the supplied series."}')],
            provider='Google',forecast_format='point',limits=Limits(narrated=True),minimal_submission=True)
        self.assertEqual(result['value'],2)
        self.assertEqual(self.calls[0]['toolConfig']['functionCallingConfig']['mode'],'NONE')
        self.assertIn('native function',json.dumps(self.calls[1]))
        self.assertEqual(self.calls[0]['generationConfig']['responseMimeType'],'application/json')

    def test_google_stops_three_repeated_malformed_function_calls(self):
        body={'candidates':[{'finishReason':'MALFORMED_FUNCTION_CALL','content':{'parts':[]}}]}
        with self.assertRaisesRegex(ValueError,'Repeated incomplete'):
            self.run_case([HttpResult(200,json.dumps(body).encode(),'test')]*3,
                provider='Google',limits=Limits(narrated=True),minimal_submission=True)
        self.assertEqual(len(self.calls),3)

    def test_deepseek_recovers_from_empty_successful_point_forecast_response(self):
        def response(content):
            body = {'choices':[{'finish_reason':'stop','message':{'content':content}}],
                    'usage':{'prompt_tokens':12,'completion_tokens':100}}
            return HttpResult(200,json.dumps(body).encode(),'test')

        result = self.run_case([
            response(''),
            response('{"prediction":0.2,"markdown":"Used the supplied history."}'),
        ], provider='DeepSeek', forecast_format='point', limits=Limits(narrated=True),
            minimal_submission=True)
        self.assertEqual(result['value'], 0.2)
        self.assertIn('compact complete JSON', json.dumps(self.calls[1]))
        self.assertEqual(len(self.reservations), 2)
        self.assertEqual(len(self.usage), 2)

    def test_deepseek_stops_after_three_consecutive_incomplete_outputs(self):
        def response(reason, content):
            body = {'choices':[{'finish_reason':reason,'message':{'content':content}}],
                    'usage':{'prompt_tokens':12,'completion_tokens':100}}
            return HttpResult(200,json.dumps(body).encode(),'test')

        actions = [response('length',''), response('stop','{'), response('stop','')]
        with self.assertRaisesRegex(ValueError, 'Repeated incomplete'):
            self.run_case(actions, provider='DeepSeek', limits=Limits(narrated=True),
                          minimal_submission=True)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[0]['reasoning_effort'], 'low')
        self.assertEqual(self.calls[0]['max_tokens'], 8192)
        self.assertEqual(self.calls[0]['response_format'], {'type':'json_object'})
        held = json.loads((self.root/'run/held.json').read_bytes())
        self.assertEqual(held['reason'], 'repeated_incomplete_output')

    def test_anthropic_max_tokens_gets_a_compact_json_retry(self):
        def response(reason, text):
            body = {'stop_reason':reason,'content':[{'type':'text','text':text}],
                    'usage':{'input_tokens':12,'output_tokens':20}}
            return HttpResult(200,json.dumps(body).encode(),'test')

        result = self.run_case([
            response('max_tokens','{"value":'),
            response('end_turn','{"probability":0.5,"markdown":"The latest value is close to the threshold."}')
        ], provider='Anthropic', limits=Limits(narrated=True), minimal_submission=True)
        self.assertEqual(result['value'], 0.5)
        self.assertIn('compact complete JSON', json.dumps(self.calls[1]))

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

    def test_third_format_error_disables_only_that_tool(self):
        request = {'code':'print(1)', 'environment':'python-stdlib', 'inputs':{}}
        bad = {'action':'tool','tool':'calculation','request':request}
        fixed = {**bad,'request':{**request,'inputs':[]}}
        other = {'action':'tool','tool':'fetch','request':{'url':'https://example.com'}}
        executed = []
        def run(kind, request):
            executed.append(kind)
            return b'ok','text/plain',[]
        actions = [bad, fixed, bad, bad, fixed, other, {'action':'final','value':0.7,'sources':[]}]
        result = self.run_case(actions, operation=run)
        self.assertEqual(executed, ['calculation','fetch'])
        self.assertEqual(result['value'], 0.7)
        events = [json.loads(p.read_text())['data'] for p in sorted((self.audit.recorder.root/'events').glob('*.json'))]
        self.assertEqual([e['count'] for e in events if e.get('code') == 'tool_format_error'], [1, 2, 3])
        self.assertEqual(sum(e.get('code') == 'disabled_tool_request' for e in events), 1)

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
