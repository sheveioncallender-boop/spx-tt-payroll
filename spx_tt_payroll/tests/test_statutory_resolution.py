"""Special coverage and evidence workflow. Evidence fixtures are synthetic,
not a representation that BIR/NIB issued an actual determination."""
import base64
from odoo.tests import tagged
from odoo.tests.common import TransactionCase
from odoo.exceptions import UserError, ValidationError, AccessError
from . import test_statutory_validation as statutory_cases
from . import test_supplement as supplement_cases


@tagged('post_install', '-at_install')
class TestStatutoryResolution(TransactionCase):
    make_pay = statutory_cases.TestStatutoryValidation.make_pay
    profile = statutory_cases.TestStatutoryValidation.profile

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.employee = cls.env['hr.employee'].create({
            'name':'Special coverage TEST ONLY', 'company_id':cls.env.company.id,
            'birthday':'1980-01-01','tt_payroll_status':'active','tt_pay_type':'monthly',
            'tt_monthly_salary':9500,'tt_pay_frequency_id':cls.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method':'cash','tt_bir_number':'TEST','tt_nis_number':'TEST'})

    def treatment(self, mode, start='2026-01-05', end='2026-01-25'):
        return self.profile(nis_special_treatment=mode, nis_treatment_from=start,
                            nis_treatment_to=end, nis_treatment_reference='SYNTHETIC coverage fixture')

    def direction(self, line, **changes):
        values = dict(run_employee_id=line.id, reference='SYNTHETIC determination — NOT a BIR/NIB instruction',
            reason='Test the evidence workflow only; amounts supplied by this synthetic fixture.',
            evidence=base64.b64encode(b'Synthetic regression evidence. No actual statutory instruction.'),
            evidence_name='synthetic-evidence.txt',confirmed=True,
            paye=500,employee_nis=488,employer_nis=976,health_surcharge=24.75)
        values.update(changes)
        return self.env['spx.tt.payroll.statutory.direction.wizard'].create(values)

    def codes(self, line):
        return {item['code'] for item in line._get_attention_items()}

    def test_low_earnings_verified_class_one_and_expiry(self):
        self.treatment('class_one',end='2026-02-01')
        _,line,_=self.make_pay(amount=800)
        self.assertEqual(line.employee_nis_amount,58.40)
        self.assertEqual(line.employer_nis_amount,116.80)
        self.assertNotIn('nis_below_class_one',self.codes(line))
        _,feb,_=self.make_pay(amount=800,start='2026-02-01',end='2026-02-28')
        self.assertEqual(feb.employee_nis_amount,0)
        self.assertIn('nis_below_class_one',self.codes(feb))

    def test_low_earnings_not_insurable_does_not_exempt_higher_pay(self):
        self.treatment('not_insurable',end='2026-02-01')
        self.employee.tt_nis_number=False
        _,line,earning=self.make_pay(amount=800)
        self.assertEqual(line.employee_nis_amount,0)
        self.assertNotIn('nis_below_class_one',self.codes(line))
        self.assertNotIn('missing_nis',self.codes(line))
        self.assertEqual(line.health_surcharge_amount,0)
        earning.manual_amount=9500
        self.assertIn('missing_nis',self.codes(line))
        self.assertEqual(line.health_surcharge_amount,33)
        self.assertEqual(line.employee_nis_amount,488)
        self.assertEqual(line.employer_nis_amount,976)

    def test_nib_credit_weeks_and_forecast_relief(self):
        self.treatment('benefit_credit',start='2026-01-12',end='2026-01-25')
        _,line,_=self.make_pay()
        self.assertEqual(line.employee_nis_amount,244)
        self.assertEqual(line.employer_nis_amount,488)
        # 50 contribution weeks x 122; no invented relief for the two credits.
        self.assertAlmostEqual(line.paye_amount,(114000-90000-6100*.7)*.25/12,places=2)
        self.assertIn('NIB benefit credit',line.item_line_ids.filtered(lambda i:i.statutory_code=='employee_nis').note)

    def test_unpaid_apprentice_employer_only_one_dollar(self):
        self.treatment('unpaid_apprentice',end='2026-02-01')
        _,line,item=self.make_pay(amount=0)
        self.assertEqual(line.employee_nis_amount,0)
        self.assertEqual(line.employer_nis_amount,4)
        self.assertEqual(line.net_pay,0)
        item.manual_amount=100
        self.assertIn('apprentice_has_earnings',self.codes(line))

    def test_coverage_requires_reference_and_complete_weeks(self):
        for changes in [dict(nis_treatment_reference=' '),dict(nis_treatment_from='2026-01-06')]:
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.profile(nis_special_treatment='class_one',nis_treatment_from=changes.get('nis_treatment_from','2026-01-05'),
                    nis_treatment_to='2026-02-01',nis_treatment_reference=changes.get('nis_treatment_reference','TEST'))

    def test_documented_transition_does_not_clear_attendance_or_identity(self):
        self.employee.birthday='1966-01-20'
        _,line,_=self.make_pay()
        self.direction(line).action_apply()
        self.assertNotIn('statutory_age_transition',self.codes(line))
        self.assertIn('attendance_not_confirmed',self.codes(line))
        self.assertEqual(line.health_surcharge_amount,24.75)
        self.assertEqual(line.paye_amount,500)
        with self.assertRaises(UserError): line.action_mark_reviewed()
        self.employee.birthday=False
        self.assertIn('missing_birth_date',self.codes(line))
        self.assertIn('statutory_direction_stale',self.codes(line))

    def test_payroll_edits_expire_evidence_and_preserve_prior_record(self):
        self.employee.birthday='1966-01-20'
        _,line,earning=self.make_pay()
        self.direction(line).action_apply()
        old=line.statutory_direction_id
        earning.manual_amount=10000
        self.assertIn('statutory_direction_stale',self.codes(line))
        self.assertFalse(line._current_statutory_direction())
        self.assertNotEqual(line.paye_amount,500)
        self.direction(line,paye=600).action_apply()
        self.assertEqual(len(line.statutory_direction_ids),2)
        self.assertEqual(old.paye,500)
        self.assertEqual(line.paye_amount,600)
        with self.assertRaises(UserError): old.write({'paye':0})
        with self.assertRaises(UserError): old.unlink()
        with self.assertRaises(UserError): line.unlink()
        with self.assertRaises(UserError): line.write({'statutory_direction_id':old.id})

    def test_evidence_and_nonnegative_amounts_required(self):
        self.employee.birthday='1966-01-20'
        _,line,_=self.make_pay()
        for values in [dict(confirmed=False),dict(reference=' '),dict(evidence=False),dict(paye=-1),dict(paye=10000)]:
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.direction(line,**values).action_apply()
        with self.assertRaises(UserError):
            self.env['spx.tt.payroll.statutory.direction'].sudo().create({})

    def test_manager_only_even_with_direct_method_call(self):
        self.employee.birthday='1966-01-20'
        _,line,_=self.make_pay()
        wizard=self.direction(line)
        officer=self.env['res.users'].create({'name':'Officer TEST','login':'statutory-officer-test',
            'group_ids':[(6,0,[self.env.ref('spx_tt_payroll.group_tt_payroll_officer').id])]})
        with self.assertRaises(UserError):
            wizard.with_user(officer).action_apply()

    def test_monthly_arrears_uses_only_contributions_paid_in_year(self):
        run,line,_=self.make_pay()
        run.payment_date='2026-02-05'
        self.assertNotIn('irregular_payment_calendar',self.codes(line))
        # Eleven payments Feb-Dec cover earnings Jan-Nov, 48 contribution Mondays.
        self.assertAlmostEqual(line.paye_amount,(104500-90000-48*122*.7)*.25/11,places=2)

    def test_december_monthly_paid_january_uses_dated_rates(self):
        run,line,_=self.make_pay(start='2026-12-01',end='2026-12-31')
        run.payment_date='2027-01-05'
        self.assertEqual(line.employee_nis_amount,488)
        self.assertNotIn('cross_year_payroll',self.codes(line))
        self.assertNotIn('irregular_payment_calendar',self.codes(line))
        # Dec 2026 four weeks + Jan-Nov 2027 forty-eight weeks.
        self.assertAlmostEqual(line.paye_amount,(114000-90000-(488+48*144.6)*.7)*.25/12,places=2)

    def test_determination_approval_locks_amounts_and_evidence(self):
        self.employee.birthday='1966-01-20'
        run,line,_=self.make_pay()
        line.attendance_review_note='Synthetic zero clockings checked; fixture earnings entered separately.'
        line.action_confirm_attendance(); run.action_calculate()
        self.direction(line).action_apply()
        self.assertFalse(self.codes(line))
        line._calculate_statutory_items()
        self.assertTrue(line._current_statutory_direction())
        line.action_mark_reviewed(); run.action_approve()
        saved=(line.paye_amount,line.employee_nis_amount,line.health_surcharge_amount,line.net_pay)
        self.assertEqual(run.state,'approved')
        self.assertEqual(saved,(500,488,24.75,8487.25))
        self.profile(paye_exempt=True)
        self.assertEqual(saved,(line.paye_amount,line.employee_nis_amount,line.health_surcharge_amount,line.net_pay))
        with self.assertRaises(UserError): self.direction(line).action_apply()
        with self.assertRaises(UserError): self.direction(line).action_use_automatic()

    def test_restore_automatic_keeps_evidence_and_restores_checks(self):
        self.employee.birthday='1966-01-20'
        _,line,_=self.make_pay()
        wizard=self.direction(line); wizard.action_apply()
        original=line.statutory_direction_id
        wizard.action_use_automatic()
        self.assertFalse(line.statutory_direction_id)
        self.assertEqual(line.statutory_direction_ids,original)
        self.assertIn('statutory_age_transition',self.codes(line))

    def test_changed_ytd_expires_determination(self):
        self.employee.birthday='1966-02-20'
        _,line,_=self.make_pay(start='2026-02-01',end='2026-02-28')
        self.direction(line).action_apply()
        self.profile(opening_ytd_year=2026,opening_ytd_date='2026-01-31',
                     opening_taxable_earnings=9500,opening_paye=400)
        self.assertFalse(line._current_statutory_direction())
        self.assertIn('statutory_direction_stale',self.codes(line))

    def test_full_year_monthly_arrears_reconciles_and_preserves_history(self):
        from calendar import monthrange
        from datetime import date
        records=self.env['spx.tt.payroll.run.employee']
        first_snapshot=None
        for payment_month in range(1,13):
            year,month=(2026,12) if payment_month == 1 else (2027,payment_month-1)
            run,line,_=self.make_pay(start=date(year,month,1),end=date(year,month,monthrange(year,month)[1]))
            run.payment_date=date(2027,payment_month,5)
            line.attendance_review_note='Synthetic annual arrears fixture: manual test earnings, no clockings.'
            line.action_confirm_attendance(); run.action_calculate()
            self.assertFalse(self.codes(line))
            line.action_mark_reviewed(); run.action_approve()
            records |= line
            if first_snapshot is None: first_snapshot=line._payslip_summary_values()
        self.assertEqual(sum(records.mapped('gross_pay')),114000)
        self.assertAlmostEqual(sum(records.mapped('employee_nis_amount')),7428.80,places=2)
        self.assertAlmostEqual(sum(records.mapped('paye_amount')),4699.96,places=2)
        self.assertEqual(records[0]._payslip_summary_values(),first_snapshot)

    def test_prior_schedule_all_classes_and_2026_first_week(self):
        from datetime import date
        expected=[(200,11.90,23.80,1.79),(340,17.40,34.80,2.61),(450,23.30,46.60,3.50),
            (610,30.10,60.20,4.52),(760,37.20,74.40,5.58),(930,45.10,90.20,6.77),
            (1120,53.20,106.40,7.98),(1300,61.40,122.80,9.21),(1490,70.40,140.80,10.56),
            (1710,79.60,159.20,11.94),(1910,89.10,178.20,13.37),(2140,99.40,198.80,14.91),
            (2380,110.20,220.40,16.53),(2630,122.10,244.20,18.32),(2920,133.30,266.60,20),
            (3138,138.10,276.20,20.72)]
        _,line,_=self.make_pay(2000,'weekly','2025-12-29','2026-01-04')
        for minimum,ee,er,z in expected:
            row=line._find_nis_class(minimum,date(2025,12,29))
            self.assertEqual((row['employee_weekly'],row['employer_weekly'],row['class_z_weekly']),(ee,er,z))
        self.assertEqual(line.employee_nis_amount,89.10)
        self.assertNotIn('cross_year_payroll',self.codes(line))
        self.assertNotIn('unsupported_nis_date',self.codes(line))

    def test_monday_65_birthday_splits_nis_and_forecast_automatically(self):
        self.employee.birthday='1961-01-19'
        _,line,_=self.make_pay()
        self.assertEqual(line.employee_nis_amount,244)
        self.assertAlmostEqual(line.employer_nis_amount,488+2*18.30,places=2)
        self.assertEqual(line.health_surcharge_amount,0)
        self.assertAlmostEqual(line.paye_amount,(114000-90000-244*.7)*.25/12,places=2)
        self.assertNotIn('statutory_age_transition',self.codes(line))
        self.assertNotIn('nis_forecast_age_transition',self.codes(line))

    def test_monday_60_birthday_splits_health_surcharge(self):
        self.employee.birthday='1966-01-19'
        _,line,_=self.make_pay()
        self.assertEqual(line.health_surcharge_amount,16.50)
        self.assertEqual(line.employee_nis_amount,488)
        self.assertNotIn('statutory_age_transition',self.codes(line))

    def test_confirmed_midweek_age_dates_drive_current_and_future_weeks(self):
        self.employee.birthday='1961-06-17'
        self.profile(nis_age_65_week='2026-06-15',age_treatment_reference='SYNTHETIC NIB week confirmation')
        _,jan,_=self.make_pay()
        self.assertNotIn('nis_forecast_age_transition',self.codes(jan))
        # 23 contribution Mondays before the confirmed June 15 change.
        self.assertAlmostEqual(jan.paye_amount,(114000-90000-23*122*.7)*.25/12,places=2)
        _,june,_=self.make_pay(start='2026-06-01',end='2026-06-30')
        self.assertEqual(june.employee_nis_amount,244)
        self.assertAlmostEqual(june.employer_nis_amount,488+3*18.30,places=2)
        self.assertNotIn('statutory_age_transition',self.codes(june))

    def test_age_16_confirmation_controls_both_nis_and_health(self):
        self.employee.birthday='2010-01-21'
        self.profile(nis_age_16_week='2026-01-19',health_age_16_week='2026-01-26',
                     age_treatment_reference='SYNTHETIC NIB/BIR confirmation')
        _,line,_=self.make_pay()
        self.assertEqual(line.employee_nis_amount,244)
        self.assertAlmostEqual(line.employer_nis_amount,488+2*18.30,places=2)
        self.assertEqual(line.health_surcharge_amount,8.25)
        self.assertNotIn('statutory_age_transition',self.codes(line))

    def test_invalid_age_confirmation_cannot_create_blanket_exemption(self):
        self.employee.birthday='1961-06-17'
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.profile(nis_age_65_week='2026-01-05',age_treatment_reference='TEST')

    def test_pensioner_uses_current_certified_allocation_not_budget_assumption(self):
        self.employee.birthday='1960-01-01'
        profile=self.profile(retirement_pension_recipient=True)
        _,line,_=self.make_pay(start='2027-01-01',end='2027-01-31')
        self.assertIn('pensioner_2027_policy',self.codes(line))
        profile.write(dict(td1_approved=True,td1_effective_date='2027-01-01',td1_expiry_date='2027-12-31',
            use_personal_allowance_override=True,personal_allowance_override=90000,
            td1_reference='SYNTHETIC certificate allocating 90000 to this employment'))
        self.assertNotIn('pensioner_2027_policy',self.codes(line))
        self.assertEqual(line.paye_amount,500)
        self.assertEqual(line.employee_nis_amount,0)
        self.assertAlmostEqual(line.employer_nis_amount,86.76,places=2)
        profile.td1_reference=False
        self.assertIn('pensioner_2027_policy',self.codes(line))

    def test_nonresident_confirmed_standard_treatment_expires(self):
        profile=self.profile(resident=False,nonresident_paye_confirmed=True,
            td1_approved=True,td1_effective_date='2026-01-01',td1_expiry_date='2026-12-31',td1_reference='SYNTHETIC ITU instruction')
        _,line,_=self.make_pay()
        self.assertNotIn('nonresident_tax_review',self.codes(line))
        self.assertEqual(line.paye_amount,2375)
        profile.approved_other_deductions_annual=1000
        self.assertIn('nonresident_tax_review',self.codes(line))
        profile.write(dict(approved_other_deductions_annual=0,td1_expiry_date='2026-01-15'))
        self.assertIn('nonresident_tax_review',self.codes(line))

    def test_native_joining_date_requires_partial_contribution_allocation(self):
        self.employee.contract_date_start='2026-01-20'
        _,line,_=self.make_pay()
        self.assertIn('partial_employment_period',self.codes(line))
        self.direction(line).action_apply()
        self.assertNotIn('partial_employment_period',self.codes(line))
        self.assertEqual(self.employee.contract_date_start.isoformat(),'2026-01-20')

    def test_documented_refund_preserves_paid_pay_and_prevents_double_refund(self):
        base,original=supplement_cases.TestPayrollSupplement.regular(self)
        base.action_mark_paid()
        saved=original._payslip_summary_values()
        run,line,_=supplement_cases.TestPayrollSupplement.supplement(self,base,amount=0)
        self.direction(line,correction_of_id=original.id,paye=-100,
                       employee_nis=0,employer_nis=0,health_surcharge=0).action_apply()
        self.assertEqual(line.net_pay,100)
        supplement_cases.TestPayrollSupplement.complete(self,run,line)
        self.assertEqual(original._payslip_summary_values(),saved)
        self.assertAlmostEqual(line._get_ytd_values(include_current=True)['paye'],307.48,places=2)
        _,second,_=supplement_cases.TestPayrollSupplement.supplement(self,base,amount=0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.direction(second,correction_of_id=original.id,paye=-350,
                           employee_nis=0,employer_nis=0,health_surcharge=0).action_apply()

    def test_documented_contribution_correction_retains_original_period_link(self):
        base,original=supplement_cases.TestPayrollSupplement.regular(self)
        base.action_mark_paid()
        run,line,_=supplement_cases.TestPayrollSupplement.supplement(self,base,amount=500)
        self.direction(line,correction_of_id=original.id,paye=100,
                       employee_nis=10,employer_nis=20,health_surcharge=0).action_apply()
        supplement_cases.TestPayrollSupplement.complete(self,run,line)
        self.assertEqual(line.net_pay,390)
        self.assertEqual(line.statutory_direction_id.correction_of_id,original)
        self.assertEqual(original.employee_nis_amount,488)

    def test_refund_rejects_unpaid_and_different_employee_sources(self):
        base,original=supplement_cases.TestPayrollSupplement.regular(self)
        _,line,_=supplement_cases.TestPayrollSupplement.supplement(self,base,amount=0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.direction(line,correction_of_id=original.id,paye=-10,
                           employee_nis=0,employer_nis=0,health_surcharge=0).action_apply()

    def test_bonus_after_mixed_age_period_uses_same_dated_treatment(self):
        self.employee.birthday='1961-01-19'
        base,original=supplement_cases.TestPayrollSupplement.regular(self)
        run,line,_=supplement_cases.TestPayrollSupplement.supplement(self,base,amount=5000)
        self.assertNotIn('supplement_status_change',self.codes(line))
        # Only the two normal weeks have an employee contribution increment.
        self.assertEqual(line.employee_nis_amount,95)
        self.assertAlmostEqual(line.employer_nis_amount,190+2*(25.43-18.30),places=2)
        supplement_cases.TestPayrollSupplement.complete(self,run,line)
        self.assertEqual(original.employee_nis_amount,244)
