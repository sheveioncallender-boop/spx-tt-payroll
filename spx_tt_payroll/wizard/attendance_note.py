from odoo import _, fields, models
from odoo.exceptions import ValidationError


class PayrollAttendanceNoteWizard(models.TransientModel):
    _name = "spx.tt.payroll.attendance.note.wizard"
    _description = "Add a Short-Hours Attendance Note"

    run_employee_id = fields.Many2one(
        "spx.tt.payroll.run.employee", required=True, readonly=True, ondelete="cascade",
    )
    employee_id = fields.Many2one(related="run_employee_id.employee_id", string="Employee")
    missing_hours = fields.Float(related="run_employee_id.missing_hours", string="Missing Hours")
    note = fields.Text(string="Attendance Note", required=True)

    def action_save_note(self):
        self.ensure_one()
        note = (self.note or "").strip()
        if not note:
            raise ValidationError(_("Enter a reason for the missing hours."))
        line = self.run_employee_id
        line._check_can_add_attendance_note()
        line.write({"attendance_review_note": note})
        return {"type": "ir.actions.act_window_close"}
