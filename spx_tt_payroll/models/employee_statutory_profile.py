from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, AccessError


class TTEmployeeStatutoryProfile(models.Model):
    _name = "spx.tt.employee.statutory.profile"
    _description = "Employee PAYE and Statutory Profile"
    _rec_name = "employee_id"
    _order = "employee_id"
    _check_company_auto = True

    employee_id = fields.Many2one(
        "hr.employee",
        required=True,
        ondelete="cascade",
        index=True,
        check_company=True,
    )
    company_id = fields.Many2one(
        "res.company",
        related="employee_id.company_id",
        store=True,
        index=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="company_id.currency_id",
        readonly=True,
    )

    resident = fields.Boolean(
        string="Resident Individual",
        default=True,
        help="Resident employees receive the statutory personal allowance unless an override is entered.",
    )
    paye_exempt = fields.Boolean(string="PAYE Exempt")
    td1_approved = fields.Boolean(string="TD1 Confirmed")
    td1_reference = fields.Char(string="BIR / TD1 Certificate Reference")
    nonresident_paye_confirmed = fields.Boolean(string='ITU Confirmed Standard Employment PAYE',
        help='Use only when the IRD International Tax Unit has confirmed standard employment PAYE without resident allowances/reliefs. Record its reference and effective dates. Other treaty or special instructions require a per-payment determination.')
    td1_effective_date = fields.Date(string="TD1 Effective Date")
    td1_expiry_date = fields.Date(string="TD1 Expiry Date")
    use_personal_allowance_override = fields.Boolean(
        string="Use TD1 Personal Allowance",
        help="Use the allowance allocated to this employment on the current TD1 certificate, including zero. Existing positive overrides continue to apply.",
    )
    personal_allowance_override = fields.Monetary(
        string="Annual Personal Allowance Override",
        currency_field="currency_id",
        help="Annual allowance allocated to this employment. Enable Use TD1 Personal Allowance to apply an explicit zero; otherwise zero uses the statutory default.",
    )
    approved_pension_annuity_annual = fields.Monetary(
        string="Approved Annual Pension / Annuity",
        currency_field="currency_id",
        help="Approved annual pension, annuity, or tax-savings deductions. This is combined with the 70% NIS relief and limited by the statutory cap.",
    )
    approved_other_deductions_annual = fields.Monetary(
        string="Other Approved Annual Deductions",
        currency_field="currency_id",
        help="Other annual deductions approved on the employee's TD1, excluding personal allowance, pension/annuity, and NIS relief.",
    )
    approved_tax_credits_annual = fields.Monetary(
        string="Approved Annual Tax Credits",
        currency_field="currency_id",
    )

    retirement_pension_recipient = fields.Boolean(
        string="Receives NIS Retirement Pension",
        help="Used to apply Class Z employer-only NIS where applicable.",
    )
    pension_only_income = fields.Boolean(
        string="Only Source of Income is Pension",
        help="Health Surcharge is not deducted where the employee's only source of income is pension.",
    )

    nis_special_treatment = fields.Selection([
        ('normal', 'Normal contributions'),
        ('class_one', 'Insurable low earnings — Class I'),
        ('not_insurable', 'Low earnings — not insurable'),
        ('unpaid_apprentice', 'Unpaid apprentice'),
        ('benefit_credit', 'NIB benefit credit'),
    ], default='normal', required=True, string='NIS Treatment')
    nis_treatment_from = fields.Date(string='First Contribution Monday')
    nis_treatment_to = fields.Date(string='Last Contribution Sunday')
    nis_treatment_reference = fields.Char(string='NIB / Coverage Reference',
        help='Record the evidence establishing insurability, apprenticeship or NIB benefit receipt. Ordinary Odoo leave approval alone does not establish NIB benefit receipt.')
    nis_age_16_week = fields.Date(string='First Normal NIS Week at 16')
    nis_age_65_week = fields.Date(string='First Class Z Week at 65')
    health_age_16_week = fields.Date(string='First Health Surcharge Week at 16')
    health_age_60_week = fields.Date(string='First Exempt Health Surcharge Week at 60')
    age_treatment_reference = fields.Char(string='Age-Transition Confirmation Reference',
        help='Confirm the applicable contribution Monday with NIB/BIR for a birthday during a week. Monday birthdays are handled automatically. This is not a general exemption.')

    def _check_nis_treatment_access(self, values):
        if (set(values) & {'nis_special_treatment', 'nis_treatment_from', 'nis_treatment_to', 'nis_treatment_reference',
                          'nis_age_16_week', 'nis_age_65_week', 'health_age_16_week', 'health_age_60_week', 'age_treatment_reference',
                          'nonresident_paye_confirmed'}
                and not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager')):
            raise AccessError(_('Only a Payroll Manager can confirm special statutory treatment.'))

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            self._check_nis_treatment_access(values)
        return super().create(vals_list)

    def write(self, values):
        self._check_nis_treatment_access(values)
        return super().write(values)

    @api.constrains('nis_age_16_week', 'nis_age_65_week', 'health_age_16_week', 'health_age_60_week', 'age_treatment_reference', 'employee_id')
    def _check_age_weeks(self):
        from datetime import timedelta
        for record in self:
            for field, age in [('nis_age_16_week',16), ('nis_age_65_week',65),
                               ('health_age_16_week',16), ('health_age_60_week',60)]:
                week = record[field]
                if not week:
                    continue
                birthday = record.employee_id.birthday
                if not birthday or not (record.age_treatment_reference or '').strip():
                    raise ValidationError(_('A date of birth and supporting confirmation reference are required for an age-transition week.'))
                try:
                    transition = birthday.replace(year=birthday.year + age)
                except ValueError:
                    transition = birthday.replace(year=birthday.year + age, day=28)
                first = transition - timedelta(days=transition.weekday())
                if week not in (first, first + timedelta(days=7)):
                    raise ValidationError(_('Use the confirmed Monday of the birthday week or the following week. Other determinations must be recorded against the specific payment.'))

    @api.constrains('nis_special_treatment', 'nis_treatment_from', 'nis_treatment_to', 'nis_treatment_reference')
    def _check_nis_treatment(self):
        for record in self:
            if record.nis_special_treatment == 'normal':
                continue
            if (not record.nis_treatment_from or not record.nis_treatment_to
                    or record.nis_treatment_from.weekday() != 0
                    or record.nis_treatment_to.weekday() != 6
                    or record.nis_treatment_to < record.nis_treatment_from
                    or not (record.nis_treatment_reference or '').strip()):
                raise ValidationError(_('Enter the first Monday, last Sunday and supporting reference for the confirmed NIS treatment. Partial benefit weeks require a documented statutory determination.'))

    def _nis_treatment_on(self, contribution_date):
        self.ensure_one()
        if (self.nis_special_treatment != 'normal' and self.nis_treatment_from
                and self.nis_treatment_to and self.nis_treatment_from <= contribution_date <= self.nis_treatment_to):
            return self.nis_special_treatment
        return 'normal'

    opening_ytd_year = fields.Integer(string="Opening YTD Year")
    opening_ytd_date = fields.Date(
        string="Balances Through",
        help="Last payment date included in these opening balances. Enter the complete year-to-date totals through this date. Later TT Payroll payments are added automatically. Do not duplicate completed TT Payroll records in these balances.",
    )
    opening_period_count = fields.Integer(
        string="Completed Pay Periods Before Odoo",
        help="Number of payroll periods already completed in the opening year before this module began calculating payroll.",
    )
    opening_taxable_earnings = fields.Monetary(
        string="Opening Taxable Earnings",
        currency_field="currency_id",
    )
    opening_paye = fields.Monetary(string="Opening PAYE", currency_field="currency_id")
    opening_employee_nis = fields.Monetary(
        string="Opening Employee NIS",
        currency_field="currency_id",
    )
    opening_health_surcharge = fields.Monetary(
        string="Opening Health Surcharge",
        currency_field="currency_id",
    )
    opening_income = fields.Monetary(
        string="Opening Income / Wages",
        currency_field="currency_id",
        help="Wages already paid in the opening payroll year before TT Payroll was used.",
    )
    opening_additions = fields.Monetary(
        string="Opening Additions",
        currency_field="currency_id",
    )
    opening_gross = fields.Monetary(
        string="Opening Gross Pay",
        currency_field="currency_id",
    )
    opening_other_deductions = fields.Monetary(
        string="Opening Other Deductions",
        currency_field="currency_id",
        help="Non-statutory deductions already taken in the opening payroll year.",
    )
    opening_loans = fields.Monetary(
        string="Opening Loan Payments",
        currency_field="currency_id",
    )
    opening_net = fields.Monetary(
        string="Opening Net Pay",
        currency_field="currency_id",
    )
    notes = fields.Text()

    _spx_tt_employee_statutory_profile_unique = models.Constraint('unique(employee_id)', 'Each employee can only have one PAYE and statutory profile.')

    @api.constrains(
        "personal_allowance_override",
        "approved_pension_annuity_annual",
        "approved_other_deductions_annual",
        "approved_tax_credits_annual",
        "opening_period_count",
        "opening_taxable_earnings",
        "opening_paye",
        "opening_employee_nis",
        "opening_health_surcharge",
        "opening_income",
        "opening_additions",
        "opening_gross",
        "opening_other_deductions",
        "opening_loans",
        "opening_net",
    )
    def _check_non_negative_values(self):
        for record in self:
            values = [
                record.personal_allowance_override,
                record.approved_pension_annuity_annual,
                record.approved_other_deductions_annual,
                record.approved_tax_credits_annual,
                record.opening_period_count,
                record.opening_taxable_earnings,
                record.opening_paye,
                record.opening_employee_nis,
                record.opening_health_surcharge,
                record.opening_income,
                record.opening_additions,
                record.opening_gross,
                record.opening_other_deductions,
                record.opening_loans,
                record.opening_net,
            ]
            if any(value < 0 for value in values):
                raise ValidationError(_("Statutory profile amounts and period counts cannot be negative."))

    @api.constrains("td1_effective_date", "td1_expiry_date")
    def _check_td1_dates(self):
        for record in self:
            if (
                record.td1_effective_date
                and record.td1_expiry_date
                and record.td1_expiry_date < record.td1_effective_date
            ):
                raise ValidationError(_("The TD1 expiry date cannot be before its effective date."))
