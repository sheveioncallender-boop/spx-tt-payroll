"""Frozen NIS contribution weeks and append-only historical allocations."""
from datetime import timedelta
import math

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_ALLOCATION = object()


class EmployeeNISReporting(models.Model):
    _inherit = 'hr.employee'
    tt_nis_reporting_name = fields.Char(string='NIS Reporting Name', tracking=True,
        groups='spx_tt_payroll.group_tt_payroll_user',
        help='Surname followed by first names, exactly as registered with NIB. Used on NI184; your normal Odoo employee name stays unchanged.')


class NISAllocation(models.Model):
    _name = 'spx.tt.nis.allocation'
    _description = 'Verified NIS Reporting Allocation'
    _order = 'id desc'
    run_employee_id = fields.Many2one('spx.tt.payroll.run.employee', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='run_employee_id.company_id', store=True, index=True)
    reason = fields.Text(required=True)
    reference = fields.Char(required=True)
    evidence = fields.Binary(required=True, attachment=False)
    evidence_name = fields.Char(required=True)
    confirmed_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    confirmed_at = fields.Datetime(required=True)
    snapshot = fields.Json(required=True)
    summary_html = fields.Html(compute='_compute_summary_html', string='Verified Details')

    @api.depends('snapshot')
    def _compute_summary_html(self):
        for record in self:
            record.summary_html = self.env['ir.qweb']._render(
                'spx_tt_payroll.nis_allocation_history_content', {'saved': record.snapshot or {}})

    @api.model_create_multi
    def create(self, values):
        if self.env.context.get('tt_nis_allocation') is not _ALLOCATION:
            raise AccessError(_('Use Verify NIS Reporting Allocation on the completed employee calculation.'))
        return super().create(values)

    def write(self, values):
        raise UserError(_('NIS reporting evidence cannot be edited. Record a new verified allocation.'))

    def unlink(self):
        raise UserError(_('NIS reporting history must be retained.'))


