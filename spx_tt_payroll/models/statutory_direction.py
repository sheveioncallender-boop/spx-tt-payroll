"""Evidence-backed, per-payment determinations for exceptional statutory cases.

This is not automatic statutory validation. A manager records externally checked
amounts and evidence. Changed inputs expire the determination; native attendance,
review, chronology and payment safeguards still apply.
"""
import base64
import hashlib
import json
import math

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from .calculation_security import INTERNAL, LOCKED

_DIRECTION = object()
AMOUNTS = ('paye', 'employee_nis', 'employer_nis', 'health_surcharge')
RESOLVABLE = frozenset({
    'irregular_payment_calendar', 'unsupported_statutory_year', 'pensioner_2027_policy',
    'nis_partial_week', 'unsupported_nis_date', 'nonresident_tax_review',
    'statutory_age_transition', 'nis_forecast_age_transition', 'cross_year_payroll',
    'nis_below_class_one', 'partial_employment_period', 'supplement_status_change', 'supplement_exemption_change',
})


class StatutoryDirection(models.Model):
    _name = 'spx.tt.payroll.statutory.direction'
    _description = 'Documented Statutory Determination'
    _rec_name = 'reference'
    _order = 'id desc'
    run_employee_id = fields.Many2one('spx.tt.payroll.run.employee', required=True, ondelete='restrict')
    company_id = fields.Many2one(related='run_employee_id.company_id', store=True)
    currency_id = fields.Many2one(related='run_employee_id.currency_id')
    reference = fields.Char(required=True)
    reason = fields.Text(required=True)
    evidence = fields.Binary(required=True, attachment=False)
    evidence_name = fields.Char(required=True)
    confirmed_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    confirmed_at = fields.Datetime(required=True)
    fingerprint = fields.Char(required=True)
    resolved_codes = fields.Json(required=True)
    correction_of_id = fields.Many2one('spx.tt.payroll.run.employee', string='Original Paid Calculation', ondelete='restrict')
    paye = fields.Monetary(required=True)
    employee_nis = fields.Monetary(required=True)
    employer_nis = fields.Monetary(required=True)
    health_surcharge = fields.Monetary(required=True)

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('tt_statutory_direction') is not _DIRECTION:
            raise UserError(_('Use Record Statutory Determination on the employee calculation.'))
        return super().create(vals_list)

    def write(self, vals):
        raise UserError(_('Statutory evidence and history cannot be changed. Record a new determination.'))

    def unlink(self):
        raise UserError(_('Statutory evidence and history must be retained.'))


