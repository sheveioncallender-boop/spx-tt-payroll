import base64
from io import BytesIO
from zipfile import ZipFile

from lxml import etree
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import HttpCase
from odoo.tools.pdf import PdfReader

from .test_calculation_fixes import TestCalculationFixes
from .test_earnings_history import TestEarningsHistory
from .test_supplement import TestPayrollSupplement


@tagged('post_install', '-at_install')
class TestItemBreakdown(HttpCase):
    new_run = TestCalculationFixes.new_run
    regular = TestPayrollSupplement.regular
    supplement = TestPayrollSupplement.supplement
    complete = TestPayrollSupplement.complete
    second_employee = TestEarningsHistory.second_employee

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.monthly = cls.env.ref('spx_tt_payroll.pay_frequency_monthly')

    def setUp(self):
        super().setUp()
        self.second_employee('Item breakdown QA')

    def report(self, **values):
        return self.env['spx.tt.payroll.reporting'].create(dict({
            'report_kind': 'item_breakdown', 'date_from': '2026-01-01', 'date_to': '2026-01-31',
            'employee_id': self.employee.id}, **values))

    def test_hidden_additions_loan_and_statutory_tie_to_register(self):
        base, _line = self.regular()
        base.action_mark_paid()
        extra, line, bonus = self.supplement(base, 500)
        bonus.write({'description': '=Saved bonus', 'show_on_payslip': False})
        self.env['spx.tt.payroll.run.item'].create({
            'run_employee_id': line.id, 'pay_item_id': self.env.ref('spx_tt_payroll.pay_item_loan').id,
            'description': 'Loan instalment', 'calculation_method': 'manual', 'manual_amount': 35})
        self.complete(extra, line)
        before = line.read(['write_date','gross_pay','total_deductions','net_pay','locked_summary'])
        data = self.report()._report_data()
        self.assertEqual(data['differences'], 0)
        totals = data['section_totals']
        self.assertEqual((totals['addition'], totals['loan']), (500, 35))
        self.assertEqual(totals['item_deductions'], data['totals']['deductions'])
        self.assertEqual(data['totals']['gross'], 10000)
        self.assertFalse(any(d['group'] not in ('Addition','Loan or advance','Other deduction','Statutory deduction')
                             for d in data['details']))
        saved = next(d for d in data['details'] if d['item_id'] == bonus.id)
        self.assertEqual((saved['regular_run'], saved['description'], saved['visible']), (base.name, '=Saved bonus', False))
        self.assertEqual(self.report(payroll_status='paid')._report_data()['section_totals']['addition'], 0)
        self.assertEqual(before, line.read(['write_date','gross_pay','total_deductions','net_pay','locked_summary']))

    def test_repeated_items_negative_deductions_and_historical_description(self):
        _run, line = self.new_run()
        pay_item = self.env['spx.tt.pay.item'].create({'name': 'Club dues', 'code': 'QA_CLUB',
                                                       'category': 'deduction', 'calculation_method': 'manual'})
        for value in (30, -5):
            self.env['spx.tt.payroll.run.item'].create({'run_employee_id': line.id, 'pay_item_id': pay_item.id,
                'description': 'Club deduction', 'manual_amount': value})
        pay_item.name = 'Renamed club item'
        data = self.report(payroll_status='draft')._report_data()
        club = next(d for d in data['item_summary'] if d['description'] == 'Club deduction')
        self.assertEqual((club['count'], club['amount']), (2,25))
        self.assertEqual(data['section_totals']['other'], 25)
        self.assertEqual(data['differences'], 0)
        self.assertTrue(data['is_draft'])

    def test_held_cancelled_access_and_cached_output(self):
        run, line = self.new_run()
        line.write({"review_state": "on_hold", "hold_reason": "QA decision"})
        wizard = self.report(payroll_status='all')
        data = wizard._report_data()
        self.assertEqual((data['details'], data['checks'], data['section_totals']['item_deductions']), ([], [], 0))
        self.assertEqual(data['omitted'][0]['line_id'], line.id)
        wizard.action_preview()
        self.assertIn('outside totals', wizard.preview_html)
        wizard.action_export_xlsx()
        wizard.write({'date_to': '2026-02-01'})
        self.assertFalse(wizard.export_file or wizard.preview_html)
        with self.assertRaises(AccessError):
            wizard.with_user(self.env.ref('base.public_user'))._report_data()
        run.action_cancel()
        with self.assertRaises(UserError):
            wizard._report_data()

    def test_native_preview_excel_and_pdf(self):
        base, _employee = self.regular()
        extra, line, bonus = self.supplement(base, 500)
        bonus.description = '=Historical allowance'
        self.complete(extra, line)
        wizard = self.report(run_ids=[(6, 0, extra.ids)])
        wizard.action_preview()
        self.assertIn('=Historical allowance', wizard.preview_html)
        wizard.action_export_xlsx()
        self.assertIn('Additions_and_Deductions', wizard.export_filename)
        with ZipFile(BytesIO(base64.b64decode(wizard.export_file))) as book:
            ns = {'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            sheet = etree.fromstring(book.read('xl/worksheets/sheet1.xml'))
            self.assertEqual(sheet.xpath('//x:c[@r="E7"]/x:v/text()', namespaces=ns), ['500'])
            self.assertEqual(sheet.xpath('//x:c[@r="L7"]/x:v/text()', namespaces=ns), ['0'])
            self.assertNotIn(b'<f>', book.read('xl/worksheets/sheet3.xml'))
            self.assertIn(b'=Historical allowance', book.read('xl/sharedStrings.xml'))
        pdf, _format = self.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(
            'spx_tt_payroll.action_report_payroll_register', wizard.ids)
        rendered = ' '.join(' '.join(page.extract_text().split()) for page in PdfReader(BytesIO(pdf), strict=False).pages)
        for label in ('Additions and Deductions Breakdown', 'Historical allowance', '500.00'):
            self.assertIn(label, rendered)
