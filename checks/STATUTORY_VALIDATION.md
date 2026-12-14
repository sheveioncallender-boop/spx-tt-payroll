# Statutory validation — 2026 rules, v19.0.1.9.1

This release expands regression coverage. Passing tests demonstrate the listed
scenarios; they do not certify every employment arrangement or future tax year.
Reports remain a separate phase.

## Primary sources checked 14 December 2026

- NIBTT 2026 contribution schedule: https://www.nibtt.net/Contribution_Rates/NISContributions20260105.pdf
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

## Corrections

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
- NIS 2027 replacement table and tax-year policy. Dates from 4 January 2027 remain
  blocked for automatic NIS; 2026 rates must not be reused indefinitely. All
  other income years also block approval, even where NIS is exempt.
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
