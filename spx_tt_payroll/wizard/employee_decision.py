from odoo import _, fields, models
from odoo.exceptions import UserError


class PayrollEmployeeDecision(models.TransientModel):
    _name = "spx.tt.payroll.employee.decision"
    _description = "Payroll Hold or Exclusion"

    line_id = fields.Many2one("spx.tt.payroll.run.employee", required=True, ondelete="cascade")
    employee_id = fields.Many2one(related="line_id.employee_id")
    decision = fields.Selection([("on_hold", "Place on Hold"), ("excluded", "Exclude from Run")], required=True)
    reason = fields.Text(required=True)

    def action_apply(self):
        self.ensure_one()
        self.check_access("read")
        if not (self.reason or "").strip():
            raise UserError(_("Enter a reason for this decision."))
        self.line_id.write({"review_state": self.decision, "hold_reason": self.reason.strip()})
        return {"type": "ir.actions.act_window_close"}
