# Statutory validation — v19.0.1.9.6

This release expands regression coverage. Passing tests demonstrate the listed
scenarios; they do not certify every employment arrangement or future tax year.
Reports remain a separate phase.

## v1.9.6 supported treatments and documented exceptions

This section supersedes historical blanket restrictions below. It does **not**
claim all statutory situations are automatically calculated or certified.

- Complete monthly and semi-monthly earnings periods can be paid within the
  current or following regular pay period. PAYE forecasts follow remaining
  payment slots; projected NIS ends at the last earnings period paid in that
  income year. December 2026 earnings paid in January 2027 are supported.
  Longer arrears and irregular periods still require a determination.
- A manager can record dated, referenced NIS coverage: insurable low earnings
  at Class I, confirmed non-insurable low earnings, unpaid apprentices (employer
  $1 per contribution week), or full NIB benefit-credit weeks (no employee or
  employer NIS for those credited weeks). Reference and complete Monday–Sunday
  coverage are required. Normal contributions resume outside the dates. Low-pay
  non-insurability does not exempt earnings above the normal threshold.
- Benefit credit is a payroll statutory fact, not a duplicate leave request.
  Native Odoo Time Off remains authoritative for leave approval and payable hours.
  Its approval alone does not prove receipt of a NIB benefit.
- **Record Statutory Determination** is a manager-only, evidence-backed route for
  the unresolved age-transition, pensioner, non-resident, partial-week,
  unsupported-date and irregular-calendar calculations. The manager records all
  four final statutory amounts, supporting document, reference and calculation
  basis. This is externally checked input, not an automatic legal determination.
- The determination is bound to the employee, period, earnings, hours, statutory
  profile and YTD values. Changed inputs invalidate it and restore the review
  block. Supporting evidence, previous determinations and audit records cannot
  be edited or deleted. Restoring automatic calculation retains the evidence.
- Attendance confirmation, missing identity/banking data, negative net pay,
  overlapping/later completed payments, review and approved-history locks cannot
  be bypassed by a statutory determination. No tax refund or historical amendment
  is inferred from an ordinary calculation.

Age-transition calculations now use dated contribution weeks for current amounts
and future NIS relief. Monday birthdays are unambiguous and automatic. A midweek
birthday needs a manager-recorded NIB/BIR effective-week confirmation and reference;
the configured week must be the birthday week or the following week. Changes to the
employee's native birthday invalidate incompatible confirmations. NIS and Health
Surcharge confirmations are separate because they have different age thresholds.

For 2027 pensioner employment, a current referenced BIR/TD1 certificate explicitly
allocating the personal allowance enables normal automatic PAYE. No proposed
102,000 allowance is inferred. Non-residents can use standard employment PAYE
without resident relief only after a current referenced ITU confirmation is
recorded. Other instructions can use a documented per-payment determination.

The prior official NIS schedule effective September 5, 2016 is also loaded, so
contribution weeks in late December 2025 paid in January 2026 use the prior rates.
Native employment start/end dates flag partial employment periods for an evidenced
contribution allocation without replacing Odoo contracts, Attendance or Time Off.

Documented same-year statutory refunds and contribution corrections link to an
original paid employee calculation, retained unchanged. Negative amounts require
that link; each refund is limited to the original statutory amount less earlier
approved refunds linked to it. Company, employee, currency, year and payment-date
checks apply. Zero-gross supplementary refunds are permitted only with a current
documented correction and non-negative net pay. No bank transaction is initiated.

Automatic midweek birthday allocation without authority confirmation, new
pensioner policy without confirmed entitlement, and prior-year amendments remain
outside the automatically validated scope. Backdated contribution corrections
use documented amounts and retain the original-period link; statutory reporting
must use that link when the reporting phase is implemented. Employer certificates,
ITU decisions and NIB benefit records cannot be fabricated by the software.

Primary references for the added coverage:
- Prior NIS schedule: https://www.nibtt.net/Contribution_Rates/cont_Sept05_2016.htm
- Non-resident confirmation: https://www.ird.gov.tt/international-tax
- Registration / low-earnings eligibility, including the registration-date caveat:
  https://www.nibtt.net/Registration_09/registration%282%29.html
- NIB benefit-credit weeks and contribution periods:
  https://www.nibtt.net/Registration_09/emp_contribution_2.html
- Unpaid-apprentice contribution:
  https://www.nibtt.net/Contribution_Rates/rates.html
