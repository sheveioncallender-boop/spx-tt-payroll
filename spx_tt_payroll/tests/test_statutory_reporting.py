"""Statutory reconciliation uses immutable payments, not current tax profiles."""
import base64
from datetime import date
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from odoo.tests import tagged
from odoo.tests.common import HttpCase, new_test_user
from odoo.exceptions import AccessError, UserError
from . import test_supplement as supplements
from . import test_statutory_resolution as directions


@tagged('post_install', '-at_install')
class TestStatutoryReporting(HttpCase):
    regular = supplements.TestPayrollSupplement.regular
    supplement = supplements.TestPayrollSupplement.supplement
    complete = supplements.TestPayrollSupplement.complete
    direction = directions.TestStatutoryResolution.direction

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.env.company.currency_id = cls.env.ref('base.TTD')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Statutory Report QA', 'company_id': cls.env.company.id, 'birthday': '1980-01-01',
            'tt_payroll_status': 'active', 'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': cls.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method': 'cash', 'tt_bir_number': '0001234567', 'tt_nis_number': '123456789'})

    def wizard(self, **values):
        return self.env['spx.tt.payroll.reporting'].create(dict({
            'report_kind': 'statutory', 'date_from': '2026-01-01', 'date_to': '2026-01-31',
            'payroll_status': 'paid'}, **values))

    def test_paid_unpaid_and_supplement_are_separate(self):
        base, original = self.regular()
        with self.assertRaises(UserError):
            self.wizard()._report_data()
        base.action_mark_paid()
        extra, line, _ = self.supplement(base, 500)
        self.complete(extra, line)
        data = self.wizard(payroll_status='completed')._report_data()
        self.assertEqual(data['paid_totals']['gross'], 9500)
        self.assertEqual(data['unpaid_totals']['gross'], 500)
        self.assertEqual(data['statutory_totals']['employees'], 1)
        self.assertEqual(len(data['statutory_months']), 2)
        self.assertEqual(len(data['statutory_employees']), 2)
        self.assertEqual(data['statutory_totals']['hs'], 33)
        self.assertAlmostEqual(data['statutory_totals']['ird_total'], original.paye_amount + line.paye_amount + 33, places=2)
        self.assertEqual(self.wizard()._report_data()['statutory_totals']['gross'], 9500)

    def test_saved_identifiers_survive_hr_changes(self):
        run, line = self.regular()
        self.employee.write({'tt_bir_number': 'CHANGED', 'tt_nis_number': 'CHANGED', 'name': 'Renamed', 'active': False})
        data = self.wizard(payroll_status='approved')._report_data()
        self.assertEqual(data['rows'][0]['bir'], '0001234567')
        self.assertEqual(data['rows'][0]['nis_number'], '123456789')
        self.assertEqual(data['rows'][0]['employee'], 'Statutory Report QA')
        self.assertFalse(data['statutory_checks'])
        with self.assertRaises(UserError):
            line.write({'locked_identity': {'bir': 'forged'}})

    def test_legacy_identifiers_not_reconstructed_from_live_employee(self):
        model = type(self.env['spx.tt.payroll.run.employee'])
        with patch.object(model, '_payslip_identity', return_value={
                'employee': 'Historical Name', 'company': self.env.company.name, 'department': '', 'frequency': 'Monthly'}):
            run, line = self.regular()
        self.employee.tt_bir_number = 'LIVE VALUE'
        before = line.read(['write_date', 'locked_identity', 'locked_summary'])
        data = self.wizard(payroll_status='approved')._report_data()
        self.assertEqual(data['rows'][0]['bir'], '')
        self.assertIn('historical_identity', {c['code'] for c in data['statutory_checks']})
        self.assertEqual(line.read(['write_date', 'locked_identity', 'locked_summary']), before)

    def test_payment_month_not_period_month(self):
        run, _ = self.regular(frequency='weekly', start='2026-01-26', end='2026-02-01', hours=40)
        run.action_mark_paid()
        with self.assertRaises(UserError):
            self.wizard()._report_data()
        data = self.wizard(date_from='2026-02-01', date_to='2026-02-28')._report_data()
        self.assertEqual(data['statutory_months'][0]['month'], '2026-02')
        self.assertEqual(data['rows'][0]['period_from'], '2026-01-26')

    def test_refund_and_paye_exclusions_preserve_amounts(self):
        base, original = self.regular()
        base.action_mark_paid()
        refund, line, _ = self.supplement(base, 0)
        self.direction(line, correction_of_id=original.id, paye=-100,
                       employee_nis=0, employer_nis=0, health_surcharge=0).action_apply()
        self.complete(refund, line)
        refund.action_mark_paid()
        extra, addition, item = self.supplement(base, 100)
        item.exclude_from_paye = True
        self.complete(extra, addition)
        data = self.wizard(payroll_status='completed')._report_data()
        self.assertEqual(data['statutory_totals']['excluded'], 100)
        self.assertEqual(data['statutory_totals']['taxable'], 9500)
        self.assertAlmostEqual(data['statutory_totals']['paye'], original.paye_amount+addition.paye_amount-100, places=2)
        self.assertEqual(next(r for r in data['rows'] if r['line_id'] == line.id)['paye'], -100)
        self.assertTrue({'correction', 'paye_exclusion'} <= {c['code'] for c in data['statutory_checks']})
        self.assertEqual(next(r for r in data['rows'] if r['line_id'] == line.id)['correction_of'], base.name)

    def test_annual_opening_balances_are_separate_and_include_opening_only_employee(self):
        run, line = self.regular()
        run.action_mark_paid()
        # A separate migration employee needs no copies of native HR versions.
        opening_employee = self.env['hr.employee'].create({
            'name': 'Opening balances only', 'company_id': self.env.company.id})
        self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': opening_employee.id, 'opening_ytd_year': 2026, 'opening_ytd_date': '2026-01-31',
            'opening_period_count': 1, 'opening_gross': 1000, 'opening_taxable_earnings': 900,
            'opening_paye': 20, 'opening_health_surcharge': 33, 'opening_employee_nis': 40})
        data = self.wizard(report_kind='annual', date_to='2026-12-31', employee_id=self.employee.id)._report_data()
        self.assertTrue(data['partial_scope'])
        self.assertEqual(data['statutory_totals']['gross'], 9500)
        self.assertEqual(data['opening_balances'][0]['gross'], 1000)
        self.assertIn('opening_balance', {c['code'] for c in data['statutory_checks']})

    def test_dates_currency_and_draft_controls(self):
        self.regular()
        with self.assertRaises(UserError):
            self.wizard(report_kind='annual')._report_data()
        for state in ('all', 'draft'):
            with self.assertRaises(UserError):
                self.wizard(payroll_status=state)._report_data()
        wizard = self.wizard(report_kind='annual')
        wizard._onchange_statutory_kind()
        self.assertEqual(wizard.date_to, date(2026, 12, 31))
        self.assertEqual(wizard.payroll_status, 'paid')
        with self.assertRaises(UserError):
            self.wizard(payroll_status='approved', currency_id=self.env.ref('base.USD').id)._report_data()

    def test_opening_only_company_is_not_reported_as_complete_zero(self):
        self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': self.employee.id, 'opening_ytd_year': 2026,
            'opening_ytd_date': '2026-01-31', 'opening_gross': 1000})
        data = self.wizard(report_kind='annual', date_to='2026-12-31')._report_data()
        self.assertEqual(data['statutory_totals']['gross'], 0)
        self.assertEqual(data['opening_balances'][0]['gross'], 1000)
        self.assertTrue({'no_payments', 'opening_balance'} <= {c['code'] for c in data['statutory_checks']})

    def test_identifier_changes_across_paid_and_unpaid_are_flagged(self):
        base, _ = self.regular()
        base.action_mark_paid()
        self.employee.write({'tt_bir_number': 'BAD-BIR', 'tt_nis_number': 'BAD-NIS'})
        extra, line, _ = self.supplement(base, 100)
        self.complete(extra, line)
        data = self.wizard(payroll_status='completed')._report_data()
        self.assertTrue({'identity_changed', 'bir_format', 'nis_format'} <= {c['code'] for c in data['statutory_checks']})

    def test_read_only_pdf_excel_and_formula_safety(self):
        self.employee.name = '=HYPERLINK("https://example.invalid","QA")'
        run, line = self.regular()
        before = line.read(['write_date', 'locked_summary', 'locked_identity'])
        wizard = self.wizard(payroll_status='approved')
        with patch.object(type(line), '_calculate_statutory_items', side_effect=AssertionError('Recalculation')), \
                patch.object(type(line), '_get_ytd_values', side_effect=AssertionError('Live YTD')):
            wizard.action_preview()
            self.assertIn('9,500.00', wizard.preview_html)
            wizard.action_export_xlsx()
            with ZipFile(BytesIO(base64.b64decode(wizard.export_file))) as archive:
                self.assertIn('Opening Balances', archive.read('xl/workbook.xml').decode())
                self.assertIn('0001234567', archive.read('xl/sharedStrings.xml').decode())
                for name in archive.namelist():
                    if name.startswith('xl/worksheets/sheet'):
                        self.assertNotIn(b'<f>', archive.read(name))
            pdf, _kind = self.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(
                'spx_tt_payroll.action_report_payroll_register', wizard.ids)
            self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertEqual(line.read(['write_date', 'locked_summary', 'locked_identity']), before)

    def test_report_owner_access_and_http_download(self):
        self.regular()
        reader = new_test_user(self.env, login='statutory_report_reader', password='report-test',
                               groups='spx_tt_payroll.group_tt_payroll_user',
                               company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        wizard = self.wizard(payroll_status='approved')
        with self.assertRaises(AccessError):
            wizard.with_user(reader)._report_data()
        own = self.env['spx.tt.payroll.reporting'].with_user(reader).create({
            'report_kind': 'statutory', 'payroll_status': 'approved',
            'date_from': '2026-01-01', 'date_to': '2026-01-31'})
        action = own.action_export_xlsx()
        self.authenticate('statutory_report_reader', 'report-test')
        response = self.url_open(action['url'])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'PK'))
