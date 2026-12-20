"""Supplementary payments use completed periods without duplicating clockings."""
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, Form
from odoo.exceptions import UserError, ValidationError


@tagged('post_install', '-at_install')
class TestPayrollSupplement(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.employee = cls.env['hr.employee'].create({
            'name':'Supplement QA fixture', 'birthday':'1980-01-01',
            'company_id':cls.env.company.id, 'tt_payroll_status':'active',
            'tt_pay_type':'monthly', 'tt_monthly_salary':9500,
            'tt_pay_frequency_id':cls.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method':'cash','tt_bir_number':'TEST','tt_nis_number':'TEST'})

    def regular(self, frequency="monthly", start="2026-01-01", end="2026-01-31", hours=160, extra_employee=None):
        run=self.env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
            'pay_frequency_id':self.env.ref('spx_tt_payroll.pay_frequency_' + frequency).id,
            'date_start':start,'date_end':end,'payment_date':end})
        employees = self.employee | extra_employee if extra_employee else self.employee
        for person in employees:
            line = self.env['spx.tt.payroll.run.employee'].create({'run_id': run.id, 'employee_id': person.id})
            self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
                'run_employee_id': line.id, 'adjustment_hours': hours, 'reason': 'Synthetic regular payroll fixture',
            }).action_apply_adjustment()
            line.action_confirm_attendance()
        run.action_calculate()
        for line in run.employee_line_ids:
            line.action_mark_reviewed()
        run.action_approve()
        line = run.employee_line_ids.filtered(lambda employee: employee.employee_id == self.employee)
        return run,line

    def supplement(self, base, amount=5000):
        run=self.env['spx.tt.payroll.run'].create({
            'pay_frequency_id':self.env.ref('spx_tt_payroll.pay_frequency_off_cycle').id,
            'regular_run_id':base.id,'supplement_reason':'Synthetic bonus after regular payment',
            'date_start':base.date_start,'date_end':base.date_end,'payment_date':base.payment_date})
        line=run.employee_line_ids.filtered(lambda x:x.employee_id==self.employee)
        item=self.env['spx.tt.payroll.run.item'].create({
            'run_employee_id':line.id,'pay_item_id':self.env.ref('spx_tt_payroll.pay_item_phone_allowance').id,
            'description':'Additional bonus fixture','category':'earning','calculation_method':'manual','manual_amount':amount})
        return run,line,item

    def complete(self,run,line):
        run.action_calculate(); line.action_confirm_supplement(); line.action_mark_reviewed(); run.action_approve()

    def test_bonus_after_regular_pay_charges_only_increment_and_keeps_history(self):
        base,original=self.regular()
        saved=original._payslip_summary_values()
        base.action_mark_paid()
        run,line,_=self.supplement(base)
        self.assertEqual(line.attendance_record_count,0)
        self.assertEqual(line.scheduled_hours,0)
        self.assertEqual(line.payable_hours,0)
        self.assertFalse(line.item_line_ids.filtered(lambda i:i.source in ('salary','attendance','recurring')))
        self.assertEqual(line.gross_pay,5000)
        self.assertAlmostEqual(line.employee_nis_amount,190,places=2)
        self.assertAlmostEqual(line.employer_nis_amount,380,places=2)
        self.assertEqual(line.health_surcharge_amount,0)
        self.assertAlmostEqual(line.paye_amount,1216.75,places=2)
        self.assertAlmostEqual(line.net_pay,3593.25,places=2)
        self.complete(run,line)
        self.assertEqual(original._payslip_summary_values(),saved)
        self.assertEqual(base.state,'paid')
        self.assertAlmostEqual(line._payslip_summary_values()['ytd']['gross'],14500,places=2)
        second,next_line,_=self.supplement(base,1000)
        self.assertEqual(next_line.employee_nis_amount,0)
        self.assertEqual(next_line.employer_nis_amount,0)
        self.assertEqual(next_line.health_surcharge_amount,0)
        self.assertAlmostEqual(next_line.paye_amount,250,places=2)
        self.complete(second,next_line)
        self.assertEqual(original._payslip_summary_values(),saved)
        self.assertAlmostEqual(line.paye_amount,1216.75,places=2)
        with self.assertRaises(UserError): base.action_reset_to_draft()

    def test_refresh_never_reimports_regular_pay_and_hours_cannot_be_adjusted(self):
        base,_=self.regular(); run,line,_=self.supplement(base)
        line.action_refresh_attendance(); line.action_recalculate_earnings()
        self.assertEqual(line.gross_pay,5000)
        self.assertEqual(line.payable_hours,0)
        with self.assertRaises(UserError):
            self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
                'run_employee_id':line.id,'adjustment_hours':8,'reason':'Duplicate hours attempt'}).action_apply_adjustment()
        line.action_confirm_supplement()
        run.supplement_reason='Changed reason requires confirmation'
        self.assertFalse(line.attendance_confirmed)

    def test_reason_confirmation_and_review_are_required(self):
        base,_=self.regular(); run,line,item=self.supplement(base)
        run.supplement_reason=False
        self.assertIn('supplement_reason',{i['code'] for i in line._get_attention_items()})
        with self.assertRaises(UserError): line.action_mark_reviewed()
        run.supplement_reason='Synthetic reason restored'
        run.action_calculate(); line.action_confirm_supplement(); line.action_mark_reviewed()
        item.manual_amount=6000
        self.assertFalse(line.attendance_confirmed)
        self.assertNotEqual(line.review_state,'reviewed')
        with self.assertRaises(UserError): run.action_approve()
        self.complete(run,line)

    def test_stale_contribution_allocation_cannot_be_approved(self):
        base,_=self.regular()
        run,line,_=self.supplement(base)
        run.action_calculate(); line.action_confirm_supplement(); line.action_mark_reviewed()
        sibling,sibling_line,_=self.supplement(base,1000)
        self.complete(sibling,sibling_line)
        with self.assertRaises(UserError), self.env.cr.savepoint(): run.action_approve()
        line.action_recalculate_earnings(); line.action_confirm_supplement(); line.action_mark_reviewed(); run.action_approve()
        self.assertAlmostEqual(line.employee_nis_amount+sibling_line.employee_nis_amount,190,places=2)
        self.assertAlmostEqual(line.paye_amount+sibling_line.paye_amount,1466.75,places=2)

    def test_missing_reference_and_outside_period_are_rejected(self):
        base,_=self.regular()
        values=dict(pay_frequency_id=self.env.ref('spx_tt_payroll.pay_frequency_off_cycle').id,
            date_start=base.date_start,date_end=base.date_end,payment_date=base.payment_date)
        empty=self.env['spx.tt.payroll.run'].create(values)
        self.assertFalse(empty.employee_line_ids)
        with self.assertRaises(ValidationError),self.env.cr.savepoint():
            self.env['spx.tt.payroll.run'].create(dict(values,regular_run_id=base.id,payment_date='2026-02-01'))
        run,line,_=self.supplement(base)
        with self.assertRaises(UserError): run.regular_run_id=False
        with self.assertRaises(UserError): run.is_off_cycle=False
        wizard=self.env['spx.tt.payroll.attention.wizard'].create_for_calculation(line)
        self.assertTrue(wizard.issue_line_ids.filtered(lambda x:x.issue_code=='supplement_not_confirmed').detail)

    def test_health_surcharge_only_adds_difference_between_bands(self):
        self.employee.write({'tt_monthly_salary':469.99,'tt_nis_exempt':True})
        base,original=self.regular()
        self.assertAlmostEqual(original.health_surcharge_amount,19.20,places=2)
        run,line,_=self.supplement(base,30)
        self.assertAlmostEqual(line.health_surcharge_amount,13.80,places=2)
        self.assertEqual(line.employee_nis_amount,0)
        self.assertAlmostEqual(line.net_pay,16.20,places=2)
        self.complete(run,line)

    def _check_interval_supplement(self, frequency, end, hours, weeks):
        self.employee.write({'tt_pay_type':'hourly','tt_hourly_rate':50,
            'tt_pay_frequency_id':self.env.ref('spx_tt_payroll.pay_frequency_'+frequency).id})
        base,original=self.regular(frequency,'2026-01-05',end,hours)
        run,line,_=self.supplement(base,2000)
        expected_nis=(169.5-109.4)*weeks if weeks==1 else (163.6-109.4)*weeks
        self.assertAlmostEqual(line.employee_nis_amount,expected_nis,places=2)
        self.assertAlmostEqual(line.paye_amount,line.currency_id.round((2000-expected_nis*.7)*.25),places=2)
        self.assertEqual(line.health_surcharge_amount,0)
        self.complete(run,line)

    def test_weekly_supplement_allocates_same_week(self):
        self._check_interval_supplement('weekly','2026-01-11',40,1)

    def test_fortnightly_supplement_allocates_same_weeks(self):
        self._check_interval_supplement('fortnightly','2026-01-18',80,2)

    def test_following_regular_month_uses_supplement_in_ytd(self):
        base,_=self.regular(); run,line,_=self.supplement(base)
        self.complete(run,line)
        feb,following=self.regular(start='2026-02-01',end='2026-02-28')
        self.assertAlmostEqual(following.paye_amount,407.48,places=2)
        self.assertEqual(following._get_ytd_values()['taxable'],14500)
        self.assertEqual(following._get_ytd_values()['employee_nis'],678)

    def test_paye_excluded_supplement_keeps_contributions(self):
        base,_=self.regular(); run,line,item=self.supplement(base)
        item.exclude_from_paye=True
        self.assertEqual(line.paye_amount,0)
        self.assertAlmostEqual(line.employee_nis_amount,190,places=2)
        self.assertAlmostEqual(line.net_pay,4810,places=2)
        self.complete(run,line)

    def test_pension_status_change_cannot_silently_reallocate_prior_contributions(self):
        base,_=self.regular(); run,line,_=self.supplement(base)
        self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id':self.employee.id,'retirement_pension_recipient':True})
        self.assertIn('supplement_status_change',{i['code'] for i in line._get_attention_items()})
        with self.assertRaises(UserError): line.action_mark_reviewed()

    def test_additional_payment_form_exposes_reference_and_reason_before_save(self):
        base,_=self.regular()
        action=base.action_create_supplement()
        with Form(self.env['spx.tt.payroll.run'].with_context(action['context'])) as form:
            self.assertTrue(form.is_off_cycle)
            self.assertEqual(form.regular_run_id,base)
            form.supplement_reason='Native form regression fixture'
        self.assertEqual(form.record.regular_run_id,base)
        self.assertEqual(form.record.employee_line_ids.payable_hours,0)


    def test_new_supplement_accepts_an_employee_selected_inline(self):
        second = self.env['hr.employee'].create({
            'name': 'Second eligible supplement employee', 'birthday': '1980-01-01',
            'company_id': self.env.company.id, 'tt_payroll_status': 'active', 'tt_pay_type': 'monthly',
            'tt_monthly_salary': 9500, 'tt_pay_frequency_id': self.employee.tt_pay_frequency_id.id,
            'tt_payment_method': 'cash', 'tt_bir_number': 'TEST-2', 'tt_nis_number': 'TEST-2',
        })
        base, _employee = self.regular(extra_employee=second)
        action = base.action_create_supplement()
        with Form(self.env['spx.tt.payroll.run'].with_context(action['context'])) as form:
            form.supplement_reason = 'Selected employee on the new additional payment form'
            with form.employee_line_ids.new() as line:
                line.employee_id = self.employee
        self.assertEqual(form.record.employee_line_ids.employee_id, self.employee)
        self.assertEqual(form.record.employee_line_ids.payable_hours, 0)

    def test_2027_supplement_uses_new_contribution_rates_and_ordinary_allowance(self):
        base,original=self.regular(start='2027-01-01',end='2027-01-31')
        saved=original._payslip_summary_values()
        run,line,_=self.supplement(base)
        self.assertAlmostEqual(original.paye_amount,390.35,places=2)
        self.assertAlmostEqual(line.employee_nis_amount,224.80,places=2)
        self.assertAlmostEqual(line.employer_nis_amount,449.60,places=2)
        self.assertEqual(line.health_surcharge_amount,0)
        self.assertAlmostEqual(line.paye_amount,1210.66,places=2)
        self.assertAlmostEqual(line.net_pay,3564.54,places=2)
        self.complete(run,line)
        self.assertEqual(original._payslip_summary_values(),saved)
        _,following=self.regular(start='2027-02-01',end='2027-02-28')
        self.assertAlmostEqual(following.paye_amount,390.34,places=2)
        self.assertEqual(following._get_ytd_values()['taxable'],14500)
        self.assertAlmostEqual(following._get_ytd_values()['employee_nis'],803.20,places=2)

    def test_year_rollover_excludes_completed_previous_year_and_locks_history(self):
        self.employee.write({'tt_pay_type':'hourly','tt_hourly_rate':50,
            'tt_pay_frequency_id':self.env.ref('spx_tt_payroll.pay_frequency_weekly').id})
        previous,old=self.regular('weekly','2026-12-21','2026-12-27',40)
        snapshot=old._payslip_summary_values()
        current,line=self.regular('weekly','2026-12-28','2027-01-03',40)
        self.assertEqual(current.payroll_year,2027)
        self.assertEqual(line._get_ytd_values()['taxable'],0)
        self.assertEqual(line._payslip_summary_values()['ytd']['gross'],2000)
        self.assertAlmostEqual(line.paye_amount,44.70,places=2)
        self.assertEqual(old._payslip_summary_values(),snapshot)
        # Supplementary year-end allocation remains separate and unsupported.
        extra,addition,_=self.supplement(current,500)
        self.assertIn('cross_year_payroll',{i['code'] for i in addition._get_attention_items()})
        with self.assertRaises(UserError): self.complete(extra,addition)
