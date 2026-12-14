"""Additional payments allocated to a completed regular payroll.

Native clockings stay on the original payroll. This run pays monetary additions
only, with contributions assessed on combined earnings and prior charges removed.
"""
from datetime import timedelta
from decimal import Decimal

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from .calculation_security import INTERNAL, WORKFLOW, internal
from .calculation_math import (annual_paye_liability, monday_dates, projection_periods,
                               projected_contribution_end, td1_is_current)


class PayrollSupplement(models.Model):
    _inherit = 'spx.tt.payroll.run'

    is_off_cycle = fields.Boolean(compute='_compute_is_off_cycle')
    regular_run_id = fields.Many2one('spx.tt.payroll.run', string='Regular Payroll',
        check_company=True, ondelete='restrict', copy=False, tracking=True,
        domain="[('company_id', '=', company_id), ('state', 'in', ['approved', 'paid']), ('pay_frequency_id.code', '!=', 'OFF_CYCLE')]")
    supplement_reason = fields.Text(string='Reason for Additional Payment', copy=False, tracking=True)

    @api.depends('pay_frequency_id', 'pay_frequency_id.code')
    def _compute_is_off_cycle(self):
        for run in self:
            run.is_off_cycle = run.pay_frequency_id.code == 'OFF_CYCLE'

    @api.onchange('pay_frequency_id')
    def _onchange_supplement_type(self):
        # Unsaved forms must expose the reference and reason immediately,
        # including when the frequency arrives through action defaults.
        self._compute_is_off_cycle()

    @api.onchange('regular_run_id')
    def _onchange_regular_run(self):
        if self.regular_run_id:
            self.date_start = self.regular_run_id.date_start
            self.date_end = self.regular_run_id.date_end
            self.payment_date = self.regular_run_id.payment_date

    @api.model_create_multi
    def create(self, vals_list):
        if any('is_off_cycle' in values for values in vals_list):
            raise UserError(_('The payroll type is determined by its pay frequency.'))
        runs = super().create(vals_list)
        for run in runs.filtered('is_off_cycle'):
            run._record_change(_('Additional payroll created'), {
                'regular_payroll': run.regular_run_id.name,
                'reason': run.supplement_reason,
            })
        return runs

    @api.constrains('regular_run_id', 'pay_frequency_id', 'company_id', 'date_start', 'date_end', 'payment_date')
    def _check_regular_run(self):
        for run in self.filtered('regular_run_id'):
            base = run.regular_run_id
            if (not run.is_off_cycle or base == run or base.is_off_cycle
                    or base.state not in ('approved', 'paid') or base.company_id != run.company_id):
                raise ValidationError(_('Choose an approved or paid regular payroll from this company.'))
            if (run.date_start != base.date_start or run.date_end != base.date_end
                    or not base.payment_date <= run.payment_date <= base.date_end
                    or run.payment_date < base.date_start):
                raise ValidationError(_('Use the regular payroll period and a pay date within that period, on or after its regular payment. For a later payment, use the regular payroll for the period in which it is paid.'))

    def write(self, vals):
        if 'is_off_cycle' in vals:
            raise UserError(_('The payroll type is determined by its pay frequency.'))
        if 'regular_run_id' in vals and self.employee_line_ids:
            raise UserError(_('Clear the draft employees before changing the regular payroll.'))
        result = super().write(vals)
        if 'supplement_reason' in vals:
            self.employee_line_ids._invalidate_review()
            self.employee_line_ids.filtered('is_off_cycle').with_context(tt_payroll_workflow=WORKFLOW).write({'attendance_confirmed':False})
        return result

    def _completed_allocation_runs(self):
        self.ensure_one()
        if not self.is_off_cycle or not self.regular_run_id:
            return self.browse()
        siblings = self.search([
            ('regular_run_id', '=', self.regular_run_id.id), ('id', '!=', self.id),
            ('state', 'in', ['approved', 'paid']), ('payment_date', '<=', self.payment_date),
        ])
        return self.regular_run_id | siblings

    def _eligible_employee_domain(self):
        if not self.is_off_cycle:
            return super()._eligible_employee_domain()
        # Do not pull every active employee, or their already-paid attendance.
        eligible = self.regular_run_id.employee_line_ids.filtered(
            lambda line: line.review_state not in ('on_hold', 'excluded')).employee_id
        return [('id', 'in', eligible.ids), ('id', 'not in', self.employee_line_ids.employee_id.ids),
                ('company_id', '=', self.company_id.id)]

    def action_create_supplement(self):
        self.ensure_one()
        if self.state not in ('approved', 'paid') or self.is_off_cycle:
            raise UserError(_('Start an additional payment from an approved or paid regular payroll.'))
        return {'type':'ir.actions.act_window', 'name':_('Additional Payroll Payment'),
            'res_model':self._name, 'view_mode':'form', 'target':'current',
            'context':dict(self.env.context, default_company_id=self.company_id.id,
                default_pay_frequency_id=self.env.ref('spx_tt_payroll.pay_frequency_off_cycle').id,
                default_regular_run_id=self.id, default_date_start=self.date_start,
                default_date_end=self.date_end, default_payment_date=self.payment_date)}


