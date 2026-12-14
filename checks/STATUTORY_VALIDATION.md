# Statutory validation — v19.0.1.9.2

This release expands regression coverage. Passing tests demonstrate the listed
scenarios; they do not certify every employment arrangement or future tax year.
Reports remain a separate phase.

## Primary sources checked 14 December 2026

- NIBTT 2026 contribution schedule: https://www.nibtt.net/Contribution_Rates/NISContributions20260105.pdf
- NIBTT 2027 contribution schedule: https://www.nibtt.net/Contribution_Rates/NISContributions20270104.pdf
- NIBTT contribution dates and replacement tables: https://www.nibtt.net/Contribution_Rates/rates.html
- NIBTT contribution weeks: https://www.nibtt.net/Registration_09/emp_contribution_2.html
- NIBTT bonuses, intermittent employment and tax relief: https://www.nibtt.net/Registration_09/emp_payments.html
- IRD PAYE obligations: https://www.ird.gov.tt/PAYE
- IRD employer calculation outline: https://www.ird.gov.tt/corporations
- IRD TD1 (2023 form): https://www.ird.gov.tt/Media/Default/IRDForms/F-TD1--2023.pdf
- IRD Health Surcharge: https://www.ird.gov.tt/health-surcharge

Secondary comparison requested by the project owner:
https://ttpaysheet.com/trinidad-paye-nis-calculator. This is a first-pay example,
not an oracle for every year-to-date, bonus or special-employment scenario.

## v1.9.2 contribution-date corrections

- NIS is calculated for each contribution Monday inside the earnings period,
  using the table effective for that Monday. A late payment no longer selects
  a newer table or suppresses the original period's deductions.
- Added all 16 official 2027 classes, including employer and Class Z rates.
  January 2027 monthly earnings 9,500: employee NIS 578.40, employer 1,156.80.
  March 2027 (five Mondays): employee 723.00, employer 1,446.00.
- Mixed 2026/2027 contribution periods use both dated rates. These remain draft
  only: accurate NIS does not remove the separate cross-year/PAYE blockers.
- PAYE projection receives the total of dated future recurring NIS contributions;
  the current contribution class is not reused after a rate change.
- Missing tables never produce a misleading partial NIS total. A short period
  with no Monday now requires partial-week allocation review instead of an
  invented contribution. This is not an inference that no NIS is legally due.
- PAYE calculation notes use the same Odoo currency rounding as the deduction.
  Live testing found a half-cent display discrepancy (390.34 versus the correct
  390.35 deduction); the stored deduction was already correct.
- Contributions outside the validated 2026/2027 horizon are blocked. The horizon
  is a software validation boundary, not an assertion that 2027 rates expire.
- Additions show their calculation method and only the inputs it uses. Manual
  bonuses have an Amount field; rate, quantity and percentage inputs appear
  only where relevant. The one-off flag is visible by default. Existing stored
  amounts, native HR flows and approved history are unchanged by the upgrade.

New regression coverage: 128 independent 2027 class boundary lookups across
four frequencies, all classes through actual four/five-Monday deductions,
all Class Z amounts, delayed payments, mixed-rate periods, unavailable weeks,
partial-week blocking and the validation horizon. Pure date/projection tests
also cover explicit zero future relief and the year boundary. A 2027 draft
PAYE arithmetic fixture is not statutory approval of 2027 tax rules.

## Earlier v1.9.1 corrections

1. PAYE projection now includes actual current NIS plus projected recurring NIS.
   A one-off bonus no longer projects its higher contribution class through all
   future months. Monthly 9,500 plus January bonus 5,000: annual insurable relief
   uses 6,534 employee NIS, and projected PAYE is 508.88 (previously 475.63).
2. A weekly/fortnightly starter with no history projects from the current period,
   consistently with the monthly method, rather than inventing earlier earnings.
   Remaining fortnightly payments are whole payments, not fractional payments.
3. A current TD1 can explicitly allocate a zero personal allowance to this
   employment. Existing positive overrides retain their meaning. TD1 relief
   now requires dates within the current income year; undated or multi-year
   confirmations cannot apply relief indefinitely.
4. Date of birth is visible in the existing Odoo employee payroll workspace.
   Missing/invalid birth dates, age-transition periods, positive earnings below
   Class I, cross-tax-year runs and off-cycle allocation appear in Review Items.
   These are approval blockers, not a claim that special allocation is implemented.

Non-resident profiles no longer automatically receive resident-only NIS/pension
relief, other deductions or tax credits. Their draft calculation is blocked
from approval pending validated International Tax Unit treatment. Source:
https://www.ird.gov.tt/international-tax

## Regression coverage

- All 16 NIS classes: minimum/maximum earnings, employee/employer/Class Z amounts,
  weekly, fortnightly, semi-monthly and monthly equivalent bases (128 lookups).
- All classes through actual generated deduction lines in four- and five-Monday
  months (32 payroll scenarios).
- Health Surcharge low/high boundaries, zero pay, all regular frequencies.
- Ages 15, 16, 59, 60, 64 and 65 outside transition periods; pension-recipient
  Class Z; explicit independent statutory exemptions.
- TD1 current/expired/unconfirmed declarations, inclusive effective dates,
  combined pension/NIS cap, other deductions, credits, non-resident default,
  allocated zero and positive personal allowance.
- PAYE-excluded additions still contribute to gross/NIS/Health Surcharge unless
  their separate NIS setting excludes them.
- One-off bonus in January and December; a complete monthly year reconciles to
  independent annual tax (119,000 earnings, 6,534 NIS, 6,106.55 PAYE).
- Opening YTD only applies in its selected year; later-pay calculations;
  annual allowance and upper tax-band boundaries; no automatic tax refunds.
- Existing native attendance/leave, controlled hours, audit, approval-lock,
  company-security, payslip and v1.8.5 paid-history upgrade tests remain enabled.

## Release limits / remaining statutory work

The following are not fully validated and must not be presented as complete:

- Off-cycle and adjustment payroll allocation against contributions/tax already
  collected in the regular period (approval already blocked in earlier builds).
- 2027 tax-year policy remains outstanding. The NIS replacement table is now
  implemented and tested separately; all non-2026 payment years still block
  approval, even where NIS is exempt. Do not treat a budget announcement as
  enacted PAYE policy.
- Contribution allocation at age changes during a pay period; those runs block.
- Cross-year pay periods/payment dates and real weekly/fortnightly pay calendars
  with lagged payments, odd remaining weeks or 53-week years. Calendar arithmetic
  tests alone do not validate statutory allocation; cross-year runs block.
- NIB benefit-credit periods (sickness, maternity, injury), unpaid apprentices,
  reinstatement arrears and partial commencement/termination weeks. Native leave
  approval is not proof of NIB benefit receipt. These scenarios need dedicated
  support and authoritative examples before live use.
- Positive pay below Class I requires insurability verification, rather than an
  automatic inference of exemption. It is now an attention blocker.
- Multiple-source TD1/TD1A allocations require the actual BIR certificate. A field
  and arithmetic test do not establish the employee's entitlement.
- One-off PAYE withholding timing is the existing YTD-projection policy requested
  for calculator consistency. Confirm exceptional-payment treatment against the
  applicable PAYE regulations/IRD examples before claiming full statutory sign-off.
- Opening balances still require a clean migration cutover: do not enter the
  same earnings as both opening balances and historical completed Odoo payrolls.

No native Odoo Attendance, Time Off, Employee or Accounting flow is replaced.
Accounting remains optional. Approved/paid values remain frozen.
