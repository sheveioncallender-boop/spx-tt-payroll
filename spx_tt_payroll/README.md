# Trinidad & Tobago Payroll for Odoo 19

**Created and developed by Spxcorp Limited**  
Website: https://www.spxcorp.net

Trinidad & Tobago Payroll provides a complete, easy-to-use attendance-first payroll workspace for companies operating in Trinidad and Tobago. It integrates directly with Odoo Employees, Attendances, Work Schedules, and Time Off; calculates PAYE, Employee NIS, Employer NIS, and Health Surcharge; processes recurring earnings and deductions; and generates modern employee payslips and a live payroll dashboard.

## Install, set up, back up and remove payroll

Release **19.0.1.10.0** adds a guided setup and a removable payroll workspace. Deploy all three add-on folders together. In Apps, activate **Trinidad & Tobago Payroll**. Open **TT Payroll** as Administrator. The guide walks through the company registrations, pay calendar, employees and opening balances, Accounting and final review. It saves progress per company. A company with existing runs can reopen it from **Configuration → Payroll Setup**.

Open **Configuration → Backup and Restore** as a Settings administrator with access to all companies. Choose **Back Up Payroll**, enter a password of 12 or more characters, choose **Create Backup File**, then download the dated `.ttpay` file. Store the password separately. Each file contains a complete payroll snapshot across the database's companies, including payslip snapshots, payroll setup and opening balances, statutory reports and supporting documents, payroll chatter, and Accounting links. Native Odoo employee records, attendance, bank transactions and accounting books remain in their own apps.

After erasing and reinstalling the matching release in the original Odoo database, choose **Restore Payroll**, upload the file, enter its password, and select **Check Backup**. Check the companies, timestamp and record counts, then choose **Restore Payroll**. Existing matching history is recognized on a repeat import. Recovery stops when the target already has different payroll history or payroll journal activity or bank matches have changed since that file was saved. A migration retaining the original Odoo database and its identity can use the same file. On a different or blank Odoo installation, the file password alone opens a read-only recovery copy with a payroll register CSV and the saved records in JSON. Live operation requires the original shared employees and books. This format supports snapshots up to 64 MiB before compression and the standard payroll sequences. Keep copies for each restore point you want to retain.

**Uninstall and Keep Data** removes the workspace and retains the underlying **TT Payroll Records** module, including existing journal links. Reinstall the workspace in Apps to resume. **Uninstall and Erase Payroll Data** applies database-wide. It requires typing **ERASE PAYROLL** and confirming. It removes payroll-owned records and fields, including payroll attachments. Shared employees, native Accounting entries, reconciliations and external backups have their own lifecycles. After erasure, a fresh install starts setup again.

## Earlier releases

Version **19.0.1.9.16** adds **Attendance-to-Pay Reconciliation** under **TT Payroll → Reporting**.
Filter by pay date or payroll run to trace saved clocked hours, leave, holidays and adjustments
to regular and overtime pay. The preview, Letter PDF and Excel export show calculation
differences and outstanding attendance reviews. Off-cycle earnings retain their reference
to the regular run. The report uses the hours saved on each calculation.

Version **19.0.1.9.15** adds Payroll Comparison. In **TT Payroll → Reporting**, select
**Payroll Comparison** and enter an earlier and a current pay-date range. The preview, PDF
and Excel workbook compare saved payroll totals, explain employee net changes through
earnings and deductions, and list held or excluded calculations. Both periods use the
same filters. Approved and Paid is the default.
It preserves native Odoo attendance, leave and payroll calculation workflows. Install branch: **main**.
See [statutory validation and supported scenarios](../checks/STATUTORY_VALIDATION.md).

Regular resident employment payroll for 2026 and 2027 has automated regression
coverage under the published rules checked on 14 December 2026. The ordinary
90,000 personal allowance continues; the proposed pensioner change is not applied.
Complete 7/14-day weekly/fortnightly cycles crossing from 2026 into a 2027 payment
use payment-year PAYE and contribution-week NIS. Pay must fall on/after period end
and before the next period closes. Other cross-year cases, irregular periods,
non-residents, 2027 pensioner profiles and age-transition allocation remain blocked.
An upcoming age 16/65 transition also blocks an unvalidated annual NIS forecast.
This is not unrestricted statutory certification; recheck future enacted changes
before processing a new statutory year.

