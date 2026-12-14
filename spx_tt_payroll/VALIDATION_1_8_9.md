# TT Payroll v1.8.9 — payslip and refresh clarity

Odoo module version: **19.0.1.8.9**. Deployment branch: **main**.

This maintenance update preserves the 2026 calculation formulas and native Odoo
Employees, Attendances and Time Off workflows.

- Payslips identify the currency using the configured native currency symbol.
- The generated timestamp uses the company work schedule timezone, with Trinidad
  time as the fallback, and includes the timezone abbreviation.
- Refresh Employee Profile explains that taxes and contributions recalculate
  and that attendance and employee review must be confirmed again.
- The technical statutory-code column is hidden by default in employer contributions.
- Dashboard spacing applies to the inner Odoo sheet, avoiding outer margins that
  caused horizontal overflow in the Odoo 19 form renderer.
- Reset and Cancel actions are hidden for locked payrolls, matching the existing
  server protection. This does not add a reopening workflow.
- Payrolls dated from 4 January 2027 are flagged and cannot be reviewed or
  approved using the expired 2026 NIS table (unless NIS-exempt). The replacement
  rates are not implemented in this release. Source: NIBTT contribution rates,
  https://www.nibtt.net/Contribution_Rates/rates.html.

The report regression test checks the configured symbol and a UTC-midnight
boundary in America/Port_of_Spain. Existing calculation, native-record,
permissions, locking and upgrade-history tests remain in place.

Update the repository and upgrade the existing app; do not uninstall it.
Phase 6 expansion, the dashboard redesign and final statutory acceptance remain
separate work. The packaged NIS table covers payroll dates from 5 January 2026
through 3 January 2027. The replacement table requires validation before those
later payrolls can be approved.
