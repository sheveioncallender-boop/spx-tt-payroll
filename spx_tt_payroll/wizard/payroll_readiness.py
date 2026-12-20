from odoo import api, fields, models


class TTPayrollReadiness(models.TransientModel):
    _name = "spx.tt.payroll.readiness"
    _description = "Trinidad Payroll Checklist"
    _rec_name = "name"

    name = fields.Char(default="Payroll Checklist", readonly=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        readonly=True,
    )
    employee_total = fields.Integer(compute="_compute_counts")
    ready_count = fields.Integer(compute="_compute_counts")
    incomplete_count = fields.Integer(compute="_compute_counts")
    missing_frequency_count = fields.Integer(compute="_compute_counts")
    missing_pay_count = fields.Integer(compute="_compute_counts")
    missing_bir_count = fields.Integer(compute="_compute_counts")
    missing_nis_count = fields.Integer(compute="_compute_counts")
    missing_schedule_count = fields.Integer(compute="_compute_counts")
    missing_bank_count = fields.Integer(compute="_compute_counts")

    @api.model
    def action_open_readiness(self):
        """Create a fresh checklist and open it safely."""
        wizard = self.create({})
        action = self.env.ref(
            "spx_tt_payroll.action_tt_payroll_readiness_window"
        ).read()[0]
        action["res_id"] = wizard.id
        return action

    @api.depends("company_id")
    def _compute_counts(self):
        for checklist in self:
            values = checklist._get_readiness_values(checklist.company_id)
            for name, value in values.items():
                if name not in ("name", "company_id"):
                    checklist[name] = value

    def _employees(self):
        self.ensure_one()
        return self.env["hr.employee"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("active", "=", True),
                ("tt_payroll_status", "!=", "excluded"),
            ]
        )

    @api.model
    def _get_readiness_values(self, company):
        employees = self.env["hr.employee"].search(
            [
                ("company_id", "=", company.id),
                ("active", "=", True),
                ("tt_payroll_status", "!=", "excluded"),
            ]
        )
        ready = employees.filtered(
            lambda employee: not employee._tt_get_payroll_issues()
        )
        return {
            "name": "Payroll Checklist",
            "company_id": company.id,
            "employee_total": len(employees),
            "ready_count": len(ready),
            "incomplete_count": len(employees - ready),
            "missing_frequency_count": len(
                employees.filtered(lambda employee: not employee.tt_pay_frequency_id)
            ),
            "missing_pay_count": len(
                employees.filtered(self._employee_missing_pay_information)
            ),
            "missing_bir_count": len(
                employees.filtered(lambda employee: not employee.tt_bir_number)
            ),
            "missing_nis_count": len(
                employees.filtered(
                    lambda employee: not employee.tt_nis_exempt
                    and not employee.tt_nis_number
                )
            ),
            "missing_schedule_count": len(
                employees.filtered(lambda employee: not employee.resource_calendar_id)
            ),
            "missing_bank_count": len(
                employees.filtered(
                    lambda employee: employee.tt_payment_method == "bank"
                    and (
                        not employee.tt_bank_name
                        or not employee.tt_bank_account_number
                    )
                )
            ),
        }

    @api.model
    def _employee_missing_pay_information(self, employee):
        if not employee.tt_pay_basis:
            return True
        if employee.tt_pay_basis == "salary":
            return employee.tt_monthly_salary <= 0
        return employee.tt_hourly_rate <= 0

    def _employee_action(self, domain):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "hr.open_view_employee_list_my"
        )
        action["name"] = "Employees"
        action["view_mode"] = "list,form"
        action["views"] = [(False, "list"), (False, "form")]
        action["domain"] = [
            ("company_id", "=", self.company_id.id),
            ("active", "=", True),
            ("tt_payroll_status", "!=", "excluded"),
        ] + domain
        return action

    def action_open_all(self):
        return self._employee_action([])

    def action_open_ready(self):
        employee_ids = self._employees().filtered(
            lambda employee: not employee._tt_get_payroll_issues()
        ).ids
        return self._employee_action([("id", "in", employee_ids)])

    def action_open_incomplete(self):
        employee_ids = self._employees().filtered(
            lambda employee: bool(employee._tt_get_payroll_issues())
        ).ids
        return self._employee_action([("id", "in", employee_ids)])

    def action_open_missing_frequency(self):
        return self._employee_action([("tt_pay_frequency_id", "=", False)])

    def action_open_missing_pay(self):
        employee_ids = self._employees().filtered(
            self._employee_missing_pay_information
        ).ids
        return self._employee_action([("id", "in", employee_ids)])

    def action_open_missing_bir(self):
        return self._employee_action([("tt_bir_number", "=", False)])

    def action_open_missing_nis(self):
        return self._employee_action(
            [("tt_nis_exempt", "=", False), ("tt_nis_number", "=", False)]
        )

    def action_open_missing_schedule(self):
        return self._employee_action([("resource_calendar_id", "=", False)])

    def action_open_missing_bank(self):
        return self._employee_action(
            [
                ("tt_payment_method", "=", "bank"),
                "|",
                ("tt_bank_name", "=", False),
                ("tt_bank_account_number", "=", False),
            ]
        )

    def action_refresh(self):
        self.ensure_one()
        self.invalidate_recordset()
        return {
            "type": "ir.actions.act_window",
            "name": "Payroll Checklist",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }
