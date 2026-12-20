from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    profiles = env["spx.tt.employee.statutory.profile"].search([("opening_ytd_year", ">", 0)])
    lines = env["spx.tt.payroll.run.employee"].search([
        ("employee_id", "in", profiles.employee_id.ids),
        ("run_id.state", "in", ["draft", "attendance_review", "calculated", "under_review"]),
    ])
    # Reevaluate stored readiness with the new checks without recalculating payroll.
    for field in ("display_status", "issue_count", "issue_summary"):
        env.add_to_compute(lines._fields[field], lines)
    env.flush_all()
