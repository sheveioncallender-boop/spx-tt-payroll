import base64
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from odoo.tests import tagged
from odoo.tests.common import HttpCase, new_test_user
from odoo.exceptions import AccessError, UserError, ValidationError
from . import test_supplement as supplements


@tagged('post_install', '-at_install')
class TestNISReporting(HttpCase):
    regular = supplements.TestPayrollSupplement.regular
    supplement = supplements.TestPayrollSupplement.supplement
    complete = supplements.TestPayrollSupplement.complete

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.env.company.currency_id = cls.env.ref('base.TTD')
        cls.env.company.tt_nis_employer_number = '123456'
        cls.employee = cls.env['hr.employee'].create({
            'name':'NIS Report QA', 'tt_nis_reporting_name':'Report QA NIS', 'birthday':'1980-01-01',
            'company_id':cls.env.company.id, 'tt_payroll_status':'active', 'tt_pay_type':'monthly',
            'tt_monthly_salary':9500, 'tt_pay_frequency_id':cls.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method':'cash', 'tt_bir_number':'0001234567', 'tt_nis_number':'012345678',
            'contract_date_start':'2026-01-01'})

    def wizard(self, **values):
        return self.env['spx.tt.payroll.reporting'].create(dict({
            'report_kind':'nis', 'date_from':'2026-01-01', 'date_to':'2026-01-31',
            'payroll_status':'completed'}, **values))

    def allocation(self, line, rows=None, **values):
        if rows is None:
            rows = [dict(monday=f'2026-01-{day}', employee=122, employer=244, salary=9500 if day=='05' else 0)
                    for day in ('05','12','19','26')]
        return self.env['spx.tt.nis.allocation.wizard'].create(dict({
            'run_employee_id':line.id, 'reporting_name':'Report QA NIS', 'nis_number':'012345678',
            'birth':'1980-01-01', 'employed':'2026-01-01', 'reason':'Synthetic reporting evidence; no actual NIB submission',
            'reference':'QA-ALLOCATION', 'evidence':base64.b64encode(b'Synthetic allocation evidence'),
            'evidence_name':'test-evidence.txt', 'confirmed':True,
            'week_ids':[(0,0,row) for row in rows]}, **values))

    def test_four_and_five_mondays_match_saved_contributions(self):
        run, line = self.regular()
        data = self.wizard()._report_data()
        self.assertTrue(data['ready'], data['checks'])
        self.assertEqual(data['rows'][0]['weeks'], [366]*4)
        self.assertEqual(data['totals']['employee_nis'], 488)
        self.assertEqual(data['totals']['employer_nis'], 976)
        self.assertEqual(data['totals']['salary'], 9500)
        march, _ = self.regular(start='2026-03-01', end='2026-03-31')
        data = self.wizard(date_from='2026-03-01',date_to='2026-03-31')._report_data()
        self.assertEqual(data['rows'][0]['weeks'], [366]*5)
        self.assertEqual(data['totals']['total'], 1830)

    def test_off_cycle_contributions_are_incremental(self):
        run, original = self.regular()
        extra, line, _ = self.supplement(run,5000)
        self.complete(extra,line)
        data = self.wizard()._report_data()
        self.assertEqual(len(data['rows']),1)
        self.assertEqual(data['totals']['salary'],14500)
        self.assertEqual(data['totals']['employee_nis'],678)
        self.assertEqual(data['totals']['employer_nis'],1356)
        self.assertEqual(data['rows'][0]['weeks'],[508.5]*4)
        self.assertEqual(len(data['details']),8)

    def test_payment_next_month_does_not_move_contribution_week(self):
        run,line=self.regular(frequency='weekly',start='2026-01-26',end='2026-02-01',hours=40)
        data=self.wizard()._report_data()
        self.assertEqual(data['totals']['total'],line.employee_nis_amount+line.employer_nis_amount)
        self.assertEqual(data['details'][0]['pay_date'],'2026-02-01')
        feb=self.wizard(date_from='2026-02-01',date_to='2026-02-28')._report_data()
        self.assertEqual(feb['totals']['total'],0)
        self.assertFalse(feb['rows'])
        self.assertFalse(feb['ready'])

    def test_locked_snapshot_survives_profile_and_table_changes(self):
        run,line=self.regular()
        before=line.read(['write_date','locked_identity','locked_summary'])
        self.employee.write({'birthday':'1950-01-01','tt_nis_reporting_name':'Changed','tt_nis_number':'CHANGED','active':False})
        with patch.object(type(line),'_nis_week_values',side_effect=AssertionError('Historical recalculation')):
            data=self.wizard()._report_data()
        self.assertEqual(data['rows'][0]['identity']['nis'],'012345678')
        self.assertEqual(data['rows'][0]['identity']['birth'],'1980-01-01')
        self.assertEqual(data['totals']['total'],1464)
        self.assertEqual(line.read(['write_date','locked_identity','locked_summary']),before)

    def test_legacy_allocation_is_audited_and_does_not_change_payroll(self):
        with patch.object(type(self.env['spx.tt.payroll.run.employee']),'_build_nis_reporting_snapshot',return_value={}):
            run,line=self.regular()
        data=self.wizard()._report_data()
        self.assertEqual(len(data['unresolved']),1)
        self.assertEqual(data['totals']['total'],0)
        before=line.read(['write_date','gross_pay','net_pay','locked_identity','locked_summary'])
        with patch.object(type(line),'_calculate_statutory_items',side_effect=AssertionError('Recalculation')):
            self.allocation(line).action_confirm()
            self.allocation(line,reporting_name='Corrected Reporting Name',reference='QA-REVISION').action_confirm()
        self.assertEqual(len(line.nis_allocation_ids),2)
        self.assertEqual(self.wizard()._report_data()['rows'][0]['identity']['name'],'Corrected Reporting Name')
        self.assertEqual(line.read(['write_date','gross_pay','net_pay','locked_identity','locked_summary']),before)
        self.assertTrue(run.change_ids.filtered(lambda c:c.description=='NIS reporting allocation verified'))
        with self.assertRaises(UserError): line.nis_allocation_ids.write({'reason':'edit'})
        with self.assertRaises(UserError): line.nis_allocation_ids.unlink()
        with self.assertRaises(AccessError): self.env['spx.tt.nis.allocation'].with_context(tt_nis_allocation=True).create({})

    def test_cross_month_fortnight_requires_verified_salary_allocation(self):
        run,line=self.regular(frequency='fortnightly',start='2026-01-26',end='2026-02-08',hours=80)
        self.assertFalse(line._nis_reporting_data()['complete'])
        rows=[dict(monday=day,employee=line.employee_nis_amount/2,employer=line.employer_nis_amount/2,
                   salary=line.gross_pay/2) for day in ['2026-01-26','2026-02-02']]
        self.allocation(line,rows).action_confirm()
        jan=self.wizard()._report_data()
        feb=self.wizard(date_from='2026-02-01',date_to='2026-02-28')._report_data()
        self.assertAlmostEqual(jan['totals']['salary']+feb['totals']['salary'],line.gross_pay,places=2)
        self.assertEqual(jan['totals']['employee_nis']+feb['totals']['employee_nis'],line.employee_nis_amount)

    def test_unbalanced_duplicate_wrong_week_and_unconfirmed_rejected(self):
        run,line=self.regular()
        bad=self.allocation(line,confirmed=False)
        with self.assertRaises(ValidationError): bad.action_confirm()
        bad.confirmed=True
        bad.week_ids[0].employee=0
        with self.assertRaises(ValidationError): bad.action_confirm()
        bad.week_ids[0].employee=122
        bad.week_ids[0].monday='2026-01-12'
        with self.assertRaises(ValidationError): bad.action_confirm()
        bad.week_ids[0].monday='2026-02-02'
        with self.assertRaises(ValidationError): bad.action_confirm()

    def test_no_report_allocation_privilege_for_payroll_reader(self):
        run,line=self.regular()
        reader=new_test_user(self.env,login='nis_reader',groups='spx_tt_payroll.group_tt_payroll_user',
            company_id=self.env.company.id,company_ids=[(6,0,self.env.company.ids)])
        with self.assertRaises(AccessError): line.with_user(reader).action_verify_nis_allocation()
        wizard=self.allocation(line)
        with self.assertRaises(AccessError): wizard.with_user(reader).action_confirm()
        report=self.wizard()
        with self.assertRaises(AccessError): report.with_user(reader)._report_data()

    def test_company_currency_month_and_draft_scope(self):
        self.regular()
        for values in [dict(date_from='2026-01-02'),dict(date_to='2026-02-28'),dict(payroll_status='draft'),
                       dict(currency_id=self.env.ref('base.USD').id)]:
            with self.assertRaises(UserError):self.wizard(**values)._report_data()
        company=self.env['res.company'].create({'name':'Other NIS Company'})
        with self.assertRaises(AccessError):
            self.wizard(company_id=company.id).with_context(allowed_company_ids=self.env.company.ids)._report_data()
        data=self.wizard(employee_id=self.employee.id)._report_data()
        self.assertTrue(data['filtered'])
        self.assertFalse(data['ready'])

    def test_pdf_excel_and_preview_show_same_weeks(self):
        self.regular()
        wizard=self.wizard()
        wizard.action_preview()
        self.assertIn('1,464.00',wizard.preview_html)
        wizard.action_export_xlsx()
        with ZipFile(BytesIO(base64.b64decode(wizard.export_file))) as archive:
            self.assertIn('Contribution Detail',archive.read('xl/workbook.xml').decode())
            self.assertIn('012345678',archive.read('xl/sharedStrings.xml').decode())
            self.assertIn('<v>1464</v>',archive.read('xl/worksheets/sheet1.xml').decode())
        pdf,_=self.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(
            'spx_tt_payroll.action_report_payroll_register',wizard.ids)
        self.assertTrue(pdf.startswith(b'%PDF'))
