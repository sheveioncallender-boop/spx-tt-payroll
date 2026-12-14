"""Independent PAYE fixtures for first and later pays; no Odoo dependency."""
import importlib.util
from pathlib import Path
from datetime import date
import unittest
spec=importlib.util.spec_from_file_location("math_rules",Path(__file__).resolve().parents[1]/"spx_tt_payroll/models/calculation_math.py")
math_rules=importlib.util.module_from_spec(spec);spec.loader.exec_module(math_rules)

class ProjectionTests(unittest.TestCase):
    def test_monthly_arrears_calendar_and_forecast_end(self):
        self.assertTrue(math_rules.regular_month_calendar('MONTHLY',date(2026,1,1),date(2026,1,31),date(2026,2,5)))
        self.assertFalse(math_rules.regular_month_calendar('MONTHLY',date(2026,1,2),date(2026,1,31),date(2026,2,5)))
        self.assertFalse(math_rules.regular_month_calendar('MONTHLY',date(2026,1,1),date(2026,1,31),date(2026,3,1)))
        self.assertEqual(math_rules.projected_contribution_end('MONTHLY',date(2026,1,1),date(2026,1,31),date(2026,2,5)),date(2026,11,30))
        self.assertEqual(math_rules.projected_contribution_end('MONTHLY',date(2026,12,1),date(2026,12,31),date(2027,1,5)),date(2027,11,30))

    def test_half_month_arrears_and_leap_calendar(self):
        self.assertTrue(math_rules.regular_month_calendar('SEMI_MONTHLY',date(2026,1,16),date(2026,1,31),date(2026,2,5)))
        self.assertEqual(math_rules.projected_contribution_end('SEMI_MONTHLY',date(2026,1,16),date(2026,1,31),date(2026,2,5)),date(2026,12,15))
        self.assertEqual(math_rules.advance_period_end('MONTHLY',date(2028,1,31),1),date(2028,2,29))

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
        self.assertAlmostEqual(result["amount"],657.4833333333,places=7)

    def test_december_settles_remaining_projected_tax(self):
        result=self.calculate(start=date(2026,12,1),end=date(2026,12,31),previous_taxable=104500,
                              previous_nis=5856,previous_paye=4482.28,previous_periods=11)
        self.assertAlmostEqual(result["amount"],407.52,places=7)

    def test_overpaid_tax_does_not_create_an_unapproved_refund(self):
        self.assertEqual(self.calculate(previous_paye=10000,previous_periods=1)["amount"],0)

    def test_weekly_first_pay_uses_51_remaining_sunday_paydays(self):
        result=self.calculate(taxable=2000,weekly_nis=109.4,frequency="WEEKLY",
                              start=date(2026,1,5),end=date(2026,1,11))
        self.assertAlmostEqual(result["amount"],39.6785294117647,places=7)

    def test_weekly_with_history(self):
        result=self.calculate(taxable=2000,weekly_nis=109.4,frequency="WEEKLY",
                              start=date(2026,1,12),end=date(2026,1,18),previous_periods=1,
                              previous_taxable=2000,previous_nis=109.4,previous_paye=39.68)
        self.assertEqual(result["annual_gross"],102000)
        self.assertAlmostEqual(result["amount"],39.6785,places=7)

    def test_semimonthly_projection(self):
        result=self.calculate(taxable=4750,frequency="SEMI_MONTHLY",end=date(2026,1,15))
        self.assertEqual(result["periods"],24)
        self.assertAlmostEqual(result["amount"],203.7416666667,places=7)

    def test_fortnightly_projection(self):
        result=self.calculate(taxable=4000,weekly_nis=109.4,frequency="FORTNIGHTLY",
                              start=date(2026,1,5), end=date(2026,1,18))
        self.assertEqual(result["periods"],25)
        self.assertAlmostEqual(result["amount"],61.71,places=7)

    def test_53_monday_year(self):
        self.assertEqual(math_rules.mondays_between(date(2029,1,1),date(2029,12,31)),53)