class PayrollStatutoryDirection(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'
    statutory_direction_id = fields.Many2one('spx.tt.payroll.statutory.direction', readonly=True,
                                             copy=False, ondelete='restrict')
    statutory_direction_ids = fields.One2many('spx.tt.payroll.statutory.direction', 'run_employee_id', readonly=True)
    def write(self, vals):
        if set(vals) & {'statutory_direction_id', 'statutory_direction_ids'}:
            if self.env.context.get('tt_statutory_direction') is not _DIRECTION:
                raise UserError(_('Use the statutory determination action.'))
        return super().write(vals)

    def unlink(self):
        if self.statutory_direction_ids:
            raise UserError(_('This calculation has statutory evidence. Exclude it from the payroll instead.'))
        return super().unlink()

    def _statutory_input_fingerprint(self):
        self.ensure_one()
        profile = self._get_statutory_profile()
        values = {
            'employee': self.employee_id.sudo().read([field for field in ('birthday', 'contract_date_start', 'contract_date_end') if field in self.employee_id._fields])[0],
            'run': self.run_id.read(['date_start', 'date_end', 'payment_date', 'pay_frequency_id', 'company_id'])[0],
            'profile': {k:v for k,v in profile.read()[0].items() if k not in ('write_date','write_uid','create_date','create_uid','display_name','notes')} if profile else {},
            'calculation': self.read(['payable_hours', 'scheduled_hours', 'actual_worked_hours',
                'paid_leave_hours', 'unpaid_leave_hours', 'attendance_adjustment_hours',
                'nis_exempt', 'health_surcharge_exempt', 'pay_basis', 'salary_amount', 'hourly_rate'])[0],
            'items': self.item_line_ids.filtered(lambda item: item.statutory_code == 'none').read([
                'category', 'amount', 'exclude_from_paye', 'nis_applicable', 'one_off']),
            'ytd': self._get_ytd_values(),
            'allocations': self.run_id._completed_allocation_runs().ids,
        }
        return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()

    def _current_statutory_direction(self):
        self.ensure_one()
        direction = self.statutory_direction_id
        return direction if direction and direction.fingerprint == self._statutory_input_fingerprint() else self.env['spx.tt.payroll.statutory.direction']

    def _calculate_statutory_items(self):
        result = super()._calculate_statutory_items()
        for line in self.filtered(lambda item: item.run_state not in LOCKED):
            direction = line._current_statutory_direction()
            if direction:
                # Write final *additional* amounts for a supplement, not its
                # combined-period figure. Never subtract prior amounts twice.
                for code in AMOUNTS:
                    items = line.item_line_ids.filtered(lambda item: item.statutory_code == code)
                    if len(items) != 1:
                        raise UserError(_('Recalculate to restore the four statutory lines.'))
                    items.with_context(tt_payroll_internal_write=INTERNAL).write({
                        'calculation_method': 'manual', 'manual_amount': direction[code],
                        'reference': direction.reference,
                        'note': _('Documented statutory determination: %s. Confirmed by %s. %s') %
                                (direction.reference, direction.confirmed_by.name, direction.reason),
                        'source': 'statutory',
                    })
        return result

    def _get_attention_items(self):
        items = super()._get_attention_items()
        if self.run_state in LOCKED:
            return items
        for item in items:
            if item['code'] in RESOLVABLE:
                item.update(action_kind='statutory_direction', action_label=_('Record Determination'))
                item['detail'] = _('Check the employee settings and payroll dates. For a confirmed exception, a Payroll Manager can record a documented statutory determination with supporting evidence for this payment.')
        if not self.statutory_direction_id:
            return items
        direction = self._current_statutory_direction()
        if direction:
            codes = set(direction.resolved_codes or []) & RESOLVABLE
            if (direction.correction_of_id and self.is_off_cycle and self.net_pay >= 0
                    and any(direction[code] != 0 for code in AMOUNTS)):
                codes.add('supplement_amount')
            return [item for item in items if item['code'] not in codes]
        return items + [dict(code='statutory_direction_stale', title=_('Statutory determination needs a fresh review'),
            detail=_('Payroll inputs or year-to-date figures changed after the documented determination. Record updated evidence and amounts before review.'),
            action_kind='statutory_direction', action_label=_('Record Determination'), sequence=44)]

    def action_record_statutory_direction(self):
        self.ensure_one()
        self.run_id._assert_open()
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise UserError(_('Only a Payroll Manager can record a statutory determination.'))
        return dict(type='ir.actions.act_window', name=_('Record Statutory Determination'),
                    res_model='spx.tt.payroll.statutory.direction.wizard', view_mode='form', target='new',
                    context=dict(self.env.context, default_run_employee_id=self.id))


class StatutoryDirectionWizard(models.TransientModel):
    _name = 'spx.tt.payroll.statutory.direction.wizard'
    _description = 'Record Statutory Determination'
    run_employee_id = fields.Many2one('spx.tt.payroll.run.employee', required=True, readonly=True)
    currency_id = fields.Many2one(related='run_employee_id.currency_id')
    employee_id = fields.Many2one(related='run_employee_id.employee_id')
    company_id = fields.Many2one(related='run_employee_id.company_id')
    payroll_year = fields.Integer(related='run_employee_id.run_id.payroll_year')
    reference = fields.Char(string='Authority / Adviser Reference')
    reason = fields.Text(string='Treatment and Calculation Basis', required=True)
    evidence = fields.Binary(string='Supporting Document', attachment=False)
    evidence_name = fields.Char()
    confirmed = fields.Boolean(string='I checked these amounts and the supporting determination for this employee and payment')
    correction_of_id = fields.Many2one('spx.tt.payroll.run.employee', string='Original Paid Calculation',
        domain="[('employee_id', '=', employee_id), ('company_id', '=', company_id), ('run_state', '=', 'paid'), ('run_id.payroll_year', '=', payroll_year), ('review_state', 'not in', ['on_hold', 'excluded'])]",
        help='Required for a documented refund or backdated contribution correction. The original paid payroll stays unchanged. Only the same employee, company and payment year are supported.')
    paye = fields.Monetary(string='PAYE', required=True)
    employee_nis = fields.Monetary(string='Employee NIS', required=True)
    employer_nis = fields.Monetary(string='Employer NIS', required=True)
    health_surcharge = fields.Monetary(string='Health Surcharge', required=True)

    def action_apply(self):
        self.ensure_one()
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise UserError(_('Only a Payroll Manager can record a statutory determination.'))
        line = self.run_employee_id
        line.check_access('write')
        line.run_id._assert_open()
        if (not self.confirmed or not (self.reference or '').strip()
                or not (self.reason or '').strip() or not self.evidence or not self.evidence_name):
            raise ValidationError(_('Attach the supporting determination, enter its reference and calculation basis, and confirm the amounts.'))
        try:
            document = base64.b64decode(self.evidence, validate=True)
        except (ValueError, TypeError):
            raise ValidationError(_('Attach a valid supporting document.'))
        if not document or len(document) > 5 * 1024 * 1024:
            raise ValidationError(_('Attach a supporting document up to 5 MB.'))
        amounts = {code: self[code] for code in AMOUNTS}
        if any(not math.isfinite(value) for value in amounts.values()):
            raise ValidationError(_('Enter valid statutory amounts.'))
        original = self.correction_of_id
        if any(value < 0 for value in amounts.values()) and not original:
            raise ValidationError(_('Link the original paid calculation for a documented statutory refund.'))
        if original:
            original.check_access('read')
            if (original == line or original.run_state != 'paid' or original.review_state in ('on_hold','excluded')
                    or original.employee_id != line.employee_id or original.company_id != line.company_id
                    or original.currency_id != line.currency_id
                    or original.run_id.payroll_year != line.run_id.payroll_year
                    or original.run_id.payment_date > line.run_id.payment_date):
                raise ValidationError(_('Choose an earlier paid calculation for this employee, company and payment year.'))
            prior_corrections = self.env['spx.tt.payroll.statutory.direction'].search([
                ('correction_of_id','=',original.id), ('run_employee_id','!=',line.id),
                ('run_employee_id.run_id.state','in',['approved','paid']),
                ('run_employee_id.review_state','not in',['on_hold','excluded']),
            ]).filtered(lambda record: record.run_employee_id.statutory_direction_id == record)
            for code, value in amounts.items():
                available = getattr(original, code + '_amount') + sum(min(0, record[code]) for record in prior_corrections)
                if value < 0 and line.currency_id.compare_amounts(-value, available) > 0:
                    raise ValidationError(_('The %s refund exceeds the original amount less earlier recorded refunds.') % code.replace('_',' ').upper())
        if sum(amounts[code] for code in ('paye', 'employee_nis', 'health_surcharge')) > line.gross_pay:
            raise ValidationError(_('Employee statutory deductions cannot exceed gross pay.'))
        issues = super(PayrollStatutoryDirection, line)._get_attention_items()
        codes = sorted({item['code'] for item in issues} & RESOLVABLE)
        if not codes and not line.statutory_direction_id and not original:
            raise UserError(_('No exceptional statutory issue needs a determination. Use the automatic calculation.'))
        before = {code: getattr(line, code + '_amount') for code in AMOUNTS}
        record = self.env['spx.tt.payroll.statutory.direction'].sudo().with_context(tt_statutory_direction=_DIRECTION).create({
            'run_employee_id': line.id, 'reference': self.reference.strip(), 'reason': self.reason.strip(),
            'evidence': self.evidence, 'evidence_name': self.evidence_name,
            'confirmed_by': self.env.user.id, 'confirmed_at': fields.Datetime.now(),
            'fingerprint': line._statutory_input_fingerprint(), 'resolved_codes': codes or ['documented_correction'],
            'correction_of_id': original.id,
            **{code: line.currency_id.round(value) for code, value in amounts.items()},
        })
        line.with_context(tt_statutory_direction=_DIRECTION).write({'statutory_direction_id': record.id})
        line._calculate_statutory_items()
        line._compute_issues_and_status()
        line.run_id._record_change(_('Statutory determination recorded'),
            dict(before=before, after=amounts, reference=record.reference,
                 determination_id=record.id, original_paid_calculation=original.id,
                 resolved_codes=codes), line.employee_id.name)
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def action_use_automatic(self):
        self.ensure_one()
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise UserError(_('Only a Payroll Manager can change statutory treatment.'))
        line = self.run_employee_id
        line.check_access('write')
        line.run_id._assert_open()
        if not (self.reason or '').strip():
            raise ValidationError(_('Enter why the documented determination is being replaced by automatic calculation.'))
        previous = line.statutory_direction_id
        line.with_context(tt_statutory_direction=_DIRECTION).write({'statutory_direction_id': False})
        line._calculate_statutory_items()
        line._compute_issues_and_status()
        line.run_id._record_change(_('Automatic statutory calculation restored'),
            dict(previous_determination=previous.id, reason=self.reason.strip()),line.employee_id.name)
        return {'type':'ir.actions.client','tag':'reload'}
