from odoo import api, fields, models, _
from odoo.exceptions import UserError


class EmployerCreditInput(models.TransientModel):
    _name = 'spx.tt.payroll.credit.input'
    _description = 'Authority notice for an employer credit'

    wizard_id = fields.Many2one('spx.tt.payroll.refund.wizard', required=True, ondelete='cascade')
    partner_id = fields.Many2one('res.partner', string='Authority', required=True)
    reference = fields.Char(string='Employer credit notice', required=True)
    notice_date = fields.Date(required=True)
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    amount = fields.Monetary(string='Authorized credit', required=True)


class EmployerCredit(models.Model):
    _name = 'spx.tt.payroll.authority.credit'
    _description = 'Payroll authority credit issued to the employer'
    _rec_name = 'reference'
    _order = 'notice_date, id'

    correction_id = fields.Many2one('spx.tt.payroll.run', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='correction_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='correction_id.currency_id')
    partner_id = fields.Many2one('res.partner', string='Authority', required=True, ondelete='restrict')
    reference = fields.Char(required=True)
    notice_date = fields.Date(required=True)
    amount = fields.Monetary(string='Authorized', required=True)
    line_ids = fields.Many2many('account.move.line', string='Credit journal items')
    remaining = fields.Monetary(string='Available', compute='_compute_usage')
    applied_run_ids = fields.Many2many('spx.tt.payroll.run', compute='_compute_usage', string='Applied to')

    _unique_notice = models.Constraint('UNIQUE(company_id, partner_id, reference)',
                                       'This authority credit notice was already recorded.')

    @api.depends('line_ids.amount_residual_currency', 'line_ids.matched_credit_ids.credit_move_id')
    def _compute_usage(self):
        for notice in self:
            notice.remaining = sum(notice.line_ids.mapped('amount_residual_currency'))
            others = notice.line_ids.matched_credit_ids.credit_move_id.move_id.tt_payroll_run_id
            notice.applied_run_ids = others - notice.correction_id.tt_refund_of_id


class CreditPayrollRun(models.Model):
    _inherit = 'spx.tt.payroll.run'

    tt_credit_ids = fields.One2many('spx.tt.payroll.authority.credit', 'correction_id', string='Employer credits')

    tt_applied_credit = fields.Monetary(string='Employer credits applied', compute='_compute_applied_credit')

    @api.depends('tt_entry_ids.line_ids.matched_debit_ids.debit_move_id')
    def _compute_applied_credit(self):
        for run in self:
            dues = run._tt_latest_entry().line_ids.filtered(lambda line: line.tt_payroll_role == 'remit')
            matches = dues.matched_debit_ids
            credit_lines = self.env['spx.tt.payroll.authority.credit'].sudo().search([
                ('company_id', '=', run.company_id.id), ('line_ids', 'in', matches.debit_move_id.ids)]).line_ids
            run.tt_applied_credit = sum(match.credit_amount_currency for match in matches
                if match.debit_move_id in credit_lines and match.debit_move_id.move_id.tt_payroll_run_id.tt_refund_of_id != run)

    def _tt_available_credit_pairs(self, dues):
        if not dues or self.tt_refund_of_id:
            return
        notices = self.env['spx.tt.payroll.authority.credit'].sudo().search([
            ('company_id', '=', self.company_id.id), ('currency_id', '=', self.currency_id.id),
            ('partner_id', 'in', dues.partner_id.ids), ('notice_date', '<=', self.payment_date),
            ('correction_id.tt_refund_of_id.date_end', '<', self.date_start),
            ('line_ids.reconciled', '=', False)])
        for notice in notices:
            for debit in notice.line_ids.filtered(lambda line: line.amount_residual_currency > 0):
                for due in dues.filtered(lambda line: line.partner_id == debit.partner_id
                                         and line.account_id == debit.account_id and line.name == debit.name
                                         and line.amount_residual_currency < 0):
                    yield debit, due

    def action_tt_remit(self):
        self.ensure_one()
        if not self.env.user.has_group('account.group_account_user'):
            raise UserError(_('Accounting access is required to register a remittance.'))
        self.check_access('read')
        self.sudo()._lock_calculation()
        move = self._tt_latest_entry()
        if move.state != 'posted' or move.reversal_move_ids.filtered(lambda rev: rev.state != 'cancel'):
            return super().action_tt_remit()
        dues = move.line_ids.filtered(lambda line: line.tt_payroll_role == 'remit' and line.credit and not line.reconciled)
        if dues._tt_has_unapplied_payment():
            raise UserError(_('Match or cancel the existing remittance payment first.'))
        applied = 0
        for debit, due in self._tt_available_credit_pairs(dues):
            if debit.reconciled or due.reconciled:
                continue
            before = due.amount_residual_currency
            (debit.with_env(self.env) | due).reconcile()
            applied += due.amount_residual_currency - before
        if applied:
            self._record_change(_('Employer remittance credit applied'), {'amount': self.currency_id.round(applied),
                                                                          'entry': move.name})
            if all(line.reconciled for line in dues):
                return {'type': 'ir.actions.client', 'tag': 'reload'}
        return super().action_tt_remit()
