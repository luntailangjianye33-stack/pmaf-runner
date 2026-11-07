import tempfile
import unittest
import zipfile
from pathlib import Path

from pmaf.tabular import monthly_ods


class MonthlySourceTests(unittest.TestCase):
    def workbook(self, root, *, duplicate=False, header='Broilers'):
        def row(*values):
            cells = []
            for value in values:
                attr = f' office:value="{value}"' if isinstance(value, (int, float)) else ''
                cells.append(f'<table:table-cell{attr}><text:p>{value}</text:p></table:table-cell>')
            return '<table:table-row>' + ''.join(cells) + '</table:table-row>'
        data = row('Title') + row('Million Chicks') + row('Year', 'Month', header)
        data += row(2026, 'August', 97.42) + row(2026, 'September', 95.87)
        if duplicate:
            data += row(2026, 'September', 96.0)
        xml = ('<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
               'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
               'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
               '<table:table table:name="Monthly">' + data + '</table:table></office:document-content>')
        path = root / 'source.ods'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('content.xml', xml)
        return path

    def test_month_values_and_source_locations(self):
        with tempfile.TemporaryDirectory() as folder:
            records = monthly_ods(self.workbook(Path(folder)), 'Monthly', 3, 'Broilers', 'Million Chicks')
            self.assertEqual(records[-1], dict(period='2026-09', value=95.87, row=5, column=3))
            self.assertEqual(len(records), 2)

    def test_changed_series_and_duplicate_month_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            for options in ({'header': 'Layers'}, {'duplicate': True}):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    monthly_ods(self.workbook(Path(folder), **options), 'Monthly', 3, 'Broilers', 'Million Chicks')
