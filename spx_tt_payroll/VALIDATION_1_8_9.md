# TT Payroll v1.8.9 — payslip and refresh clarity

Odoo module version: **19.0.1.8.9**. Deployment branch: **main**.

This maintenance update preserves the calculation formulas and native Odoo
Employees, Attendances and Time Off workflows.

- Payslips identify the currency using the configured native currency symbol.
- The generated timestamp uses the company work schedule timezone, with Trinidad
  time as the fallback, and includes the timezone abbreviation.
- Refresh Employee Profile explains that taxes and contributions recalculate
  and that attendance and employee review must be confirmed again.
- The technical statutory-code column is hidden by default in employer contributions.
- Reset and Cancel actions are hidden for locked payrolls, matching the existing
  server protection. This does not add a reopening workflow.

The report regression test checks the configured symbol and a UTC-midnight
boundary in America/Port_of_Spain. Existing calculation, native-record,
permissions, locking and upgrade-history tests remain in place.

Update the repository and upgrade the existing app; do not uninstall it.
Phase 6 expansion, the dashboard redesign and final statutory acceptance remain
separate work. The packaged NIS table is effective 5 January 2026; later statutory
changes require separate validation before processing those periods.
