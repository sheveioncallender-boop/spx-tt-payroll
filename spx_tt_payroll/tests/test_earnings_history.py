"""Employee history totals, scope, exports and unchanged saved payroll."""
import base64
from io import BytesIO
from zipfile import ZipFile
from unittest.mock import patch

from lxml import etree
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import HttpCase, new_test_user
from odoo.tools.pdf import PdfReader

from .test_supplement import TestPayrollSupplement
from .test_calculation_fixes import TestCalculationFixes
from .test_statutory_resolution import TestStatutoryResolution
from ..wizard.payroll_reporting import AMOUNTS


@tagged('post_install', '-at_install')
class TestEarningsHistory(HttpCase):
    new_run = TestCalculationFixes.new_run
    full_pay = TestCalculationFixes.full_pay
    regular = TestPayrollSupplement.regular
    supplement = TestPayrollSupplement.supplement
    complete = TestPayrollSupplement.complete
    direction = TestStatutoryResolution.direction

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.monthly = cls.env.ref('spx_tt_payroll.pay_frequency_monthly')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Earnings QA', 'company_id': cls.env.company.id, 'birthday': '1980-01-01',
            'tt_payroll_status': 'active', 'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': cls.monthly.id, 'tt_payment_method': 'cash',
            'tt_bir_number': 'TEST', 'tt_nis_number': 'TEST'})

    def wizard(self, **values):
        return self.env['spx.tt.payroll.reporting'].create(dict({
            'date_from': '2026-01-01', 'date_to': '2026-02-28', 'report_kind': 'earnings_history'}, **values))

    def second_employee(self, name):
        self.employee = self.env['hr.employee'].create({
            'name': name, 'company_id': self.env.company.id, 'birthday': '1985-01-01',
            'tt_payroll_status': 'active', 'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': self.monthly.id, 'tt_payment_method': 'cash',
            'tt_bir_number': 'TEST2', 'tt_nis_number': 'TEST2'})
        return self.employee

    def test_employee_and_month_totals_match_saved_register(self):
        self.regular()
        self.regular(start='2026-02-01', end='2026-02-28')
        wizard = self.wizard()
        data = wizard._report_data()
        self.assertEqual(data['title'], 'Employee Earnings History')
        self.assertEqual(data['totals']['employees'], 1)
        self.assertEqual(data['totals']['gross'], 19000)
        self.assertEqual(data['employees'][0]['totals']['calculations'], 2)
        self.assertEqual([r['pay_date'] for r in data['history_rows']], ['2026-01-31', '2026-02-28'])
        self.assertEqual([m['month'] for m in data['months']], ['2026-01', '2026-02'])
        wizard.report_kind = 'register'
        register = wizard._report_data()
        for key in AMOUNTS:
            self.assertAlmostEqual(data['totals'][key], register['totals'][key], places=2)
            self.assertAlmostEqual(sum(m['totals'][key] for m in data['months']), data['totals'][key], places=2)

    def test_same_names_separate_and_changed_archived_name_preserves_history(self):
        department = self.env['hr.department'].create({'name': 'Original Department', 'company_id': self.env.company.id})
        self.employee.department_id = department
        self.regular()
        first = self.employee
        first.name = 'Renamed QA'
        self.regular(start='2026-02-01', end='2026-02-28')
        first.active = False
        self.second_employee('Renamed QA')
        self.regular()
        data = self.wizard()._report_data()
        self.assertEqual(len(data['employees']), 2)
        self.assertEqual({section['number'] for section in data['employees']}, {1, 2})
        first_section = next(s for s in data['employees'] if s['employee_id'] == first.id)
        self.assertEqual(first_section['totals']['gross'], 19000)
        self.assertEqual(first_section['names'], 'Earnings QA / Renamed QA')
        first.department_id = False
        department.name = 'Renamed Department'
        filtered = self.wizard(employee_id=first.id, department_id=department.id)._report_data()
        self.assertEqual(filtered['totals']['gross'], 19000)
        self.assertEqual(filtered['employees'][0]['departments'], 'Original Department')

    def test_paid_filter_supplements_and_negative_refunds(self):
        run, original = self.regular()
        run.action_mark_paid()
        extra, line, item = self.supplement(run, 500)
        self.complete(extra, line)
        refund_run, refund, item = self.supplement(run, 0)
        self.direction(refund, correction_of_id=original.id, paye=-100, employee_nis=0,
                       employer_nis=0, health_surcharge=0).action_apply()
        self.complete(refund_run, refund)
        data = self.wizard()._report_data()
        self.assertEqual(data['totals']['gross'], 10000)
        self.assertEqual(data['totals']['wages'], 9500)
        self.assertEqual(data['employees'][0]['totals']['calculations'], 3)
        correction = next(r for r in data['history_rows'] if r['line_id'] == refund.id)
        self.assertEqual(correction['paye'], -100)
        self.assertEqual(correction['net'], 100)
        self.assertEqual(correction['correction_of'], run.name)
        self.assertEqual(self.wizard(payroll_status='paid')._report_data()['totals']['gross'], 9500)

    def test_draft_cancelled_held_and_empty_scope(self):
        run, line = self.full_pay()
        with self.assertRaises(UserError):
            self.wizard()._report_data()
        draft = self.wizard(payroll_status='all')._report_data()
        self.assertTrue(draft['is_draft'])
        line.write({"review_state": "on_hold", "hold_reason": "QA decision"})
        held = self.wizard(payroll_status='all')._report_data()
        self.assertEqual(held['employees'], [])
        self.assertEqual(held['totals']['gross'], 0)
        self.assertEqual(len(held['omitted']), 1)
        wizard = self.wizard(payroll_status='all')
        wizard.action_preview()
        wizard.action_export_xlsx()
        self.assertIn('Held / Excluded', wizard.preview_html)
        run.action_cancel()
        with self.assertRaises(UserError):
            self.wizard(payroll_status='all')._report_data()

    def test_inclusive_pay_date_range_and_no_opening_balances(self):
        run, line = self.full_pay()
        run.payment_date = '2026-02-05'
        data = self.wizard(payroll_status='all', date_from='2026-02-05', date_to='2026-02-05')._report_data()
        self.assertEqual(data['months'][0]['month'], '2026-02')
        self.assertEqual(data['history_rows'][0]['period_from'], '2026-01-01')
        self.assertEqual(data['totals']['gross'], line.gross_pay)
        with self.assertRaises(UserError):
            self.wizard(payroll_status='all', date_to='2026-02-04')._report_data()

    def test_excel_dates_numbers_totals_and_safe_employee_names(self):
        self.employee.name = '=HYPERLINK("https://example.invalid","test")'
        self.regular()
        wizard = self.wizard()
        wizard.action_export_xlsx()
        self.assertEqual(wizard.export_filename, 'TT_Payroll_Employee_Earnings_History_2026-01-01_2026-02-28.xlsx')
        ns = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        with ZipFile(BytesIO(base64.b64decode(wizard.export_file))) as archive:
            book = etree.fromstring(archive.read('xl/workbook.xml'))
            self.assertEqual(book.xpath('//x:sheet/@name', namespaces=ns),
                             ['Employee Summary', 'Earnings History', 'Monthly Summary', 'Held and Excluded'])
            summary = etree.fromstring(archive.read('xl/worksheets/sheet1.xml'))
            self.assertEqual(summary.xpath('//x:c[@r="H9"]/x:v/text()', namespaces=ns), ['9500'])
            self.assertEqual(summary.xpath('//x:c[@r="H10"]/x:v/text()', namespaces=ns), ['9500'])
            history = etree.fromstring(archive.read('xl/worksheets/sheet2.xml'))
            self.assertEqual(history.xpath('//x:c[@r="M9"]/x:v/text()', namespaces=ns), ['9500'])
            date_cell = history.xpath('//x:c[@r="D9"]', namespaces=ns)[0]
            self.assertNotEqual(date_cell.get('t'), 's')
            self.assertGreater(float(date_cell.find('x:v', namespaces=ns).text), 45000)
            for number in range(1, 5):
                sheet = etree.fromstring(archive.read(f'xl/worksheets/sheet{number}.xml'))
                self.assertFalse(sheet.xpath('//x:f', namespaces=ns))
                self.assertFalse(sheet.xpath('//x:hyperlink', namespaces=ns))
            self.assertIn('HYPERLINK', archive.read('xl/sharedStrings.xml').decode())

    def test_preview_pdf_and_exports_do_not_change_payroll(self):
        run, line = self.regular()
        before = line.read(['write_date', 'gross_pay', 'net_pay', 'locked_summary', 'locked_identity'])
        changes = run.change_ids.ids
        wizard = self.wizard()
        with patch.object(type(line), '_calculate_statutory_items', side_effect=AssertionError('Report recalculated')), \
                patch.object(type(line), '_get_ytd_values', side_effect=AssertionError('Report read live YTD')):
            wizard.action_preview()
            wizard.action_export_xlsx()
            action = wizard.with_context(discard_logo_check=True).action_print_pdf()
            self.assertEqual(action['report_name'], 'spx_tt_payroll.report_payroll_register')
            report = self.env['ir.actions.report'].with_context(force_report_rendering=True)
            pdf, kind = report._render_qweb_pdf('spx_tt_payroll.action_report_payroll_register', wizard.ids)
        self.assertIn('Employee Earnings History', wizard.preview_html)
        self.assertIn('9,500.00', wizard.preview_html)
        pages = PdfReader(BytesIO(pdf), strict=False).pages
        self.assertGreaterEqual(len(pages), 2)
        for page in pages:
            self.assertEqual(tuple(map(float, page.mediabox)), (0, 0, 792, 612))
        text = ' '.join(' '.join(p.extract_text().split()) for p in pages)
        self.assertIn('Employee Earnings History', text)
        self.assertIn('Employee total', text)
        self.assertIn('9,500.00', text)
        self.assertEqual(before, line.read(['write_date', 'gross_pay', 'net_pay', 'locked_summary', 'locked_identity']))
        self.assertEqual(changes, run.change_ids.ids)

    def test_long_history_pdf_continues_without_missing_rows(self):
        self.regular()
        wizard = self.wizard()
        data = wizard._report_data()
        section = data['employees'][0]
        section['rows'] = [dict(section['rows'][0], run=f'HISTORYROW{n:03d}') for n in range(36)]
        report = self.env['ir.actions.report'].with_context(force_report_rendering=True)
        with patch.object(type(wizard), '_report_data', return_value=data):
            pdf, kind = report._render_qweb_pdf('spx_tt_payroll.action_report_payroll_register', wizard.ids)
        pages = PdfReader(BytesIO(pdf), strict=False).pages
        self.assertGreater(len(pages), 2)
        text = ' '.join(' '.join(page.extract_text().split()) for page in pages)
        for n in range(36):
            self.assertEqual(text.count(f'HISTORYROW{n:03d}'), 1)
        self.assertEqual(text.count('Employee total'), 1)

    def test_access_isolation_and_currency_filter(self):
        run, line = self.regular()
        wizard = self.wizard()
        reader = new_test_user(self.env, login='history_reader', groups='spx_tt_payroll.group_tt_payroll_user',
                               company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        with self.assertRaises(AccessError):
            wizard.with_user(reader)._report_data()
        own = self.env['spx.tt.payroll.reporting'].with_user(reader).create({
            'date_from': '2026-01-01', 'date_to': '2026-02-28', 'report_kind': 'earnings_history'})
        self.assertEqual(own._report_data()['totals']['gross'], 9500)
        company = self.env['res.company'].create({'name': 'History Other Company'})
        with self.assertRaises(AccessError):
            self.wizard(company_id=company.id).with_context(allowed_company_ids=self.env.company.ids)._report_data()
        wrong = self.env.ref('base.EUR') if run.currency_id != self.env.ref('base.EUR') else self.env.ref('base.USD')
        with self.assertRaises(UserError):
            self.wizard(currency_id=wrong.id, run_ids=[(6, 0, run.ids)])._report_data()

    def test_hourly_weekly_history_retains_hours_and_employee_filter(self):
        self.employee.write({'tt_pay_type': 'hourly', 'tt_hourly_rate': 50,
                             'tt_pay_frequency_id': self.env.ref('spx_tt_payroll.pay_frequency_weekly').id})
        run, line = self.regular(frequency='weekly', start='2026-01-05', end='2026-01-11', hours=40)
        data = self.wizard(employee_id=self.employee.id,
                           pay_frequency_id=run.pay_frequency_id.id)._report_data()
        self.assertEqual(data['totals']['gross'], 2000)
        self.assertEqual(data['history_rows'][0]['payable_hours'], 40)
        self.assertEqual(data['history_rows'][0]['frequency'], run.pay_frequency_id.name)
        with self.assertRaises(UserError):
            self.wizard(pay_frequency_id=self.monthly.id)._report_data()
