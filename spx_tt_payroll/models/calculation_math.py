"""Payroll arithmetic independent of the Odoo ORM.

Amounts are not rounded until they are written in the payroll currency.
Projection uses the current recurring taxable pay and recorded YTD history.
Manual one-off earnings are counted once, not projected into future pays.
"""
from datetime import date, timedelta
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP


def regular_week_calendar(frequency, start, end, payment):
    """A complete 7/14-day earnings cycle paid before the next cycle closes.

    This bounds the recurring forecast; it is not a rule for arrears or partial
    employment. NIS stays with earnings weeks and PAYE with the payment year.
    """
    days = {"WEEKLY": 7, "FORTNIGHTLY": 14}.get(frequency)
    return bool(days and start and end and payment
                and (end - start).days == days - 1
                and 0 <= (payment - end).days < days)


def advance_period_end(frequency, end, periods):
    """Advance a complete monthly/half-monthly earnings slot."""
    if frequency == 'MONTHLY':
        ordinal = end.year * 12 + end.month - 1 + periods
        year, month = divmod(ordinal, 12)
        return date(year, month + 1, monthrange(year, month + 1)[1])
    ordinal = (end.year * 12 + end.month - 1) * 2 + (end.day > 15) + periods
    month_ordinal, half = divmod(ordinal, 2)
    year, month = divmod(month_ordinal, 12)
    return date(year, month + 1, 15 if half == 0 else monthrange(year, month + 1)[1])


def regular_month_calendar(frequency, start, end, payment):
    if not start or not end or not payment or frequency not in ('MONTHLY', 'SEMI_MONTHLY'):
        return False
    if (start.year, start.month) != (end.year, end.month):
        return False
    expected_start = 1 if frequency == 'MONTHLY' or end.day <= 15 else 16
    expected_end = 15 if frequency == 'SEMI_MONTHLY' and expected_start == 1 else monthrange(end.year, end.month)[1]
    return (start.day == expected_start and end.day == expected_end
            and start <= payment <= advance_period_end(frequency, end, 1))


