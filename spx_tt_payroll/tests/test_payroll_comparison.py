import base64
from io import BytesIO
from zipfile import ZipFile

from lxml import etree
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import HttpCase
from odoo.tools.pdf import PdfReader

from .test_earnings_history import TestEarningsHistory
from .test_supplement import TestPayrollSupplement


@tagged('post_install', '-at_install')
class TestPayrollComparison(HttpCase):
    regular = TestPayrollSupplement.regular
    supplement = TestPayrollSupplement.supplement
    complete = TestPayrollSupplement.complete
    second_employee = TestEarningsHistory.second_employee
    full_pay = TestEarningsHistory.full_pay
    new_run = TestEarningsHistory.new_run

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.monthly = cls.env.ref('spx_tt_payroll.pay_frequency_monthly')

    def setUp(self):
        super().setUp()
        self.second_employee('Payroll Comparison QA')

    def wizard(self, **values):
        return self.env['spx.tt.payroll.reporting'].create(dict({
            'report_kind': 'comparison', 'previous_from': '2026-01-01', 'previous_to': '2026-01-31',
            'date_from': '2026-02-01', 'date_to': '2026-02-28'}, **values))

    def test_all_amounts_reconcile_to_each_register_with_supplement(self):
        first, _line = self.regular()
        current, _line = self.regular(start='2026-02-01', end='2026-02-28')
        current.action_mark_paid()
        extra, extra_line, _item = self.supplement(current, 500)
        self.complete(extra, extra_line)
        data = self.wizard()._report_data()
        self.assertEqual(data['counts'], [1, 2])
        self.assertEqual(data['headcount'], [1, 1])
        self.assertEqual(data['employees'][0]['presence'], 'Both periods')
        self.assertEqual(data['employees'][0]['figures']['gross']['change'], 500)
        for side, runs in [('previous', first), ('current', current | extra)]:
            register = self.wizard(report_kind='register', date_from='2026-01-01',
                                   run_ids=[(6, 0, runs.ids)])._report_data()
            for metric in data['comparison']:
                self.assertEqual(metric[side], register['totals'][metric['key']])
                self.assertEqual(metric[side], data['employees'][0]['figures'][metric['key']][side])
        self.assertEqual(self.wizard(payroll_status='paid')._report_data()['counts'], [0, 1])

    def test_disjoint_inclusive_dates_and_distinct_people(self):
        first, _ = self.regular()
        self.regular(start='2026-02-01', end='2026-02-28')
        self.employee.active = False
        self.second_employee('Payroll Comparison QA')
        self.regular(start='2026-03-01', end='2026-03-31')
        options = dict(previous_from='2026-01-31', date_from='2026-03-31', date_to='2026-03-31')
        data = self.wizard(**options)._report_data()
        self.assertEqual(data['counts'], [1, 1])
        previous, current = data['employees']
        self.assertEqual(previous['presence'], 'Previous only')
        self.assertEqual(current['presence'], 'Current only')
        self.assertEqual(previous['figures']['net']['rate'], -1)
        self.assertIsNone(current['figures']['net']['rate'])
        self.assertEqual(self.wizard(**options, run_ids=[(6, 0, first.ids)])._report_data()['counts'], [1, 0])

    def test_held_and_cancelled_do_not_enter_totals(self):
        run, line = self.full_pay()
        with self.assertRaises(UserError):
            self.wizard()._report_data()
        line.write({"review_state": "on_hold", "hold_reason": "QA decision"})
        data = self.wizard(payroll_status='all')._report_data()
        self.assertEqual(data['counts'], [0, 0])
        self.assertEqual(data['omitted'][0]['period'], 'Previous')
        self.assertTrue(data['is_draft'])
        run.action_cancel()
        with self.assertRaises(UserError):
            self.wizard(payroll_status='all')._report_data()

    def test_reject_overlapping_reversed_and_missing_previous_ranges(self):
        for values in ({'previous_to': '2026-02-01'}, {'previous_from': '2026-02-01'},
                       {'previous_from': False}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.wizard(**values)

    def test_preview_pdf_excel_and_saved_payroll(self):
        self.employee.name = '=comparison'
        run, line = self.regular()
        before = line.read(['write_date', 'gross_pay', 'net_pay', 'locked_identity', 'locked_summary'])
        wizard = self.wizard()
        wizard.action_preview()
        self.assertIn('Previous only', wizard.preview_html)
        wizard.action_export_xlsx()
        self.assertIn('2026-01-01_2026-01-31_vs_2026-02-01_2026-02-28', wizard.export_filename)
        with ZipFile(BytesIO(base64.b64decode(wizard.export_file))) as archive:
            ns = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            summary = etree.fromstring(archive.read('xl/worksheets/sheet1.xml'))
            def values(cell):
                return summary.xpath(f'//x:c[@r="{cell}"]/x:v/text()', namespaces=ns)
            self.assertEqual(values('B10'), ['9500'])
            self.assertEqual(values('C10'), ['0'])
            self.assertEqual(values('D10'), ['-9500'])
            self.assertEqual(values('E10'), ['-1'])
            self.assertNotIn(b'<f>', archive.read('xl/worksheets/sheet2.xml'))
            self.assertIn(b'=comparison', archive.read('xl/sharedStrings.xml'))
        report = self.env['ir.actions.report'].with_context(force_report_rendering=True)
        pdf, _kind = report._render_qweb_pdf('spx_tt_payroll.action_report_payroll_register', wizard.ids)
        pages = PdfReader(BytesIO(pdf), strict=False).pages
        self.assertGreaterEqual(len(pages), 2)
        content = ' '.join(' '.join(page.extract_text().split()) for page in pages)
        for term in ('Payroll Comparison', '9,500.00', 'Previous only', 'Employee net pay comparison'):
            self.assertIn(term, content)
        self.assertEqual(before, line.read(['write_date', 'gross_pay', 'net_pay', 'locked_identity', 'locked_summary']))

    def test_saving_filters_discards_previous_preview_and_download(self):
        self.regular()
        wizard = self.wizard()
        for filters in ({'payroll_status': 'paid'}, {'previous_to': '2026-01-30'}):
            wizard.write({'payroll_status': 'completed', 'previous_to': '2026-01-31'})
            wizard.action_preview()
            wizard.action_export_xlsx()
            self.assertTrue(wizard.preview_html and wizard.export_file and wizard.export_filename)
            wizard.write(filters)
            with self.assertRaisesRegex(UserError, 'No employee payroll calculations'):
                wizard.action_preview()
            wizard.invalidate_recordset()
            self.assertFalse(wizard.preview_html)
            self.assertFalse(wizard.export_file)
            self.assertFalse(wizard.export_filename)
