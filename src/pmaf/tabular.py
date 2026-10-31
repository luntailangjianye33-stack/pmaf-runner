"""Strict monthly source readers for archived UK statistical workbooks.

Readers return values and cell locations; release identity and vintage acceptance
remain the responsibility of the calling outcome workflow.
"""
import calendar
import math
import re
import zipfile
from defusedxml import ElementTree as ET

NS = {'table': 'urn:oasis:names:tc:opendocument:xmlns:table:1.0',
      'office': 'urn:oasis:names:tc:opendocument:xmlns:office:1.0'}


def ods_rows(path, sheet):
    with zipfile.ZipFile(path) as z:
        if z.getinfo('content.xml').file_size > 32*1024*1024:
            raise ValueError('Oversized workbook XML')
        root = ET.fromstring(z.read('content.xml'))
    tables = [t for t in root.findall('.//table:table', NS)
              if t.get('{'+NS['table']+'}name') == sheet]
    if len(tables) != 1:
        raise ValueError('Missing or duplicate sheet')
    rows = []
    for row in tables[0].findall('table:table-row', NS):
        cells = []
        for cell in row:
            repeat = int(cell.get('{'+NS['table']+'}number-columns-repeated', '1'))
            text = ''.join(cell.itertext()).strip()
            numeric = cell.get('{'+NS['office']+'}value')
            value = float(numeric) if numeric is not None else text
            # Only the first 32 columns are relevant to these published tables.
            cells.extend([value]*min(repeat, max(0, 32-len(cells))))
        repeat = int(row.get('{'+NS['table']+'}number-rows-repeated', '1'))
        if any(v != '' for v in cells):
            if repeat != 1:
                raise ValueError('Repeated nonempty rows require explicit review')
            rows.append(cells)
        else:
            if repeat + len(rows) > 5000:
                break
            rows.extend([cells]*repeat)
    return rows


def monthly_ods(path, sheet, column, header, unit):
    rows = ods_rows(path, sheet)
    if unit not in str(rows[1][0]) or rows[2][column-1] != header:
        raise ValueError('Workbook unit or column changed')
    result=[]
    for index, row in enumerate(rows[3:], start=4):
        if len(row) < column or type(row[0]) not in (int, float):
            continue
        month = re.sub(r'[^A-Za-z]', '', str(row[1]))
        if month not in list(calendar.month_name)[1:]:
            continue
        value = row[column-1]
        if type(value) not in (int, float) or not math.isfinite(value):
            continue
        period = f'{int(row[0]):04d}-{list(calendar.month_name).index(month):02d}'
        result.append(dict(period=period, value=value, row=index, column=column))
    if len({r['period'] for r in result}) != len(result):
        raise ValueError('Duplicate monthly observation')
    return sorted(result, key=lambda x:x['period'])


def monthly_electricity(path):
    from openpyxl import load_workbook
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook['Month']
        if 'monthly data (TWh)' not in str(sheet['A1'].value) or sheet['N6'].value != 'Total electricity available':
            raise ValueError('Electricity table definition changed')
        result=[]
        for row in sheet.iter_rows(min_row=7, max_col=14):
            label, value = row[0].value, row[13].value
            if not isinstance(label, str):
                continue
            m=re.fullmatch(r'([A-Za-z]+) (\d{4})(?:\s*\[.*\])?', label.strip())
            if not m or m[1] not in list(calendar.month_name)[1:]:
                continue
            if type(value) not in (int,float) or not math.isfinite(value):
                continue
            result.append(dict(period=f'{m[2]}-{list(calendar.month_name).index(m[1]):02d}',
                               value=value, cell=row[13].coordinate))
        if len({r['period'] for r in result}) != len(result):
            raise ValueError('Duplicate electricity month')
        return sorted(result,key=lambda x:x['period'])
    finally:
        workbook.close()


def read_target(path, target):
    spec=target.get('tabular_source', {'kind':target['resolution']['kind']})
    if spec['kind']=='uk_gas_xlsx': return monthly_gas(path)
    if spec['kind']=='uk_poultry_ods':
        return monthly_ods(path,spec['sheet'],spec['column'],spec['header'],spec['unit_label'])
    if spec['kind']=='uk_electricity_xlsx':
        return monthly_electricity(path)
    raise ValueError('Unsupported tabular source')


def monthly_gas(path):
    from openpyxl import load_workbook
    workbook=load_workbook(path,read_only=True,data_only=True)
    try:
        sheet=workbook['Month (GWh)']
        if 'monthly data (GWh)' not in str(sheet['A1'].value) or sheet['L8'].value!='Domestic':
            raise ValueError('Gas table definition changed')
        result=[]
        for row in sheet.iter_rows(min_row=9,max_col=12):
            label,value=row[0].value,row[11].value
            if not isinstance(label,str): continue
            label=re.sub(r'\[[^]]*\]','',label).strip()
            m=re.fullmatch(r'([A-Za-z]+) (\d{4})',label)
            if not m or m[1] not in list(calendar.month_name)[1:]: continue
            if type(value) not in (int,float) or not math.isfinite(value): continue
            result.append(dict(period=f'{m[2]}-{list(calendar.month_name).index(m[1]):02d}',
                               value=value,cell=row[11].coordinate))
        if len({r['period'] for r in result})!=len(result): raise ValueError('Duplicate gas month')
        return sorted(result,key=lambda x:x['period'])
    finally: workbook.close()