class StatutoryProjectionValidation(unittest.TestCase):
    calculate = ProjectionTests.calculate
    def test_bonus_current_nis_not_repeated_in_future_months(self):
        result = self.calculate(taxable=14500, one_off=5000, weekly_nis=122,
                                current_nis=678, current_weeks=4, regular_current_nis=488)
        self.assertEqual(result['annual_gross'], 119000)
        self.assertEqual(result['annual_nis'], 6534)
        self.assertAlmostEqual(result['amount'], 1624.2333333333, places=7)

    def test_new_weekly_starter_only_projects_remaining_year(self):
        result = self.calculate(taxable=2000, frequency='WEEKLY', weekly_nis=109.4,
                                start=date(2026,7,6), end=date(2026,7,12))
        self.assertEqual(result['periods'], 25)
        self.assertEqual(result['annual_gross'], 50000)
        self.assertEqual(result['amount'], 0)

    def test_fortnight_projection_never_has_half_a_payment(self):
        result = self.calculate(taxable=4000, frequency='FORTNIGHTLY', weekly_nis=109.4,
                                start=date(2026,12,14), end=date(2026,12,27), previous_periods=24)
        self.assertEqual(result['periods'], 1)

    def test_personal_allowance_and_upper_band_boundaries(self):
        for gross, annual_tax in [(90000,0), (90000.12,.03), (1090000,250000), (1090010,250003)]:
            with self.subTest(gross=gross):
                result = self.calculate(taxable=gross, weekly_nis=0, start=date(2026,12,1), end=date(2026,12,31))
                self.assertAlmostEqual(result['amount'], annual_tax, places=7)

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
                                    current_nis=current_nis, current_weeks=weeks, regular_current_nis=122*weeks,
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


