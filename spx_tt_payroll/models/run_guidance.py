from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, RedirectWarning


class PayrollRun(models.Model):
    _inherit = "spx.tt.payroll.run"

    guided_run = fields.Boolean(copy=False, default=False)
    preview_employee_ids = fields.Many2many("hr.employee", compute="_compute_preview",
                                            string="Employees in this run")
    preview_employee_count = fields.Integer(compute="_compute_preview")
    existing_run_url = fields.Char(compute="_compute_preview")
    pending_attendance = fields.Integer(compute="_compute_pending")
    pending_reviews = fields.Integer(compute="_compute_pending")

    @api.depends("state", "employee_line_ids.attendance_confirmed", "employee_line_ids.review_state",
                 "company_id.tt_payroll_require_review")
    def _compute_pending(self):
        for run in self:
            payable = run.employee_line_ids.filtered(lambda l: l.review_state not in ("on_hold", "excluded"))
            run.pending_attendance = len(payable.filtered(lambda l: not l.attendance_confirmed))
            run.pending_reviews = len(payable.filtered(lambda l: l.review_state != "reviewed")) if run.company_id.tt_payroll_require_review else 0

    next_step = fields.Char(compute="_compute_next_step")
    next_owner = fields.Char(compute="_compute_next_step")

    can_take_next_step = fields.Boolean(compute="_compute_next_step")

    def _workflow_step(self):
        self.ensure_one()
        if self.state == "draft":
            if self.existing_run_url:
                return _("Open Existing Run"), "spx_tt_payroll.group_tt_payroll_officer"
            if self.is_off_cycle and self.employee_count:
                return _("Calculate Payroll"), "spx_tt_payroll.group_tt_payroll_officer"
            return _("Generate Payroll"), "spx_tt_payroll.group_tt_payroll_officer"
        if self.state == "attendance_review":
            if self.pending_attendance and not self.is_off_cycle:
                return _("Confirm Attendance"), "spx_tt_payroll.group_tt_payroll_officer"
            return _("Calculate Payroll"), "spx_tt_payroll.group_tt_payroll_officer"
        if self.state == "calculated":
            if self.pending_reviews:
                return _("Review Calculations"), "spx_tt_payroll.group_tt_payroll_reviewer"
            return _("Submit for Review"), "spx_tt_payroll.group_tt_payroll_officer"
        if self.state == "under_review":
            return _("Approve Payroll"), "spx_tt_payroll.group_tt_payroll_manager"
        if self.state == "approved":
            return _("Mark Paid"), "spx_tt_payroll.group_tt_payroll_manager"
        return (_("Payroll Complete") if self.state == "paid" else _("Cancelled")), False

    @api.depends("state", "pending_attendance", "pending_reviews", "existing_run_url", "employee_count", "is_off_cycle")
    @api.depends_context("uid", "lang")
    def _compute_next_step(self):
        owners = {
            "spx_tt_payroll.group_tt_payroll_officer": _("Payroll Clerk"),
            "spx_tt_payroll.group_tt_payroll_reviewer": _("Payroll Reviewer"),
            "spx_tt_payroll.group_tt_payroll_manager": _("Payroll Manager"),
            "account.group_account_user": _("Accountant"),
            "account.group_account_manager": _("Accounting Administrator"),
        }
        for run in self:
            step, group = run._workflow_step()
            run.next_step = step
            run.next_owner = owners.get(group, False)
            run.can_take_next_step = bool(group and self.env.user.has_group(group))

    def _scope(self):
        return [("company_id", "=", self.company_id.id),
                ("pay_frequency_id", "=", self.pay_frequency_id.id),
                ("state", "!=", "cancelled"), ("id", "!=", self._origin.id or 0)]

    def _scope_filters(self):
        return [("department_id", "=", self.department_id.id or False),
                ("payroll_group_id", "=", self.payroll_group_id.id or False)]

    def _existing_period(self, employees):
        self.ensure_one()
        if not self.date_start or not self.date_end or not self.pay_frequency_id or self.is_off_cycle:
            return self.browse()
        domain = self._scope() + [("date_start", "<=", self.date_end), ("date_end", ">=", self.date_start)]
        same = self.search(domain + self._scope_filters(), limit=1)
        if same or not employees:
            return same
        # A company-wide run and a departmental run can cover the same person.
        return self.search([("company_id", "=", self.company_id.id),
                            ("id", "!=", self._origin.id or 0), ("state", "!=", "cancelled"),
                            ("pay_frequency_id.code", "!=", "OFF_CYCLE"), ("date_start", "<=", self.date_end),
                            ("date_end", ">=", self.date_start),
                            ("employee_line_ids", "any", [("employee_id", "in", employees.ids),
                                                        ("review_state", "not in", ["on_hold", "excluded"])])], limit=1)

    @api.depends("state", "company_id", "pay_frequency_id", "department_id", "payroll_group_id",
                 "date_start", "date_end", "employee_line_ids")
    def _compute_preview(self):
        for run in self:
            employees = self.env["hr.employee"]
            existing = self.browse()
            if run.state == "draft" and run.company_id and run.pay_frequency_id and not run.is_off_cycle:
                employees = employees.search(run._eligible_employee_domain())
                existing = run._existing_period(employees | run.employee_line_ids.employee_id)
            run.preview_employee_count = len(employees)
            run.preview_employee_ids = employees
            run.existing_run_url = "/odoo/spx.tt.payroll.run/%s" % existing.id if existing else False

    @api.onchange("company_id", "pay_frequency_id", "department_id", "payroll_group_id")
    def _suggest_scope_period(self):
        if self.employee_line_ids or not self.pay_frequency_id or self.is_off_cycle or self._origin.id:
            return
        prior = self.search(self._scope() + self._scope_filters(), order="date_end desc, id desc", limit=1)
        today = fields.Date.context_today(self)
        code = self.pay_frequency_id.code
        if prior:
            start = prior.date_end + timedelta(days=1) if prior.state in ("approved", "paid") else prior.date_start
        elif code in ("WEEKLY", "FORTNIGHTLY"):
            anchor = self.company_id.tt_fortnight_start if code == "FORTNIGHTLY" else self.company_id.tt_week_start
            days = 14 if code == "FORTNIGHTLY" else 7
            start = today - timedelta(days=(today-anchor).days % days if anchor else today.weekday())
        elif code in ("MONTHLY", "SEMI_MONTHLY"):
            start = today.replace(day=16 if code == "SEMI_MONTHLY" and today.day > 15 else 1)
        else:
            return
        self.date_start = start
        self._onchange_period_from_frequency()

    def web_save(self, vals, specification, next_id=None):
        # New from a breadcrumb, a smart button or a deep link has no menu defaults.
        # Every interactive creation must use the same preview and duplicate checks.
        if not self:
            vals = dict(vals, guided_run=True)
        return super().web_save(vals, specification, next_id=next_id)

    def _guard_generation(self):
        self.ensure_one()
        self.check_access("write")
        if self.company_id not in self.env.companies:
            raise UserError(_("Select the payroll company first."))
        # A stable company row also serializes two attempts at its very first payroll.
        # Concurrent writes retry on a fresh snapshot under Odoo's repeatable-read isolation.
        self.env.cr.execute("UPDATE res_company SET write_date = write_date WHERE id = %s", [self.company_id.id])
        employees = self.env["hr.employee"].search(self._eligible_employee_domain()) | self.employee_line_ids.employee_id
        existing = self._existing_period(employees)
        if existing:
            raise RedirectWarning(_("This period is already covered by %s. Open that run to continue.", existing.name),
                                  {"type": "ir.actions.act_window", "res_model": self._name, "res_id": existing.id,
                                   "views": [(False, "form")], "name": existing.name}, _("Open Existing Run"))

    def action_generate_payroll(self):
        self.ensure_one()
        self._check_state({"draft", "attendance_review"})
        if self.is_off_cycle:
            return self.action_load_employees()
        self._guard_generation()
        self._load_eligible_employees(silent=False, change_state=False)
        if not self.employee_line_ids:
            raise UserError(_("No eligible employees match this frequency and department. Check employee payroll setup."))
        self._set_state("attendance_review")
        return {"type": "ir.actions.client", "tag": "reload"}

    def action_calculate(self):
        for run in self.filtered(lambda r: r.guided_run and not r.is_off_cycle):
            if run.state == "draft" or run.pending_attendance:
                raise UserError(_("Generate payroll and confirm attendance for every payable employee before calculating."))
        return super().action_calculate()

    def action_submit_for_review(self):
        if any(run.guided_run and run.pending_reviews for run in self):
            raise UserError(_("Review each payable employee before submitting payroll."))
        return super().action_submit_for_review()