- PAYE payment-year reporting:
  https://www.ird.gov.tt/PAYE/AnnualReturn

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

## v1.9.5 ordinary 2027 employment and year-end cycles

This section supersedes the historical blanket 2027 and cross-year blockers below.
Official IRD pages checked on 14 December 2026 continue to specify 90,000 personal
allowance, 25%/30% bands and the 60,000 combined pension/NIS relief cap. The Budget
2027 pensioner proposal is not applied to ordinary employment and no enacted
pensioner eligibility rule is inferred from the budget guide. Profiles marked as
receiving NIS retirement pension or pension-only income remain blocked for 2027
pending that separate validation. Ordinary 2027 employee payroll is enabled using
the published continuing rules; future enacted changes still require review.

Complete weekly/fortnightly 7/14-day cycles crossing 2026 to a 2027 payment are
supported. Payment must be on/after period end and before the next cycle closes.
IRD annual returns follow income paid in the calendar year; NIBTT contributions
follow weeks in the earnings period. December contribution weeks therefore keep
their 2026 rate even when PAYE/YTD belongs to 2027. Prior-year TD1 and opening
balances do not carry into the new payment year. Partial cycles, advance pay,
longer arrears, monthly/semi-monthly arrears and supplementary year-end corrections
remain outside this extension. Relevant review/approval guards remain in place.

Independent full-year fixtures:
- Monthly 9,500 / semi-monthly 4,750: gross 114,000, employee NIS 7,519.20,
  annual PAYE 4,684.14 in 2027.
- Weekly 2,000, paid January 3 through December 26: gross 104,000,
  NIS 6,719.00 (one 2026 week plus 51 at 2027 rates), annual PAYE 2,324.18.
- Fortnightly 4,000, paid January 10 through December 26: same annual totals.
- New weekly starter paid January 10: 51 payments, gross 102,000,
  NIS 6,609.60, PAYE 1,843.32.

Review also identified that a future 16th/65th birthday could make the forecast
reuse the current NIS age band for the rest of the year. Such a forecast now
blocks approval instead of silently reducing or increasing PAYE using unvalidated
relief. This is a detected boundary, not completed age-transition support.

Sources in addition to the list above:
- Payment-year reporting: https://www.ird.gov.tt/PAYE/AnnualReturn
- Continuing allowance/relief: https://www.ird.gov.tt/individual/deductions-and-required-supporting-documents
- Budget proposal (not enactment): https://www.ttparliament.org/wp-content/uploads/2026/11/Guide-To-The-Budget-2027.pdf

## v1.9.4 exceptional and supplementary payments

Employment Regulations 2 and 5 are implemented as a comparison of annual tax
liability with and without the exceptional payment. The additional liability is
withheld now; ordinary tax continues across the remaining regular pays. Current
NIS relief is also compared with/without the taxable bonus. Credits are applied
once to each liability; previous overpayment cannot generate an automatic refund.
This is the implementation interpretation of the published regulations, not a
claim of an individual IRD determination or an externally certified payslip.

January salary 9,500 plus taxable bonus 5,000: ordinary annual tax 4,889.80;
with-bonus annual tax 6,106.55; incremental tax 1,216.75. January PAYE 1,624.23,
employee NIS 678, Health Surcharge 33, net 12,164.77. February PAYE 407.48;
full-year PAYE reconciles to 6,106.55. Native approved overtime is also counted once and its extra tax withheld now;
the Odoo overtime approval flow is unchanged. This supersedes the earlier draft spreading
policy and the v1.9.3 blanket bonus blocker below.

A supplementary run links to an approved/paid regular payroll from the same
company and contribution/payment period. It never imports clockings, regular
wages or recurring items. NIS/Health Surcharge assess combined earnings less
charges already saved on the regular run and prior supplements. Additional PAYE
compares annual liability before/after this payment; future pay uses the regular
run's recurring earnings. Approval allows only these linked overlaps and still
rejects unrelated/later completed payrolls and stale reviewed calculations.

For a separate 5,000 bonus after the 9,500 January regular payment: additional
employee NIS 190, employer NIS 380, Health Surcharge 0, PAYE 1,216.75, net 3,593.25.
A further 1,000 adds PAYE 250 and no additional contributions at the top class.
Existing approved/paid records and payslip snapshots remain immutable.

