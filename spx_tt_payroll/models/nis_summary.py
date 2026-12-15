"""NI187 preparation from the same verified contribution months as NI184."""
import base64
import hashlib
import json
import math
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import file_open
from ..reports.ni187_pdf import render_ni187

_INTERNAL = object()
INPUTS = {'employer_name', 'employer_address', 'employer_number', 'employer_phone',
          'balance_bf', 'declarant_name', 'declarant_position', 'verification_note',
          'evidence', 'evidence_name', 'amounts_confirmed', 'revision_reason'}


def fingerprint(source):
    return hashlib.sha256(json.dumps(source, sort_keys=True, default=str).encode()).hexdigest()


def rounded_amount(value, currency):
    amount = float(value or 0)
    if not math.isfinite(amount) or amount < 0:
        raise ValidationError(_('Enter a finite, non-negative amount. Reconcile credits separately with NIB.'))
    return currency.round(amount)


class NISSummary(models.Model):
    _name = 'spx.tt.nis.summary'
    _description = 'NI187 Contribution Summary'
    _order = 'date_from desc, id desc'
    _check_company_auto = True

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id', store=True, depends=['company_id'])
    date_from = fields.Date(string='Contribution Month From', required=True,
        default=lambda self: fields.Date.start_of(fields.Date.context_today(self), 'month'))
    date_to = fields.Date(string='Contribution Month To', required=True,
        default=lambda self: fields.Date.end_of(fields.Date.context_today(self), 'month'))
    state = fields.Selection([('draft', 'In Preparation'), ('ready', 'Ready to Print')], default='draft', readonly=True, copy=False)
    employer_name = fields.Char(required=True)
    employer_address = fields.Text(required=True)
    employer_number = fields.Char(string='Employer NIS Number')
    employer_phone = fields.Char(string='Telephone')
    balance_bf = fields.Monetary(string='Balance Brought Forward', help='Verified opening amount outside the contribution months below. Never repeat contributions already included in this summary.')
    declarant_name = fields.Char(string='Declarant Name')
    declarant_position = fields.Char(string='Declarant Position')
    verification_note = fields.Text(string='Verification Note')
    evidence = fields.Binary(string='Supporting Records', attachment=False)
    evidence_name = fields.Char()
    amounts_confirmed = fields.Boolean(string='I checked the contribution months, opening balance, penalties and interest, including zero amounts')
    month_ids = fields.One2many('spx.tt.nis.summary.month', 'summary_id', copy=False)
    audit_ids = fields.One2many('spx.tt.nis.summary.audit', 'summary_id', readonly=True)
    source = fields.Json(readonly=True, copy=False)
    source_hash = fields.Char(readonly=True, copy=False)
    loaded_by = fields.Many2one('res.users', readonly=True, copy=False)
    loaded_at = fields.Datetime(readonly=True, copy=False)
    verified_by = fields.Many2one('res.users', readonly=True, copy=False)
    verified_at = fields.Datetime(readonly=True, copy=False)
    previous_id = fields.Many2one('spx.tt.nis.summary', readonly=True, copy=False, check_company=True, ondelete='restrict')
    revision_reason = fields.Text(string='Reason for Revision')
    pdf_file = fields.Binary(readonly=True, attachment=False, copy=False)
    pdf_filename = fields.Char(readonly=True, copy=False)
    employee_count = fields.Integer(compute='_compute_totals', string='Employees in Selected Period')
    contributions = fields.Monetary(compute='_compute_totals', string='Contributions Due')
    penalties = fields.Monetary(compute='_compute_totals', string='Penalties')
    interest = fields.Monetary(compute='_compute_totals', string='Interest')
    total_due = fields.Monetary(compute='_compute_totals', string='Total Amount Due')

    @api.depends('date_from', 'date_to', 'employer_name')
    def _compute_name(self):
        for r in self:
            r.name = _('NI187 · %(start)s to %(end)s · %(company)s', start=r.date_from, end=r.date_to, company=r.employer_name or '')

    @api.depends('month_ids.contributions', 'month_ids.penalty', 'month_ids.interest', 'balance_bf', 'source')
    def _compute_totals(self):
        for r in self:
            r.employee_count = len({row['employee_id'] for month in r.source or [] for row in month['rows'] if row['total'] > 0})
            r.contributions = sum(r.month_ids.mapped('contributions'))
            r.penalties = sum(r.month_ids.mapped('penalty'))
            r.interest = sum(r.month_ids.mapped('interest'))
            r.total_due = r.balance_bf + r.contributions + r.penalties + r.interest

    def _employer_values(self, company):
        return dict(employer_name=company.name, employer_address='\n'.join(p for p in (
            company.street, company.street2, company.city, company.state_id.name, company.country_id.name) if p),
            employer_number=company.tt_nis_employer_number or '', employer_phone=company.phone or '')

    @api.model
    def default_get(self, field_names):
        values = super().default_get(field_names)
        company = self.env['res.company'].browse(values.get('company_id') or self.env.context.get('default_company_id') or self.env.company.id)
        if company not in self.env.companies:
            raise AccessError(_('Select an allowed company.'))
        for key, value in self._employer_values(company).items():
            if key in field_names:
                values.setdefault(key, value)
        return values

    @api.onchange('company_id')
    def _onchange_company(self):
        if not self.source_hash:
            self.update(self._employer_values(self.company_id))

    def _manager(self):
        self.check_access('write')
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise AccessError(_('Only a Payroll Manager can prepare or verify NI187.'))
        if any(r.company_id not in self.env.companies for r in self):
            raise AccessError(_('Select an allowed company.'))

    def _lock(self):
        self._manager()
        if self:
            self.flush_recordset()
            self.env.cr.execute('SELECT id FROM spx_tt_nis_summary WHERE id IN %s ORDER BY id FOR UPDATE', [tuple(self.ids)])
            self.env.cr.execute('UPDATE spx_tt_nis_summary SET write_date=write_date WHERE id IN %s', [tuple(self.ids)])
            self.invalidate_recordset()

    def _audit(self, description, details=''):
        self.ensure_one()
        self.env['spx.tt.nis.summary.audit'].sudo().with_context(ni187=_INTERNAL).create(dict(
            summary_id=self.id, description=description, details=details,
            changed_by=self.env.user.id, changed_at=fields.Datetime.now()))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise AccessError(_('Only a Payroll Manager can create NI187 preparations.'))
        if self.env.context.get('ni187') is not _INTERNAL:
            protected = set(self._fields) - INPUTS - {'company_id', 'date_from', 'date_to'}
            if any('default_' + name in self.env.context for name in protected):
                raise UserError(_('Use the preparation and verification actions to create protected report values.'))
        for vals in vals_list:
            # Odoo may send an empty editable one-to-many when saving a new form.
            if 'month_ids' in vals and not vals['month_ids']:
                vals.pop('month_ids')
            if self.env.context.get('ni187') is not _INTERNAL and set(vals) - INPUTS - {'company_id', 'date_from', 'date_to'}:
                raise UserError(_('Create the summary, then use Load Contributions.'))
            company = self.env['res.company'].browse(vals.get('company_id') or self.env.context.get('default_company_id') or self.env.company.id)
            vals.setdefault('company_id', company.id)
            if company not in self.env.companies:
                raise AccessError(_('Select an allowed company.'))
            vals['balance_bf'] = rounded_amount(vals.get('balance_bf', self.env.context.get('default_balance_bf', 0)), company.currency_id)
            for key, value in self._employer_values(company).items():
                vals.setdefault(key, value)
        records = super().create(vals_list)
        for r in records:
            r._audit(_('Preparation created'))
        return records

    def write(self, values):
        self._lock()
        if self.env.context.get('ni187') is _INTERNAL:
            return super().write(values)
        if set(values) - INPUTS - {'company_id', 'date_from', 'date_to', 'month_ids'} or any(r.state != 'draft' for r in self):
            raise UserError(_('Ready summaries are protected. Use Create Revision.'))
        values = dict(values)
        if 'company_id' in values and self.env['res.company'].browse(values['company_id']) not in self.env.companies:
            raise AccessError(_('Select an allowed company.'))
        if 'balance_bf' in values:
            values['balance_bf'] = rounded_amount(values['balance_bf'], self.env.ref('base.TTD'))
        for command in values.get('month_ids', []):
            if (len(self) != 1 or len(command) != 3 or command[0] != 1
                    or command[1] not in self.month_ids.ids or set(command[2]) - {'penalty', 'interest'}):
                raise UserError(_('Only update penalty or interest on this preparation’s existing contribution months.'))
        if set(values) & {'company_id', 'date_from', 'date_to'} and any(self.mapped('source_hash')):
            raise UserError(_('Loaded contribution months are fixed. Create another summary for a different period.'))
        for r in self:
            details = []
            for key, value in values.items():
                if key == 'month_ids':
                    continue  # The month write records its before/after values.
                label = self._fields[key].string
                details.append(_('%s: supporting file replaced', label) if key == 'evidence' else '%s: %s → %s' % (label, r[key] or '', value))
            r._audit(_('Preparation details changed'), '\n'.join(details))
        return super().write(values)

    def unlink(self):
        raise UserError(_('Retain NI187 preparation and revision history.'))

    @api.constrains('date_from', 'date_to', 'company_id', 'balance_bf')
    def _check_scope(self):
        for r in self:
            if (r.date_from.day != 1 or r.date_to != fields.Date.end_of(r.date_to, 'month')
                    or r.date_to < r.date_from or (r.date_to.year-r.date_from.year)*12+r.date_to.month-r.date_from.month >= 24):
                raise ValidationError(_('Select complete contribution months, from one month up to 24 months.'))
            if r.currency_id.name != 'TTD' or r.company_id.currency_id.name != 'TTD':
                raise ValidationError(_('NI187 requires TTD. No automatic currency conversion is allowed.'))
            if not math.isfinite(r.balance_bf) or r.balance_bf < 0:
                raise ValidationError(_('Enter a finite, non-negative opening balance. Reconcile credits separately with NIB.'))

    def _source_data(self):
        self.ensure_one()
        self.check_access('read')
        self._check_scope()
        result = []
        start = self.date_from
        while start <= self.date_to:
            end = fields.Date.end_of(start, 'month')
            report = self.env['spx.tt.payroll.reporting'].create(dict(company_id=self.company_id.id,
                currency_id=self.currency_id.id, report_kind='nis', date_from=start, date_to=end, payroll_status='completed'))
            data = report._report_data()
            if not data['ready']:
                messages = '\n'.join(dict.fromkeys(row['message'] for row in data['checks']))
                raise UserError(_('Resolve the NI184 checks for %(month)s before loading NI187:\n%(checks)s', month=start.strftime('%Y-%m'), checks=messages))
            if data['totals']['total'] <= 0:
                raise UserError(_('No positive contributions are due for %s. Reconcile any nil period separately before preparing NI187.', start.strftime('%Y-%m')))
            # These are plain saved reporting values. No payroll calculation or native HR writes.
            result.append(dict(date_from=start.isoformat(), date_to=end.isoformat(),
                rows=data['rows'], details=data['details'], totals=data['totals']))
            start = end + timedelta(days=1)
        return result

    def action_load(self):
        self.ensure_one()
        self._lock()
        if self.state != 'draft':
            raise UserError(_('Create a revision to reload a ready summary.'))
        source = self._source_data()
        if self.month_ids and any(m.penalty or m.interest for m in self.month_ids):
            raise UserError(_('This preparation has penalty or interest entries. Create a revision so those entries remain in its audit history.'))
        self.month_ids.with_context(ni187=_INTERNAL).unlink()
        self.env['spx.tt.nis.summary.month'].with_context(ni187=_INTERNAL).create([
            dict(summary_id=self.id, date_from=m['date_from'], date_to=m['date_to'],
                 employee_count=sum(row['total'] > 0 for row in m['rows']), contributions=m['totals']['total'],
                 penalty=0, interest=0) for m in source])
        self.with_context(ni187=_INTERNAL).write(dict(source=source, source_hash=fingerprint(source),
            amounts_confirmed=False, loaded_by=self.env.user.id, loaded_at=fields.Datetime.now()))
        self._audit(_('Contributions loaded'), _('Months: %(months)s; contributions: %(amount).2f', months=len(source), amount=self.contributions))
        return True

    def _assert_current(self):
        if not self.source_hash or fingerprint(self._source_data()) != self.source_hash:
            raise UserError(_('The saved NIS source has changed. Create a revision and verify the updated figures.'))

    def _pdf(self):
        phone = ''.join(c for c in self.employer_phone or '' if c.isascii() and c.isdigit())
        if len(phone) == 11 and phone.startswith('1868'): phone = phone[4:]
        elif len(phone) == 10 and phone.startswith('868'): phone = phone[3:]
        registration = (self.employer_number or '').strip()
        if (len(phone) != 7 or len(registration) != 6 or not registration.isascii() or not registration.isdigit()
                or not (self.employer_name or '').strip() or not (self.employer_address or '').strip()
                or not (self.declarant_name or '').strip() or not (self.declarant_position or '').strip()):
            raise UserError(_('Complete the employer name, address, six-digit NIS number, local telephone and declarant name/position.'))
        values = dict(name=self.employer_name, address=self.employer_address, number=registration, phone=phone,
            start=str(self.date_from), end=str(self.date_to), count=self.employee_count, balance=self.balance_bf,
            contributions=self.contributions, penalty=self.penalties, interest=self.interest, total=self.total_due,
            declarant=self.declarant_name, position=self.declarant_position,
            months=[dict(start=str(m.date_from), end=str(m.date_to), contributions=m.contributions,
                         penalty=m.penalty, interest=m.interest, total=m.total, count=m.employee_count) for m in self.month_ids])
        with file_open('spx_tt_payroll/reports/forms/ni187.pdf', 'rb') as stream:
            try:
                return render_ni187(stream.read(), values)
            except (ValueError, UnicodeEncodeError) as error:
                raise UserError(_('A name, address or amount cannot fit the NI187. Check the details before printing; registered names will not be truncated.')) from error

    def action_verify(self):
        self.ensure_one()
        self._lock()
        if self.state != 'draft' or not self.month_ids:
            raise UserError(_('Load the contribution months into a draft preparation first.'))
        self._assert_current()
        if not self.amounts_confirmed or not (self.verification_note or '').strip() or not self.with_context(bin_size=False).evidence or not self.evidence_name:
            raise UserError(_('Check the amounts, attach supporting records and enter a verification note. Zero balances, penalties and interest must also be confirmed.'))
        if self.previous_id and not (self.revision_reason or '').strip():
            raise UserError(_('Enter the reason for this revision.'))
        pdf = self._pdf()
        self.with_context(ni187=_INTERNAL).write(dict(state='ready', verified_by=self.env.user.id,
            verified_at=fields.Datetime.now(), pdf_file=base64.b64encode(pdf),
            pdf_filename='NI187_%s_%s.pdf' % (self.date_from, self.date_to)))
        self._audit(_('Summary verified and locked'), _('Supporting file: %(file)s; SHA256: %(digest)s',
            file=self.evidence_name, digest=hashlib.sha256(base64.b64decode(self.with_context(bin_size=False).evidence)).hexdigest()))
        return True

    def action_print(self):
        self.ensure_one()
        self.check_access('read')
        if self.state != 'ready':
            raise UserError(_('Verify this NI187 summary before printing.'))
        self._assert_current()
        return dict(type='ir.actions.act_url', target='self',
            url='/web/content?model=spx.tt.nis.summary&id=%s&field=pdf_file&filename_field=pdf_filename&download=true' % self.id)

    def action_revision(self):
        self.ensure_one()
        self._lock()
        if not self.source_hash:
            raise UserError(_('Load contributions before creating a revision.'))
        values = {key: self.with_context(bin_size=False)[key] for key in INPUTS - {'revision_reason', 'amounts_confirmed'}}
        values.update(company_id=self.company_id.id, date_from=self.date_from, date_to=self.date_to, previous_id=self.id)
        revision = self.with_context({k: v for k, v in self.env.context.items() if not k.startswith('default_')}).with_context(ni187=_INTERNAL).create(values)
        revision.action_load()
        for month in revision.month_ids:
            old = self.month_ids.filtered(lambda m: m.date_from == month.date_from)
            if old and old.contributions == month.contributions:
                month.write(dict(penalty=old.penalty, interest=old.interest))
        self._audit(_('Revision created'), revision.name)
        return dict(type='ir.actions.act_window', res_model=self._name, res_id=revision.id, view_mode='form', target='current')


