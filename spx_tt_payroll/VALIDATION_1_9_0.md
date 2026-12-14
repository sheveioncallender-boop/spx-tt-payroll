# TT Payroll v1.9.0 — clearer payroll navigation

Continue to deploy branch main and upgrade the existing app. Do not uninstall.

- Keep one dashboard payroll selector; remove duplicate selection and open-run buttons.
- The selected run action reads Review Hours, Review Payroll or View Payroll according to its existing stage. No workflow transitions are changed.
- Keep selected-payroll issues separate from company-wide employee setup information.
- Label adjustment history counts accurately and use neutral wording for employees awaiting checks.
- Compare the latest six non-cancelled runs only within the selected pay frequency, payroll group and department. Draft totals are explicitly provisional.
- Include all unresolved critical attention codes in the dashboard count, including unavailable statutory tables.
- Explain why refreshed attendance requires confirmation and employee review again.
- Correct the Odoo 19 toolbar's negative margins within the dashboard only.

This release preserves v1.8.9 payslip currency/time fixes, 2026 calculations, locking and native Employees, Attendances and Time Off integration. Phase 6 expansion and 2027 NIS rate-table implementation remain separate work.
