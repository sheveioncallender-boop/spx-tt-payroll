"""Reporting reads saved payroll, applies access rules, and never recalculates."""
import base64
from io import BytesIO
from zipfile import ZipFile
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tests.common import HttpCase, new_test_user
from odoo.exceptions import AccessError, UserError, ValidationError
from . import test_calculation_fixes as calculations
from . import test_supplement as supplements
from . import test_statutory_resolution as directions


@tagged('post_install', '-at_install')
class TestPayrollReporting(HttpCase):
    new_run = calculations.TestCalculationFixes.new_run
    full_pay = calculations.TestCalculationFixes.full_pay
    regular = supplements.TestPayrollSupplement.regular
    supplement = supplements.TestPayrollSupplement.supplement
    complete = supplements.TestPayrollSupplement.complete
    direction = directions.TestStatutoryResolution.direction

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.monthly = cls.env.ref('spx_tt_payroll.pay_frequency_monthly')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Reporting QA', 'company_id': cls.env.company.id, 'birthday': '1980-01-01',
            'tt_payroll_status': 'active', 'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': cls.monthly.id, 'tt_payment_method': 'cash',
            'tt_bir_number': 'TEST', 'tt_nis_number': 'TEST'})

    def wizard(self, **values):
        return self.env['spx.tt.payroll.reporting'].create(dict(
            {'date_from': '2026-01-01', 'date_to': '2026-01-31'}, **values))

    def test_register_reconciles_to_approved_payslip_and_run(self):
        run, line = self.regular()
        data = self.wizard()._report_data()
        current = line._payslip_summary_values()['current']
        row = data['rows'][0]
        for key, value in [('wages', current['income']), ('gross', run.gross_pay),
                           ('deductions', run.total_deductions), ('net', current['net']),
                           ('paye', current['paye']), ('nis', current['nis']), ('hs', current['hsur'])]:
            self.assertAlmostEqual(row[key], value, places=2)
            self.assertAlmostEqual(data['totals'][key], value, places=2)
        self.assertEqual(row['employer_nis'], 976)
        self.assertEqual(row['cost'], 10476)
        self.assertTrue(row['reconciles'])
        self.assertFalse(data['is_draft'])

    def test_drafts_opt_in_and_cancelled_never_included(self):
        run, line = self.full_pay()
        with self.assertRaises(UserError):
            self.wizard()._report_data()
        draft = self.wizard(payroll_status='draft')._report_data()
        self.assertTrue(draft['is_draft'])
        self.assertEqual(draft['totals']['gross'], 9500)
        run.action_cancel()
        with self.assertRaises(UserError):
            self.wizard(payroll_status='all')._report_data()

    def test_held_excluded_outside_totals(self):
        _, original = self.full_pay()
        run, held = self.full_pay()
        held.write({"review_state": "on_hold", "hold_reason": "QA decision"})
        _, excluded = self.full_pay()
        excluded.write({'review_state': 'excluded', 'hold_reason': 'QA exclusion'})
        data = self.wizard(payroll_status='all')._report_data()
        self.assertEqual(data['totals']['gross'], original.gross_pay)
        self.assertEqual(data['totals']['calculations'], 1)
        self.assertEqual(len(data['omitted']), 2)
        self.assertNotIn('net', data['omitted'][0])
        held_only = self.wizard(payroll_status='all', run_ids=[(6, 0, run.ids)])._report_data()
        self.assertEqual(held_only['totals']['gross'], 0)
        self.assertEqual(len(held_only['omitted']), 1)

    def test_saved_identity_and_departments_survive_hr_changes(self):
        department = self.env['hr.department'].create({'name': 'Original Department', 'company_id': self.env.company.id})
        self.employee.department_id = department
        run, line = self.regular()
        self.employee.name = 'Changed after approval'
        department.name = 'Renamed after approval'
        self.employee.department_id = False
        self.employee.active = False
        data = self.wizard(department_id=department.id)._report_data()
        self.assertEqual(data['rows'][0]['employee'], 'Reporting QA')
        self.assertEqual(data['rows'][0]['department'], 'Original Department')
        self.assertEqual(data['departments'][0]['name'], 'Original Department')
        self.assertEqual(data['totals']['gross'], 9500)

    def test_pay_dates_determine_year_and_range(self):
        run, line = self.full_pay()
        run.payment_date = '2026-02-05'
        with self.assertRaises(UserError):
            self.wizard(payroll_status='all')._report_data()
        data = self.wizard(payroll_status='all', date_from='2026-02-05', date_to='2026-02-05')._report_data()
        self.assertEqual(data['rows'][0]['period_from'], '2026-01-01')
        self.assertEqual(data['rows'][0]['pay_date'], '2026-02-05')
        with self.assertRaises(ValidationError):
            self.wizard(date_from='2026-03-01')

    def test_supplement_no_duplicate_wages_or_distinct_employee_count(self):
        base, original = self.regular()
        run, line, item = self.supplement(base, 500)
        self.complete(run, line)
        data = self.wizard()._report_data()
        self.assertEqual(data['totals']['gross'], 10000)
        self.assertEqual(data['totals']['wages'], 9500)
        self.assertEqual(data['totals']['additions'], 500)
        self.assertEqual(data['totals']['employees'], 1)
        self.assertEqual(data['totals']['calculations'], 2)
        self.assertEqual(data['rows'][1]['regular_run'], base.name)
        self.assertEqual(data['rows'][1]['worked_hours'], 0)

    def test_refund_keeps_negative_deduction_and_original_reference(self):
        base, original = self.regular()
        base.action_mark_paid()
        run, line, item = self.supplement(base, 0)
        self.direction(line, correction_of_id=original.id, paye=-100, employee_nis=0,
                       employer_nis=0, health_surcharge=0).action_apply()
        self.complete(run, line)
        data = self.wizard()._report_data()
        refund = next(row for row in data['rows'] if row['run_id'] == run.id)
        self.assertEqual(refund['paye'], -100)
        self.assertEqual(refund['net'], 100)
        self.assertEqual(refund['correction_of'], base.name)
        self.assertAlmostEqual(data['totals']['paye'], original.paye_amount-100, places=2)
        self.assertTrue(refund['reconciles'])

    def test_hidden_items_still_reconcile_and_loans_separate(self):
        run, line = self.full_pay()
        for code, amount in [('pay_item_phone_allowance', 100), ('pay_item_loan', 50)]:
            self.env['spx.tt.payroll.run.item'].create({
                'run_employee_id': line.id, 'pay_item_id': self.env.ref('spx_tt_payroll.'+code).id,
                'calculation_method': 'manual', 'manual_amount': amount, 'show_on_payslip': False})
        data = self.wizard(payroll_status='all')._report_data()
        self.assertEqual(data['totals']['gross'], 9600)
        self.assertEqual(data['totals']['additions'], 100)
        self.assertEqual(data['totals']['loans'], 50)
        self.assertTrue(data['rows'][0]['reconciles'])

    def test_reporting_does_not_mutate_or_recalculate(self):
        run, line = self.regular()
        before = (line.read(['write_date', 'gross_pay', 'net_pay', 'locked_summary']), run.change_ids.ids)
        with patch.object(type(line), '_calculate_statutory_items', side_effect=AssertionError('Report recalculated')), \
                patch.object(type(line), '_get_ytd_values', side_effect=AssertionError('Range report consulted live YTD')):
            wizard = self.wizard()
            wizard.action_preview()
            wizard.action_export_xlsx()
            wizard.action_print_pdf()
        self.assertEqual(before, (line.read(['write_date', 'gross_pay', 'net_pay', 'locked_summary']), run.change_ids.ids))

    def test_excel_numeric_totals_and_formula_injection_safe(self):
        self.employee.name = '=HYPERLINK("https://example.invalid","test")'
        self.regular()
        wizard = self.wizard()
        action = wizard.action_export_xlsx()
        self.assertIn('download=true', action['url'])
        with ZipFile(BytesIO(base64.b64decode(wizard.export_file))) as archive:
            workbook = archive.read('xl/workbook.xml').decode()
            self.assertIn('Department Summary', workbook)
            self.assertIn('Held and Excluded', workbook)
            sheet = archive.read('xl/worksheets/sheet1.xml').decode()
            self.assertIn('<v>9500</v>', sheet)
            self.assertNotIn('<f>', sheet)
            self.assertIn('HYPERLINK', archive.read('xl/sharedStrings.xml').decode())

    def test_pdf_and_preview_use_same_source(self):
        self.regular()
        wizard = self.wizard()
        wizard.action_preview()
        self.assertIn('9,500.00', wizard.preview_html)
        self.assertIn('Payroll Summary', wizard.preview_html)
        report = self.env['ir.actions.report']
        content, _kind = report._render_qweb_html('spx_tt_payroll.action_report_payroll_register', wizard.ids)
        self.assertIn(b'9,500.00', content)
        pdf, _kind = report.with_context(force_report_rendering=True)._render_qweb_pdf('spx_tt_payroll.action_report_payroll_register', wizard.ids)
        self.assertTrue(pdf.startswith(b'%PDF'))

    def test_excel_http_download_as_report_owner(self):
        self.regular()
        reader = new_test_user(self.env, login='report_download', password='report-test',
                               groups='spx_tt_payroll.group_tt_payroll_user',
                               company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        wizard = self.env['spx.tt.payroll.reporting'].with_user(reader).create({
            'date_from': '2026-01-01', 'date_to': '2026-01-31'})
        action = wizard.action_export_xlsx()
        self.authenticate('report_download', 'report-test')
        response = self.url_open(action['url'])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'PK'))
        self.assertIn('TT_Payroll_2026-01-01_2026-01-31.xlsx', response.headers['Content-Disposition'])

    def test_summary_and_run_shortcut(self):
        run, line = self.regular()
        action = run.action_open_reports()
        wizard = self.env['spx.tt.payroll.reporting'].browse(action['res_id'])
        self.assertEqual(wizard.run_ids, run)
        wizard.report_kind = 'summary'
        wizard.action_preview()
        self.assertIn('Payroll Summary', wizard.preview_html)
        self.assertNotIn('Statutory reference:', wizard.preview_html)
        self.assertEqual(wizard._report_data()['totals']['net'], round(line.net_pay, 2))
        run.action_mark_paid()
        self.assertEqual(self.wizard(payroll_status='paid')._report_data()['totals']['gross'], 9500)
        with self.assertRaises(UserError):
            self.wizard(payroll_status='approved')._report_data()

    def test_employee_frequency_and_group_filters(self):
        self.regular()
        self.assertEqual(self.wizard(employee_id=self.employee.id)._report_data()['totals']['employees'], 1)
        weekly = self.env.ref('spx_tt_payroll.pay_frequency_weekly')
        with self.assertRaises(UserError):
            self.wizard(pay_frequency_id=weekly.id)._report_data()
        group = self.env['spx.tt.payroll.group'].create({
            'name': 'No matching payroll', 'code': 'REPORT_QA', 'company_id': self.env.company.id})
        with self.assertRaises(UserError):
            self.wizard(payroll_group_id=group.id)._report_data()

    def test_access_and_cross_company_controls(self):
        run, line = self.regular()
        reader = new_test_user(self.env, login='report_reader', groups='spx_tt_payroll.group_tt_payroll_user',
                               company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        own = self.env['spx.tt.payroll.reporting'].with_user(reader).create({
            'date_from': '2026-01-01', 'date_to': '2026-01-31'})
        self.assertEqual(own._report_data()['totals']['gross'], 9500)
        preparer = new_test_user(self.env, login='report_preparer',
                                groups='spx_tt_payroll.group_tt_payroll_manager',
                                company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        other = self.env['spx.tt.payroll.reporting'].with_user(preparer).create({
            'date_from': '2026-01-01', 'date_to': '2026-01-31'})
        with self.assertRaises(AccessError):
            other.with_user(reader)._report_data()
        outsider = new_test_user(self.env, login='non_payroll_reader', groups='base.group_user')
        with self.assertRaises(AccessError):
            other.with_user(outsider)._report_data()
        company = self.env['res.company'].create({'name': 'Other Company'})
        with self.assertRaises(AccessError):
            self.wizard(company_id=company.id).with_context(allowed_company_ids=self.env.company.ids)._report_data()
        wrong_currency = self.env.ref('base.EUR') if run.currency_id != self.env.ref('base.EUR') else self.env.ref('base.USD')
        with self.assertRaises(UserError):
            self.wizard(currency_id=wrong_currency.id, run_ids=[(6, 0, run.ids)])._report_data()

    def test_accounting_style_summary_and_inventory_search(self):
        run, line = self.regular()
        base = self.wizard(report_kind='summary')
        result = base.workspace_render([['employee_id', '=', self.employee.id]], 'Employee: Reporting QA')
        shown = self.env['spx.tt.payroll.reporting'].browse(result['id'])
        self.assertIn('<details', result['html'])
        self.assertIn('9,500.00', result['html'])
        self.assertEqual(shown._report_data()['totals']['net'], line.net_pay)
        self.assertIn('Employee: Reporting QA', shown._report_data()['filters'])
        empty = shown.workspace_render([['employee_id', '=', False]], 'Employee missing')
        self.assertFalse(empty['html'])
        self.assertIn('No employee payroll calculations', empty['message'])
        # A later search must leave the earlier screen's export intact.
        self.assertEqual(shown._report_data()['totals']['gross'], 9500)
        self.assertIn('download=true', shown.action_export_xlsx()['url'])
        with ZipFile(BytesIO(base64.b64decode(shown.export_file))) as book:
            self.assertIn('name="Statement" sheetId="1"', book.read('xl/workbook.xml').decode())
            self.assertIn('<v>9500</v>', book.read('xl/worksheets/sheet1.xml').decode())
        pdf_html, _ = self.env['ir.actions.report']._render_qweb_html(
            'spx_tt_payroll.action_report_payroll_register', shown.ids)
        self.assertIn(b'Employee deductions', pdf_html)
        self.assertIn(b'9,500.00', pdf_html)
        register = run.action_open_reports()
        self.assertEqual(register['tag'], 'spx_tt_payroll.report_workspace')
        selected = self.env['spx.tt.payroll.reporting'].browse(register['params']['wizard_id'])
        report = selected.workspace_render([], kind='register')
        self.assertIn(run.name, report['html'])
        self.assertIn('9,500.00', report['html'])
        self.assertEqual(selected.run_ids, run)

    def test_report_workspace_defaults_and_statutory_filter_scope(self):
        self.env.company.currency_id = self.env.ref('base.TTD')
        run, _line = self.regular()
        run.action_mark_paid()
        wizard = self.wizard()
        annual = wizard.workspace_render([['employee_id', '=', self.employee.id]], 'Reporting QA', kind='annual')
        filtered = self.env['spx.tt.payroll.reporting'].browse(annual['id'])
        self.assertTrue(filtered._report_data()['partial_scope'])
        self.assertEqual(filtered.payroll_status, 'paid')
        self.assertEqual(filtered.date_to.month, 12)
        nis = wizard.workspace_render([['employee_id', '=', self.employee.id]], 'Reporting QA', kind='nis')
        contribution = self.env['spx.tt.payroll.reporting'].browse(nis['id'])
        self.assertTrue(contribution._report_data()['filtered'])
        self.assertFalse(contribution._report_data()['ready'])
        with self.assertRaises(UserError):
            contribution.action_print_ni184()
        comparison = wizard.workspace_render([], kind='comparison')
        self.assertTrue(comparison['html'])
        start = wizard.workspace_start()
        initial = self.env['spx.tt.payroll.reporting'].browse(start['id'])
        self.assertEqual(initial.report_kind, 'summary')
        self.assertEqual(initial.company_id, self.env.company)

    def test_changed_workspace_period_reaches_prior_reports_and_exports(self):
        register = self.wizard()
        register.write({"report_kind": "register", "date_from": "2026-12-01", "date_to": "2026-12-31"})

        def switch(report, kind=None, period=None):
            return report.browse(report.workspace_render([], kind=kind, period=period)["id"])

        summary = switch(register, "summary")
        summary.write({"date_from": "2027-06-01", "date_to": "2027-06-30"})
        june = switch(summary, "register")
        self.assertEqual((str(june.date_from), str(june.date_to)), ("2027-06-01", "2027-06-30"))
        annual = switch(june, "annual")
        self.assertEqual((str(annual.date_from), str(annual.date_to)), ("2027-01-01", "2027-12-31"))
        nis = switch(annual, "nis")
        self.assertEqual((nis.date_from, nis.date_to), (june.date_from, june.date_to))
        history = switch(nis, "summary")
        self.assertEqual((history.date_from, history.date_to), (june.date_from, june.date_to))
        year = switch(history, period="last_year")
        restored = switch(year, "register")
        self.assertEqual((restored.date_from, restored.date_to), (year.date_from, year.date_to))

    def test_workspace_restores_register_after_annual_and_passes_td4_year(self):
        wizard = self.wizard(payroll_status="all")
        wizard.write({"report_kind": "register", "date_from": "2027-02-01", "date_to": "2027-02-28"})
        def switch(report, kind):
            return report.browse(report.workspace_render([], kind=kind)["id"])
        annual = switch(wizard, "annual")
        action = annual.action_td4_returns()
        self.assertEqual(action["context"]["default_income_year"], 2027)
        self.assertEqual(action["context"]["default_company_id"], wizard.company_id.id)
        restored = switch(annual, "register")
        self.assertEqual((restored.date_from, restored.date_to, restored.payroll_status, restored.run_ids),
                         (wizard.date_from, wizard.date_to, wizard.payroll_status, wizard.run_ids))