## Additional payments

From an approved or paid regular payroll, select **Additional Payment**. Enter
the reason and only the additional earnings. Confirm Additional Payment, review,
and approve through the existing workflow. The original hours and pay stay locked.
Contributions use combined period earnings less amounts already charged; PAYE
uses the additional annual liability. This supports positive supplementary pay
in the regular payment period. Later-period payments must link to that period;
refunds, reinstatement/backdated contributions and cross-year corrections remain
unsupported. Exclude employees not receiving an additional payment.

## Automatic statutory calculations

- PAYE using annualized/cumulative year-to-date earnings
- Resident personal allowance default of TT$90,000
- 25% tax up to TT$1,000,000 chargeable income and 30% above
- Employee TD1 deductions, pension/annuity relief, tax credits, and opening YTD values
- Employee and employer NIS using contribution-dated NIBTT classes effective 5 January 2026 and 4 January 2027
- Class Z employer-only NIS for employees under 16, aged 65+, or marked as receiving a retirement pension
- Health Surcharge at TT$8.25 or TT$4.80 per applicable payroll week, with age and pension-only exemptions

## Normal workflow

1. Create a payroll run.
2. Eligible Odoo employees and their attendance are loaded automatically.
3. Salary or Regular Hours is calculated from final payable hours.
4. Recurring additions and deductions are loaded from the employee profile.
5. PAYE, NIS, Employer NIS, and Health Surcharge are calculated automatically.
6. Review the Taxes and Employer Contributions tabs before approval.

Use **Employees > Statutory > PAYE / TD1 Settings** only for approved employee-specific deductions, tax credits, pension status, or opening year-to-date balances. For opening amounts, enter **Balances Through**; undated or overlapping migration balances prevent approval.

### Accounting

When both Accounting and TT Payroll are installed, the companion addon **TT Payroll Accounting** connects them. On an existing database, update the Apps list and install the companion. In **Accounting → Configuration → Payroll Accounting**, select the company, miscellaneous payroll journal, wage expense account and a reconcilable payable for employees. Map PAYE, Health Surcharge and both NIS contributions to the approved accounts and payees. Map the expense side of employer contributions too. Map loan and advance recoveries to the reconcilable employee receivable. Choose the outstanding payments account on the bank journal’s outbound payment method.

Approval prepares one balanced draft accrual dated at period end. Finance posts it using the run’s **Journal Entries** button. **Register Wage Payment** opens Odoo’s payment wizard for employee wages. Match the bank outflow in Accounting, then use **Mark Paid** on the run. For partial payments, the remaining wages stay open. Cash settlement follows the cash journal. Use **Accounting → Liabilities and Recoveries** on the run to review or select individual payees, or **Register Remittance** for the remaining payables. Posting feeds the general ledger, profit and loss, balance sheet and partner balances through the selected accounts.

When a frozen run uses another currency, the entry retains the original currency amounts and uses the company’s Odoo exchange rate on the period end date. Missing historical rates block posting. Any conversion rounding difference uses the company’s currency gain or loss account. Historical paid runs are never automatically posted. For an earlier approved, unpaid run, Finance should verify whether it was already booked before using **Prepare Journal Entry**. Correct a posted accrual through **Reverse Entry**. After undoing existing payment matches and posting a full reversal, Finance can prepare a replacement for an approved unpaid run. Actual transfers and statutory submissions follow the company’s bank and filing processes.


## v1.4.3 PAYE earning treatment

- Salary, overtime, bonuses, and recurring allowances are included in PAYE taxable earnings by default.
- Use **Exclude from PAYE** only for an approved exception.
- Excluding an earning from PAYE does not remove it from Gross Pay, NIS treatment, Health Surcharge, or the payslip.


## Phase 4 - Controlled Payable Hours Adjustments

Payroll officers must use **Adjust Payable Hours** for manual attendance corrections.
Each adjustment requires hours to add/remove and a reason, recalculates wages and
statutory deductions immediately, posts a payroll chatter note, and saves immutable
before-and-after audit history. Direct editing of approved adjustment hours is blocked.

## v1.5.1 - Guided attention items

