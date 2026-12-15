"""Exercise the actual renderer across Odoo-supported PDF library versions.

Run outside Odoo; only its PDF import is supplied by the selected backend.
The full ORM suite separately covers certificate allocation and permissions.
"""
import importlib
import importlib.util
import os
from io import BytesIO
from pathlib import Path
import sys
import types
import unittest

import fitz


class TestTD4PdfBackends(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = importlib.import_module(os.environ.get('TT_PDF_BACKEND', 'pypdf'))
        # Odoo unwraps indirect values in DictionaryObject.get.
        def unwrapped_get(obj, key, default=None):
            try:
                return obj[key]
            except KeyError:
                return default
        cls.backend.generic.DictionaryObject.get = unwrapped_get
        sys.modules['odoo'] = types.ModuleType('odoo')
        sys.modules['odoo.tools'] = types.ModuleType('odoo.tools')
        sys.modules['odoo.tools.pdf'] = cls.backend
        cls.reports = Path(__file__).resolve().parents[1] / 'spx_tt_payroll' / 'reports'
        spec = importlib.util.spec_from_file_location('td4_renderer', cls.reports / 'td4_pdf.py')
        cls.renderer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.renderer)
        cls.values = dict.fromkeys(cls.renderer.FIELD_MAP.values(), 0)
        cls.values.update(year=2025, employee_block='SYNTHETIC QA ONLY',
                          employer_block='TEST COMPANY ONLY', employee_bir='0001234568',
                          employee_nis='012345679', employer_bir='0007654321',
                          employer_paye='PYE-12345678', gross_earnings=200,
                          remuneration=200, paye=5)

    def test_original_forms_render_and_reopen(self):
        for kind in ('Income', 'Pension', 'Severance'):
            template = self.reports / 'forms' / ('td4_severance.pdf' if kind == 'Severance' else 'td4.pdf')
            original = fitz.open(template)
            original_images = [original.extract_image(x[0])['image'] for x in original[0].get_images()]
            for editable in (True, False):
                with self.subTest(kind=kind, editable=editable):
                    content = self.renderer.render_td4(template.read_bytes(), self.values,
                                                       editable=editable, pension=kind == 'Pension')
                    doc = fitz.open(stream=content, filetype='pdf')
                    self.assertEqual(len(doc), 1)
                    page = doc[0]
                    text = page.get_text()
                    self.assertIn('200.00', text)
                    if kind != 'Income':
                        self.assertIn(kind.upper(), text)
                    self.assertEqual([doc.extract_image(x[0])['image'] for x in page.get_images()], original_images)
                    widgets = list(page.widgets() or [])
                    self.assertEqual(len(widgets), 27 if editable else 0)
                    # Force full rendering, then edit, save and reopen using
                    # an independent reader rather than trusting extraction.
                    self.assertTrue(page.get_pixmap().samples)
                    if editable:
                        widget = next(w for w in widgets if w.field_name == 'EMPLOYEES NAME AND RESIDENTIAL ADDRESS')
                        widget.field_value = 'EDITED SYNTHETIC QA'
                        widget.update()
                        reopened = fitz.open(stream=doc.tobytes(), filetype='pdf')
                        self.assertIn('EDITED SYNTHETIC QA', reopened[0].get_text())
                        if kind != 'Income':
                            self.assertIn(kind.upper(), reopened[0].get_text())
                    parsed = self.backend.PdfReader(BytesIO(content), strict=False)
                    self.assertEqual(len(parsed.pages), 1)


if __name__ == '__main__':
    unittest.main()