class NISSummaryMonth(models.Model):
    _name = 'spx.tt.nis.summary.month'
    _description = 'NI187 Contribution Month'
    _order = 'date_from, id'
    summary_id = fields.Many2one('spx.tt.nis.summary', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='summary_id.company_id', store=True)
    currency_id = fields.Many2one(related='summary_id.currency_id')
    date_from = fields.Date(readonly=True, required=True, string='From')
    date_to = fields.Date(readonly=True, required=True, string='To')
    employee_count = fields.Integer(readonly=True, string='Employees')
    contributions = fields.Monetary(readonly=True, string='Contributions Due')
    penalty = fields.Monetary(string='Penalty')
    interest = fields.Monetary(string='Interest')
    total = fields.Monetary(compute='_compute_total')
    @api.depends('contributions', 'penalty', 'interest')
    def _compute_total(self):
        for r in self: r.total = r.contributions + r.penalty + r.interest
    @api.model_create_multi
    def create(self, values):
        if self.env.context.get('ni187') is not _INTERNAL:
            raise AccessError(_('Use Load Contributions to prepare the monthly rows.'))
        return super().create(values)
    def write(self, values):
        self.mapped('summary_id')._lock()
        self.check_access('write')
        if set(values) - {'penalty', 'interest'} or any(r.summary_id.state != 'draft' for r in self):
            raise UserError(_('Only penalty and interest can be entered on a draft contribution month.'))
        values = {key: rounded_amount(value, self.env.ref('base.TTD')) for key, value in values.items()}
        for r in self:
            r.summary_id._audit(_('Monthly adjustment changed'), '%s\n%s' % (r.date_from,
                '\n'.join('%s: %.2f → %.2f' % (self._fields[k].string, r[k], v) for k,v in values.items())))
        return super().write(values)
    def unlink(self):
        if self.env.context.get('ni187') is not _INTERNAL:
            raise UserError(_('Contribution rows are retained with the summary.'))
        return super().unlink()
    @api.constrains('penalty', 'interest')
    def _check_amounts(self):
        for r in self:
            if any(not math.isfinite(r[k]) or r[k] < 0 for k in ('penalty', 'interest')):
                raise ValidationError(_('Penalty and interest must be finite, non-negative verified amounts.'))


class NISSummaryAudit(models.Model):
    _name = 'spx.tt.nis.summary.audit'
    _description = 'NI187 Preparation History'
    _order = 'id desc'
    summary_id = fields.Many2one('spx.tt.nis.summary', required=True, ondelete='restrict')
    company_id = fields.Many2one(related='summary_id.company_id', store=True)
    description = fields.Char(required=True)
    details = fields.Text()
    changed_by = fields.Many2one('res.users', required=True)
    changed_at = fields.Datetime(required=True)
    @api.model_create_multi
    def create(self, values):
        if self.env.context.get('ni187') is not _INTERNAL:
            raise AccessError(_('NI187 history is recorded automatically.'))
        return super().create(values)
    def write(self, values):
        raise UserError(_('NI187 history is immutable.'))
    def unlink(self):
        raise UserError(_('NI187 history must be retained.'))