- Calculation Status now includes a **Review Items** action when issues remain.
- A guided window lists each unresolved issue in plain language.
- Each issue links directly to the appropriate resolution: employee profile,
  statutory details, Odoo Attendances, payable-hours adjustment, attendance
  confirmation, or payroll recalculation.
- Approved manual hours no longer leave the original no-attendance warning open;
  only the final attendance confirmation remains when the adjustment fully
  resolves expected hours.

## Phase 5A — Odoo Time Off integration (v1.6.0)

- Depends on Odoo Time Off (`hr_holidays`) and uses its employee requests, leave types, approval states, and paid/unpaid setting.
- Approved paid Time Off adds scheduled leave hours to payroll payable hours.
- Approved unpaid Time Off reduces payable hours and salary without requiring a duplicate payroll leave entry.
- Pending Time Off is displayed but never paid until it is approved in Odoo.
- A permanent payroll snapshot preserves the Time Off records used for each payroll calculation.
- Attendance that overlaps approved Time Off is flagged and prevented from being paid twice.
- Payroll officers can open the employee's original Odoo Time Off records directly from the calculation.


## Phase 7 — Premium Payslip (v1.7.0)

- US Letter portrait payslip based on the established Trinidad payroll structure.
- Preserves Wages, Bank Transfers, Additions, Taxes, Deductions, Loans, and Current/YTD Summary.
- Salaried employees do not expose internal hourly proration on the payslip.
- Draft previews display a watermark; approved and paid payrolls print without it.
- Individual payslips can be previewed or printed from the employee calculation.
- All payable employee payslips can be printed together from the payroll run.
- Optional opening YTD payslip balances support mid-year migration.

## Version 1.8.0 - Payroll Dashboard

- Adds a modern live dashboard as the payroll application landing page.
- Current Payroll, Attention, Employees, Attendance & Time Off, Statutory Deductions, Payroll Cost, Payments, Payslips, Reports, and Recent Runs cards.
- Every card opens the related filtered Odoo records.
- Responsive three-column desktop, two-column tablet, and one-column mobile layout.


## v1.9.6 — special statutory treatment

Complete monthly/half-monthly payroll paid within the following pay period now
uses a dated contribution forecast. Special NIS coverage is recorded with dates
and a supporting reference in the existing employee statutory settings.

For exceptions needing an external determination, a Payroll Manager can select
**Record Statutory Determination** from Review Items or the employee calculation.
Attach the supporting BIR/NIB direction or checked adviser calculation and enter
all four final deductions/contributions for this payment. Evidence is retained;
changed inputs require a new determination. Native attendance confirmation and
approved-history protections still apply. This route is **not** automatic
statutory certification. See `checks/STATUTORY_VALIDATION.md` for remaining scope.

Age changes use dated contribution weeks, including future PAYE relief. Monday
birthdays are automatic; midweek changes use the manager's recorded NIB/BIR week
confirmation. Referenced current BIR/TD1 allocations support pensioner employment;
referenced ITU confirmation supports standard non-resident employment PAYE.

Documented refunds and contribution corrections can link to the original paid
calculation in the same payment year. Refunds cannot exceed the original charge
less earlier approved refunds. Original paid payslips remain unchanged. Prior-year
amendments are not automatically processed.

## v1.9.8 — statutory reconciliation

Reporting now includes **PAYE & Health Surcharge Reconciliation** and **Annual
Statutory Reconciliation**, with matching previews, PDF and six-sheet Excel
exports. Select the report in the existing Reporting workspace. Selecting a
statutory report defaults to Paid Only; Approved Only provides an unpaid preview.
Paid and approved-unpaid rows stay separate when both are selected. Annual
reconciliation requires 1 January–31 December of one calendar year.

Reports read saved payments and deductions, retain signed corrections and their
references, and group by payment month and employee. They never calculate payroll
or change native attendance, leave, employee records or approved history. Future
approvals freeze BIR/NIS identifiers alongside existing payslip identity; older
payrolls flag unsaved identifiers instead of substituting today's HR values.
Opening balances are shown separately, company-wide, including opening-only
employees; they are not silently added to selected payroll totals. Filtered scope,
PAYE exclusions, identity changes and reconciliation differences are highlighted.

