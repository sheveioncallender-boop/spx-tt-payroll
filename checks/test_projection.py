"""Independent PAYE fixtures for first and later pays; no Odoo dependency."""
import importlib.util
from pathlib import Path
from datetime import date
import unittest
spec=importlib.util.spec_from_file_location("math_rules",Path(__file__).resolve().parents[1]/"spx_tt_payroll/models/calculation_math.py")
math_rules=importlib.util.module_from_spec(spec);spec.loader.exec_module(math_rules)

class ProjectionTests(unittest.TestCase):
    def calculate(self, **changes):
        values=dict(taxable=9500,one_off=0,weekly_nis=122,frequency="MONTHLY",start=date(2026,1,1),end=date(2026,1,31))
        values.update(changes)
        return math_rules.projected_paye(**values)

    def test_first_month_matches_calculator(self):
        self.assertAlmostEqual(self.calculate()["amount"],407.4833333333,places=7)

    def test_february_accounts_for_prior_tax_and_nis(self):
        result=self.calculate(start=date(2026,2,1),end=date(2026,2,28),previous_taxable=9500,
                              previous_nis=488,previous_paye=407.48,previous_periods=1)
        self.assertAlmostEqual(result["annual_gross"],114000)
        self.assertAlmostEqual(result["annual_nis"],6344)
        self.assertAlmostEqual(result["amount"],407.4836363636,places=7)

    def test_five_monday_june_with_history(self):
        result=self.calculate(start=date(2026,6,1),end=date(2026,6,30),previous_taxable=47500,
                              previous_nis=2562,previous_paye=2037.4,previous_periods=5)
        self.assertAlmostEqual(result["amount"],407.4857142857,places=7)

    def test_late_first_month_does_not_invent_previous_pay(self):
        self.assertEqual(self.calculate(start=date(2026,5,1),end=date(2026,5,31))["amount"],0)

    def test_one_off_bonus_not_repeated_twelve_times(self):
        result=self.calculate(taxable=10500,one_off=1000)
        self.assertEqual(result["annual_gross"],115000)
        self.assertAlmostEqual(result["amount"],428.3166666667,places=7)

    def test_december_settles_remaining_projected_tax(self):
        result=self.calculate(start=date(2026,12,1),end=date(2026,12,31),previous_taxable=104500,
                              previous_nis=5856,previous_paye=4482.28,previous_periods=11)
        self.assertAlmostEqual(result["amount"],407.52,places=7)

    def test_overpaid_tax_does_not_create_an_unapproved_refund(self):
        self.assertEqual(self.calculate(previous_paye=10000,previous_periods=1)["amount"],0)

    def test_weekly_first_pay_matches_calculator(self):
        result=self.calculate(taxable=2000,weekly_nis=109.4,frequency="WEEKLY",
                              start=date(2026,1,5),end=date(2026,1,11))
        self.assertAlmostEqual(result["amount"],48.1626923077,places=7)

    def test_weekly_with_history(self):
        result=self.calculate(taxable=2000,weekly_nis=109.4,frequency="WEEKLY",
                              start=date(2026,1,12),end=date(2026,1,18),previous_periods=1,
                              previous_taxable=2000,previous_nis=109.4,previous_paye=48.16)
        self.assertEqual(result["annual_gross"],104000)
        self.assertAlmostEqual(result["amount"],48.1627450980,places=7)

    def test_semimonthly_projection(self):
        result=self.calculate(taxable=4750,frequency="SEMI_MONTHLY",end=date(2026,1,15))
        self.assertEqual(result["periods"],24)
        self.assertAlmostEqual(result["amount"],203.7416666667,places=7)

    def test_fortnightly_projection(self):
        result=self.calculate(taxable=4000,weekly_nis=109.4,frequency="FORTNIGHTLY")
        self.assertEqual(result["periods"],26)
        self.assertAlmostEqual(result["amount"],96.3253846154,places=7)

    def test_53_monday_year(self):
        self.assertEqual(math_rules.mondays_between(date(2029,1,1),date(2029,12,31)),53)


class StatutoryProjectionValidation(unittest.TestCase):
    calculate = ProjectionTests.calculate
    def test_bonus_current_nis_not_repeated_in_future_months(self):
        result = self.calculate(taxable=14500, one_off=5000, weekly_nis=122,
                                current_nis=678, current_weeks=4)
        self.assertEqual(result['annual_gross'], 119000)
        self.assertEqual(result['annual_nis'], 6534)
        self.assertAlmostEqual(result['amount'], 508.8791666667, places=7)

    def test_new_weekly_starter_only_projects_remaining_year(self):
        result = self.calculate(taxable=2000, frequency='WEEKLY', weekly_nis=109.4,
                                start=date(2026,7,6), end=date(2026,7,12))
        self.assertEqual(result['periods'], 26)
        self.assertEqual(result['annual_gross'], 52000)
        self.assertEqual(result['amount'], 0)

    def test_fortnight_projection_never_has_half_a_payment(self):
        result = self.calculate(taxable=4000, frequency='FORTNIGHTLY', weekly_nis=109.4,
                                start=date(2026,12,14), end=date(2026,12,27), previous_periods=24)
        self.assertEqual(result['periods'], 2)

    def test_personal_allowance_and_upper_band_boundaries(self):
        for gross, annual_tax in [(90000,0), (90000.12,.03), (1090000,250000), (1090010,250003)]:
            with self.subTest(gross=gross):
                result = self.calculate(taxable=gross/12, weekly_nis=0)
                self.assertAlmostEqual(result['amount']*12, annual_tax, places=7)

    def test_pension_and_nis_share_one_cap(self):
        for pension, relief in [(0,4440.8),(55000,59440.8),(60000,60000),(100000,60000)]:
            with self.subTest(pension=pension):
                self.assertAlmostEqual(self.calculate(pension=pension)['relief'], relief, places=7)

    def test_credit_never_becomes_unauthorised_cash_refund(self):
        self.assertEqual(self.calculate(credits=100000)['amount'], 0)

    def test_complete_year_with_bonus_reconciles_to_independent_annual_tax(self):
        from calendar import monthrange
        from decimal import Decimal, ROUND_HALF_UP
        taxable = nis = paye = 0
        for month in range(1,13):
            start, end = date(2026,month,1), date(2026,month,monthrange(2026,month)[1])
            weeks = math_rules.mondays_between(start,end)
            bonus = 5000 if month == 1 else 0
            current_nis = (169.5 if bonus else 122)*weeks
            result = self.calculate(taxable=9500+bonus, one_off=bonus, weekly_nis=122,
                                    current_nis=current_nis, current_weeks=weeks,
                                    start=start,end=end,previous_taxable=taxable,
                                    previous_nis=nis,previous_paye=paye,previous_periods=month-1)
            paye += float(Decimal(str(result['amount'])).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
            taxable += 9500+bonus
            nis += current_nis
        self.assertEqual(taxable,119000)
        self.assertEqual(nis,6534)
        self.assertAlmostEqual(paye,6106.55,places=2)

    def test_december_uses_actual_nis_and_prior_tax(self):
        result = self.calculate(taxable=14500,one_off=5000,weekly_nis=122,current_nis=678,current_weeks=4,
                                start=date(2026,12,1),end=date(2026,12,31),previous_taxable=104500,
                                previous_nis=5856,previous_paye=4482.28,previous_periods=11)
        self.assertAlmostEqual(result['amount'],1624.27,places=2)

class DatedContributionTests(unittest.TestCase):
    def test_contribution_mondays_cross_rate_boundary(self):
        self.assertEqual(math_rules.monday_dates(date(2026,12,28), date(2027,1,10)),
                         [date(2026,12,28), date(2027,1,4)])

    def test_no_monday_is_not_invented(self):
        self.assertEqual(math_rules.monday_dates(date(2026,1,6), date(2026,1,9)), [])
        self.assertEqual(math_rules.monday_dates(date(2026,1,9), date(2026,1,6)), [])
        self.assertEqual(math_rules.monday_dates(None, None), [])

    def test_explicit_future_relief_does_not_repeat_old_weekly_rate(self):
        result = math_rules.projected_paye(taxable=9500, one_off=0, weekly_nis=122,
            current_nis=578.4, future_nis=6940.8, frequency='MONTHLY',
            start=date(2027,1,1), end=date(2027,1,31))
        self.assertAlmostEqual(result['annual_nis'], 7519.2, places=2)
        self.assertAlmostEqual(result['amount'], 390.345, places=3)

    def test_zero_future_relief_is_explicit(self):
        result = math_rules.projected_paye(taxable=9500, one_off=0, weekly_nis=122,
            current_nis=488, future_nis=0, frequency='MONTHLY',
            start=date(2026,12,1), end=date(2026,12,31), previous_nis=5856)
        self.assertEqual(result['annual_nis'], 6344)


if __name__ == "__main__":
    unittest.main()
