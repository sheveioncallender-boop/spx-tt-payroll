import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import config
from odoo.addons.spx_tt_payroll.lifecycle import APP, BACKUP_PORTAL, BRIDGE, CORE, RETAINED, validate_backup_portal
from odoo.addons.spx_tt_payroll.models.td4_return import bir_number

STEPS = [('company', 'Company'), ('schedule', 'Pay schedule'), ('people', 'Employees and YTD'),
         ('accounts', 'Accounting'), ('review', 'Review'), ('done', 'Complete'), ('existing', 'Established payroll')]
PURGE = object()


class Company(models.Model):
    _inherit = 'res.company'

    tt_setup_step = fields.Selection(STEPS, default='company', required=True, copy=False)
    tt_employer_bir = fields.Char(string='Employer BIR number', copy=False)
    tt_employer_paye = fields.Char(string='Employer PAYE number', copy=False)
    tt_first_pay_date = fields.Date(string='First planned pay date', copy=False)
    tt_opening_basis = fields.Selection([('new', 'No earlier payroll this tax year'),
                                         ('opening', 'Carry forward earlier payroll this tax year')],
                                        string='Opening balances', copy=False)
    tt_roster_checked = fields.Boolean(string='I reviewed the employees, TD1 details and opening balances', copy=False)


class PayrollDashboard(models.TransientModel):
    _inherit = 'spx.tt.payroll.dashboard'

    @api.model
    def action_open_workspace(self):
        if self.env['ir.config_parameter'].sudo().get_param(RETAINED):
            raise UserError(_('Install Trinidad & Tobago Payroll from Apps to reopen retained payroll.'))
        if self.env.company.tt_setup_step not in ('done', 'existing') and self.env.user.has_group('base.group_system'):
            return self.env['spx.tt.payroll.setup.guide'].action_open()
        return self.action_open_dashboard()


