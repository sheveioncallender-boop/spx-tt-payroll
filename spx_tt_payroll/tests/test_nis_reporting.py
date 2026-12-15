import base64
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from odoo.tests import tagged
from odoo.tests.common import HttpCase, new_test_user
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import file_open
from odoo.tools.pdf import PdfReader
from . import test_supplement as supplements
from . import test_statutory_resolution as coverage
from . import test_statutory_validation as statutory
from ..reports.ni184_pdf import render_ni184


@tagged('post_install', '-at_install')
class TestNISReporting(HttpCase):
    regular = supplements.TestPayrollSupplement.regular
    supplement = supplements.TestPayrollSupplement.supplement
    complete = supplements.TestPayrollSupplement.complete
    profile = statutory.TestStatutoryValidation.profile
    treatment = coverage.TestStatutoryResolution.treatment
    direction = coverage.TestStatutoryResolution.direction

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

    def test_open_payslip_does_not_build_approval_reporting_snapshot(self):
        run=self.env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
            'pay_frequency_id':self.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'date_start':'2026-01-01','date_end':'2026-01-31','payment_date':'2026-01-31'})
        line=self.env['spx.tt.payroll.run.employee'].create({'run_id':run.id,'employee_id':self.employee.id})
        with patch.object(type(line),'_build_nis_reporting_snapshot',side_effect=AssertionError('Approval only')):
            self.assertEqual(line._payslip_identity()['employee'],self.employee.name)

    def test_ended_employment_requires_verified_last_worked_date(self):
        self.employee.contract_date_end='2026-01-31'
        run,line=self.regular()
        self.assertFalse(line._nis_reporting_data()['complete'])
        with self.assertRaises(ValidationError):self.allocation(line).action_confirm()
        self.allocation(line,last_worked='2026-01-30').action_confirm()
        self.assertEqual(self.wizard()._report_data()['rows'][0]['identity']['last_worked'],'2026-01-30')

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
        report = self.wizard()
        report.action_preview()
        self.assertIn('NIS Report QA', report.preview_html)
        report.action_export_xlsx()
        with ZipFile(BytesIO(base64.b64decode(report.export_file))) as archive:
            self.assertIn('NIS Report QA', archive.read('xl/sharedStrings.xml').decode())
        self.assertEqual(data['totals']['total'],0)
        before=line.read(['write_date','gross_pay','net_pay','locked_identity','locked_summary'])
        with patch.object(type(line),'_calculate_statutory_items',side_effect=AssertionError('Recalculation')):
            self.allocation(line).action_confirm()
            self.allocation(line,reporting_name='Corrected Reporting Name',reference='QA-REVISION').action_confirm()
        self.assertEqual(len(line.nis_allocation_ids),2)
        self.assertIn('Corrected Reporting Name',line.nis_allocation_ids[0].summary_html)
        self.assertIn('244.00',line.nis_allocation_ids[0].summary_html)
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
        bad.week_ids[0].monday='2026-01-05'
        bad.week_ids[0].employee=-122
        bad.week_ids[1].employee=366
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

    def test_benefit_credits_are_zero_weeks_not_redistributed(self):
        self.treatment('benefit_credit',start='2026-01-12',end='2026-01-25')
        self.regular()
        data = self.wizard()._report_data()
        self.assertEqual(data['rows'][0]['weeks'], [366,0,0,366])
        self.assertEqual(data['totals']['employee_nis'],244)
        self.assertEqual(data['totals']['employer_nis'],488)

    def test_correction_reports_original_month_and_blocks_negative_form(self):
        run,original = self.regular()
        run.action_mark_paid()
        february,_ = self.regular(start='2026-02-01',end='2026-02-28')
        correction,line,_ = self.supplement(february,0)
        self.direction(line, correction_of_id=original.id, paye=0,
                       employee_nis=-122, employer_nis=-244, health_surcharge=0).action_apply()
        self.complete(correction,line)
        self.assertFalse(line._nis_reporting_data()['complete'])
        self.allocation(line,[dict(monday='2026-01-05',employee=-122,employer=-244,salary=0)]).action_confirm()
        report=self.wizard()
        data=report._report_data()
        self.assertEqual(data['rows'][0]['weeks'],[0,366,366,366])
        self.assertEqual(data['totals']['total'],1098)
        self.assertTrue(any('Negative corrections' in row['message'] for row in data['checks']))
        with self.assertRaises(UserError): report.action_print_ni184()

    def test_class_z_starts_on_the_correct_contribution_week(self):
        self.employee.birthday='1961-01-19'
        self.regular()
        data=self.wizard()._report_data()
        self.assertEqual(data['rows'][0]['weeks'],[366,366,18.30,18.30])
        self.assertEqual(data['totals']['employee_nis'],244)
        self.assertAlmostEqual(data['totals']['employer_nis'],524.60,places=2)

    def test_official_form_requires_complete_scope_and_company_details(self):
        self.regular()
        report=self.wizard()
        with self.assertRaises(UserError): report.action_print_ni184()
        self.env.company.write(dict(tt_nis_service_centre='123456', street='1 Synthetic Street',
                                    city='Port of Spain', phone='+1 868 555 0123'))
        with self.assertRaises(UserError): self.wizard(employee_id=self.employee.id).action_print_ni184()
        result=report.action_print_ni184()
        self.assertEqual(result['type'],'ir.actions.act_url')
        pdf=PdfReader(BytesIO(base64.b64decode(report.export_file)),strict=False)
        self.assertEqual(len(pdf.pages),1)
        text=pdf.pages[0].extract_text()
        for value in ['012345678','1,464.00','9,500.00','Report QA NIS']:
            self.assertIn(value,text)
        self.assertEqual(float(pdf.pages[0].mediabox.width),1008)
        self.assertEqual(float(pdf.pages[0].mediabox.height),612)

    def test_official_form_paginates_and_carries_totals_without_truncation(self):
        self.regular()
        data=self.wizard()._report_data()
        data['rows']=[dict(data['rows'][0]) for _ in range(12)]
        with file_open('spx_tt_payroll/reports/forms/ni184.pdf.b64','rb') as f:
            template=base64.b64decode(f.read())
        employer=dict(name='Synthetic Employer',registration='123456',centre='123456',
                      phone='5550123',address1='Synthetic address',address2='Port of Spain')
        pdf=render_ni184(template,data,employer,'QA Tester','2026-12-14')
        pages=PdfReader(BytesIO(pdf),strict=False).pages
        self.assertEqual(len(pages),2)
        self.assertEqual(pages[0].extract_text().count('012345678'),11)
        self.assertEqual(pages[1].extract_text().count('012345678'),1)
        self.assertIn('16,104.00',pages[1].extract_text())
        self.assertIn('17,568.00',pages[1].extract_text())
        data['rows'][0]['identity']=dict(data['rows'][0]['identity'],name='Long Registered Name '*100)
        with self.assertRaises(ValueError):render_ni184(template,data,employer,'QA Tester','2026-12-14')

    def test_duplicate_registration_blocks_company_form(self):
        self.regular()
        self.employee=self.env['hr.employee'].create({
            'name':'Different NIS Employee', 'tt_nis_reporting_name':'Another Registered Name',
            'birthday':'1980-01-01','contract_date_start':'2026-01-01',
            'company_id':self.env.company.id, 'tt_payroll_status':'active',
            'tt_pay_type':'monthly', 'tt_monthly_salary':9500,
            'tt_pay_frequency_id':self.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method':'cash','tt_bir_number':'0001234568','tt_nis_number':'012345678'})
        self.regular()
        data=self.wizard()._report_data()
        self.assertEqual(len(data['rows']),2)
        self.assertFalse(data['ready'])
        self.assertTrue(any('same NIS number' in row['message'] for row in data['checks']))
