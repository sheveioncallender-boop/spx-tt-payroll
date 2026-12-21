"""Annual certificates are reporting snapshots, never payroll recalculations."""
import base64
import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import file_open

from ..reports.td4_pdf import render_td4, MONEY

_INTERNAL = object()
INCOME = ('remuneration', 'commission', 'allowance_it76', 'travel_allowance',
          'other_allowance', 'previous_income', 'savings_plan')
ANNUAL_INPUTS = (*INCOME, 'td1_deductions', 'travel_dispensation', 'employer_fund',
                'employee_pension', 'weeks_employed', 'hs_high_weeks', 'hs_low_weeks',
                'employee_name', 'employee_address', 'employee_bir', 'employee_nis',
                'verification_note', 'evidence', 'evidence_name')
SOURCE_KEYS = ('gross', 'paye', 'nis', 'hs', 'excluded', 'other', 'employer_other')
CERTIFICATE_TYPES = [('Income', 'Income'), ('Pension', 'Pension'), ('Severance', 'Severance')]
OPENING = ('opening_ytd_date', 'opening_period_count', 'opening_gross',
           'opening_taxable_earnings', 'opening_paye', 'opening_employee_nis', 'opening_health_surcharge')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def source_digest(source):
    # Current HR names are only labels for legacy/opening records. A later
    # native HR rename must not invalidate a verified historical certificate.
    return digest({kind: [{key: value for key, value in row.items()
                           if key not in ('employee_label', 'employee')} for row in source.get(kind, [])]
                   for kind in ('payroll', 'openings')})


def source_totals(source):
    totals = {key: sum(row[key] for row in source.get('payroll', [])) for key in SOURCE_KEYS}
    for row in source.get('openings', []):
        for key, field in {'gross': 'opening_gross', 'paye': 'opening_paye',
                           'nis': 'opening_employee_nis', 'hs': 'opening_health_surcharge'}.items():
            totals[key] += row[field]
        totals['excluded'] += row['opening_gross'] - row['opening_taxable_earnings']
    return totals


def bir_number(value):
    value = (value or '').strip()
    if not re.fullmatch(r'(?:[0-9]{7}|[0-9]{10})', value) or len(set(value)) == 1:
        raise UserError(_('Enter a valid 7 or 10 digit BIR number; repeated placeholder digits are not allowed.'))
    return value.zfill(10)


def csv_text(value):
    # IRD requires unquoted fields. Never let text create rows or columns.
    result = ' '.join(str(value or '').replace(',', ' ').replace('"', ' ').split())
    if result.startswith(('=', '+', '-', '@')):
        raise UserError(_('A name or address starts with a spreadsheet formula character. Correct it before export.'))
    return result