class SetupGuide(models.TransientModel):
    _name = 'spx.tt.payroll.setup.guide'
    _description = 'TT Payroll Setup'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    stage = fields.Selection(STEPS[:5], required=True, default='company')
    country_id = fields.Many2one(related='company_id.country_id')
    currency_id = fields.Many2one(related='company_id.currency_id')
    employer_bir = fields.Char(related='company_id.tt_employer_bir', readonly=False)
    employer_paye = fields.Char(related='company_id.tt_employer_paye', readonly=False)
    nis = fields.Char(related='company_id.tt_nis_employer_number', readonly=False)
    centre = fields.Char(related='company_id.tt_nis_service_centre', readonly=False)
    frequency_id = fields.Many2one(related='company_id.tt_payroll_default_frequency_id', readonly=False)
    hours_day = fields.Float(related='company_id.tt_payroll_default_hours_per_day', readonly=False)
    hours_week = fields.Float(related='company_id.tt_payroll_default_hours_per_week', readonly=False)
    weekly_start = fields.Date(related='company_id.tt_week_start', readonly=False)
    fortnight_start = fields.Date(related='company_id.tt_fortnight_start', readonly=False)
    first_pay_date = fields.Date(related='company_id.tt_first_pay_date', readonly=False)
    opening_basis = fields.Selection(related='company_id.tt_opening_basis', readonly=False)
    roster_checked = fields.Boolean(related='company_id.tt_roster_checked', readonly=False)
    accounting_installed = fields.Boolean(compute='_counts')
    roster = fields.Integer(compute='_counts', string='Active payroll employees')
    incomplete = fields.Integer(compute='_counts', string='Employees needing setup')
    opening_count = fields.Integer(compute='_counts', string='Employee opening balances')
    issues = fields.Text(compute='_counts', string='Still to complete')

    @api.depends_context('lang')
    def _compute_display_name(self):
        for guide in self:
            guide.display_name = _('Payroll Setup')

    def _employees(self):
        return self.env['hr.employee'].with_context(active_test=True).search([
            ('company_id', '=', self.company_id.id), ('active', '=', True), ('tt_payroll_status', '=', 'active')])

    def _openings(self):
        year = self.first_pay_date.year if self.first_pay_date else 0
        return self.env['spx.tt.employee.statutory.profile'].search([
            ('employee_id', 'in', self._employees().ids), ('opening_ytd_year', '=', year), ('opening_ytd_date', '!=', False)])

    def _problems(self, stage):
        c = self.company_id
        if stage == 'company':
            missing = [label for value, label in [(c.country_id, _('Country')), (c.street, _('Street')),
                       (c.city, _('City')), (c.phone, _('Company phone')), (self.nis, _('Employer NIS number')),
                       (self.centre, _('NIB service centre'))] if not value]
            if not c.tt_payroll_enabled:
                missing.append(_('Enable TT Payroll in company payroll settings.'))
            try:
                bir_number(self.employer_bir)
            except UserError:
                missing.append(_('A valid employer BIR number'))
            if not re.fullmatch(r'PYE-[0-9]{8}', self.employer_paye or ''):
                missing.append(_('Employer PAYE number in PYE-12345678 format'))
            return missing
        if stage == 'schedule':
            if not self.frequency_id or self.frequency_id.code == 'OFF_CYCLE' or not self.first_pay_date:
                return [_('Select a regular pay frequency and first pay date.')]
            frequencies = set(self._employees().tt_pay_frequency_id.mapped('code')) | {self.frequency_id.code}
            if 'WEEKLY' in frequencies and not self.weekly_start:
                return [_('Enter the weekly cycle reference date.')]
            if 'FORTNIGHTLY' in frequencies and not self.fortnight_start:
                return [_('Enter the fortnightly cycle reference date.')]
        if stage == 'people':
            staff = self._employees()
            problems = []
            if not staff:
                problems.append(_('Add at least one active payroll employee, or return here when the roster is ready.'))
            pending = staff.filtered(lambda e: e._tt_get_payroll_issues() or not e.birthday)
            if pending:
                problems.append(_('Complete payroll setup and birth dates for: %s') % ', '.join(pending.mapped('name')))
            openings = self._openings()
            if not self.opening_basis or not self.roster_checked:
                problems.append(_('Choose the opening-balance treatment and confirm your employee review.'))
            if self.opening_basis == 'opening' and not openings:
                problems.append(_('Enter the prior payroll totals on each affected employee’s PAYE / TD1 profile.'))
            if self.opening_basis == 'new' and openings:
                problems.append(_('Opening balances already exist for the selected tax year. Check the opening-balance treatment.'))
            if self.first_pay_date and any(p.opening_ytd_date >= self.first_pay_date for p in openings):
                problems.append(_('Opening balances must end before the first planned payday.'))
            return problems
        if stage == 'accounts' and 'spx.tt.payroll.account.setup' in self.env:
            cfg = self.env['spx.tt.payroll.account.setup'].search([('company_id', '=', c.id)], limit=1)
            tt_currency = self.env.ref('base.TTD')
            if c.currency_id != tt_currency and self.first_pay_date and not self.env['res.currency.rate'].search_count([
                    ('currency_id', '=', tt_currency.id), ('name', '<=', self.first_pay_date),
                    ('company_id', 'in', [False, c.root_id.id])], limit=1):
                return [_('Enter the dated TTD exchange rate for the first payroll period in Accounting.')]
            if not cfg:
                return [_('Choose the payroll journal, wage expense and wages payable accounts.')]
            try:
                cfg._check_configuration()
                cfg.rule_ids._check_mapping()
            except ValidationError as exc:
                return [str(exc)]
            required = self.env['spx.tt.pay.item'].browse([self.env.ref(CORE + '.pay_item_' + code).id
                for code in ('paye', 'employee_nis', 'health_surcharge', 'employer_nis')])
            staff = self._employees()
            if len(staff.work_contact_id) != len(staff):
                return [_('Assign a distinct work contact to each payroll employee for wage payments.')]
            if staff.filtered(lambda employee: employee.tt_payment_method == 'bank') and not self.env['account.journal'].search_count([
                    ('company_id', '=', c.id), ('type', '=', 'bank')], limit=1):
                return [_('Set up the bank journal for employee payments in Accounting.')]
            recurring = self.env['spx.tt.employee.pay.item'].search([
                ('employee_id', 'in', staff.ids), ('category', 'in', ['deduction', 'employer'])])
            required |= recurring.pay_item_id
            missing = required - cfg.rule_ids.pay_item_id
            if missing:
                return [_('Map accounts and payees for: %s') % ', '.join(missing.mapped('name'))]
        return []

    @api.depends('company_id', 'stage', 'first_pay_date', 'opening_basis', 'roster_checked', 'frequency_id',
                 'employer_bir', 'employer_paye', 'nis', 'centre', 'weekly_start', 'fortnight_start')
    def _counts(self):
        for w in self:
            staff = w._employees()
            w.roster = len(staff)
            w.incomplete = len(staff.filtered(lambda e: e._tt_get_payroll_issues() or not e.birthday))
            w.opening_count = len(w._openings())
            w.accounting_installed = 'spx.tt.payroll.account.setup' in w.env
            stages = [s for s, label in STEPS[:4]] if w.stage == 'review' else [w.stage]
            w.issues = '\n'.join(problem for s in stages for problem in w._problems(s))

    def _current(self):
        self.ensure_one()
        if not self.env.user.has_group('base.group_system') or self.company_id != self.env.company:
            raise AccessError(_('Open payroll setup as an administrator in the selected company.'))

    def _form(self):
        return dict(type='ir.actions.act_window', name=_('Payroll Setup'), res_model=self._name,
                    res_id=self.id, view_mode='form', target='current')

    @api.model
    def action_open(self):
        stage = self.env.company.tt_setup_step
        return self.create({'stage': 'company' if stage in ('done', 'existing') else stage})._form()

    def action_next(self):
        self._current()
        stages = [s for s, label in STEPS[:5]]
        index = stages.index(self.stage)
        # Re-check every prerequisite at finish, including edits in another tab.
        for s in (stages[:4] if self.stage == 'review' else [self.stage]):
            missing = self._problems(s)
            if missing:
                raise UserError('\n'.join(missing))
        if self.stage == 'review':
            self.company_id.tt_setup_step = 'done'
            return self.env['spx.tt.payroll.dashboard'].action_open_dashboard()
        self.stage = stages[index + 1]
        if self.company_id.tt_setup_step not in ('done', 'existing'):
            self.company_id.tt_setup_step = self.stage
        return self._form()

    def action_back(self):
        self._current()
        stages = [s for s, label in STEPS[:5]]
        self.stage = stages[max(0, stages.index(self.stage) - 1)]
        if self.company_id.tt_setup_step not in ('done', 'existing'):
            self.company_id.tt_setup_step = self.stage
        return self._form()

    def action_company(self):
        self._current()
        return dict(type='ir.actions.act_window', res_model='res.company', res_id=self.company_id.id,
                    view_mode='form', target='current')

    def action_employees(self):
        self._current()
        action = self.env['ir.actions.actions']._for_xml_id(CORE + '.action_tt_payroll_employees')
        action.update(domain=[('company_id', '=', self.company_id.id)], context={'default_company_id': self.company_id.id})
        return action

    def action_accounts(self):
        self._current()
        model = 'spx.tt.payroll.account.setup'
        cfg = self.env[model].search([('company_id', '=', self.company_id.id)], limit=1)
        return dict(type='ir.actions.act_window', name=_('Payroll Accounting'), res_model=model, res_id=cfg.id or False,
                    view_mode='form', target='current', context={'default_company_id': self.company_id.id})