class PayrollNISReporting(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'
    nis_allocation_ids = fields.One2many('spx.tt.nis.allocation', 'run_employee_id', readonly=True)

    def write(self, values):
        if 'nis_allocation_ids' in values:
            raise UserError(_('Use Verify NIS Reporting Allocation.'))
        return super().write(values)

    def _nis_reporting_data(self):
        self.ensure_one()
        revision = self.env['spx.tt.nis.allocation'].search([('run_employee_id', '=', self.id)], limit=1)
        return revision.snapshot if revision else (self.locked_identity or {}).get('nis_reporting', {})

    def _nis_reporting_identity(self):
        employee = self.employee_id
        return dict(name=employee.tt_nis_reporting_name or '', nis=employee.tt_nis_number or '',
                    birth=fields.Date.to_string(employee.birthday) or '',
                    employed=fields.Date.to_string(employee.contract_date_start) or '', last_worked='',
                    employment_end=fields.Date.to_string(employee.contract_date_end) or '')

    def _nis_reporting_bounds(self):
        original = self.statutory_direction_id.correction_of_id
        run = original.run_id if original else self.run_id
        return run.date_start - timedelta(days=run.date_start.weekday()), run.date_end

    def _build_nis_reporting_snapshot(self):
        """Only called while open, immediately alongside approval identity.

        Never reverse-engineer historical notes, or spread an unknown total.
        A salary allocation is monthly reporting attribution, not weekly wages.
        """
        self.ensure_one()
        result = dict(version=1, identity=self._nis_reporting_identity(), weeks=[], complete=False, reason='')
        employment_end = result['identity'].get('employment_end')
        if employment_end and fields.Date.to_date(employment_end) <= self.run_id.date_end:
            result['reason'] = _('Employment has ended. Verify the last date worked and weekly reporting allocation against the original records.')
            return result
        if self.statutory_direction_id:
            result['reason'] = _('A documented determination needs verified weekly reporting allocation.')
            return result
        dates = self._nis_contribution_dates()
        if not dates or len({day.strftime('%Y-%m') for day in dates}) != 1:
            result['reason'] = _('Check the weekly contribution and salary allocation across contribution months.')
            return result
        prior = {}
        if self.is_off_cycle:
            for line in self._allocation_lines():
                saved = line._nis_reporting_data()
                if not saved.get('complete'):
                    result['reason'] = _('Verify the original payroll allocation before allocating this additional payment.')
                    return result
                for row in saved['weeks']:
                    amounts = prior.setdefault(row['monday'], [0.0, 0.0])
                    amounts[0] += row['employee']
                    amounts[1] += row['employer']
        earnings = sum(self._statutory_earnings().filtered('nis_applicable').mapped('amount'))
        rows = []
        for index, day in enumerate(dates):
            ee, er, label = self._nis_week_values(earnings, day)
            old = prior.get(day.isoformat(), (0, 0))
            ee, er = self.currency_id.round(ee-old[0]), self.currency_id.round(er-old[1])
            if ee < 0 or er < 0:
                result['reason'] = _('Verify the contribution change against the earlier payroll.')
                return result
            rows.append(dict(monday=day.isoformat(), employee=ee, employer=er,
                             salary=self.gross_pay if index == 0 else 0.0, treatment=label))
        actual = {code: sum(i.amount for i in self.item_line_ids if i.statutory_code == code)
                  for code in ('employee_nis', 'employer_nis')}
        if any(not self.currency_id.is_zero(sum(r[key] for r in rows)-actual[code])
               for key, code in [('employee', 'employee_nis'), ('employer', 'employer_nis')]):
            result['reason'] = _('Weekly contributions do not reconcile with the saved payroll. Verify the allocation.')
            return result
        result.update(weeks=rows, complete=True)
        return result

    def _approval_identity(self):
        return dict(super()._approval_identity(), nis_reporting=self._build_nis_reporting_snapshot())

    def action_verify_nis_allocation(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise AccessError(_('Only a Payroll Manager can verify NIS reporting allocations.'))
        if self.run_state not in ('approved', 'paid') or self.review_state in ('on_hold', 'excluded'):
            raise UserError(_('Select an included employee on an approved or paid payroll.'))
        return dict(type='ir.actions.act_window', name=_('Verify NIS Reporting Allocation'),
                    res_model='spx.tt.nis.allocation.wizard', view_mode='form', target='new',
                    context=dict(self.env.context, default_run_employee_id=self.id))


class NISAllocationWizard(models.TransientModel):
    _name = 'spx.tt.nis.allocation.wizard'
    _description = 'Verify NIS Reporting Allocation'
    run_employee_id = fields.Many2one('spx.tt.payroll.run.employee', required=True, readonly=True)
    company_id = fields.Many2one(related='run_employee_id.company_id')
    currency_id = fields.Many2one(related='run_employee_id.currency_id')
    employee_nis = fields.Monetary(related='run_employee_id.employee_nis_amount')
    employer_nis = fields.Monetary(related='run_employee_id.employer_nis_amount')
    gross = fields.Monetary(related='run_employee_id.gross_pay')
    reporting_name = fields.Char(string='Surname and First Names', required=True)
    nis_number = fields.Char(string='NIS Number')
    birth = fields.Date(string='Date of Birth', required=True)
    employed = fields.Date(string='Date Employed', required=True)
    last_worked = fields.Date(string='Last Date Worked')
    reference = fields.Char(string='Supporting Reference', required=True)
    reason = fields.Text(required=True)
    evidence = fields.Binary(string='Supporting Document', required=True, attachment=False)
    evidence_name = fields.Char(required=True)
    confirmed = fields.Boolean(string='I checked the allocation and identity against the original records')
    week_ids = fields.One2many('spx.tt.nis.allocation.week', 'wizard_id', string='Contribution Weeks')

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        line = self.env['spx.tt.payroll.run.employee'].browse(values.get('run_employee_id'))
        if line:
            line.check_access('read')
            saved = line._nis_reporting_data()
            identity = saved.get('identity', {})
            values.update(reporting_name=identity.get('name', ''), nis_number=identity.get('nis', ''),
                          birth=identity.get('birth') or False, employed=identity.get('employed') or False,
                          last_worked=identity.get('last_worked') or False)
            rows = saved.get('weeks', [])
            if not rows:
                start, end = line._nis_reporting_bounds()
                rows = [dict(monday=(start+timedelta(days=7*i)).isoformat(), employee=0, employer=0, salary=0)
                        for i in range((end-start).days//7+1)]
            values['week_ids'] = [(0, 0, {key: row[key] for key in ('monday', 'employee', 'employer', 'salary')}) for row in rows]
        return {key: value for key, value in values.items() if key in names}

    def action_confirm(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise AccessError(_('Only a Payroll Manager can verify NIS reporting allocations.'))
        line = self.run_employee_id
        line.check_access('read')
        line.run_id._lock_calculation()
        line.action_verify_nis_allocation()
        if line.company_id not in self.env.companies or line.currency_id.name != 'TTD':
            raise AccessError(_('Use a TTD payroll in an allowed company.'))
        if (not self.confirmed or not (self.reason or '').strip() or not (self.reference or '').strip()
                or not self.evidence or not (self.evidence_name or '').strip() or not (self.reporting_name or '').strip()):
            raise ValidationError(_('Confirm the checked identity and allocation, with a reason, reference and supporting document.'))
        if self.birth > self.employed or (self.last_worked and self.last_worked < self.employed):
            raise ValidationError(_('Check the birth, employment and last-worked dates.'))
        employment_end = (line.locked_identity or {}).get('nis_reporting', {}).get('identity', {}).get('employment_end')
        if employment_end and fields.Date.to_date(employment_end) <= line.run_id.date_end and not self.last_worked:
            raise ValidationError(_('Employment had ended when this payroll was approved. Verify and enter the last date worked.'))
        start, end = line._nis_reporting_bounds()
        rows = []
        seen = set()
        for week in self.week_ids:
            if week.monday in seen or week.monday.weekday() != 0 or not start <= week.monday <= end:
                raise ValidationError(_('Use unique contribution Mondays in the original payroll period.'))
            seen.add(week.monday)
            if any(not math.isfinite(week[key]) for key in ('employee', 'employer', 'salary')):
                raise ValidationError(_('Enter finite contribution and salary amounts.'))
            rows.append(dict(monday=week.monday.isoformat(), employee=line.currency_id.round(week.employee),
                             employer=line.currency_id.round(week.employer), salary=line.currency_id.round(week.salary),
                             treatment='Verified allocation'))
        if not rows:
            raise ValidationError(_('Enter the contribution weeks, including zero-contribution weeks where applicable.'))
        amounts = {code: sum(i.amount for i in line.item_line_ids if i.statutory_code == code)
                   for code in ('employee_nis', 'employer_nis')}
        for key, amount in [('employee', amounts['employee_nis']), ('employer', amounts['employer_nis']), ('salary', line.gross_pay)]:
            if any(r[key] < 0 for r in rows) and amount >= 0:
                raise ValidationError(_('Do not offset a positive allocation with negative weeks. Allocate each saved total without changing its sign.'))
            if any(r[key] > 0 for r in rows) and amount < 0:
                raise ValidationError(_('Allocate a negative correction without positive offsetting weeks.'))
            if not line.currency_id.is_zero(sum(r[key] for r in rows)-amount):
                raise ValidationError(_('Allocated employee NIS, employer NIS and salary must each match the saved payroll totals.'))
        snapshot = dict(version=1, complete=True, reason='', weeks=sorted(rows, key=lambda r:r['monday']),
                        identity=dict(name=self.reporting_name.strip(), nis=(self.nis_number or '').strip(),
                        birth=self.birth.isoformat(), employed=self.employed.isoformat(),
                        last_worked=fields.Date.to_string(self.last_worked) or '', employment_end=employment_end or ''))
        revision = self.env['spx.tt.nis.allocation'].sudo().with_context(tt_nis_allocation=_ALLOCATION).create(dict(
            run_employee_id=line.id, reason=self.reason, reference=self.reference,
            evidence=self.evidence, evidence_name=self.evidence_name, snapshot=snapshot,
            confirmed_by=self.env.user.id, confirmed_at=fields.Datetime.now()))
        line.run_id._record_change(_('NIS reporting allocation verified'),
                                  dict(allocation_id=revision.id, reference=self.reference, reason=self.reason),
                                  line.employee_id.name)
        return {'type': 'ir.actions.act_window_close'}


class NISAllocationWeek(models.TransientModel):
    _name = 'spx.tt.nis.allocation.week'
    _description = 'NIS Reporting Week'
    wizard_id = fields.Many2one('spx.tt.nis.allocation.wizard', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='wizard_id.company_id')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    monday = fields.Date(string='Contribution Monday', required=True)
    employee = fields.Monetary(string='Employee NIS')
    employer = fields.Monetary(string='Employer NIS')
    salary = fields.Monetary(string='Salary Allocation', help='Used only to attribute gross salary to contribution months; not a weekly wage calculation.')