NIBTT specifies that retroactive increases/bonuses change the class for the
week/fortnight/month of payment. Reinstatement of reduced pay has separate
backdated contribution treatment and is not implemented by this positive-payment
flow. Neither negative refunds nor unsupported periods gain approval support.

## v1.9.3 payment calendars and migration balances

- Weekly/fortnightly annual forecasts now count actual future paydays at 7/14-day
  intervals from the current payment date. Contribution relief stops at the last
  earnings period paid in that tax year. A contribution Monday is not a payday.
- For a new starter paid 2,000 on Sunday 11 January 2026, there are 51 Sunday
  payments through 27 December, not 52. First PAYE is 39.68 and net 1,842.67;
  annual earnings 102,000, employee NIS 5,579.40, annual PAYE 2,023.61. The generic
  calculator's 48.16 assumes 52 payments. Approved historical pays are unchanged.
- Fortnightly 4,000 paid 18 January through 20 December has 25 payments, earnings
  100,000, NIS 5,470 and PAYE 1,542.75. Semi-monthly 4,750 has 24 payments and
  reconciles to the same 114,000 / 6,344 / 4,889.80 totals as monthly 9,500.
- Decimal monetary arithmetic prevents binary float accumulation losing a cent
  at year-end. Currency rounding remains at the deduction boundary.
- Opening balances now require **Balances Through**. They apply only after that
  date in the same year. Completed records within that range are not added again.
  Any overlap with completed TT Payroll records blocks approval for reconciliation;
  missing/mismatched cutoff dates and backdated payments also block. No historical
  cutoff is guessed during upgrade. Opening amounts remain preserved for review.
- Monthly/semi-monthly payments outside their usual calendar slot now block;
  the system does not pretend an unsupported lagged schedule is validated.
- Taxable one-off payments now explicitly block approval while their withholding
  timing remains unverified. The existing calculator-compatible draft projection
  is preserved. Regulation 5 requires a comparison including/excluding exceptional
  payments, but the retrieved sources do not supply a sufficient worked example
  to certify the calculator's spreading policy. An approval block is not support
  for this scenario and must not be represented as completed bonus validation.

Primary source for withholding obligations and exceptional payments:
https://www.ird.gov.tt/PAYE and Income Tax (Employment) Regulations 2, 5 and 21:
https://www.energy.gov.tt/wp-content/uploads/2021/07/Income-Tax-Act-75.01.pdf
The historical consolidation is used for regulation wording only, not current
allowances/rates. OAS also hosts the regulations:
https://www.oas.org/juridico/english/mesicic3_tto_income_tax.pdf

The annual payment-calendar correction follows the existing YTD forecast design;
it is not a claim that every irregular/seasonal employment case has an IRD ruling.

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

- Positive same-period supplementary payments are supported as described above.
  Negative refunds, later-period corrections without a completed payment-period
  payroll and reinstatement/backdated contribution adjustments remain unsupported.
- Ordinary 2027 employment is covered as described above. Pensioner eligibility
  under the proposed allowance change remains outstanding. Years beyond 2027
  still block approval, even where NIS is exempt. Future enacted changes require
  review; a budget announcement is not treated as enacted policy.
- Contribution allocation at age changes during a pay period; those runs block.
- Cross-year cases outside the complete 2026-to-2027 weekly/fortnightly cycles
  above remain blocked. Irregular calendars, special 53-payment arrangements,
  monthly arrears and supplementary year-end corrections need dedicated validation.
- NIB benefit-credit periods (sickness, maternity, injury), unpaid apprentices,
  reinstatement arrears and partial commencement/termination weeks. Native leave
  approval is not proof of NIB benefit receipt. These scenarios need dedicated
  support and authoritative examples before live use.
- Positive pay below Class I requires insurability verification, rather than an
  automatic inference of exemption. It is now an attention blocker.
- Multiple-source TD1/TD1A allocations require the actual BIR certificate. A field
  and arithmetic test do not establish the employee's entitlement.
- Bonus/overtime withholding now uses the regulation-based incremental liability
  method above. Independent statutory certification and reconciliation against
  actual employer BIR declarations are distinct from regression testing.
- Opening migration cutovers are now dated and overlap is blocked. Reconciliation
  of externally supplied balances remains the employer's responsibility.

No native Odoo Attendance, Time Off, Employee or Accounting flow is replaced.
Accounting remains optional. Approved/paid values remain frozen.