class PayrollRemoval(models.TransientModel):
    _name = 'spx.tt.payroll.removal'
    _description = 'Payroll Backup and Removal'

    mode = fields.Selection([('keep', 'Uninstall and keep payroll data'), ('erase', 'Uninstall and erase payroll data')],
                            required=True, default='keep', string='Removal option')
    confirmation = fields.Char(string='Type ERASE PAYROLL')
    database = fields.Char(default=lambda self: self.env.cr.dbname, readonly=True)
    backup_method = fields.Selection([('hosting', 'Hosting backups'), ('odoo', 'Database Manager'),
                                      ('manual', 'Hosting account')], compute='_compute_backup_method')

    def _compute_backup_method(self):
        hosted = self.env['ir.config_parameter'].sudo().get_param(BACKUP_PORTAL)
        for wizard in self:
            wizard.backup_method = 'hosting' if hosted else ('odoo' if config['list_db'] else 'manual')

    def action_open_hosting_backups(self):
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_('Only a Settings administrator can open payroll backup settings.'))
        url = self.env['ir.config_parameter'].sudo().get_param(BACKUP_PORTAL)
        if not url:
            raise UserError(_('Set the hosting backup page under TT Payroll Settings.'))
        validate_backup_portal(url)
        return {'type': 'ir.actions.act_url', 'url': url, 'target': 'new'}

    def action_remove(self):
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_('Only a Settings administrator can remove payroll.'))
        erase = self.mode == 'erase'
        if erase and self.confirmation != 'ERASE PAYROLL':
            raise UserError(_('Type ERASE PAYROLL to remove payroll-owned records for every company in this database.'))
        mod = self.env['ir.module.module'].search([('name', '=', CORE if erase else APP)], limit=1)
        if not mod or mod.state != 'installed':
            raise UserError(_('The payroll workspace is already removed. Install Trinidad & Tobago Payroll to reopen it.'))
        others = mod.downstream_dependencies().filtered(lambda m: m.name not in (APP, CORE, BRIDGE))
        if others:
            raise UserError(_('Another installed app depends on payroll: %s. Review its dependency before removal.') %
                            ', '.join(others.mapped('shortdesc')))
        return mod.with_context(tt_purge_request=PURGE).button_immediate_uninstall()


class Module(models.Model):
    _inherit = 'ir.module.module'

    def button_uninstall_wizard(self):
        if len(self) == 1 and self.name in (APP, CORE) and self.state == 'installed':
            if not self.env.user.has_group('base.group_system'):
                raise AccessError(_('Only a Settings administrator can remove payroll.'))
            return self.env['ir.actions.actions']._for_xml_id(CORE + '.action_payroll_removal')
        return super().button_uninstall_wizard()

    def button_uninstall(self):
        if self.env.context.get('tt_purge_request') is not PURGE and CORE in (self | self.downstream_dependencies()).mapped('name'):
            raise UserError(_('Choose whether to keep or erase records in TT Payroll → Configuration → Backup and Removal.'))
        return super().button_uninstall()
