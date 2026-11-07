"""Fixed PDF/XLSX reader. Parse original bytes only inside the document worker."""
import base64
import io
import json
import re
import sys
from zipfile import ZipFile

MAX_DOCUMENT = 8 * 1024 * 1024
MAX_DOCUMENT_WIRE = 12 * 1024 * 1024
ROUTER = 'runner:quarantined-document-v1'


def document_kind(raw,content_type=''):
    mime=content_type.partition(';')[0].strip().lower()
    if raw.lstrip()[:5]==b'%PDF-' or mime=='application/pdf':
        return 'pdf'
    if raw.startswith(b'PK\x03\x04') or mime=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':
        return 'xlsx'  # Candidate only. The isolated reader verifies the workbook.
    return None


def selector_kind(selector):
    if re.fullmatch(r'pdf:(info|[1-9][0-9]{0,4})', selector):
        return 'pdf'
    if selector == 'xlsx:sheets' or re.fullmatch(
            r'xlsx:.{1,31}![A-Z]{1,3}[1-9][0-9]{0,6}:[A-Z]{1,3}[1-9][0-9]{0,6}', selector):
        return 'xlsx'
    return None


def extract(raw, selector):
    if len(raw) > MAX_DOCUMENT or not selector_kind(selector) or document_kind(raw) != selector_kind(selector):
        raise ValueError('Unsupported document or selector')
    if selector.startswith('pdf:'):
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(raw))
        if pdf.is_encrypted:
            raise ValueError('Encrypted PDF')
        info = {'pages':len(pdf.pages)}
        if selector == 'pdf:info':
            entries=[]
            pending=list(reversed(pdf.outline))
            while pending and len(entries)<60:
                item=pending.pop()
                if isinstance(item,list):
                    pending.extend(reversed(item))
                else:
                    index=pdf.get_destination_page_number(item)
                    if index is not None and index>=0:
                        entries.append({'page':index+1,'heading':str(item.title)[:240]})
            info['outline']=entries
        else:
            page = int(selector.split(':')[1])
            text = pdf.pages[page-1].extract_text(extraction_mode='layout') or ''
            info.update(page=page, text=text, status='text_layer' if text.strip() else 'no_text_layer',
                        caution='Verify equations against the original page; layout is approximate.')
        return info

    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries, get_column_letter
    with ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if (len(entries)>2048 or sum(e.file_size for e in entries)>32*1024*1024
                or 'xl/workbook.xml' not in archive.namelist()):
            raise ValueError('Unsupported or oversized workbook')
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    try:
        if selector == 'xlsx:sheets':
            return {'sheets':book.sheetnames}
        sheet, area = selector[5:].rsplit('!',1)
        x,y,x2,y2 = range_boundaries(area)
        if x2 < x or y2 < y or x2>16384 or y2>1048576 or (x2-x+1)*(y2-y+1)>512:
            raise ValueError('Range must contain 1 to 512 cells')
        rows = []
        for idx,row in enumerate(book[sheet].iter_rows(min_row=y,max_row=y2,min_col=x,max_col=x2,
                                                       values_only=True),y):
            rows.append({get_column_letter(x+i)+str(idx):v for i,v in enumerate(row)})
        headings=[list(r) for r in book[sheet].iter_rows(min_row=1,max_row=6,min_col=1,
                                                         max_col=min(16,max(4,x2)),values_only=True)]
        return {'sheet':sheet,'range':area,'rows':rows,'top_left_context':headings,
                'values':'Stored cell values only; formula caches may be missing or stale.'}
    finally:
        book.close()


if __name__ == '__main__':
    request = json.loads(sys.stdin.buffer.read(MAX_DOCUMENT_WIRE+1))
    data = extract(base64.b64decode(request['original'],validate=True), request['selector'])
    output = json.dumps(data, ensure_ascii=False, default=str).encode('utf-8')
    if len(output)>80000:
        raise ValueError('Excerpt too large')
    sys.stdout.buffer.write(output)

