"""Offline document worker acceptance using synthetic documents and no model API."""
import argparse
import io
import json
from functools import partial

from pmaf.research_tools import isolated_document, socket_document


def pdf_fixture():
    # A one-page PDF with a genuine searchable text layer.
    stream=b'BT /F1 12 Tf 20 60 Td (Bank scenario: 2.4 percent) Tj ET'
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
             b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 100] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
             b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
             b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
    out=io.BytesIO(b'%PDF-1.4\n')
    out.seek(0,2)
    offsets=[]
    for number,obj in enumerate(objects,1):
        offsets.append(out.tell())
        out.write(f'{number} 0 obj\n'.encode()+obj+b'\nendobj\n')
    start=out.tell()
    out.write(b'xref\n0 6\n0000000000 65535 f \n')
    for offset in offsets:
        out.write(f'{offset:010d} 00000 n \n'.encode())
    out.write(f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF'.encode())
    return out.getvalue()


def workbook_fixture():
    from openpyxl import Workbook
    book=Workbook()
    sheet=book.active
    sheet.title='Prices'
    sheet.append(['Period','Index (2020=100)'])
    sheet.append(['2026-08',107.5])
    buf=io.BytesIO()
    book.save(buf)
    book.close()
    return buf.getvalue()


def check(converter):
    page=json.loads(converter(pdf_fixture(),'pdf:1'))
    cells=json.loads(converter(workbook_fixture(),'xlsx:Prices!A1:B2'))
    if ('Bank scenario: 2.4 percent' not in page['text'] or cells['rows'][1]['B2']!=107.5
            or not page.get('image') or page['image']!=cells.get('image')):
        raise ValueError('Document worker failed synthetic acceptance')
    return page['image']


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket',default='/run/pmaf-calc.sock')
    parser.add_argument('--direct-worker',action='store_true')
    args=parser.parse_args()
    print(check(isolated_document if args.direct_worker else partial(socket_document,socket_path=args.socket)))

