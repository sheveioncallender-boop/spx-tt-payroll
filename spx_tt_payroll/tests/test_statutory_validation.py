"""2026 statutory fixtures transcribed from NIBTT/IRD, not production constants.

Sources and unsupported scenarios: checks/STATUTORY_VALIDATION.md.
Every fixture is rolled back; no employee or payment is sent externally.
"""
from datetime import date
from odoo.tests import tagged
from odoo.tests.common import TransactionCase
from odoo.exceptions import UserError


# class, weekly minimum, monthly minimum, employee, employer, Class Z
OFFICIAL_2026 = [
    ('I', 200, 867, 14.60, 29.20, 2.20),
    ('II', 340, 1473, 21.30, 42.60, 3.20),
    ('III', 450, 1950, 28.60, 57.20, 4.30),
    ('IV', 610, 2643, 37, 74, 5.56),
    ('V', 760, 3293, 45.60, 91.20, 6.84),
    ('VI', 930, 4030, 55.40, 110.80, 8.32),
    ('VII', 1120, 4853, 65.30, 130.60, 9.80),
    ('VIII', 1300, 5633, 75.30, 150.60, 11.30),
    ('IX', 1490, 6457, 86.40, 172.80, 12.96),
    ('X', 1710, 7410, 97.70, 195.40, 14.66),
    ('XI', 1910, 8277, 109.40, 218.80, 16.42),
    ('XII', 2140, 9273, 122, 244, 18.30),
    ('XIII', 2380, 10313, 135.30, 270.60, 20.30),
    ('XIV', 2630, 11397, 149.90, 299.80, 22.49),
    ('XV', 2920, 12653, 163.60, 327.20, 24.55),
    ('XVI', 3138, 13600, 169.50, 339, 25.43),
]


# Independent transcription of NIBTT's 4 January 2027 PDF, page 1.
OFFICIAL_2027 = [
    ('I', 200, 867, 17.30, 34.60, 2.60),
    ('II', 340, 1473, 25.30, 50.60, 3.80),
    ('III', 450, 1950, 33.90, 67.80, 5.09),
    ('IV', 610, 2643, 43.80, 87.60, 6.58),
    ('V', 760, 3293, 54.10, 108.20, 8.12),
    ('VI', 930, 4030, 65.60, 131.20, 9.85),
    ('VII', 1120, 4853, 77.40, 154.80, 11.61),
    ('VIII', 1300, 5633, 89.30, 178.60, 13.40),
    ('IX', 1490, 6457, 102.40, 204.80, 15.36),
    ('X', 1710, 7410, 115.80, 231.60, 17.37),
    ('XI', 1910, 8277, 129.60, 259.20, 19.45),
    ('XII', 2140, 9273, 144.60, 289.20, 21.69),
    ('XIII', 2380, 10313, 160.30, 320.60, 24.05),
    ('XIV', 2630, 11397, 177.60, 355.20, 26.65),
    ('XV', 2920, 12653, 193.90, 387.80, 29.09),
    ('XVI', 3138, 13600, 200.80, 401.60, 30.13),
]


