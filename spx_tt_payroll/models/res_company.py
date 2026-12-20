from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = "res.company"

    tt_week_start = fields.Date(string="Weekly cycle reference date")
    tt_fortnight_start = fields.Date(string="Fortnightly cycle reference date")

    tt_nis_employer_number = fields.Char(string='Employer NIS Registration Number')
    tt_nis_service_centre = fields.Char(string='NIB Service Centre Code')

    tt_payroll_enabled = fields.Boolean(
        string="Enable TT Payroll", default=True
    )
    tt_payroll_default_frequency_id = fields.Many2one(
        "spx.tt.pay.frequency", string="Default Pay Frequency"
    )
    tt_payroll_default_hours_per_day = fields.Float(
        string="Default Hours per Day", default=8.0
    )
    tt_payroll_default_hours_per_week = fields.Float(
        string="Default Hours per Week", default=40.0
    )
    tt_payroll_require_review = fields.Boolean(
        string="Require Payroll Review", default=True
    )
    tt_payroll_require_approval = fields.Boolean(
        string="Require Payroll Approval", default=True
    )

    @api.constrains("tt_payroll_default_hours_per_day", "tt_payroll_default_hours_per_week")
    def _check_payroll_work_hours(self):
        for company in self:
            if not 0 < company.tt_payroll_default_hours_per_day <= 24:
                raise ValidationError(_("Default hours per day must be greater than zero and at most 24."))
            if not 0 < company.tt_payroll_default_hours_per_week <= 168:
                raise ValidationError(_("Default hours per week must be greater than zero and at most 168."))

    @api.constrains("tt_nis_employer_number")
    def _check_nis_employer_number(self):
        for company in self:
            number = (company.tt_nis_employer_number or "").strip()
            if number and not (len(number) == 6 and number.isascii() and number.isdigit()):
                raise ValidationError(_("Enter the six-digit employer NIS registration number."))

    @api.constrains("tt_nis_service_centre")
    def _check_nis_service_centre(self):
        for company in self:
            code = (company.tt_nis_service_centre or "").strip()
            if code and not (len(code) <= 6 and code.isascii() and code.isalnum()):
                raise ValidationError(_("Enter the NIB service centre code using up to six letters or digits."))