class PaymentCalendarTests(unittest.TestCase):
    def test_final_weekly_pay_settles_actual_year_without_january_payment(self):
        result = math_rules.projected_paye(taxable=2000, one_off=0, weekly_nis=109.4,
            frequency='WEEKLY', start=date(2026,12,21), end=date(2026,12,27),
            previous_taxable=100000, previous_nis=5470, previous_paye=1984)
        self.assertEqual(result['periods'], 1)
        self.assertEqual(result['annual_gross'], 102000)
        self.assertAlmostEqual(result['annual_nis'], 5579.4)
        self.assertAlmostEqual(result['amount'], 39.605)

    def test_lagged_weekly_pay_forecasts_only_periods_paid_this_year(self):
        final_day = math_rules.projected_contribution_end('WEEKLY',
            date(2026,12,14), date(2026,12,20), date(2026,12,24))
        self.assertEqual(final_day, date(2026,12,27))
        periods, weeks = math_rules.projection_periods('WEEKLY', date(2026,12,14),
            date(2026,12,24), period_end=date(2026,12,20))
        self.assertEqual((periods, weeks), (2,2))

    def test_payment_weekday_can_give_52_or_53_paydays(self):
        self.assertEqual(math_rules.projection_periods('WEEKLY', date(2026,1,1), date(2026,1,1))[0],53)
        self.assertEqual(math_rules.projection_periods('WEEKLY', date(2026,1,5), date(2026,1,5))[0],52)
        self.assertEqual(math_rules.projection_periods('WEEKLY', date(2026,1,5), date(2026,1,11))[0],51)

    def test_complete_regular_calendars_reconcile_to_actual_annual_tax(self):
        from calendar import monthrange
        from datetime import timedelta
        from decimal import Decimal, ROUND_HALF_UP
        # Independently enumerate actual paydays; never use the implementation's
        # remaining-period helper to manufacture expected annual liabilities.
        calendars = {}
        for frequency, days, gross, rate in [('WEEKLY',7,2000,109.4), ('FORTNIGHTLY',14,4000,109.4)]:
            rows=[]; start=date(2026,1,5)
            while True:
                end=start+timedelta(days=days-1)
                if end.year != 2026: break
                rows.append((start,end,gross,rate))
                start=end+timedelta(days=1)
            calendars[frequency]=rows
        calendars['SEMI_MONTHLY']=[
            (date(2026,m,a),date(2026,m,b),4750,122)
            for m in range(1,13) for a,b in [(1,15),(16,monthrange(2026,m)[1])]]
        for frequency, rows in calendars.items():
            taxable=nis=paye=0
            for index,(start,end,gross,rate) in enumerate(rows):
                current_nis=sum(rate for d in range((end-start).days+1)
                    if (start+timedelta(days=d)).weekday()==0)
                result=math_rules.projected_paye(taxable=gross,one_off=0,weekly_nis=rate,
                    current_nis=current_nis,current_weeks=round(current_nis/rate),
                    frequency=frequency,start=start,end=end,
                    previous_taxable=taxable,previous_nis=nis,previous_paye=paye,previous_periods=index)
                taxable+=gross; nis+=current_nis
                paye+=float(Decimal(str(result['amount'])).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
            liability=max(0,taxable-90000-.7*nis)*.25
            expected=float(Decimal(str(liability)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
            with self.subTest(frequency=frequency):
                self.assertAlmostEqual(paye,expected,places=2)
                self.assertEqual(result['periods'],1)

    def test_opening_balances_have_a_strict_same_year_cutoff(self):
        from types import SimpleNamespace
        profile=SimpleNamespace(opening_ytd_year=2026,opening_ytd_date=date(2026,5,31),opening_paye=100)
        self.assertTrue(math_rules.opening_applies(profile,date(2026,6,1)))
        for day in [date(2026,5,31),date(2026,1,31),date(2027,6,1)]:
            self.assertFalse(math_rules.opening_applies(profile,day))
        profile.opening_ytd_date=None
        self.assertFalse(math_rules.opening_applies(profile,date(2026,6,1)))


if __name__ == "__main__":
    unittest.main()


class ExceptionalWithholdingTests(unittest.TestCase):
    calculate = ProjectionTests.calculate

    def test_current_bonus_tax_not_deferred(self):
        result = self.calculate(taxable=14500, one_off=5000, current_nis=678,
                                regular_current_nis=488, future_nis=5856)
        self.assertEqual(result['exceptional_tax'],1216.75)
        self.assertAlmostEqual(result['amount'],1624.2333333333,places=7)
        following = self.calculate(start=date(2026,2,1), end=date(2026,2,28),
            previous_taxable=14500,previous_nis=678,previous_paye=1624.23,previous_periods=1)
        self.assertAlmostEqual(following['amount'],407.4836363636,places=7)

    def test_bonus_crosses_upper_tax_band(self):
        # No NIS: recurring 1,090,000 less 90,000 allowance = 1m at 25%.
        result = self.calculate(taxable=1090000/12+10000,one_off=10000,weekly_nis=0)
        self.assertAlmostEqual(result['exceptional_tax'],3000,places=2)
        self.assertAlmostEqual(result['amount'],250000/12+3000,places=2)

    def test_bonus_uses_remaining_allowance(self):
        result=self.calculate(taxable=12000,one_off=5000,weekly_nis=0)
        self.assertEqual(result['amount'],0)
        result=self.calculate(taxable=17000,one_off=10000,weekly_nis=0)
        self.assertEqual(result['amount'],1000)

    def test_credits_apply_to_both_liabilities_once(self):
        result=self.calculate(taxable=14500,one_off=5000,current_nis=678,
            regular_current_nis=488,future_nis=5856,credits=5500)
        self.assertEqual(result['amount'],606.55)
        self.assertEqual(result['exceptional_tax'],606.55)

    def test_previous_overpayment_caps_bonus_deduction(self):
        result=self.calculate(taxable=14500,one_off=5000,current_nis=678,
            regular_current_nis=488,future_nis=5856,previous_paye=6000)
        self.assertEqual(result['amount'],106.55)
        self.assertEqual(result['exceptional_tax'],106.55)
        self.assertEqual(self.calculate(taxable=14500,one_off=5000,previous_paye=9000)['amount'],0)

    def test_nis_class_jump_cannot_create_negative_bonus_tax(self):
        result=self.calculate(taxable=9500.01,one_off=.01,current_nis=600,
            regular_current_nis=488,future_nis=5856)
        self.assertEqual(result['exceptional_tax'],0)
        self.assertGreaterEqual(result['amount'],0)


class TestPaymentYearBoundaries(unittest.TestCase):
    def test_regular_week_calendar_boundaries(self):
        for frequency, end, last, invalid in [
            ('WEEKLY', date(2027,1,3), date(2027,1,9), date(2027,1,10)),
            ('FORTNIGHTLY', date(2027,1,10), date(2027,1,23), date(2027,1,24)),
        ]:
            start=date(2026,12,28)
            for pay in (end,last):
                self.assertTrue(math_rules.regular_week_calendar(frequency,start,end,pay))
            for pay in (date(2026,12,27),invalid):
                self.assertFalse(math_rules.regular_week_calendar(frequency,start,end,pay))
        self.assertFalse(math_rules.regular_week_calendar('MONTHLY',date(2026,12,1),date(2026,12,31),date(2027,1,1)))
        self.assertFalse(math_rules.regular_week_calendar('WEEKLY',None,None,None))
        self.assertFalse(math_rules.regular_week_calendar('WEEKLY',date(2026,12,28),date(2027,1,1),date(2027,1,1)))

    def test_cross_year_forecast_counts_paydays_not_contribution_years(self):
        # The first payment contains a 2026 NIS contribution; all 52 pays
        # belong to 2027. The last regular earnings period ends Dec 26.
        self.assertEqual(math_rules.projection_periods('WEEKLY',date(2026,12,28),date(2027,1,3),period_end=date(2027,1,3)),(52,52))
        self.assertEqual(math_rules.projected_contribution_end('WEEKLY',date(2026,12,28),date(2027,1,3),date(2027,1,3)),date(2027,12,26))
        result=math_rules.projected_paye(taxable=2000,one_off=0,weekly_nis=0,
            current_nis=109.4,future_nis=6609.6,frequency='WEEKLY',
            start=date(2026,12,28),end=date(2027,1,3),period_end=date(2027,1,3))
        self.assertEqual(result['annual_gross'],104000)
        self.assertEqual(result['annual_nis'],6719)
        self.assertAlmostEqual(result['amount'],2324.175/52)