@tagged('post_install', '-at_install')
class TestStatutoryValidation(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Statutory regression fixture', 'company_id': cls.env.company.id,
            'birthday': '1980-01-01', 'tt_payroll_status': 'active',
            'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': cls.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method': 'cash', 'tt_bir_number': 'TEST', 'tt_nis_number': 'TEST',
        })

    def make_pay(self, amount=9500, frequency='monthly', start='2026-01-01', end='2026-01-31'):
        frequency_id = self.env.ref('spx_tt_payroll.pay_frequency_' + frequency).id
        self.employee.tt_pay_frequency_id = frequency_id
        run = self.env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
            'company_id': self.env.company.id, 'pay_frequency_id': frequency_id,
            'date_start': start, 'date_end': end, 'payment_date': end,
        })
        line = self.env['spx.tt.payroll.run.employee'].create({'run_id': run.id, 'employee_id': self.employee.id})
        # Isolate statutory earnings from attendance, which has its own native
        # integration suite. Manual test earnings use the normal audited API.
        earning = self.env['spx.tt.payroll.run.item'].create({
            'run_employee_id': line.id,
            'pay_item_id': self.env.ref('spx_tt_payroll.pay_item_phone_allowance').id,
            'description': 'Statutory fixture', 'category': 'earning',
            'calculation_method': 'manual', 'manual_amount': amount,
        })
        return run, line, earning

    def profile(self, **values):
        profile = self.env['spx.tt.employee.statutory.profile'].search([('employee_id', '=', self.employee.id)])
        if profile:
            profile.write(values)
        else:
            profile = self.env['spx.tt.employee.statutory.profile'].create(dict(employee_id=self.employee.id, **values))
        return profile

    def test_all_nis_boundaries_and_rates_four_frequencies(self):
        # Four bases x 16 classes x min/max: 128 independent class assertions.
        for frequency, column, multiplier, start, end in [
            ('monthly', 2, 1, '2026-01-01', '2026-01-31'),
            ('semi_monthly', 2, .5, '2026-01-01', '2026-01-15'),
            ('weekly', 1, 1, '2026-01-05', '2026-01-11'),
            ('fortnightly', 1, 2, '2026-01-05', '2026-01-18'),
        ]:
            _, line, _ = self.make_pay(frequency=frequency, start=start, end=end)
            for index, row in enumerate(OFFICIAL_2026):
                upper = OFFICIAL_2026[index+1][column] - .01 if index < 15 else 1000000
                for base in [row[column], upper]:
                    with self.subTest(frequency=frequency, band=row[0], base=base):
                        actual = line._find_nis_class(base * multiplier)
                        self.assertEqual(actual['name'], row[0])
                        self.assertEqual(actual['employee_weekly'], row[3])
                        self.assertEqual(actual['employer_weekly'], row[4])
                        self.assertEqual(actual['class_z_weekly'], row[5])
            self.assertFalse(line._find_nis_class((OFFICIAL_2026[0][column] - .01) * multiplier))

    def test_all_classes_actual_deductions_four_and_five_mondays(self):
        for start, end, weeks in [('2026-01-01', '2026-01-31', 4), ('2026-06-01', '2026-06-30', 5)]:
            _, line, earning = self.make_pay(start=start, end=end)
            for row in OFFICIAL_2026:
                with self.subTest(month=start, band=row[0]):
                    earning.manual_amount = row[2]
                    self.assertAlmostEqual(line.employee_nis_amount, row[3]*weeks, places=2)
                    self.assertAlmostEqual(line.employer_nis_amount, row[4]*weeks, places=2)
                    self.assertAlmostEqual(line.health_surcharge_amount, 8.25*weeks, places=2)
                    self.assertAlmostEqual(line.net_pay, line.gross_pay - line.total_deductions, places=2)

    def test_additional_live_calculator_comparisons(self):
        # Observed in TT Paysheet's public first-January-pay calculator on
        # 14 December 2026; includes income crossing the 30% annual band.
        for gross, paye, nis, net in [(12000, 1011.33, 599.60, 10356.07),
                                      (20000, 2996.46, 678, 16292.54),
                                      (100000, 23429.09, 678, 75859.91)]:
            with self.subTest(gross=gross):
                _, line, _ = self.make_pay(amount=gross)
                self.assertAlmostEqual(line.paye_amount, paye, places=2)
                self.assertAlmostEqual(line.employee_nis_amount, nis, places=2)
                self.assertAlmostEqual(line.net_pay, net, places=2)

    def test_health_surcharge_thresholds(self):
        for frequency, start, end, low, high, weeks in [
            ('weekly', '2026-01-05', '2026-01-11', 109, 109.01, 1),
            ('monthly', '2026-01-01', '2026-01-31', 469.99, 470, 4),
            ('fortnightly', '2026-01-05', '2026-01-18', 218, 218.02, 2),
            ('semi_monthly', '2026-01-01', '2026-01-15', 234.99, 235, 2),
        ]:
            _, line, earning = self.make_pay(low, frequency, start, end)
            self.assertAlmostEqual(line.health_surcharge_amount, 4.80*weeks, places=2)
            earning.manual_amount = high
            self.assertAlmostEqual(line.health_surcharge_amount, 8.25*weeks, places=2)
            earning.manual_amount = 0
            self.assertEqual(line.health_surcharge_amount, 0)
            self.assertEqual(line.employee_nis_amount, 0)
            self.assertEqual(line.paye_amount, 0)

    def test_age_exemptions_outside_transition_period(self):
        _, line, _ = self.make_pay()
        for birthday, employee_nis, employer_nis, hs in [
            ('2011-01-01', 0, 73.20, 0), # 15: Class Z
            ('2010-01-01', 488, 976, 33), # 16
            ('1967-01-01', 488, 976, 33), # 59
            ('1966-01-01', 488, 976, 0), # 60
            ('1962-01-01', 488, 976, 0), # 64
            ('1961-01-01', 0, 73.20, 0), # 65: Class Z
        ]:
            with self.subTest(birthday=birthday):
                self.employee.birthday = birthday
                line._calculate_statutory_items()
                self.assertAlmostEqual(line.employee_nis_amount, employee_nis, places=2)
                self.assertAlmostEqual(line.employer_nis_amount, employer_nis, places=2)
                self.assertAlmostEqual(line.health_surcharge_amount, hs, places=2)

    def test_retirement_pension_class_z(self):
        self.employee.birthday = '1964-01-01'
        _, line, _ = self.make_pay()
        self.profile(retirement_pension_recipient=True)
        self.assertEqual(line.employee_nis_amount, 0)
        self.assertAlmostEqual(line.employer_nis_amount, 73.20, places=2)
        self.assertEqual(line.health_surcharge_amount, 0)
        self.assertAlmostEqual(line.paye_amount, 500, places=2)

    def test_explicit_exemptions_independent(self):
        self.employee.write({'tt_nis_exempt': True, 'tt_health_surcharge_exempt': True})
        _, line, _ = self.make_pay()
        self.assertEqual(line.employee_nis_amount, 0)
        self.assertEqual(line.employer_nis_amount, 0)
        self.assertEqual(line.health_surcharge_amount, 0)
        self.assertEqual(line.paye_amount, 500)
        self.profile(paye_exempt=True)
        self.assertEqual(line.paye_amount, 0)

    def test_one_off_bonus_uses_current_nis_only_once(self):
        _, line, _ = self.make_pay()
        self.env['spx.tt.payroll.run.item'].create({
            'run_employee_id': line.id,
            'pay_item_id': self.env.ref('spx_tt_payroll.pay_item_phone_allowance').id,
            'description': 'One-off bonus', 'category': 'earning', 'calculation_method': 'manual', 'manual_amount': 5000,
            'one_off': True,
        })
        # Annual gross 119000; NIS 4*169.50 + 48*122 = 6534.
        # Annual tax 6106.55 minus ordinary 4889.80 = 1216.75 now.
        # Ordinary monthly 407.483333 + bonus tax = 1624.233333.
        self.assertEqual(line.gross_pay, 14500)
        self.assertEqual(line.employee_nis_amount, 678)
        self.assertEqual(line.employer_nis_amount, 1356)
        self.assertAlmostEqual(line.paye_amount, 1624.23, places=2)
        self.assertAlmostEqual(line.net_pay, 12164.77, places=2)

    def test_paye_excluded_addition_still_counts_for_nis_and_health(self):
        _, line, earning = self.make_pay()
        earning.exclude_from_paye = True
        self.assertEqual(line.gross_pay, 9500)
        self.assertEqual(line.paye_amount, 0)
        self.assertEqual(line.employee_nis_amount, 488)
        self.assertEqual(line.health_surcharge_amount, 33)
        earning.nis_applicable = False
        self.assertEqual(line.employee_nis_amount, 0)
        self.assertEqual(line.health_surcharge_amount, 33)

    def test_td1_caps_credits_and_zero_allocated_allowance(self):
        _, line, _ = self.make_pay(amount=20000)
        self.profile(td1_approved=True, td1_effective_date='2026-01-01', td1_expiry_date='2026-12-31',
                     approved_pension_annuity_annual=60000, approved_other_deductions_annual=12000,
                     approved_tax_credits_annual=2400)
        # Pension plus NIS capped jointly: (240000-90000-60000-12000)*.25-2400.
        self.assertAlmostEqual(line.paye_amount, 1425, places=2)
        self.profile(use_personal_allowance_override=True, personal_allowance_override=0)
        self.assertAlmostEqual(line.paye_amount, 3300, places=2)
        self.profile(personal_allowance_override=45000)
        self.assertAlmostEqual(line.paye_amount, 2362.50, places=2)

    def test_td1_dates_are_inclusive_and_unconfirmed_relief_is_ignored(self):
        _, line, _ = self.make_pay()
        profile = self.profile(td1_approved=True, td1_effective_date='2026-01-31',
                               td1_expiry_date='2026-01-31', approved_other_deductions_annual=12000)
        self.assertAlmostEqual(line.paye_amount, 157.48, places=2)
        profile.td1_approved = False
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)
        self.assertIn('td1_not_current', {i['code'] for i in line._get_attention_items()})
        profile.write({'td1_approved': True, 'td1_effective_date': '2025-01-01', 'td1_expiry_date': '2025-12-31'})
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)

    def test_undated_and_multi_year_td1_cannot_apply_relief(self):
        _, line, _ = self.make_pay()
        profile = self.profile(td1_approved=True, approved_other_deductions_annual=12000)
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)
        self.assertIn('td1_not_current', {i['code'] for i in line._get_attention_items()})
        profile.write({'td1_effective_date': '2025-01-01', 'td1_expiry_date': '2026-12-31'})
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)
        profile.td1_effective_date = '2026-01-01'
        self.assertAlmostEqual(line.paye_amount, 157.48, places=2)

    def test_nonresident_does_not_receive_resident_reliefs(self):
        _, line, _ = self.make_pay()
        self.profile(resident=False)
        self.assertAlmostEqual(line.paye_amount, 2375, places=2)
        self.profile(td1_approved=True, td1_effective_date='2026-01-01', td1_expiry_date='2026-12-31',
                     approved_pension_annuity_annual=60000, approved_other_deductions_annual=12000,
                     approved_tax_credits_annual=2400, use_personal_allowance_override=True,
                     personal_allowance_override=45000)
        self.assertAlmostEqual(line.paye_amount, 2375, places=2)
        self.assertIn('nonresident_tax_review', {i['code'] for i in line._get_attention_items()})
        with self.assertRaises(UserError):
            line.action_mark_reviewed()

    def test_opening_ytd_is_used_only_in_matching_year(self):
        _, line, _ = self.make_pay(start='2026-06-01', end='2026-06-30')
        profile = self.profile(opening_ytd_year=2026, opening_ytd_date='2026-05-31', opening_period_count=5,
                               opening_taxable_earnings=47500, opening_employee_nis=2562,
                               opening_paye=2037.40, opening_health_surcharge=173.25)
        self.assertEqual(line.employee_nis_amount, 610)
        self.assertEqual(line.health_surcharge_amount, 41.25)
        self.assertAlmostEqual(line.paye_amount, 407.49, places=2)
        self.assertAlmostEqual(line.net_pay, 8441.26, places=2)
        profile.opening_ytd_year = 2025
        self.assertEqual(line._get_ytd_values()['taxable'], 0)
        self.assertEqual(line.paye_amount, 0)

    def test_full_year_completed_payroll_history_and_locked_payslips(self):
        from calendar import monthrange
        lines = self.env['spx.tt.payroll.run.employee']
        snapshots = {}
        for month in range(1, 13):
            run = self.env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
                'company_id': self.env.company.id,
                'pay_frequency_id': self.employee.tt_pay_frequency_id.id,
                'date_start': date(2026, month, 1),
                'date_end': date(2026, month, monthrange(2026, month)[1]),
                'payment_date': date(2026, month, monthrange(2026, month)[1]),
            })
            line = self.env['spx.tt.payroll.run.employee'].create({'run_id': run.id, 'employee_id': self.employee.id})
            self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
                'run_employee_id': line.id, 'adjustment_hours': 160,
                'reason': 'Synthetic full-year statutory regression',
            }).action_apply_adjustment()
            line.action_confirm_attendance()
            run.action_calculate()
            line.action_mark_reviewed()
            run.action_approve()
            snapshots[line.id] = line._payslip_summary_values()
            lines |= line
        self.assertEqual(sum(lines.mapped('gross_pay')), 114000)
        self.assertAlmostEqual(sum(lines.mapped('employee_nis_amount')), 6344, places=2)
        self.assertAlmostEqual(sum(lines.mapped('health_surcharge_amount')), 429, places=2)
        self.assertAlmostEqual(sum(lines.mapped('paye_amount')), 4889.80, places=2)
        self.assertAlmostEqual(lines[-1]._get_ytd_values(include_current=True)['paye'], 4889.80, places=2)
        # A changed TD1/opening balance must not rewrite any completed payslip.
        self.profile(td1_approved=True, approved_other_deductions_annual=10000,
                     opening_ytd_year=2026, opening_taxable_earnings=99999)
        self.employee.tt_monthly_salary = 20000
        self.employee.birthday = False
        for line in lines:
            self.assertEqual(line._payslip_summary_values(), snapshots[line.id])
            self.assertEqual(line.gross_pay, 9500)
            self.assertEqual(line._get_attention_items(), [])
            self.assertEqual(line.display_status, 'reviewed')

    def test_missing_or_transition_birth_date_is_not_silently_approved(self):
        _, line, _ = self.make_pay()
        for birthday, code in [(False, 'missing_birth_date'), ('1966-01-20', 'statutory_age_transition'),
                               ('2027-01-01', 'invalid_birth_date')]:
            self.employee.birthday = birthday
            self.assertIn(code, {i['code'] for i in line._get_attention_items()})
            with self.assertRaises(UserError):
                line.action_mark_reviewed()

    def test_low_nis_pay_requires_insurability_check(self):
        _, line, _ = self.make_pay(amount=800)
        self.assertIn('nis_below_class_one', {i['code'] for i in line._get_attention_items()})

    def test_nis_exemption_does_not_bypass_supported_tax_year(self):
        self.employee.tt_nis_exempt = True
        _, line, _ = self.make_pay(start='2028-01-01', end='2028-01-31')
        self.assertIn('unsupported_statutory_year', {i['code'] for i in line._get_attention_items()})
        with self.assertRaises(UserError):
            line.action_mark_reviewed()

    def test_off_cycle_and_cross_year_are_visible_before_approval(self):
        _, line, _ = self.make_pay(frequency='off_cycle')
        self.assertIn('supplement_reference', {i['code'] for i in line._get_attention_items()})
        run, line, _ = self.make_pay()
        run.payment_date = '2027-01-03'
        self.assertIn('cross_year_payroll', {i['code'] for i in line._get_attention_items()})


    def test_2027_all_nis_boundaries_four_frequencies(self):
        for frequency, column, multiplier, start, end in [
            ('monthly', 2, 1, '2027-01-01', '2027-01-31'),
            ('semi_monthly', 2, .5, '2027-01-01', '2027-01-15'),
            ('weekly', 1, 1, '2027-01-04', '2027-01-10'),
            ('fortnightly', 1, 2, '2027-01-04', '2027-01-17'),
        ]:
            _, line, _ = self.make_pay(frequency=frequency, start=start, end=end)
            for index, row in enumerate(OFFICIAL_2027):
                upper = OFFICIAL_2027[index+1][column] - .01 if index < 15 else 1000000
                for base in [row[column], upper]:
                    with self.subTest(frequency=frequency, band=row[0], base=base):
                        actual = line._find_nis_class(base * multiplier)
                        self.assertEqual(actual['name'], row[0])
                        self.assertEqual(actual['employee_weekly'], row[3])
                        self.assertEqual(actual['employer_weekly'], row[4])
                        self.assertEqual(actual['class_z_weekly'], row[5])
            self.assertFalse(line._find_nis_class((OFFICIAL_2027[0][column] - .01) * multiplier))

    def test_2027_actual_deductions_all_classes_four_and_five_mondays(self):
        for start, end, weeks in [('2027-01-01', '2027-01-31', 4), ('2027-03-01', '2027-03-31', 5)]:
            _, line, earning = self.make_pay(start=start, end=end)
            for row in OFFICIAL_2027:
                with self.subTest(month=start, band=row[0]):
                    earning.manual_amount = row[2]
                    self.assertAlmostEqual(line.employee_nis_amount, row[3]*weeks, places=2)
                    self.assertAlmostEqual(line.employer_nis_amount, row[4]*weeks, places=2)
            self.assertNotIn('unsupported_statutory_year', {i['code'] for i in line._get_attention_items()})
            self.assertFalse(line.attendance_confirmed)
            self.assertNotIn('unsupported_nis_date', {i['code'] for i in line._get_attention_items()})
            with self.assertRaises(UserError):
                line.action_mark_reviewed()

    def test_2027_class_z_actual_all_classes(self):
        self.employee.birthday = '1960-01-01'
        _, line, earning = self.make_pay(start='2027-01-01', end='2027-01-31')
        for row in OFFICIAL_2027:
            with self.subTest(band=row[0]):
                earning.manual_amount = row[2]
                self.assertEqual(line.employee_nis_amount, 0)
                self.assertAlmostEqual(line.employer_nis_amount, row[5]*4, places=2)

    def test_mixed_rate_period_uses_each_contribution_monday(self):
        run, line, _ = self.make_pay(4000, 'fortnightly', '2026-12-28', '2027-01-10')
        self.assertAlmostEqual(line.employee_nis_amount, 109.40 + 129.60, places=2)
        self.assertAlmostEqual(line.employer_nis_amount, 218.80 + 259.20, places=2)
        note = line.item_line_ids.filtered(lambda i: i.statutory_code == 'employee_nis').note
        for text in ['2026-12-28', '2027-01-04', '109.40', '129.60']:
            self.assertIn(text, note)
        self.assertNotIn('cross_year_payroll', {i['code'] for i in line._get_attention_items()})
        # Attendance and review still gate approval even with a valid calendar.
        with self.assertRaises(UserError):
            run.action_approve()

    def test_mixed_rate_class_z(self):
        self.employee.birthday = '1960-01-01'
        _, line, _ = self.make_pay(4000, 'fortnightly', '2026-12-28', '2027-01-10')
        self.assertEqual(line.employee_nis_amount, 0)
        self.assertAlmostEqual(line.employer_nis_amount, 16.42 + 19.45, places=2)

    def test_payment_date_does_not_select_contribution_table(self):
        run, line, _ = self.make_pay(2000, 'weekly', '2026-12-28', '2027-01-03')
        for payment in ['2027-01-03', '2027-01-04', '2027-01-15']:
            with self.subTest(payment=payment):
                run.payment_date = payment
                self.assertAlmostEqual(line.employee_nis_amount, 109.40, places=2)
                self.assertAlmostEqual(line.employer_nis_amount, 218.80, places=2)
        run, line, _ = self.make_pay(2000, 'weekly', '2025-12-29', '2026-01-04')
        run.payment_date = '2026-01-05'
        self.assertEqual(line.employee_nis_amount, 89.10)
        codes = {i['code'] for i in line._get_attention_items()}
        self.assertNotIn('unsupported_nis_date', codes)
        self.assertNotIn('nis_below_class_one', codes)

    def test_missing_table_cannot_create_partial_nis_total(self):
        _, line, _ = self.make_pay(4000, 'fortnightly', '2016-08-29', '2016-09-11')
        self.assertEqual(line.employee_nis_amount, 0)
        self.assertEqual(line.employer_nis_amount, 0)
        self.assertIn('unsupported_nis_date', {i['code'] for i in line._get_attention_items()})

    def test_no_monday_requires_partial_week_review(self):
        _, line, _ = self.make_pay(2000, 'weekly', '2026-01-06', '2026-01-09')
        self.assertEqual(line.employee_nis_amount, 0)
        self.assertIn('nis_partial_week', {i['code'] for i in line._get_attention_items()})
        with self.assertRaises(UserError):
            line.action_mark_reviewed()

    def test_2028_does_not_silently_reuse_2027_table(self):
        _, line, _ = self.make_pay(start='2028-01-01', end='2028-01-31')
        self.assertEqual(line.employee_nis_amount, 0)
        codes = {i['code'] for i in line._get_attention_items()}
        self.assertIn('unsupported_nis_date', codes)
        self.assertIn('unsupported_statutory_year', codes)

    def test_dated_future_nis_relief_in_2027(self):
        _, line, _ = self.make_pay(start='2027-01-01', end='2027-01-31')
        # 52 Mondays x 144.60; four current and 48 future contributions.
        expected = (114000 - 90000 - (52 * 144.60 * .7)) * .25 / 12
        self.assertAlmostEqual(line.employee_nis_amount, 578.40, places=2)
        self.assertAlmostEqual(line.paye_amount, line.currency_id.round(expected), places=2)
        note = line.item_line_ids.filtered(lambda i: i.statutory_code == 'paye').note
        self.assertIn('PAYE TT$390.35.', note)


    def _complete_regular_calendar(self, frequency, periods, gross, total_nis, total_paye,
                                   year=2026, first_start=None):
        from datetime import timedelta
        from calendar import monthrange
        frequency_id = self.env.ref('spx_tt_payroll.pay_frequency_' + frequency).id
        if frequency in ('weekly', 'fortnightly'):
            self.employee.write({'tt_pay_type': 'hourly', 'tt_hourly_rate': 50,
                                 'tt_pay_frequency_id': frequency_id})
            days = 7 if frequency == 'weekly' else 14
            first_start = first_start or date(year,1,5)
            dates = [(first_start+timedelta(days=days*i),
                      first_start+timedelta(days=days*(i+1)-1)) for i in range(periods)]
        else:
            self.employee.tt_pay_frequency_id = frequency_id
            dates = [(date(year,m,a),date(year,m,b)) for m in range(1,13)
                     for a,b in ([(1,monthrange(year,m)[1])] if frequency == 'monthly'
                                 else [(1,15),(16,monthrange(year,m)[1])])]
        lines = self.env['spx.tt.payroll.run.employee']
        first_snapshot = None
        for start,end in dates:
            run = self.env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
                'company_id': self.env.company.id, 'pay_frequency_id': frequency_id,
                'date_start': start, 'date_end': end, 'payment_date': end,
            })
            line = self.env['spx.tt.payroll.run.employee'].create({'run_id': run.id, 'employee_id': self.employee.id})
            self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
                'run_employee_id': line.id, 'adjustment_hours': line.scheduled_hours,
                'reason': 'Synthetic complete-year payment-calendar regression',
            }).action_apply_adjustment()
            line.action_confirm_attendance()
            run.action_calculate()
            line.action_mark_reviewed()
            run.action_approve()
            self.assertAlmostEqual(line.gross_pay, gross, places=2)
            if first_snapshot is None:
                first_snapshot = line._payslip_summary_values()
            lines |= line
        self.assertEqual(len(lines), periods)
        self.assertAlmostEqual(sum(lines.mapped('gross_pay')), gross*periods, places=2)
        self.assertAlmostEqual(sum(lines.mapped('employee_nis_amount')), total_nis, places=2)
        self.assertAlmostEqual(sum(lines.mapped('paye_amount')), total_paye, places=2)
        self.assertAlmostEqual(lines[-1]._get_ytd_values(include_current=True)['paye'], total_paye, places=2)
        self.assertEqual(lines[0]._payslip_summary_values(), first_snapshot)
        self.assertIn('1.00 pays remaining', lines[-1].item_line_ids.filtered(lambda x:x.statutory_code=='paye').note)

    def test_complete_weekly_year_with_51_sunday_payments(self):
        # Actual earnings 102000, paid NIS 5579.40; annual PAYE 2023.605.
        self._complete_regular_calendar('weekly', 51, 2000, 5579.40, 2023.61)

    def test_complete_fortnightly_year_with_25_sunday_payments(self):
        # Actual earnings 100000, paid NIS 5470; annual PAYE 1542.75.
        self._complete_regular_calendar('fortnightly', 25, 4000, 5470, 1542.75)

    def test_complete_semi_monthly_year(self):
        self._complete_regular_calendar('semi_monthly', 24, 4750, 6344, 4889.80)

    def test_opening_cutoff_required_and_future_balances_not_used(self):
        _, line, _ = self.make_pay(start='2026-06-01', end='2026-06-30')
        profile = self.profile(opening_ytd_year=2026, opening_period_count=5,
            opening_taxable_earnings=47500, opening_gross=47500,
            opening_employee_nis=2562, opening_paye=2037.40)
        self.assertIn('opening_cutoff_missing', {i['code'] for i in line._get_attention_items()})
        self.assertEqual(line._get_ytd_values()['taxable'], 0)
        with self.assertRaises(UserError): line.action_mark_reviewed()
        profile.opening_ytd_date = '2026-05-31'
        self.assertEqual(line._get_ytd_values()['taxable'], 47500)
        self.assertAlmostEqual(line.paye_amount,407.49,places=2)
        self.assertEqual(line._payslip_summary_values()['ytd']['gross'], 57000)
        profile.opening_ytd_date = '2026-06-30'
        self.assertEqual(line._get_ytd_values()['taxable'],0)
        self.assertIn('opening_cutoff_after_pay', {i['code'] for i in line._get_attention_items()})
        profile.opening_ytd_date = '2025-12-31'
        self.assertIn('opening_cutoff_missing', {i['code'] for i in line._get_attention_items()})

    def test_opening_overlap_is_blocked_and_never_added_twice(self):
        # Complete a real January payroll through the public workflow.
        run, first, earning = self.make_pay()
        earning.unlink()
        self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
            'run_employee_id': first.id, 'adjustment_hours':160,
            'reason':'Synthetic migration overlap fixture',
        }).action_apply_adjustment()
        first.action_confirm_attendance(); run.action_calculate()
        first.action_mark_reviewed(); run.action_approve()
        saved = first._payslip_summary_values()
        _, second, _ = self.make_pay(start='2026-02-01',end='2026-02-28')
        self.profile(opening_ytd_year=2026, opening_ytd_date='2026-01-31',
                     opening_period_count=1, opening_taxable_earnings=9500,
                     opening_gross=9500, opening_employee_nis=488, opening_paye=407.48)
        self.assertEqual(second._get_ytd_values()['taxable'],9500)
        self.assertEqual(second._payslip_summary_values()['ytd']['gross'],19000)
        self.assertIn('opening_history_overlap',{i['code'] for i in second._get_attention_items()})
        with self.assertRaises(UserError): second.action_mark_reviewed()
        self.assertEqual(first._payslip_summary_values(),saved)

    def test_opening_payslip_breakdown_must_balance_before_review(self):
        _, line, _ = self.make_pay(start="2026-02-01", end="2026-02-28")
        profile = self.profile(
            opening_ytd_year=2026, opening_ytd_date="2026-01-31", opening_period_count=1,
            opening_taxable_earnings=9900, opening_gross=9900, opening_income=9500,
            opening_additions=400, opening_paye=450, opening_employee_nis=578.40,
            opening_health_surcharge=33, opening_loans=100, opening_other_deductions=50,
            opening_net=8788.60,
        )
        def issues():
            return {item["code"] for item in line._get_attention_items() if item["code"].startswith("opening_")}
        self.assertEqual(issues(), {"opening_net_mismatch"})
        with self.assertRaises(UserError):
            line.action_mark_reviewed()
        profile.opening_net = 8688.60
        self.assertFalse(issues())
        profile.opening_additions = 401
        self.assertEqual(issues(), {"opening_gross_mismatch"})
        profile.write({"opening_additions": 400, "opening_taxable_earnings": 10000})
        self.assertEqual(issues(), {"opening_taxable_gross"})
        profile.write({"opening_taxable_earnings": 9900, "opening_other_deductions": 8738.60, "opening_net": 0})
        self.assertFalse(issues())

    def test_complete_year_with_bonus_withholds_now_and_preserves_history(self):
        from calendar import monthrange
        lines = self.env['spx.tt.payroll.run.employee']
        first_snapshot = None
        for month in range(1,13):
            run, line, earning = self.make_pay(start=date(2026,month,1),
                end=date(2026,month,monthrange(2026,month)[1]))
            earning.unlink()
            self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
                'run_employee_id':line.id,'adjustment_hours':160,
                'reason':'Synthetic bonus withholding annual regression',
            }).action_apply_adjustment()
            if month == 1:
                self.env['spx.tt.payroll.run.item'].create({
                    'run_employee_id':line.id,
                    'pay_item_id':self.env.ref('spx_tt_payroll.pay_item_phone_allowance').id,
                    'description':'One-off annual bonus fixture', 'category':'earning',
                    'calculation_method':'manual','manual_amount':5000,'one_off':True,
                })
                self.assertAlmostEqual(line.paye_amount,1624.23,places=2)
                self.assertAlmostEqual(line.net_pay,12164.77,places=2)
                self.assertIn('TT$1216.75, withheld in this pay',
                    line.item_line_ids.filtered(lambda i:i.statutory_code=='paye').note)
            elif month == 2:
                self.assertAlmostEqual(line.paye_amount,407.48,places=2)
            line.action_confirm_attendance(); run.action_calculate()
            self.assertNotIn('exceptional_paye_timing',{i['code'] for i in line._get_attention_items()})
            line.action_mark_reviewed(); run.action_approve()
            lines |= line
            if month == 1: first_snapshot=line._payslip_summary_values()
        self.assertAlmostEqual(sum(lines.mapped('paye_amount')),6106.55,places=2)
        self.assertAlmostEqual(sum(lines.mapped('employee_nis_amount')),6534,places=2)
        self.assertEqual(lines[0]._payslip_summary_values(),first_snapshot)

    def test_taxable_and_paye_excluded_bonuses_keep_distinct_nis_bases(self):
        _, line, _ = self.make_pay()
        values={'run_employee_id':line.id,
            'pay_item_id':self.env.ref('spx_tt_payroll.pay_item_phone_allowance').id,
            'category':'earning','calculation_method':'manual','one_off':True}
        self.env['spx.tt.payroll.run.item'].create(dict(values,description='Excluded bonus fixture',
            manual_amount=5000,exclude_from_paye=True))
        self.env['spx.tt.payroll.run.item'].create(dict(values,description='Taxable bonus fixture',
            manual_amount=1000))
        # Excluded 5000 still raises current NIS to 678. Excluding only the
        # taxable 1000 leaves the same class, so its incremental PAYE is 250.
        self.assertAlmostEqual(line.employee_nis_amount,678,places=2)
        self.assertAlmostEqual(line.paye_amount,654.71,places=2)

    def test_lagged_monthly_pay_still_requires_attendance_review(self):
        run, line, _ = self.make_pay()
        run.payment_date = '2026-02-05'
        self.assertNotIn('irregular_payment_calendar',{i['code'] for i in line._get_attention_items()})
        with self.assertRaises(UserError): line.action_mark_reviewed()

    def test_final_weekly_pay_has_no_future_contribution_relief(self):
        _, line, _ = self.make_pay(2000,'weekly','2026-12-21','2026-12-27')
        self.profile(opening_ytd_year=2026,opening_ytd_date='2026-12-20',opening_period_count=50,
                     opening_taxable_earnings=100000,opening_employee_nis=5470,opening_paye=1984)
        self.assertAlmostEqual(line.paye_amount,39.61,places=2)
        self.assertAlmostEqual(line.employee_nis_amount,109.4,places=2)
        self.assertAlmostEqual(line.net_pay,1842.74,places=2)

    def test_complete_2027_monthly_year(self):
        # 52 contributions x 144.60 = 7519.20. Annual tax:
        # (114000 - 90000 - 7519.20 * .7) * .25 = 4684.14.
        self._complete_regular_calendar('monthly', 12, 9500, 7519.20, 4684.14, year=2027)

    def test_complete_2027_semi_monthly_year(self):
        self._complete_regular_calendar('semi_monthly', 24, 4750, 7519.20, 4684.14, year=2027)

    def test_complete_2027_weekly_year_with_mixed_year_contributions(self):
        # Jan 3 payment includes the Dec 28, 2026 contribution at 109.40;
        # 51 later contributions at 129.60. PAYE is all in payment year 2027.
        self._complete_regular_calendar('weekly', 52, 2000, 6719.00, 2324.18,
                                        year=2027, first_start=date(2026,12,28))

    def test_complete_2027_fortnightly_year_with_mixed_rates(self):
        self._complete_regular_calendar('fortnightly', 26, 4000, 6719.00, 2324.18,
                                        year=2027, first_start=date(2026,12,28))

    def test_2027_new_starter_does_not_invent_previous_week(self):
        self._complete_regular_calendar('weekly', 51, 2000, 6609.60, 1843.32,
                                        year=2027, first_start=date(2027,1,4))

    def test_2027_pensioner_policy_is_separate_from_regular_employment(self):
        _, line, _ = self.make_pay(start='2027-01-01', end='2027-01-31')
        self.assertNotIn('unsupported_statutory_year', {i['code'] for i in line._get_attention_items()})
        self.assertAlmostEqual(line.paye_amount, 390.35, places=2)
        profile = self.profile(retirement_pension_recipient=True)
        self.assertIn('pensioner_2027_policy', {i['code'] for i in line._get_attention_items()})
        with self.assertRaises(UserError):
            line.action_mark_reviewed()
        profile.write({'retirement_pension_recipient': False, 'pension_only_income': True})
        self.assertIn('pensioner_2027_policy', {i['code'] for i in line._get_attention_items()})

    def test_cross_year_payment_resets_ytd_and_expired_td1(self):
        # Prior-year migration balances and relief must not leak into January.
        self.profile(opening_ytd_year=2026, opening_ytd_date='2026-12-20',
            opening_taxable_earnings=100000, opening_employee_nis=5000, opening_paye=5000,
            td1_approved=True, td1_effective_date='2026-01-01', td1_expiry_date='2026-12-31',
            approved_other_deductions_annual=10000)
        run, line, _ = self.make_pay(2000, 'weekly', '2026-12-28', '2027-01-03')
        self.assertEqual(run.payroll_year, 2027)
        self.assertEqual(line._get_ytd_values()['taxable'], 0)
        self.assertEqual(line._get_ytd_values()['paye'], 0)
        self.assertAlmostEqual(line.employee_nis_amount, 109.40, places=2)
        self.assertAlmostEqual(line.paye_amount, 44.70, places=2)
        self.assertIn('td1_not_current', {i['code'] for i in line._get_attention_items()})
        self.assertNotIn('cross_year_payroll', {i['code'] for i in line._get_attention_items()})

    def test_advance_partial_and_long_arrears_do_not_use_regular_calendar(self):
        run, line, _ = self.make_pay(2000, 'weekly', '2026-12-28', '2027-01-03')
        for payment in ['2026-12-31', '2027-01-10', '2027-02-01']:
            run.payment_date = payment
            self.assertIn('irregular_payment_calendar', {i['code'] for i in line._get_attention_items()})
            with self.assertRaises(UserError):
                line.action_mark_reviewed()
        run.payment_date = '2027-01-08'
        self.assertNotIn('irregular_payment_calendar', {i['code'] for i in line._get_attention_items()})
        self.assertNotIn('cross_year_payroll', {i['code'] for i in line._get_attention_items()})
        self.assertAlmostEqual(line.employee_nis_amount, 109.40, places=2)
        # An incomplete week that happens to include Monday is still partial.
        _, short, _ = self.make_pay(2000, 'weekly', '2026-01-05', '2026-01-09')
        self.assertIn('irregular_payment_calendar', {i['code'] for i in short._get_attention_items()})

    def test_future_nis_age_transition_cannot_silently_understate_paye(self):
        self.employee.birthday = '1962-07-15'
        _, line, _ = self.make_pay(start='2027-01-01', end='2027-01-31')
        codes = {i['code'] for i in line._get_attention_items()}
        self.assertNotIn('statutory_age_transition', codes)
        self.assertIn('nis_forecast_age_transition', codes)
        with self.assertRaises(UserError):
            line.action_mark_reviewed()
        self.employee.birthday = '2011-07-15'
        self.assertIn('nis_forecast_age_transition', {i['code'] for i in line._get_attention_items()})
        self.employee.birthday = '1980-07-15'
        self.assertNotIn('nis_forecast_age_transition', {i['code'] for i in line._get_attention_items()})