**These are reconciliation reports, not statutory filing exports.** NIS amounts
are payment-date totals, not NI184 contribution-week allocations. TD4 still needs
verified earnings/benefit classifications, employment/HS weeks and reconciled
opening balances. Paid payroll does not establish remittance to IRD/NIB. No forms
are filed and no remittance is initiated by this module.

Official references checked 14 December 2026:

- [IRD PAYE](https://www.ird.gov.tt/PAYE)
- [IRD annual return and approved TD4 template](https://www.ird.gov.tt/PAYE/AnnualReturn)
- [IRD TD4 supplementary file specification](https://www.ird.gov.tt/PAYE/AnnualReturn/Guide/file/supplemental)
- [NIB NI184](https://www.nibtt.net/NI_Forms/NI184.pdf)

The IRD file guide currently states cents in its field table and whole dollars
in its general numeric instructions. Resolve that inconsistency with IRD before
shipping a filing CSV. Do not convert a reconciliation workbook into a purported
filing CSV without the remaining validations.

## v1.9.7 — payroll register and summary

Open **TT Payroll → Reporting**, or **Reports** on a payroll run. Choose pay dates (not earnings-period dates), payroll status and optional employee, department, pay frequency, payroll group or payroll runs. Select the payroll currency explicitly; currencies are never silently combined or converted. Approved and paid payrolls are the default. Drafts require an explicit selection and carry a warning. Cancelled payrolls never enter report totals.

- View the register or summary in Odoo; print a Letter-landscape PDF; export a real Excel workbook.
- Excel includes Register, Payroll Summary, Department Summary, and Held and Excluded sheets.
- All saved items contribute, even when hidden on an employee payslip. Employer contributions remain separate from employee deductions. Payroll cost is gross plus employer contributions.
- Held/excluded calculations are listed separately without contributing amounts. Employee counts are distinct within each report/group; calculation counts show repeated payroll appearances.
- Approved identity snapshots preserve names and department labels. Reports use the department recorded on the calculation, not today's employee department. Historical records predating identity snapshots retain their existing fallback behavior.
- Additional payments and documented corrections retain their original-payroll references; refunds remain negative deductions.
- Reports read saved values and never calculate, refresh attendance, change approval or write historical payroll. Existing payroll permissions, company restrictions and transient-record ownership apply.
- Breakdown differences at currency precision are flagged; the report does not silently change payroll amounts to force reconciliation.

These are management reports. NI184, PAYE/Health Surcharge submissions, TD4 and annual statutory reporting are a later reporting stage. Current report filters do not add opening YTD balances or turn a date-range register into a tax-year return.

## v1.9.14 — Employee Earnings History

Open **TT Payroll → Reporting**, select **Employee Earnings History**, set the
pay-date range and choose **View Report**, **Print PDF**, or **Export Excel**.
Leave Employee blank for all employees, or select one (including archived staff).
Company, currency, department, payroll run, frequency and payroll-group filters
use the existing reporting permissions. Approved and Paid is the default; Paid
Only is available when only completed payments are wanted. Drafts are opt-in,
clearly marked; cancelled payroll is excluded and held/excluded rows are listed
outside totals.

The PDF contains employee and monthly summaries, then chronological employee
history with wages, additions, PAYE, employee NIS, Health Surcharge, other
deductions, loans, gross and net pay, and selected-range employee totals.
The Excel workbook has **Employee Summary**, **Earnings History**, **Monthly
Summary**, and **Held and Excluded** sheets, numeric amounts, real date cells,
filters and frozen headings. Detailed Excel history also includes saved hours,
employer contributions, payroll cost and supplementary/correction references.

Reports read saved payroll without recalculating or changing payment status.
Names and departments retain their saved payroll identity; grouping uses employee
records so name changes or identical names do not combine different people.
Employee numbers are local to the report. Totals cover the selected pay dates,
not lifetime or opening YTD balances, and currencies are never mixed or converted.

### Additions and Deductions Breakdown

In **TT Payroll → Reporting**, choose a pay-date range and select **Additions and
Deductions Breakdown**. The report groups saved payroll items by type and
description and shows the underlying employee, payroll run, source, payslip
visibility and amount. Wages appear in the gross-pay reconciliation. Statutory
deductions, loans and other employee deductions reconcile to saved deductions.
Held and excluded calculations appear separately. View Report, Print PDF and
Export Excel use the same filters.