class PayrollTD4Identity(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'

    def _approval_identity(self):
        values = super()._approval_identity()
        employee = self.employee_id
        values['td4_address'] = '\n'.join(str(part) for part in (
            employee.private_street, employee.private_street2, employee.private_city,
            employee.private_state_id.name, employee.private_zip, employee.private_country_id.name) if part)
        return values


class TD4Return(models.Model):
    _name = 'spx.tt.td4.return'
    _description = 'TD4 Certificates and Annual PAYE Return'
    _order = 'income_year desc, id desc'
    _check_company_auto = True

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id', store=True, depends=['company_id'])
    income_year = fields.Integer(required=True, default=lambda self: fields.Date.context_today(self).year)
    source_scope = fields.Selection([('paid', 'Paid payroll'), ('completed', 'Approved and paid — preparation only')],
        required=True, default='paid', string='Include')
    state = fields.Selection([('draft', 'In Preparation'), ('ready', 'Ready to Print / Export')], default='draft', readonly=True, copy=False)
    employer_name = fields.Char(required=True, default=lambda self: self.env.company.name)
    employer_address = fields.Text(required=True, default=lambda self: '\n'.join(p for p in (
        self.env.company.street, self.env.company.street2, self.env.company.city,
        self.env.company.state_id.name, self.env.company.zip, self.env.company.country_id.name) if p))
    employer_bir = fields.Char(string='Employer BIR Number', default=lambda self: self.env.company.tt_employer_bir)
    employer_paye = fields.Char(string='Employer PAYE Number', default=lambda self: self.env.company.tt_employer_paye)
    line_ids = fields.One2many('spx.tt.td4.line', 'return_id', readonly=True, copy=False)
    source_hash = fields.Char(readonly=True, copy=False)
    prepared_by = fields.Many2one('res.users', readonly=True, copy=False)
    prepared_at = fields.Datetime(readonly=True, copy=False)
    finalized_by = fields.Many2one('res.users', readonly=True, copy=False)
    finalized_at = fields.Datetime(readonly=True, copy=False)
    previous_id = fields.Many2one('spx.tt.td4.return', readonly=True, copy=False, check_company=True, ondelete='restrict')
    revision_reason = fields.Text(string='Reason for Revision')
    rounding = fields.Selection([('cents', 'Nearest cent — field specifications'),
        ('whole', 'Nearest whole dollar — document guidelines')], default='cents', required=True, string='CSV Amount Format')
    rounding_reference = fields.Char(string='CSV Format Confirmation',
        help='The IRD guide contains conflicting cent/whole-dollar instructions. Record the current IRD/e-Tax confirmation for the selected format before exporting CSV. PDFs always retain cents.')
    audit_ids = fields.One2many('spx.tt.td4.audit', 'return_id', readonly=True)
    checks = fields.Text(compute='_compute_checks')
    employee_count = fields.Integer(compute='_compute_totals')
    certificate_count = fields.Integer(compute='_compute_totals')
    gross_total = fields.Monetary(string='Gross Earnings', compute='_compute_totals')
    paye_total = fields.Monetary(string='PAYE Deducted', compute='_compute_totals')
    hs_total = fields.Monetary(string='Health Surcharge Deducted', compute='_compute_totals')

    @api.depends('income_year', 'company_id', 'company_id.name')
    def _compute_name(self):
        for record in self:
            record.name = _('TD4 / PAYE %(year)s — %(company)s', year=record.income_year, company=record.company_id.name)

    @api.depends('line_ids.gross_earnings', 'line_ids.paye', 'line_ids.hs', 'line_ids.employee_id')
    def _compute_totals(self):
        for record in self:
            record.employee_count = len(record.line_ids.employee_id)
            record.certificate_count = len(record.line_ids)
            record.gross_total = sum(record.line_ids.mapped('gross_earnings'))
            record.paye_total = sum(record.line_ids.mapped('paye'))
            record.hs_total = sum(record.line_ids.mapped('hs'))

    @api.depends('line_ids.verified_at', 'source_hash', 'source_scope')
    def _compute_checks(self):
        for record in self:
            messages = []
            if record.source_scope != 'paid':
                messages.append(_('Preparation only: approved unpaid payroll cannot be included in final certificates.'))
            if not record.source_hash:
                messages.append(_('Load payroll to prepare the annual employee list.'))
            elif not record.line_ids:
                messages.append(_('No annual employee income was found. This is not a nil return.'))
            pending = len(record.line_ids.filtered(lambda line: not line.verified_at))
            if pending:
                messages.append(_('%s employee certificate(s) need verification.', pending))
            record.checks = '\n'.join(messages)

    def _manager(self):
        self.check_access('write')
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise AccessError(_('Only a Payroll Manager can prepare or verify annual returns.'))
        if any(record.company_id not in self.env.companies for record in self):
            raise AccessError(_('Select an allowed company.'))

    def _lock(self):
        self._manager()
        if self:
            self.env.cr.execute('SELECT id FROM spx_tt_td4_return WHERE id IN %s ORDER BY id FOR UPDATE', [tuple(self.ids)])
            self.env.cr.execute('UPDATE spx_tt_td4_return SET write_date=write_date WHERE id IN %s', [tuple(self.ids)])
            self.invalidate_recordset()

    def _audit(self, description, details=None, evidence=False, evidence_name=False):
        self.ensure_one()
        self.env['spx.tt.td4.audit'].sudo().with_context(tt_td4=_INTERNAL).create({
            'return_id': self.id, 'description': description, 'details': json.loads(json.dumps(details or {}, default=str)),
            'changed_by': self.env.user.id, 'changed_at': fields.Datetime.now(),
            'evidence': evidence, 'evidence_name': evidence_name})

    @api.model_create_multi
    def create(self, values):
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager'):
            raise AccessError(_('Only a Payroll Manager can create annual returns.'))
        if self.env.context.get('tt_td4') is not _INTERNAL:
            protected = {'state', 'source_hash', 'prepared_by', 'prepared_at', 'finalized_by', 'finalized_at', 'previous_id', 'line_ids', 'audit_ids'}
            if any(set(val) & protected for val in values) or any('default_'+name in self.env.context for name in protected):
                raise UserError(_('Create a return, then use Load Payroll.'))
        records = super().create(values)
        for record in records:
            record._audit(_('Annual return created'))
        return records

    def write(self, values):
        self._lock()
        if self.env.context.get('tt_td4') is _INTERNAL:
            return super().write(values)
        allowed = {'company_id', 'income_year', 'source_scope', 'employer_name', 'employer_address',
                   'employer_bir', 'employer_paye', 'revision_reason', 'rounding', 'rounding_reference'}
        if set(values) - allowed or any(record.state != 'draft' for record in self):
            raise UserError(_('Ready annual returns are protected. Use Create Revision to make a correction.'))
        if set(values) & {'company_id', 'income_year', 'source_scope'} and any(self.mapped('source_hash')):
            raise UserError(_('The loaded scope is fixed. Create a new return for a different company, year or payroll status.'))
        before = {record.id: record.read(list(values))[0] for record in self}
        result = super().write(values)
        for record in self:
            record._audit(_('Annual return details changed'), {'before': before[record.id], 'after': values})
        return result

    def unlink(self):
        raise UserError(_('Retain annual return history. Drafts and revisions remain available for audit.'))

    @api.constrains('income_year', 'company_id')
    def _check_scope(self):
        for record in self:
            if record.company_id not in self.env.companies:
                raise AccessError(_('Select an allowed company.'))
            if not 2021 <= record.income_year <= 9999:
                raise ValidationError(_('This TD4 template supports income years from 2021 onwards.'))
            if record.company_id.currency_id.name != 'TTD':
                raise ValidationError(_('Annual Trinidad payroll returns require company currency TTD.'))

    def _source(self):
        """Paid-date scope. Fingerprint all source rows and migration balances."""
        self.ensure_one()
        self.check_access('read')
        self._check_scope()
        domain = [('company_id', '=', self.company_id.id),
                  ('run_id.payment_date', '>=', date(self.income_year, 1, 1)),
                  ('run_id.payment_date', '<=', date(self.income_year, 12, 31)),
                  ('run_id.state', 'in', ['paid'] if self.source_scope == 'paid' else ['approved', 'paid']),
                  ('review_state', 'not in', ['excluded', 'on_hold'])]
        calculations = self.env['spx.tt.payroll.run.employee'].search(domain, order='id')
        sources = []
        for line in calculations:
            if line.currency_id.name != 'TTD':
                raise UserError(_('A selected payroll uses a different currency. No automatic conversion is allowed.'))
            items = line.item_line_ids
            gross = sum(i.amount for i in items if i.category == 'earning')
            deductions = sum(i.amount for i in items if i.category == 'deduction')
            if (not self.currency_id.is_zero(gross-line.gross_pay)
                    or not self.currency_id.is_zero(deductions-line.total_deductions)
                    or not self.currency_id.is_zero(line.net_pay-gross+deductions)):
                raise UserError(_('Payroll %s does not reconcile with its saved items.', line.run_id.name))
            sources.append(dict(id=line.id, employee_id=line.employee_id.id, payroll=line.run_id.name,
                pay_date=str(line.run_id.payment_date), state=line.run_id.state,
                identity=line.locked_identity or {}, employee_label=line.employee_id.name if not line.locked_identity else '',
                gross=line.gross_pay,
                paye=sum(i.amount for i in items if i.statutory_code == 'paye'),
                nis=sum(i.amount for i in items if i.statutory_code == 'employee_nis'),
                hs=sum(i.amount for i in items if i.statutory_code == 'health_surcharge'),
                excluded=sum(i.amount for i in items if i.category == 'earning' and i.exclude_from_paye),
                other=sum(i.amount for i in items if i.category == 'deduction' and i.statutory_code not in ('paye', 'employee_nis', 'health_surcharge')),
                employer_other=sum(i.amount for i in items if i.category == 'employer' and i.statutory_code != 'employer_nis'),
                items=[dict(description=i.description, category=i.category, amount=i.amount,
                            statutory=i.statutory_code, excluded=i.exclude_from_paye) for i in items.sorted('id')]))
        profiles = self.env['spx.tt.employee.statutory.profile'].with_context(active_test=False).search([
            ('company_id', '=', self.company_id.id), ('opening_ytd_year', '=', self.income_year)], order='id')
        openings = []
        for profile in profiles:
            if not any(profile[key] for key in OPENING if key != 'opening_ytd_date'):
                continue
            if any(not math.isfinite(profile[key]) for key in OPENING if key != 'opening_ytd_date'):
                raise UserError(_('Opening balances must contain finite amounts for %s.', profile.employee_id.name))
            if self.currency_id.compare_amounts(profile.opening_taxable_earnings, profile.opening_gross) > 0:
                raise UserError(_('Opening gross pay is missing or below taxable earnings for %s. Complete the original gross balance before preparing the annual return.', profile.employee_id.name))
            cutoff = profile.opening_ytd_date
            if not cutoff or cutoff.year != self.income_year:
                raise UserError(_('Check the opening-balance cutoff for %s.', profile.employee_id.name))
            if any(row['employee_id'] == profile.employee_id.id and row['pay_date'] <= str(cutoff) for row in sources):
                raise UserError(_('Opening balances overlap saved payroll for %s. Reconcile the migration cutoff before preparing TD4.', profile.employee_id.name))
            openings.append(dict(employee_id=profile.employee_id.id, employee=profile.employee_id.name,
                **{key: str(profile[key]) if key == 'opening_ytd_date' else profile[key] for key in OPENING}))
        return {'payroll': sources, 'openings': openings}

    def action_load_payroll(self):
        self = self.with_context({key: value for key, value in self.env.context.items() if not key.startswith('default_')})
        self.ensure_one()
        self._lock()
        if self.state != 'draft':
            raise UserError(_('Create a revision to reload a ready return.'))
        source = self._source()
        if self.line_ids.filtered('verified_at'):
            raise UserError(_('Verified certificates are retained. Create a revision before reloading payroll.'))
        self.line_ids.with_context(tt_td4=_INTERNAL).unlink()
        groups = defaultdict(lambda: {'payroll': [], 'openings': []})
        for kind in ('payroll', 'openings'):
            for row in source[kind]:
                groups[row['employee_id']][kind].append(row)
        for employee_id, data in groups.items():
            rows, openings = data['payroll'], data['openings']
            identity = rows[-1]['identity'] if rows else {}
            totals = {key: sum(row[key] for row in rows) for key in SOURCE_KEYS}
            mapping = {'gross': 'opening_gross', 'paye': 'opening_paye', 'nis': 'opening_employee_nis', 'hs': 'opening_health_surcharge'}
            for key, field in mapping.items():
                totals[key] += sum(o[field] for o in openings)
            totals['excluded'] += sum(o['opening_gross']-o['opening_taxable_earnings'] for o in openings)
            self.env['spx.tt.td4.line'].with_context(tt_td4=_INTERNAL).create(dict(
                return_id=self.id, employee_id=employee_id, source=data,
                employee_name=identity.get('employee') or (rows[-1]['employee_label'] if rows else openings[0]['employee']),
                employee_address=identity.get('td4_address', ''), employee_bir=identity.get('bir', ''),
                employee_nis=identity.get('nis', ''), remuneration=totals['gross'],
                **{'source_'+key: self.currency_id.round(val) for key, val in totals.items()}))
        self.with_context(tt_td4=_INTERNAL).write({'source_hash': source_digest(source),
            'prepared_by': self.env.user.id, 'prepared_at': fields.Datetime.now()})
        self._audit(_('Annual payroll loaded'), {'employees': len(groups), 'source_hash': source_digest(source), 'scope': self.source_scope})
        return True

    def _assert_current(self):
        if not self.source_hash or source_digest(self._source()) != self.source_hash:
            raise UserError(_('Payroll or opening balances have changed since preparation. Reload the draft or create a revision; earlier certificates remain preserved.'))

    def _validate_employer(self):
        bir_number(self.employer_bir)
        if not re.fullmatch(r'PYE-[0-9]{8}', self.employer_paye or ''):
            raise UserError(_('Enter the employer PAYE number as PYE- followed by eight digits.'))
        if not (self.employer_name or '').strip() or not (self.employer_address or '').strip():
            raise UserError(_('Enter the employer name and address.'))

    def _validate_allocations(self):
        """Every annual source amount appears exactly once across income types."""
        self.ensure_one()
        source = self._source()
        expected = defaultdict(lambda: {'payroll': [], 'openings': []})
        for kind in ('payroll', 'openings'):
            for row in source[kind]:
                expected[row['employee_id']][kind].append(row)
        if set(expected) != set(self.line_ids.employee_id.ids):
            raise UserError(_('Annual certificates do not cover the saved employee list. Reload or create a revision.'))
        for employee_id, data in expected.items():
            lines = self.line_ids.filtered(lambda line: line.employee_id.id == employee_id)
            if len(set(lines.mapped('certificate_type'))) != len(lines):
                raise UserError(_('Only one certificate of each income type is allowed per employee.'))
            if any(source_digest(line.source or {}) != source_digest(data) for line in lines):
                raise UserError(_('A certificate no longer matches its saved annual source. Create a revision.'))
            totals = source_totals(data)
            for key in SOURCE_KEYS:
                amounts = lines.mapped('source_' + key)
                if any(not math.isfinite(amount) or amount < 0 for amount in amounts):
                    raise UserError(_('Reconcile negative or invalid annual source amounts before allocating certificates.'))
                if not self.currency_id.is_zero(sum(amounts) - totals[key]):
                    raise UserError(_('Income, Pension and Severance allocations must reconcile with every saved payroll total.'))

    def action_finalize(self):
        self.ensure_one()
        self._lock()
        if self.state != 'draft' or self.source_scope != 'paid':
            raise UserError(_('Only a draft prepared from Paid payroll can be finalized.'))
        self._assert_current()
        self._validate_allocations()
        self._validate_employer()
        if self.previous_id and not (self.revision_reason or '').strip():
            raise UserError(_('Enter the reason for this revision.'))
        if not self.line_ids or any(not line.verified_at for line in self.line_ids):
            raise UserError(_('Verify every employee certificate before finalizing. An empty report is not a nil return.'))
        owners, identities = {}, {}
        for line in self.line_ids:
            number = bir_number(line.employee_bir)
            if owners.setdefault(number, line.employee_id.id) != line.employee_id.id:
                raise UserError(_('Two employees have the same BIR number. Resolve the duplicate before finalizing.'))
            identity = (number, line.employee_nis or '', line.employee_name, line.employee_address)
            if identities.setdefault(line.employee_id.id, identity) != identity:
                raise UserError(_('Use the same verified identity on all certificates for this employee.'))
        for line in self.line_ids:
            line._validate_certificate()
            line._pdf(True)  # Fit check before finalizing, not only when printing.
        self.with_context(tt_td4=_INTERNAL).write({'state': 'ready', 'finalized_by': self.env.user.id, 'finalized_at': fields.Datetime.now()})
        self._audit(_('Annual return finalized'), {'gross': self.gross_total, 'paye': self.paye_total, 'hs': self.hs_total})
        return True

    def action_revision(self):
        self = self.with_context({key: value for key, value in self.env.context.items() if not key.startswith('default_')})
        self.ensure_one()
        self._lock()
        values = self.with_context(bin_size=False).copy_data()[0]
        values.update(previous_id=self.id, revision_reason=False, state='draft', source_hash=False)
        revision = self.with_context(tt_td4=_INTERNAL).create(values)
        revision.action_load_payroll()
        # Keep verified classifications only when source figures are identical.
        old = {employee.id: self.line_ids.filtered(lambda line: line.employee_id == employee)
               for employee in self.line_ids.employee_id}
        for line in revision.line_ids:
            previous = old.get(line.employee_id.id)
            if previous and all(source_digest(cert.source) == source_digest(line.source) for cert in previous):
                line.with_context(tt_td4=_INTERNAL).unlink()
                for cert in previous.with_context(bin_size=False):
                    values = {key: cert[key] for key in ANNUAL_INPUTS}
                    values.update(return_id=revision.id, employee_id=cert.employee_id.id,
                                  certificate_type=cert.certificate_type, source=cert.source)
                    values.update({'source_' + key: cert['source_' + key] for key in SOURCE_KEYS})
                    self.env['spx.tt.td4.line'].with_context(tt_td4=_INTERNAL).create(values)
        self._audit(_('New annual return revision created'), {'revision_id': revision.id})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': revision.id, 'view_mode': 'form', 'target': 'current'}

    def _export_check(self):
        self.ensure_one()
        self.check_access('read')
        if self.state != 'ready' or self.source_scope != 'paid':
            raise UserError(_('Finalize a verified Paid-only return before downloading official certificates or CSV.'))
        self._assert_current()

    def _download(self, content, filename):
        self.check_access('read')
        record = self.env['spx.tt.td4.download'].with_context(tt_td4=_INTERNAL).create({
            'company_id': self.company_id.id, 'data': base64.b64encode(content), 'filename': filename})
        return {'type': 'ir.actions.act_url', 'target': 'self',
            'url': '/web/content?model=spx.tt.td4.download&id=%s&field=data&filename_field=filename&download=true' % record.id}

    def action_editable_pdfs(self):
        self._export_check()
        output = BytesIO()
        with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
            for line in self.line_ids:
                archive.writestr(line._filename() + '.pdf', line._pdf(True))
        return self._download(output.getvalue(), 'TD4_%s_Editable.zip' % self.income_year)

    def action_print_pdfs(self):
        self._export_check()
        from odoo.tools.pdf import PdfReader, PdfWriter
        writer = PdfWriter()
        for line in self.line_ids:
            writer.add_page(PdfReader(BytesIO(line._pdf(False)), strict=False).pages[0])
        output = BytesIO()
        writer.write(output)
        return self._download(output.getvalue(), 'TD4_%s_Print.pdf' % self.income_year)

    def _csv(self):
        self._export_check()
        if not (self.rounding_reference or '').strip():
            raise UserError(_('Record the current IRD/e-Tax confirmation for the CSV amount format. The published guide contains conflicting cent and whole-dollar instructions.'))
        def money(amount):
            places = Decimal('.01') if self.rounding == 'cents' else Decimal('1')
            return format(Decimal(str(amount)).quantize(places, rounding=ROUND_HALF_UP), 'f')
        rows = []
        for line in self.line_ids:
            row = [str(self.income_year), bir_number(self.employer_bir), self.employer_paye,
                bir_number(line.employee_bir), csv_text(line.employee_name), csv_text(line.employee_address),
                line.employee_nis or '', money(line.td1_deductions), str(line.weeks_employed)]
            row += [money(line[key]) for key in INCOME]
            row += [money(line[key]) for key in ('gross_earnings', 'employer_fund', 'travel_dispensation', 'employee_pension', 'nis', 'paye')]
            row += [str(line.hs_weeks), str(line.hs_high_weeks), str(line.hs_low_weeks), money(line.hs), line.certificate_type]
            rows.append(','.join(row))
        content = ('\r\n'.join(rows)+'\r\n').encode('utf-8')
        if len(content) >= 10_000_000:
            raise UserError(_('The IRD supplementary CSV must be smaller than 10 MB.'))
        return content

    def action_csv(self):
        return self._download(self._csv(), 'PAYE_%s_Supplementary.csv' % self.income_year)


class TD4Line(models.Model):
    _name = 'spx.tt.td4.line'
    _description = 'Employee Annual TD4 Certificate'
    _rec_name = 'employee_name'
    _order = 'employee_name, id'
    _check_company_auto = True

    return_id = fields.Many2one('spx.tt.td4.return', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='return_id.company_id', store=True, index=True)
    return_state = fields.Selection(related='return_id.state')
    currency_id = fields.Many2one(related='return_id.currency_id')
    employee_id = fields.Many2one('hr.employee', required=True, ondelete='restrict', check_company=True)
    certificate_type = fields.Selection(CERTIFICATE_TYPES, default='Income', required=True, readonly=True, string='Certificate Type')
    employee_name = fields.Char(required=True, string='Name on Certificate')
    employee_address = fields.Text(string='Residential Address')
    employee_bir = fields.Char(string='Employee BIR Number')
    employee_nis = fields.Char(string='Employee NIS Number')
    source = fields.Json(readonly=True)
    source_gross = fields.Monetary(readonly=True, string='Saved Gross Pay')
    source_paye = fields.Monetary(readonly=True)
    source_nis = fields.Monetary(readonly=True)
    source_hs = fields.Monetary(readonly=True)
    source_excluded = fields.Monetary(readonly=True, string='Saved PAYE-excluded Earnings')
    source_other = fields.Monetary(readonly=True, string='Saved Other Deductions')
    source_employer_other = fields.Monetary(readonly=True, string='Saved Employer Contributions other than NIS')
    source_html = fields.Html(compute='_compute_source_html')
    source_checks = fields.Text(compute='_compute_source_html')
    td1_deductions = fields.Monetary(string='(1) Total Deductions as per TD1')
    weeks_employed = fields.Integer(string='(2) Weeks Employed')
    remuneration = fields.Monetary(string='(3) Remuneration before Deductions')
    commission = fields.Monetary(string='(4) Commissions')
    allowance_it76 = fields.Monetary(string='(5) Taxable Allowances — IT76')
    travel_allowance = fields.Monetary(string='(6) Taxable Travelling Allowance')
    other_allowance = fields.Monetary(string='(6) Other Taxable Allowances')
    previous_income = fields.Monetary(string='(7) Previous Years’ Income Paid this Year')
    savings_plan = fields.Monetary(string='(8) Savings Plan — Company Contributions Withdrawn')
    gross_earnings = fields.Monetary(compute='_compute_figures', store=True, string='(9) Gross Earnings')
    employer_fund = fields.Monetary(string='(10) Employer Approved Fund / Contract — Sect. 134(6)')
    travel_dispensation = fields.Monetary(string='(10) BIR-approved Travelling Dispensation')
    employee_pension = fields.Monetary(string='(11) Employee Approved Pension Fund Contributions')
    nis = fields.Monetary(related='source_nis', string='(12) Employee NIS Deducted')
    paye = fields.Monetary(related='source_paye', string='(13) PAYE Deducted')
    hs = fields.Monetary(related='source_hs', string='(14) Health Surcharge Deducted')
    hs_high_weeks = fields.Integer(string='Weeks at $8.25')
    hs_low_weeks = fields.Integer(string='Weeks at $4.80')
    hs_weeks = fields.Integer(compute='_compute_figures', store=True, string='Total Health Surcharge Weeks')
    difference = fields.Monetary(compute='_compute_figures', string='Unallocated Gross Pay')
    verification_note = fields.Text(string='Verification / Correction Note')
    evidence = fields.Binary(attachment=False, string='Annual Supporting Records')
    evidence_name = fields.Char()
    verified_by = fields.Many2one('res.users', readonly=True, copy=False)
    verified_at = fields.Datetime(readonly=True, copy=False)

    @api.depends(*INCOME, 'travel_dispensation', 'source_gross', 'hs_high_weeks', 'hs_low_weeks')
    def _compute_figures(self):
        for line in self:
            line.gross_earnings = sum(line[key] for key in INCOME)
            line.difference = line.source_gross-line.gross_earnings-line.travel_dispensation
            line.hs_weeks = line.hs_high_weeks+line.hs_low_weeks

    @api.depends('source')
    def _compute_source_html(self):
        for line in self:
            source = line.source or {}
            rows = source.get('payroll', [])
            warnings = []
            if source.get('openings'):
                warnings.append(_('Opening balances are included. Verify their original records and annual classification.'))
            if any(not row['identity'].get('td4_address') for row in rows):
                warnings.append(_('An address was not saved on every payroll. Verify the residential address from annual supporting records.'))
            if any(not row['identity'].get('statutory_identity_version') for row in rows):
                warnings.append(_('Historical statutory identity is incomplete. Any suggested employee name is only a workspace label until verified.'))
            if len({(row['identity'].get('bir'), row['identity'].get('nis')) for row in rows}) > 1:
                warnings.append(_('Saved BIR/NIS identifiers differ between payrolls. Confirm the correct registered identifiers.'))
            if any(row['excluded'] for row in rows):
                warnings.append(_('PAYE-excluded earnings need their own annual classification; exclusion is not approval for a non-taxed benefit.'))
            if any(row[key] < 0 for row in rows for key in ('gross', 'paye', 'nis', 'hs')):
                warnings.append(_('Correction amounts are included. Check their filing year and supporting determination.'))
            line.source_checks = '\n'.join(warnings)
            line.source_html = self.env['ir.qweb']._render('spx_tt_payroll.td4_source_content', {'source': source})

    @api.model_create_multi
    def create(self, values):
        if self.env.context.get('tt_td4') is not _INTERNAL:
            raise AccessError(_('Employee certificates are generated by Load Payroll.'))
        return super().create(values)

    def write(self, values):
        self.check_access('write')
        self.return_id._lock()
        if self.env.context.get('tt_td4') is _INTERNAL:
            return super().write(values)
        if set(values) - set(ANNUAL_INPUTS) or any(line.return_id.state != 'draft' or line.verified_at for line in self):
            raise UserError(_('This certificate is protected. Use Create Revision to correct verified details.'))
        def readable(vals):
            return {key: ('[supporting file updated]' if key == 'evidence' else value) for key, value in vals.items()}
        before = {line.id: readable(line.read(list(values))[0]) for line in self}
        result = super().write(values)
        for line in self:
            line.return_id._audit(_('Employee certificate details changed'), {
                'employee': line.employee_name, 'before': before[line.id], 'after': readable(values)})
        return result

    def unlink(self):
        self.return_id._lock()
        if self.env.context.get('tt_td4') is not _INTERNAL or any(line.verified_at or line.return_id.state != 'draft' for line in self):
            raise UserError(_('Retain certificate history. Use a new revision for corrections.'))
        return super().unlink()

    def _validate_certificate(self):
        self.ensure_one()
        bir_number(self.employee_bir)
        if not (self.employee_name or '').strip() or not (self.employee_address or '').strip():
            raise UserError(_('Enter the employee name and residential address shown on the certificate.'))
        if self.employee_nis and not re.fullmatch(r'[0-9]{9}', self.employee_nis):
            raise UserError(_('An employee NIS number must contain nine digits, including leading zeros.'))
        for key in MONEY | {'source_gross'}:
            if not math.isfinite(self[key]) or self[key] < 0:
                raise UserError(_('Annual certificate amounts must be finite and non-negative. Reconcile correction payrolls before exporting.'))
        for key in ('weeks_employed', 'hs_high_weeks', 'hs_low_weeks', 'hs_weeks'):
            if not 0 <= self[key] <= 52:
                raise UserError(_('IRD annual week counts must be between 0 and 52. Verify exceptional years against IRD instructions.'))
        if self.certificate_type == 'Income' and not self.weeks_employed:
            raise UserError(_('An Income TD4 needs at least one week employed. Confirm employment weeks from the original records.'))
        if not self.currency_id.is_zero(self.difference):
            raise UserError(_('TD4 earnings plus approved travelling dispensation must reconcile with saved gross pay. Reclassify the amounts without changing payroll totals.'))
        if not self.currency_id.is_zero(self.hs-self.hs_high_weeks*8.25-self.hs_low_weeks*4.8):
            raise UserError(_('Health Surcharge week counts do not reconcile with the saved deduction. Check the actual weeks and rates, including supplementary payments.'))
        if not (self.verification_note or '').strip() or not self.evidence or not self.evidence_name:
            raise UserError(_('Attach the annual supporting records and explain the verification: identity, TD1 deductions, employment/HS weeks, income classification and any opening balances or corrections.'))

    def action_open(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form', 'target': 'current'}

    def action_verify(self):
        self.ensure_one()
        self.return_id._lock()
        if self.return_id.state != 'draft' or self.verified_at:
            raise UserError(_('This certificate has already been verified.'))
        self.return_id._assert_current()
        self.return_id._validate_allocations()
        self._validate_certificate()
        self.with_context(tt_td4=_INTERNAL).write({'verified_by': self.env.user.id, 'verified_at': fields.Datetime.now()})
        self.return_id._audit(_('Employee certificate verified'), {'employee': self.employee_name,
            'certificate_type': self.certificate_type,
            'gross': self.gross_earnings, 'paye': self.paye, 'nis': self.nis, 'hs': self.hs,
            'note': self.verification_note, 'evidence_name': self.evidence_name,
            'evidence_sha256': hashlib.sha256(base64.b64decode(self.with_context(bin_size=False).evidence)).hexdigest()})
        return True

    def _pdf(self, editable):
        self.ensure_one()
        values = {key: self[key] for key in MONEY | {'weeks_employed', 'hs_weeks', 'hs_high_weeks', 'hs_low_weeks'}}
        values.update(year=self.return_id.income_year, employee_block=self.employee_name.upper()+'\n'+self.employee_address.upper(),
            employer_block=self.return_id.employer_name.upper()+'\n'+self.return_id.employer_address.upper(),
            employee_bir=bir_number(self.employee_bir), employee_nis=self.employee_nis or '',
            employer_bir=bir_number(self.return_id.employer_bir), employer_paye=self.return_id.employer_paye)
        try:
            template = 'td4_severance.pdf' if self.certificate_type == 'Severance' else 'td4.pdf'
            with file_open('spx_tt_payroll/reports/forms/' + template, mode='rb') as source:
                return render_td4(source.read(), values, editable, pension=self.certificate_type == 'Pension')
        except (ValueError, UnicodeError) as error:
            raise UserError(_('Cannot fill the official TD4 form: %s', str(error))) from error

    def _filename(self):
        suffix = '' if self.certificate_type == 'Income' else '_' + self.certificate_type
        return 'TD4_%s_%s%s' % (self.return_id.income_year, bir_number(self.employee_bir), suffix)

    def action_allocate_types(self):
        self.ensure_one()
        self.return_id._manager()
        lines = self.return_id.line_ids.filtered(lambda line: line.employee_id == self.employee_id)
        if self.return_id.state != 'draft' or lines.filtered('verified_at'):
            raise UserError(_('Create a revision before changing verified income types.'))
        values = {'return_id': self.return_id.id, 'employee_id': self.employee_id.id}
        for line in lines.filtered(lambda line: line.certificate_type != 'Income'):
            values.update({line.certificate_type.lower() + '_' + key: line['source_' + key] for key in SOURCE_KEYS})
        wizard = self.env['spx.tt.td4.allocation'].with_context({key: value for key, value in self.env.context.items()
            if not key.startswith('default_')}).create(values)
        return {'type': 'ir.actions.act_window', 'name': _('Allocate Pension / Severance'),
                'res_model': wizard._name, 'res_id': wizard.id,
                'view_mode': 'form', 'target': 'new'}

    def action_editable_pdf(self):
        self.ensure_one()
        self.check_access('read')
        self.return_id._export_check()
        return self.return_id._download(self._pdf(True), self._filename() + '_Editable.pdf')

    def action_print_pdf(self):
        self.ensure_one()
        self.check_access('read')
        self.return_id._export_check()
        return self.return_id._download(self._pdf(False), self._filename() + '_Print.pdf')


class TD4Audit(models.Model):
    _name = 'spx.tt.td4.audit'
    _description = 'Annual Return Change History'
    _order = 'id desc'
    return_id = fields.Many2one('spx.tt.td4.return', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='return_id.company_id', store=True, index=True)
    description = fields.Char(required=True)
    details = fields.Json()
    evidence = fields.Binary(attachment=False, readonly=True, string='Supporting Records')
    evidence_name = fields.Char(readonly=True)
    changed_by = fields.Many2one('res.users', required=True, ondelete='restrict')
    changed_at = fields.Datetime(required=True)
    @api.model_create_multi
    def create(self, values):
        if self.env.context.get('tt_td4') is not _INTERNAL:
            raise AccessError(_('Annual return history is recorded automatically.'))
        return super().create(values)
    def write(self, values):
        raise UserError(_('Annual return history is immutable.'))
    def unlink(self):
        raise UserError(_('Annual return history must be retained.'))


class TD4Download(models.TransientModel):
    _name = 'spx.tt.td4.download'
    _description = 'Private Annual Return Download'
    company_id = fields.Many2one('res.company', required=True)
    data = fields.Binary(attachment=False, readonly=True)
    filename = fields.Char(readonly=True)
    @api.model_create_multi
    def create(self, values):
        if self.env.context.get('tt_td4') is not _INTERNAL:
            raise AccessError(_('Use the annual return download buttons.'))
        return super().create(values)
    def write(self, values):
        raise UserError(_('Generate a new download from the annual return.'))
