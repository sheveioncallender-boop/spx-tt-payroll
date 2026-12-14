"""Supplementary payments use completed periods without duplicating clockings."""
from odoo.tests import tagged
from odoo.tests.common import TransactionCase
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

    def regular(self):
        run=self.env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
            'pay_frequency_id':self.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'date_start':'2026-01-01','date_end':'2026-01-31','payment_date':'2026-01-31'})
        line=self.env['spx.tt.payroll.run.employee'].create({'run_id':run.id,'employee_id':self.employee.id})
        self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
            'run_employee_id':line.id,'adjustment_hours':160,'reason':'Synthetic regular payroll fixture'}).action_apply_adjustment()
        line.action_confirm_attendance(); run.action_calculate(); line.action_mark_reviewed(); run.action_approve()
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
