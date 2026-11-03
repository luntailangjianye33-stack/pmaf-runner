import io
import importlib.util
import json
import sys
import unittest
from pathlib import Path

from pmaf.document_reader import extract
from pmaf.accounts import json_bytes
from pmaf.research_loop import Limits
from pmaf.research_tools import ResearchTools
import test_research_loop as fixtures

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from check_document_worker import pdf_fixture, workbook_fixture


@unittest.skipUnless(all(importlib.util.find_spec(m) for m in ('pypdf','openpyxl')),
                     'Install deploy/requirements-documents.lock for document fixtures')
class DocumentReadingTests(unittest.TestCase):
    def test_pdf_text_and_unreadable_page(self):
        from pypdf import PdfWriter
        pdf=pdf_fixture()
        self.assertEqual(extract(pdf,'pdf:info')['pages'],1)
        self.assertIn('Bank scenario: 2.4 percent',extract(pdf,'pdf:1')['text'])
        writer=PdfWriter()
        writer.add_blank_page(width=100,height=100)
        buf=io.BytesIO()
        writer.write(buf)
        self.assertEqual(extract(buf.getvalue(),'pdf:1')['status'],'no_text_layer')

    def test_excel_selection_and_limits(self):
        original=workbook_fixture()
        self.assertEqual(extract(original,'xlsx:sheets')['sheets'],['Prices'])
        sheet=extract(original,'xlsx:Prices!A2:B2')
        self.assertEqual(sheet['rows'],[{'A2':'2026-08','B2':107.5}])
        self.assertEqual(sheet['top_left_context'][0][1],'Index (2020=100)')
        with self.assertRaises(ValueError):
            extract(original,'xlsx:Prices!A1:B513')

    def exercise(self, review):
        case=fixtures.ResearchLoopTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        url='https://example.com/bank-report.pdf'
        tools=ResearchTools(case.audit,fetch=lambda url,**kw:(pdf_fixture(),'application/pdf',[url]),
                            document_converter=lambda raw,selector,**kw:json_bytes(extract(raw,selector)))
        def ref(kind):
            return next(p.name for p in (case.audit.root/'events').iterdir()
                        if json.loads((p/'receipt.json').read_bytes())['kind']==kind)
        def request():
            return dict(action='tool',tool='extraction',
                        request=dict(source_event_id=ref('download'),extractor='pdf:1'))
        result=case.run_case([dict(action='tool',tool='download',request=dict(url=url)),request,
                              lambda:dict(action='final',value=0.24,
                                          sources=[ref('extraction')] if review=='allowed' else [],
                                          rationale='Test forecast.',uncertainty='Index revisions.')],
                             limits=Limits(narrated=True),operation=tools,review=review)
        parent=case.audit.root/'events'/ref('download')
        child=case.audit.root/'events'/ref('extraction')
        self.assertFalse((parent/'delivery.json').exists())
        self.assertNotIn('Bank scenario:',json.dumps(case.calls[1]))
        excerpt=json.loads((child/'payload.bin').read_bytes())
        self.assertEqual(excerpt['source_sha256'],json.loads((parent/'receipt.json').read_bytes())['sha256'])
        if review=='allowed':
            self.assertIn('Bank scenario:',json.dumps(case.calls[-1]))
            self.assertEqual(result['sources'],[child.name])
        else:
            self.assertFalse((child/'delivery.json').exists())
            self.assertNotIn('Bank scenario:',json.dumps(case.calls[-1]))

    def test_spreadsheet_excerpt_is_usable_as_calculation_input(self):
        case=fixtures.ResearchLoopTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        source='https://example.com/table.xlsx'
        def calculator(code,inputs,**opts):
            self.assertEqual(len(inputs),1)
            rows=json.loads(next(iter(inputs.values())))['rows']
            return json_bytes(dict(stdout=str(rows[0]['B2']),workspace={},exit_code=0))
        tools=ResearchTools(case.audit,fetch=lambda url,**kw:(workbook_fixture(),'application/octet-stream',[url]),
                            document_converter=lambda raw,s,**kw:json_bytes(extract(raw,s)),calculator=calculator)
        def ref(kind):
            return next(p.name for p in (case.audit.root/'events').iterdir()
                        if json.loads((p/'receipt.json').read_bytes())['kind']==kind)
        actions=[dict(action='tool',tool='download',request=dict(url=source)),
                 lambda:dict(action='tool',tool='calculation',request=dict(inputs=[ref('download')],
                             environment='python-stdlib',code='print(inputs)')),
                 lambda:dict(action='tool',tool='extraction',request=dict(source_event_id=ref('download'),
                             extractor='xlsx:Prices!A2:B2')),
                 lambda:dict(action='tool',tool='calculation',request=dict(inputs=[ref('extraction')],
                             environment='python-stdlib',code='print(inputs)')),
                 lambda:dict(action='final',value=0.5,sources=[ref('extraction')],
                             rationale='Fixture.',uncertainty='Fixture.')]
        case.run_case(actions,operation=tools,limits=Limits(narrated=True))
        self.assertIn('unavailable_tool_input',json.dumps(case.calls[2]))
        self.assertIn('107.5',json.dumps(case.calls[-1]))
        self.assertEqual(len(list((case.audit.root/'events').iterdir())),3)

    def test_fetch_with_pdf_mime_does_not_deliver_an_unparseable_original(self):
        case=fixtures.ResearchLoopTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        url='https://example.com/download'
        tools=ResearchTools(case.audit,fetch=lambda u,**kw:(b'PRIVATE_FIXTURE','application/pdf',[u]))
        case.run_case([dict(action='tool',tool='fetch',request=dict(url=url)),
                       dict(action='final',value=0.5,sources=[],rationale='Supplied data.',uncertainty='Unknown.')],
                      operation=tools,limits=Limits(narrated=True))
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(case.calls[1]))
        self.assertIn('document_available_for_extraction',json.dumps(case.calls[1]))

    def test_allowed_excerpt_is_delivered(self):
        self.exercise('allowed')

    def test_disallowed_excerpt_is_withheld(self):
        self.exercise('republication_of_prohibited')

