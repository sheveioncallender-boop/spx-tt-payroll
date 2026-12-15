"""Evidence-backed annual classification; never changes payroll calculations."""
import base64
import hashlib
import math

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from ..models.td4_return import ANNUAL_INPUTS, SOURCE_KEYS, _INTERNAL, source_totals


class TD4Allocation(models.TransientModel):
    _name = 'spx.tt.td4.allocation'
    _description = 'Allocate Annual Pension and Severance'
    _check_company_auto = True

    return_id = fields.Many2one('spx.tt.td4.return', required=True, readonly=True, check_company=True)
    company_id = fields.Many2one(related='return_id.company_id')
    currency_id = fields.Many2one(related='return_id.currency_id')
    employee_id = fields.Many2one('hr.employee', required=True, readonly=True, check_company=True)
    reason = fields.Text(string='Reason and Records Checked')
    evidence = fields.Binary(attachment=False, string='Supporting Records')
    evidence_name = fields.Char()
    pension_gross = fields.Monetary(string='Pension Gross')
    pension_paye = fields.Monetary(string='Pension PAYE')
    pension_nis = fields.Monetary(string='Pension Employee NIS')
    pension_hs = fields.Monetary(string='Pension Health Surcharge')
    pension_excluded = fields.Monetary(string='Pension PAYE-excluded Earnings')
    pension_other = fields.Monetary(string='Pension Other Deductions')
    pension_employer_other = fields.Monetary(string='Pension Employer Contributions other than NIS')
    severance_gross = fields.Monetary(string='Severance Gross')
    severance_paye = fields.Monetary(string='Severance PAYE')
    severance_nis = fields.Monetary(string='Severance Employee NIS')
    severance_hs = fields.Monetary(string='Severance Health Surcharge')
    severance_excluded = fields.Monetary(string='Severance PAYE-excluded Earnings')
    severance_other = fields.Monetary(string='Severance Other Deductions')
    severance_employer_other = fields.Monetary(string='Severance Employer Contributions other than NIS')
    income_gross = fields.Monetary(compute='_compute_remaining', string='Remaining Income Gross')
    income_paye = fields.Monetary(compute='_compute_remaining', string='Remaining Income PAYE')
    income_nis = fields.Monetary(compute='_compute_remaining', string='Remaining Income NIS')
    income_hs = fields.Monetary(compute='_compute_remaining', string='Remaining Income Health Surcharge')

    @api.model
    def _check_amount_values(self, values, include_defaults=False):
        for kind in ('pension', 'severance'):
            for key in SOURCE_KEYS:
                field = kind + '_' + key
                value = values.get(field, self.env.context.get('default_' + field, 0) if include_defaults else 0)
                try:
                    amount = float(value or 0)
                except (TypeError, ValueError, OverflowError) as error:
                    raise UserError(_('Enter a valid non-negative allocation amount.')) from error
                if not math.isfinite(amount) or amount < 0:
                    raise UserError(_('Allocation amounts must be finite and non-negative.'))

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            self._check_amount_values(values, include_defaults=True)
        return super().create(vals_list)

    def write(self, values):
        self._check_amount_values(values)
        return super().write(values)

    @api.depends('return_id', 'employee_id', 'pension_gross', 'pension_paye', 'pension_nis',
                 'pension_hs', 'severance_gross', 'severance_paye', 'severance_nis', 'severance_hs')
    def _compute_remaining(self):
        for wizard in self:
            lines = wizard.return_id.line_ids.filtered(lambda line: line.employee_id == wizard.employee_id)
            for key in ('gross', 'paye', 'nis', 'hs'):
                wizard['income_' + key] = sum(lines.mapped('source_' + key)) - wizard['pension_' + key] - wizard['severance_' + key]

    def action_apply(self):
        self.ensure_one()
        self.check_access('write')
        report = self.return_id
        report._lock()
        report._assert_current()
        report._validate_allocations()
        lines = report.line_ids.filtered(lambda line: line.employee_id == self.employee_id)
        if not lines or report.state != 'draft' or lines.filtered('verified_at'):
            raise UserError(_('Allocate income types before verification. Create a revision to change verified certificates.'))
        if not (self.reason or '').strip() or not self.evidence or not (self.evidence_name or '').strip():
            raise UserError(_('Explain the allocation and attach the supporting payment and tax records.'))
        totals = {key: report.currency_id.round(value) for key, value in source_totals(lines[0].source).items()}
        allocations = {}
        for kind in ('Pension', 'Severance'):
            amounts = {key: self[kind.lower() + '_' + key] for key in SOURCE_KEYS}
            if any(not math.isfinite(value) or value < 0 for value in amounts.values()):
                raise UserError(_('Allocation amounts must be finite and non-negative.'))
            allocations[kind] = {key: report.currency_id.round(value) for key, value in amounts.items()}
        allocations['Income'] = {key: report.currency_id.round(totals[key] - sum(a[key] for a in allocations.values())) for key in SOURCE_KEYS}
        for kind, amounts in allocations.items():
            if any(value < 0 for value in amounts.values()):
                raise UserError(_('Pension and Severance allocations exceed a saved annual total. Check each deduction as well as gross pay.'))
            if not amounts['gross'] and any(amounts.values()):
                raise UserError(_('Each income type with deductions or contributions must also have gross income. Reconcile the supporting records.'))
            if amounts['excluded'] > amounts['gross']:
                raise UserError(_('PAYE-excluded earnings cannot exceed gross income for that certificate type.'))
        if not any(amounts['gross'] for amounts in allocations.values()):
            raise UserError(_('No positive annual income is available to allocate.'))
        # Prepare all values before deleting draft rows. Retain annual details
        # only for an unchanged allocation; changed certificates need fresh review.
        seed = lines[0].with_context(bin_size=False)
        before = {line.certificate_type: {key: line['source_' + key] for key in SOURCE_KEYS} for line in lines}
        values_list = []
        for kind in ('Income', 'Pension', 'Severance'):
            amounts = allocations[kind]
            if not amounts['gross']:
                continue
            old = lines.filtered(lambda line: line.certificate_type == kind).with_context(bin_size=False)
            values = {key: seed[key] for key in ('employee_name', 'employee_address', 'employee_bir', 'employee_nis')}
            if old and all(report.currency_id.is_zero(old['source_' + key] - amounts[key]) for key in SOURCE_KEYS):
                values.update({key: old[key] for key in ANNUAL_INPUTS})
            else:
                values.update(remuneration=amounts['gross'], verification_note=self.reason,
                              evidence=self.with_context(bin_size=False).evidence, evidence_name=self.evidence_name)
            values.update(return_id=report.id, employee_id=self.employee_id.id, certificate_type=kind, source=seed.source)
            values.update({'source_' + key: value for key, value in amounts.items()})
            values_list.append(values)
        # Strip caller defaults, including verified_by/at, on every internal create.
        clean = {key: value for key, value in self.env.context.items() if not key.startswith('default_')}
        lines.with_context(tt_td4=_INTERNAL).unlink()
        report.env['spx.tt.td4.line'].with_context(clean, tt_td4=_INTERNAL).create(values_list)
        report._validate_allocations()
        report._audit(_('Annual income types allocated'), {
            'employee_id': self.employee_id.id, 'before': before, 'after': allocations,
            'reason': self.reason, 'evidence_name': self.evidence_name,
            'evidence_sha256': hashlib.sha256(base64.b64decode(self.with_context(bin_size=False).evidence)).hexdigest()},
            evidence=self.with_context(bin_size=False).evidence, evidence_name=self.evidence_name)
        return {'type': 'ir.actions.act_window', 'res_model': report._name, 'res_id': report.id,
                'view_mode': 'form', 'target': 'current'}