class PayrollSupplementEmployee(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'

    is_off_cycle = fields.Boolean(related='run_id.is_off_cycle')

    def _allocation_lines(self):
        self.ensure_one()
        return self.run_id._completed_allocation_runs().employee_line_ids.filtered(
            lambda line: line.employee_id == self.employee_id and line.review_state not in ('on_hold', 'excluded'))

    def _regular_line(self):
        self.ensure_one()
        return self.run_id.regular_run_id.employee_line_ids.filtered(
            lambda line: line.employee_id == self.employee_id and line.review_state not in ('on_hold', 'excluded'))[:1]

    def _normal_frequency_code(self):
        if self.run_id.is_off_cycle and self.run_id.regular_run_id:
            return self.run_id.regular_run_id.pay_frequency_id.code
        return super()._normal_frequency_code()

    def _statutory_earnings(self):
        earnings = super()._statutory_earnings()
        if self.is_off_cycle:
            earnings |= self._allocation_lines().item_line_ids.filtered(lambda item:item.category == 'earning')
        return earnings

    def _pull_attendance_snapshot(self):
        self.run_id._assert_open()
        regular = self.filtered(lambda line:not line.is_off_cycle)
        if regular:
            super(PayrollSupplementEmployee, regular)._pull_attendance_snapshot()
        for line in self - regular:
            line.with_context(tt_payroll_internal_write=INTERNAL).write({
                'attendance_status':'ready', 'attendance_confirmed':False,
                'attendance_issue_summary':_('Attendance is retained on the regular payroll. Review only the additional payment.'),
            })
        return True

    def _load_default_items(self):
        self.run_id._assert_open()
        regular = self.filtered(lambda line:not line.is_off_cycle)
        if regular:
            super(PayrollSupplementEmployee, regular)._load_default_items()
        for line in self - regular:
            trusted = line.with_context(tt_payroll_internal_write=INTERNAL)
            for suffix in ('paye','employee_nis','health_surcharge','employer_nis'):
                if not line.item_line_ids.filtered(lambda item:item.statutory_code == suffix):
                    self.env['spx.tt.payroll.run.item'].with_context(tt_payroll_internal_write=INTERNAL).create(
                        trusted._prepare_statutory_item_values('spx_tt_payroll.pay_item_' + suffix))
            trusted._calculate_statutory_items()
        return True

    def _supplementary_paye(self):
        self.ensure_one()
        base = self._regular_line()
        profile = self._get_statutory_profile()
        if not base or (profile and profile.paye_exempt):
            return 0.0
        prior = self._get_ytd_values()
        current_taxable = sum(self.item_line_ids.filtered(
            lambda item:item.category == 'earning' and not item.exclude_from_paye).mapped('amount'))
        if current_taxable <= 0:
            return 0.0
        recurring = base.item_line_ids.filtered(lambda item:item.category == 'earning' and not item.one_off)
        base_run = base.run_id
        periods, _ = projection_periods(self._normal_frequency_code(), base_run.date_start,
                                        base_run.payment_date, period_end=base_run.date_end)
        future_taxable = sum(recurring.filtered(lambda item:not item.exclude_from_paye).mapped('amount')) * (periods - 1)
        future_nis = 0.0
        age = self._employee_age_on_payment_date()
        class_z = ((age is not False and (age < 16 or age >= 65))
                   or (profile and profile.retirement_pension_recipient))
        if not self.nis_exempt:
            insurable = sum(recurring.filtered('nis_applicable').mapped('amount'))
            final_day = projected_contribution_end(self._normal_frequency_code(), base_run.date_start,
                                                   base_run.date_end, base_run.payment_date)
            for day in monday_dates(base_run.date_end + timedelta(days=1), final_day):
                future_nis += self._nis_week_values(insurable, day)[0]
        td1 = td1_is_current(profile, self.run_id.payment_date)
        personal = 90000 if not profile or profile.resident else 0
        if td1 and profile.resident and (profile.use_personal_allowance_override or profile.personal_allowance_override > 0):
            personal = profile.personal_allowance_override
        options = dict(personal_allowance=personal, allow_resident_reliefs=not profile or profile.resident,
            pension=profile.approved_pension_annuity_annual if td1 else 0,
            other_deductions=profile.approved_other_deductions_annual if td1 else 0,
            credits=profile.approved_tax_credits_annual if td1 else 0)
        # Normalize accumulated ORM amounts at the currency boundary.
        decimal = lambda value: Decimal(str(self.currency_id.round(value)))
        gross, nis = decimal(prior['taxable'] + future_taxable), decimal(prior['employee_nis'] + future_nis)
        without, _, _ = annual_paye_liability(gross, nis, **options)
        current_nis = sum(self.item_line_ids.filtered(lambda item:item.statutory_code == 'employee_nis').mapped('amount'))
        with_payment, _, _ = annual_paye_liability(gross + decimal(current_taxable), nis + decimal(current_nis), **options)
        return float(max(0, with_payment - max(without, decimal(prior['paye']))))

    def _set_statutory_line(self, code, amount, reference=False, note=False):
        self.ensure_one()
        if self.is_off_cycle:
            if code == 'paye':
                amount = self._supplementary_paye()
                reference = _('Additional payment PAYE')
                note = _('Additional annual tax from this payment, after earlier PAYE. The regular payroll and earlier additional payments remain unchanged.')
            else:
                charged = sum(self._allocation_lines().item_line_ids.filtered(lambda item:item.statutory_code == code).mapped('amount'))
                full = amount
                amount = max(0, self.currency_id.round(full - charged))
                note = _('%s\nCombined period amount TT$%.2f less already charged TT$%.2f. Additional amount TT$%.2f.') % (note or '', full, charged, amount)
        return super()._set_statutory_line(code, amount, reference, note)

    def _get_attention_items(self):
        items = super()._get_attention_items()
        if not self.is_off_cycle or self.run_state in ('approved','paid','cancelled'):
            return items
        ignored = {'off_cycle_allocation','attendance_not_loaded','missing_work_schedule',
                   'no_attendance','payable_hours_short','attendance_not_confirmed','missing_earnings'}
        items = [item for item in items if item['code'] not in ignored]
        def add(code, title, message):
            items.append(dict(code=code,title=title,detail=message,action_kind='calculation',
                              action_label=_('Review Calculation'),sequence=49))
        base = self._regular_line()
        if not base:
            add('supplement_reference',_('Choose a completed regular payroll'),
                _('The employee must be included in the linked approved or paid regular payroll.'))
        elif (base.nis_exempt != self.nis_exempt or base.health_surcharge_exempt != self.health_surcharge_exempt):
            add('supplement_exemption_change',_('Statutory exemption changed'),
                _('This payment cannot reuse contribution allocation after the employee exemption changed. Reconcile the original treatment first.'))
        if base:
            original_earnings = base.item_line_ids.filtered(lambda item:item.category == 'earning')
            insurable = sum(original_earnings.filtered('nis_applicable').mapped('amount'))
            values = [self._nis_week_values(insurable, day) for day in self._nis_contribution_dates()]
            expected_ee = self.currency_id.round(sum(value[0] for value in values))
            expected_er = self.currency_id.round(sum(value[1] for value in values))
            gross = sum(original_earnings.mapped('amount'))
            equivalent = self._equivalent_statutory_earnings(gross)
            threshold = 469.99 if equivalent['basis'] == 'monthly' else 109
            expected_health = ((8.25 if equivalent['amount'] > threshold else 4.80)
                               * len(self._health_contribution_weeks(insurable))) if gross > 0 else 0
            if any(self.currency_id.compare_amounts(expected, actual) for expected, actual in (
                    (expected_ee, base.employee_nis_amount), (expected_er, base.employer_nis_amount),
                    (expected_health, base.health_surcharge_amount))):
                add('supplement_status_change',_('Statutory treatment changed since the regular pay'),
                    _('The current coverage or age settings no longer reproduce the original contributions. Reconcile the treatment with supporting evidence before allocating this additional payment.'))
        if not (self.run_id.supplement_reason or '').strip():
            add('supplement_reason',_('Enter the reason for this payment'),
                _('Record the bonus or additional amount being paid on the payroll run.'))
        if (self.payable_hours or self.actual_worked_hours or self.scheduled_hours
                or self.item_line_ids.filtered(lambda item:item.source in ('basic','salary','attendance','recurring'))):
            add('supplement_duplicate_wages',_('Regular wages cannot be paid again'),
                _('This draft contains regular attendance or automatic earnings. Cancel this draft and start an additional payment from its completed regular payroll.'))
        if self.gross_pay <= 0:
            add('supplement_amount',_('Enter the additional earnings'),
                _('Add only the additional amount. Exclude employees who are not receiving an additional payment.'))
        if not self.attendance_confirmed:
            add('supplement_not_confirmed',_('Additional payment has not been confirmed'),
                _('Check the additions, deductions and reason, then select Confirm Additional Payment.'))
        return items

    def action_confirm_supplement(self):
        self.run_id._assert_open()
        if any(not line.is_off_cycle for line in self):
            raise UserError(_('Use Confirm Attendance for a regular payroll.'))
        result = self.action_confirm_attendance()
        for line in self:
            line.run_id._record_change(_('Additional payment confirmed'),
                {'gross':line.gross_pay,'deductions':line.total_deductions,'net':line.net_pay,
                 'regular_payroll':line.run_id.regular_run_id.name,'reason':line.run_id.supplement_reason},
                line.employee_id.name)
        return result


class PayrollSupplementItem(models.Model):
    _inherit = 'spx.tt.payroll.run.item'

    def _after_change(self, employees):
        if not internal(self):
            employees.filtered('is_off_cycle').with_context(tt_payroll_workflow=WORKFLOW).write({'attendance_confirmed':False})
        return super()._after_change(employees)