def monday_dates(start, end):
    """Contribution Mondays in the earnings period, inclusive."""
    if not start or not end or end < start:
        return []
    first = start + timedelta(days=(7 - start.weekday()) % 7)
    return [first + timedelta(weeks=index) for index in range(max(0, (end - first).days // 7 + 1))]


def mondays_between(start, end):
    if end < start:
        return 0
    first = start + timedelta(days=(7 - start.weekday()) % 7)
    return max(0, (end - first).days // 7 + 1)


def projection_periods(frequency, start, end, has_history=False, period_end=None):
    """Remaining payments, including this one, and their contribution Mondays.

    ``end`` is the payment date. Weekly/fortnightly payments recur every 7/14
    days; NIS weeks belong to the earnings periods paid on those dates.
    """
    year_end = date(end.year, 12, 31)
    if frequency == "MONTHLY":
        return 13 - end.month, mondays_between(start, year_end)
    if frequency == "SEMI_MONTHLY":
        return (12 - end.month) * 2 + (2 if end.day <= 15 else 1), mondays_between(start, year_end)
    interval = 14 if frequency == "FORTNIGHTLY" else 7
    periods = (year_end - end).days // interval + 1
    last_period_end = (period_end or end) + timedelta(days=interval * (periods - 1))
    return periods, mondays_between(start, last_period_end)


def projected_contribution_end(frequency, period_start, period_end, payment_date):
    """Last earnings-period date whose regular payment falls in the tax year."""
    if frequency in ("WEEKLY", "FORTNIGHTLY"):
        periods, _ = projection_periods(frequency, period_start, payment_date, period_end=period_end)
        return period_end + timedelta(days=(14 if frequency == "FORTNIGHTLY" else 7) * (periods - 1))
    if frequency in ('MONTHLY', 'SEMI_MONTHLY') and regular_month_calendar(frequency, period_start, period_end, payment_date):
        periods, _ = projection_periods(frequency, period_start, payment_date, period_end=period_end)
        return advance_period_end(frequency, period_end, periods - 1)
    return date(payment_date.year, 12, 31)


OPENING_AMOUNT_FIELDS = (
    "opening_period_count", "opening_taxable_earnings", "opening_paye",
    "opening_employee_nis", "opening_health_surcharge", "opening_income",
    "opening_additions", "opening_gross", "opening_other_deductions",
    "opening_loans", "opening_net",
)


def has_opening_balances(profile):
    return bool(profile and any(getattr(profile, field, 0) for field in OPENING_AMOUNT_FIELDS))


def opening_applies(profile, payment_date):
    cutoff = profile.opening_ytd_date if profile else None
    return bool(has_opening_balances(profile) and cutoff and payment_date and cutoff.year == profile.opening_ytd_year
                == payment_date.year and cutoff < payment_date)


def annual_paye_liability(gross, nis, personal_allowance=90000, pension=0,
                         other_deductions=0, credits=0, allow_resident_reliefs=True):
    gross, nis, personal_allowance, pension, other_deductions, credits = (
        Decimal(str(value)) for value in (gross, nis, personal_allowance, pension, other_deductions, credits)
    )
    if not allow_resident_reliefs:
        pension = other_deductions = credits = Decimal(0)
    relief = min(Decimal(60000), max(0, pension) + max(0, nis) * Decimal(".7")) if allow_resident_reliefs else Decimal(0)
    chargeable = max(0, gross - personal_allowance - relief - other_deductions)
    tax = min(chargeable, 1000000) * Decimal(".25") + max(0, chargeable - 1000000) * Decimal(".30")
    return max(0, tax - credits), relief, chargeable


def projected_paye(*, taxable, one_off, weekly_nis, frequency, start, end,
                   previous_taxable=0.0, previous_nis=0.0, previous_paye=0.0,
                   previous_periods=0, current_nis=None, current_weeks=None, future_nis=None, period_end=None,
                   regular_current_nis=None,
                   personal_allowance=90000.0,
                   pension=0.0, other_deductions=0.0, credits=0.0,
                   allow_resident_reliefs=True):
    def money(value):
        # ORM sums are binary floats. Normalize monetary inputs before annual
        # reconciliation so accumulated 0.01/0.005 errors cannot lose a cent.
        return Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)

    taxable, one_off, weekly_nis = map(money, (taxable, one_off, weekly_nis))
    previous_taxable, previous_nis, previous_paye = map(money, (previous_taxable, previous_nis, previous_paye))
    personal_allowance, pension, other_deductions, credits = map(money, (personal_allowance, pension, other_deductions, credits))
    periods, weeks = projection_periods(frequency, start, end, bool(previous_periods), period_end)
    periods = max(1, periods)
    annual_gross = previous_taxable + taxable + (taxable - one_off) * (periods - 1)
    if future_nis is not None and current_nis is not None:
        annual_nis = previous_nis + max(0, money(current_nis)) + max(0, money(future_nis))
    elif current_nis is None:
        annual_nis = previous_nis + max(0, weekly_nis) * weeks
    else:
        future_weeks = max(0, weeks - (current_weeks or 0))
        annual_nis = previous_nis + max(0, money(current_nis)) + max(0, weekly_nis) * future_weeks
    if not allow_resident_reliefs:
        pension = other_deductions = credits = Decimal(0)
    def liability(gross, nis):
        return annual_paye_liability(gross, nis, personal_allowance, pension,
                                     other_deductions, credits, allow_resident_reliefs)

    tax, relief, chargeable = liability(annual_gross, annual_nis)
    # Employment Regulations 5: withhold the extra liability from an
    # exceptional payment now. Only ordinary pay is spread over future pays.
    # Remove its *current* NIS increment when comparing the two liabilities;
    # future contribution relief already excludes one-off earnings.
    regular_annual_nis = annual_nis
    if regular_current_nis is not None and current_nis is not None:
        regular_annual_nis = max(0, annual_nis - money(current_nis) + money(regular_current_nis))
    regular_tax, _, _ = liability(annual_gross - one_off, regular_annual_nis)
    exceptional_tax = max(0, tax - regular_tax) if one_off > 0 else Decimal(0)
    remaining_tax = max(0, tax - previous_paye)
    regular_amount = max(0, (tax - exceptional_tax - previous_paye) / periods)
    amount = min(remaining_tax, regular_amount + exceptional_tax)
    return dict(amount=float(amount), annual_gross=float(annual_gross), annual_nis=float(annual_nis),
                relief=float(relief), chargeable=float(chargeable), periods=periods,
                exceptional_tax=float(min(remaining_tax, exceptional_tax)))


def td1_is_current(profile, payment_date):
    # TD1 declarations/approved allocations are for a specific income year.
    # An undated checkbox must not carry relief into every future payroll year.
    return bool(profile and profile.td1_approved and payment_date
                and profile.td1_effective_date and profile.td1_expiry_date
                and profile.td1_effective_date.year == payment_date.year
                and profile.td1_expiry_date.year == payment_date.year
                and profile.td1_effective_date <= payment_date <= profile.td1_expiry_date)
