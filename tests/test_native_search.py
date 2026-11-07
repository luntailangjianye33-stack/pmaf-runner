import json
import unittest
import tempfile
from pathlib import Path
from pmaf.native_search import search_request, decode_search, delivered_evidence
from pmaf.providers.http import HttpResult
from pmaf.research_audit import ResearchAudit
from pmaf.research_loop import run_assignment


class NativeSearchTests(unittest.TestCase):
    def test_incremental_projection_keeps_all_evidence_text_and_original_stream(self):
        info={'search_results':[{'url':'https://example.org','snippet':'market odds'}]}
        packets=[{'output':{'search_info':info,'choices':[{'message':{'content':[{'text':t}],
                  'reasoning_content':'private transport reasoning'}}]}} for t in ['forecast ', 'probability']]
        evidence={'provider':'Alibaba Cloud','provider_packets':packets,'source_urls':['https://example.org']}
        result=delivered_evidence(evidence)
        self.assertEqual(result['returned_text'],'forecast probability')
        self.assertEqual(result['source_records'],[info])
        self.assertNotIn('private transport reasoning',json.dumps(result))
        self.assertEqual(len(evidence['provider_packets']),2)

    def wire(self, provider):
        return search_request({'provider':provider,'api_model_id':'test'},'GDP definition')

    def response(self, data):
        return HttpResult(200,json.dumps(data).encode(),None)

    def test_each_provider_uses_own_service(self):
        for p,host in [('OpenAI','api.openai.com'),('Anthropic','api.anthropic.com'),
                       ('Google','generativelanguage.googleapis.com'),
                       ('DeepSeek','api.deepseek.com'),('Alibaba Cloud','dashscope-intl.aliyuncs.com')]:
            self.assertIn(host,self.wire(p).url)

    def test_sources_are_required_not_just_generated_links(self):
        data={'status':'completed','output':[{'type':'message','content':[
              {'type':'output_text','text':'https://example.org'}]}]}
        with self.assertRaisesRegex(ValueError,'No verifiable'):
            decode_search(self.wire('OpenAI'),self.response(data))

    def test_prohibited_source_blocks_entire_evidence(self):
        data={'results':[{'url':'https://ec.europa.eu/data'},{'url':'https://polymarket.com/a'}]}
        with self.assertRaisesRegex(ValueError,'Prohibited'):
            decode_search(self.wire('DeepSeek'),self.response(data))

    def test_provider_reasoning_is_omitted_from_archived_search_evidence(self):
        data={'status':'completed','output':[
            {'type':'reasoning','summary':[{'text':'PRIVATE_MARKER'}]},
            {'type':'web_search_call','action':{'query':'GDP',
                'sources':[{'url':'https://ec.europa.eu/data'}]}}]}
        result=decode_search(self.wire('OpenAI'),self.response(data))
        self.assertEqual(result['queries'],['GDP'])
        self.assertEqual(result['source_urls'],['https://ec.europa.eu/data'])
        self.assertNotIn('PRIVATE_MARKER',json.dumps(result))

    def test_provider_metadata_extracts_sources(self):
        source={'url':'https://ec.europa.eu/data'}
        fixtures={
            'DeepSeek':{'results':[source]},
            'OpenAI':{'status':'completed','output':[{'type':'web_search_call',
                       'action':{'query':'GDP','sources':[source]}}]},
            'Anthropic':{'stop_reason':'end_turn','content':[
                         {'type':'web_search_tool_result','content':[source]}]},
            'Google':{'candidates':[{'finishReason':'STOP','groundingMetadata':{
                      'webSearchQueries':['GDP'],'groundingChunks':[{'web':{'uri':source['url']}}]}}]},
        }
        for provider,data in fixtures.items():
            with self.subTest(provider=provider):
                result=decode_search(self.wire(provider),self.response(data))
                self.assertEqual(result['source_urls'],[source['url']])

    def test_stream_requires_terminal_packet_and_retains_sources(self):
        first={'output':{'search_info':{'search_results':[{'url':'https://ec.europa.eu/data'}]}}}
        end={'output':{'choices':[{'finish_reason':'stop'}]}}
        raw=('data: '+json.dumps(first)+'\n\ndata: '+json.dumps(end)+'\n\n').encode()
        result=decode_search(self.wire('Alibaba Cloud'),HttpResult(200,raw,None))
        self.assertEqual(len(result['provider_packets']),2)
        with self.assertRaisesRegex(ValueError,'Incomplete'):
            decode_search(self.wire('Alibaba Cloud'),HttpResult(200,raw.split(b'\n\n')[0],None))

    def test_query_limit(self):
        with self.assertRaises(ValueError):
            search_request({'provider':'DeepSeek','api_model_id':'test'},'x'*129)

    def test_fragment_is_preserved_in_evidence_but_removed_for_fetch(self):
        original='https://ec.europa.eu/report.pdf#page=3'
        result=decode_search(self.wire('DeepSeek'),self.response({'results':[{'url':original}]}))
        self.assertEqual(result['source_urls'],['https://ec.europa.eu/report.pdf'])
        self.assertEqual(result['provider_packets'][0]['results'][0]['url'],original)

    def test_loop_uses_native_search_reserves_and_withholds_rejected_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit=ResearchAudit(Path(tmp)/'audit',identity=dict(experiment_id='test',
                question_id='q',model_config_id='m',repetition=1,dataset_manifest_sha256='a'*64),
                opening='2026-11-01T00:00:00+00:00',closing='2026-11-01T02:00:00+00:00',
                clock=lambda:'2026-11-01T01:00:00+00:00')
            wires,reserved,settled=[],[],[]
            owner=self
            class Transport:
                recorder=audit.recorder
                def send(self,wire,**kwargs):
                    owner.assertEqual(len(reserved),len(wires)+1)
                    wires.append(wire)
                    if len(wires)==2:
                        return owner.response({'status':'completed','output':[
                            {'type':'web_search_call','action':{'sources':[{'url':'https://example.org'}]}},
                            {'type':'message','content':[{'type':'output_text','text':'REJECTED_FACT'}]}]})
                    action=({'action':'tool','tool':'search','request':{'query':'GDP','backend':'OpenAI'}}
                            if len(wires)==1 else {'action':'final','value':0.5,'sources':[]})
                    return owner.response({'status':'completed','output':[{'type':'message',
                        'content':[{'type':'output_text','text':json.dumps(action)}]}]})
            result=run_assignment(root=Path(tmp)/'run',audit=audit,
                model={'provider':'OpenAI','api_model_id':'test'},question_text='test',
                forecast_format='binary_probability',transport=Transport(),
                tool_operation=lambda *a:self.fail('Must use native search'),
                reviewer=lambda *a:dict(classification='prediction_market',reviewer='independent',reason='test'),
                reserve=lambda c,w:reserved.append(c),settle=lambda c,r:settled.append(c))
            self.assertEqual(result['value'],0.5)
            self.assertEqual(len(reserved),3)
            self.assertEqual(reserved,settled)
            self.assertNotIn('REJECTED_FACT',json.dumps(wires[-1].body))
            self.assertIn('tools',wires[1].body)
