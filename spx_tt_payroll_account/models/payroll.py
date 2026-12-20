from collections import defaultdict

from odoo import api, fields, models, Command, _
from odoo.exceptions import UserError

from .ledger import GENERATE


class PayrollRun(models.Model):
    _inherit = 'spx.tt.payroll.run'

    tt_entry_ids = fields.One2many('account.move', 'tt_payroll_run_id', string='Journal Entries')
    tt_entry_count = fields.Integer(compute='_compute_accounting', compute_sudo=True)
    tt_payment_count = fields.Integer(compute='_compute_accounting', compute_sudo=True)
    tt_pending_payment_count = fields.Integer(compute='_compute_accounting', compute_sudo=True)
    tt_wages_due = fields.Monetary(string='Wages to register', compute='_compute_accounting', compute_sudo=True)
    tt_remit_due = fields.Monetary(string='Remittances to register', compute='_compute_accounting', compute_sudo=True)
    tt_ledger_state = fields.Selection([
        ('none', 'No entry'), ('legacy', 'Historical payroll'), ('zero', 'Zero payroll'), ('draft', 'Draft entry'),
        ('posted', 'Wages outstanding'), ('registered', 'Awaiting settlement'), ('settled', 'Wages settled'),
        ('reversed', 'Reversal'), ('review', 'Review settlement'), ('rejected', 'Rejected wage payment'),
    ], string='Accounting status', compute='_compute_accounting', compute_sudo=True)

    tt_remit_pending_bank = fields.Boolean(compute='_compute_accounting', compute_sudo=True)

    tt_wages_bank = fields.Monetary(string='Wages to bank-match', compute='_compute_accounting', compute_sudo=True)
    tt_remit_bank = fields.Monetary(string='Remittances to bank-match', compute='_compute_accounting', compute_sudo=True)

    def _tt_bank_amount(self, lines):
        # Allocate a grouped payment to the payroll lines it actually settled.
        # Count only statement matches; a manual write-off cannot clear this counter.
        allocated = defaultdict(float)
        for line in lines:
            for match in line.matched_debit_ids:
                payment = match.debit_move_id.move_id.origin_payment_id
                if payment and payment.journal_id.type == 'bank' and payment.state not in ('canceled', 'rejected'):
                    allocated[payment] += match.credit_amount_currency
            for match in line.matched_credit_ids:
                payment = match.credit_move_id.move_id.origin_payment_id
                if payment and payment.journal_id.type == 'bank' and payment.state not in ('canceled', 'rejected'):
                    allocated[payment] += match.debit_amount_currency
        amount = 0.0
        for payment, share in allocated.items():
            liquidity = payment._seek_for_lines()[0]
            principal = sum(abs(line.amount_currency) for line in liquidity)
            matched = 0.0
            for line in liquidity:
                matched += sum(match.credit_amount_currency for match in line.matched_debit_ids
                               if match.debit_move_id.move_id.statement_line_id)
                matched += sum(match.debit_amount_currency for match in line.matched_credit_ids
                               if match.credit_move_id.move_id.statement_line_id)
            fraction = min(1.0, matched / principal) if principal else 0.0
            amount += share * (1.0 - fraction)
        return self.currency_id.round(amount)

    @api.depends('tt_ledger_state', 'tt_remit_due', 'tt_remit_pending_bank')
    def _compute_next_step(self):
        super()._compute_next_step()

    def _workflow_step(self):
        if self.state in ('approved', 'paid'):
            ledger = self.tt_ledger_state
            if ledger == 'draft':
                return _('Review Journal Entry'), 'account.group_account_user'
            if ledger == 'posted':
                return _('Register Wage Payment'), 'account.group_account_user'
            if ledger == 'rejected':
                return _('Reopen Rejected Wages'), 'account.group_account_user'
            if ledger == 'registered':
                return _('Reconcile Wage Payment'), 'account.group_account_user'
            if ledger == 'reversed' or (ledger == 'none' and self.state == 'approved'):
                return _('Review Payroll Accounting'), 'account.group_account_manager'
            if ledger == 'review':
                return _('Review Payroll Accounting'), 'account.group_account_user'
            if self.state == 'paid' and ledger == 'settled':
                if self.tt_remit_due:
                    return _('Register Remittance'), 'account.group_account_user'
                if self.tt_remit_pending_bank:
                    return _('Reconcile Remittance'), 'account.group_account_user'
        return super()._workflow_step()

    def _tt_pending_bank_payments(self, lines):
        payments = self._tt_counterparts(lines).move_id.origin_payment_id | lines.tt_registered_payment_ids
        return payments.filtered(lambda payment: payment.journal_id.type == 'bank'
                                 and payment.state not in ('canceled', 'rejected')
                                 and (not payment.is_matched or not payment.reconciled_statement_line_ids))

    def action_tt_bank_matching(self):
        self.ensure_one()
        self.check_access('read')
        role = 'remit' if self.state == 'paid' else 'net'
        lines = self._tt_latest_entry().line_ids.filtered(lambda line: line.tt_payroll_role == role)
        journals = self._tt_pending_bank_payments(lines).journal_id
        if len(journals) == 1:
            return journals.open_action()
        return self.action_tt_payments()

    def _tt_latest_entry(self):
        return self.tt_entry_ids.sorted('id')[-1:]

    def _tt_has_amounts(self):
        return any(not self.currency_id.is_zero(i.amount) for i in self.employee_line_ids.filtered(
            lambda l: l.review_state not in ('on_hold', 'excluded')).item_line_ids)

    @staticmethod
    def _tt_counterparts(lines):
        return lines.matched_debit_ids.debit_move_id | lines.matched_credit_ids.credit_move_id

    def _tt_rejected_wage_payments(self, wages):
        payments = wages.tt_registered_payment_ids._tt_wage_transfers()
        return payments.filtered(lambda p: p.state == 'rejected' and p.move_id.state == 'posted'
                                 and not p.move_id.reversal_move_ids.filtered(lambda r: r.state == 'posted'))

    def action_tt_reopen_rejected_wages(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('account.group_account_user'):
            raise UserError(_('An accountant must reopen the rejected wage payment.'))
        wages = self._tt_latest_entry().line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
        payments = self._tt_rejected_wage_payments(wages)
        payments.check_access('write')
        payments._tt_reopen_rejected_wages()
        return True

    @api.depends('state', 'tt_entry_ids.state', 'tt_entry_ids.reversal_move_ids.state',
                 'tt_entry_ids.line_ids.tt_registered_payment_ids.move_id.line_ids.amount_residual_currency',
                 'tt_entry_ids.line_ids.matched_debit_ids.debit_move_id.move_id.origin_payment_id.move_id.line_ids.amount_residual_currency',
                 'tt_entry_ids.line_ids.tt_registered_payment_ids.state',
                 'tt_entry_ids.line_ids.tt_registered_payment_ids.move_id.reversal_move_ids.state',
                 'tt_entry_ids.line_ids.tt_registered_payment_ids.is_reconciled',
                 'tt_entry_ids.line_ids.tt_registered_payment_ids.is_matched',
                 'tt_entry_ids.line_ids.tt_registered_payment_ids.reconciled_statement_line_ids',
                 'tt_entry_ids.line_ids.amount_residual_currency', 'tt_entry_ids.line_ids.amount_residual', 'tt_entry_ids.line_ids.tt_payroll_role',
                 'tt_entry_ids.line_ids.matched_debit_ids.debit_move_id.move_id.origin_payment_id.is_matched',
                 'tt_entry_ids.line_ids.matched_debit_ids.debit_move_id.move_id.origin_payment_id.reconciled_statement_line_ids')
    def _compute_accounting(self):
        for run in self:
            move = run._tt_latest_entry()
            wages = move.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
            remit = move.line_ids.filtered(lambda l: l.tt_payroll_role == 'remit')
            run.tt_wages_bank = run._tt_bank_amount(wages) if move.state == 'posted' else 0
            run.tt_remit_bank = run._tt_bank_amount(remit) if move.state == 'posted' else 0
            run.tt_remit_pending_bank = bool(run._tt_pending_bank_payments(remit))
            run.tt_pending_payment_count = len(run._tt_pending_bank_payments(wages | remit))
            run.tt_entry_count = len(run.tt_entry_ids)
            run.tt_payment_count = len(run._tt_counterparts(wages | remit).move_id.origin_payment_id | (wages | remit).tt_registered_payment_ids)
            run.tt_wages_due = -sum(wages.mapped('amount_residual_currency')) if move.state == 'posted' else 0
            run.tt_remit_due = -sum(min(0, value) for value in remit.mapped('amount_residual_currency')) if move.state == 'posted' else 0
            rejected = run._tt_rejected_wage_payments(wages) if move.state == 'posted' else self.env['account.payment']
            if rejected:
                # Their original postings can still mask wages owed until Finance reopens them.
                matches = wages.matched_debit_ids.filtered(lambda m: m.debit_move_id.move_id.origin_payment_id in rejected)
                run.tt_wages_due += sum(matches.mapped('credit_amount_currency'))
            if not move:
                state = 'legacy' if run.state == 'paid' else 'none'
                if run.state == 'approved' and not run._tt_has_amounts():
                    state = 'zero'
            elif move.reversal_move_ids.filtered(lambda m: m.state != 'cancel') or move.state == 'cancel':
                state = 'reversed'
            elif move.state == 'draft':
                state = 'draft'
            elif rejected:
                state = 'rejected'
            elif any(not l.reconciled for l in wages):
                state = 'review' if run.state == 'paid' or wages._tt_has_unapplied_payment() else 'posted'
            else:
                counterparts = run._tt_counterparts(wages)
                payments = counterparts.move_id.origin_payment_id
                exchange_moves = (wages.matched_debit_ids | wages.matched_credit_ids).exchange_move_id
                if any(not l.move_id.statement_line_id and not l.move_id.origin_payment_id
                       and l.move_id not in exchange_moves for l in counterparts):
                    state = 'review'
                elif any(p.state in ('draft', 'canceled', 'rejected') or not p.is_matched
                         or (p.journal_id.type == 'bank' and not p.reconciled_statement_line_ids) for p in payments):
                    state = 'review' if run.state == 'paid' else 'registered'
                else:
                    state = 'settled'
            run.tt_ledger_state = state

    def _tt_prepare_accrual(self):
        self.ensure_one()
        if not self._tt_has_amounts():
            return
        cfg = self.env['spx.tt.payroll.account.setup'].search([('company_id', '=', self.company_id.id)], limit=1)
        if not cfg:
            raise UserError(_('Finance must configure Payroll Accounting for %s before approving payroll.', self.company_id.name))
        cfg._check_configuration()
        mappings = {rule.pay_item_id.id: rule for rule in cfg.rule_ids}
        amounts = defaultdict(float)
        currency = self.currency_id
        ledger_currency = self.company_id.currency_id
        rate = 1.0
        if currency != ledger_currency:
            dated_rate = self.env['res.currency.rate'].search_count([
                ('currency_id', '=', currency.id), ('name', '<=', self.date_end),
                ('company_id', 'in', [False, self.company_id.root_id.id])], limit=1)
            if not dated_rate:
                raise UserError(_('Finance must enter a dated %s exchange rate on or before %s. No journal entry was created.',
                                  currency.name, self.date_end))
            rate = currency._get_conversion_rate(currency, ledger_currency, self.company_id, self.date_end)
        employees = self.employee_line_ids.filtered(lambda l: l.review_state not in ('on_hold', 'excluded'))
        payees = employees.filtered(lambda l: not currency.is_zero(l.net_pay)).employee_id
        if len(payees.work_contact_id) != len(payees):
            raise UserError(_('Every payable employee needs a distinct work contact for wage payments.'))
        for employee in employees:
            person = employee.employee_id.work_contact_id
            if not person:
                raise UserError(_('Set the work contact on employee %s before posting payroll.', employee.employee_id.name))
            for item in employee.item_line_ids:
                if currency.is_zero(item.amount):
                    continue
                rule = mappings.get(item.pay_item_id.id)
                if rule:
                    rule._check_mapping()
                elif item.category != 'earning':
                    raise UserError(_('Map %s in Payroll Accounting before approving this run.', item.pay_item_id.name))
                label = item.pay_item_id.name
                if item.category in ('earning', 'employer'):
                    account = rule.debit_id if rule else cfg.wage_account_id
                    amounts[('expense', account.id, False, label)] += item.amount
                if item.category in ('deduction', 'employer'):
                    recover = rule.credit_id.account_type != 'liability_payable'
                    partner = person if recover else rule.partner_id
                    amounts[('recovery' if recover else 'remit', rule.credit_id.id, partner.id, label)] -= item.amount
            amounts[('net', cfg.net_account_id.id, person.id, _('Net wages · %s', employee.employee_id.name))] -= employee.net_pay
        if not currency.is_zero(sum(currency.round(value) for value in amounts.values())):
            raise UserError(_('The approved payroll does not balance to the cent. Review the employee totals.'))
        vals, signature = [], []
        for (role, account_id, partner_id, label), amount in amounts.items():
            foreign = currency.round(amount)
            balance = ledger_currency.round(foreign * rate)
            if currency.is_zero(foreign):
                continue
            account = self.env['account.account'].browse(account_id)
            if not account.active or (account.currency_id and account.currency_id != currency):
                raise UserError(_('Select an active payroll account compatible with %s for %s.', currency.name, label))
            maturity = self.payment_date if account.account_type in ('liability_payable', 'asset_receivable') else False
            vals.append(Command.create({'name': label, 'account_id': account_id, 'partner_id': partner_id,
                                        'tt_payroll_role': role, 'date_maturity': maturity,
                                        'currency_id': currency.id, 'amount_currency': foreign,
                                        'debit': max(0.0, balance), 'credit': max(0.0, -balance)}))
            signature.append([account_id, partner_id or 0, role, balance, currency.id, foreign, str(maturity or '')])
        rounding = -ledger_currency.round(sum(line[3] for line in signature))
        if rounding:
            rounding_account = (self.company_id.expense_currency_exchange_account_id if rounding > 0 else
                                self.company_id.income_currency_exchange_account_id)
            if not rounding_account:
                raise UserError(_('Configure the currency exchange gain and loss accounts for payroll conversion rounding.'))
            vals.append(Command.create({'name': _('Payroll currency rounding'), 'account_id': rounding_account.id,
                                        'tt_payroll_role': 'rounding', 'currency_id': ledger_currency.id,
                                        'amount_currency': rounding, 'debit': max(0, rounding), 'credit': max(0, -rounding)}))
            signature.append([rounding_account.id, 0, 'rounding', rounding, ledger_currency.id, rounding, ''])
        if not vals:
            raise UserError(_('The payroll contains offsetting lines with no ledger balance. Review it before approval.'))
        self.env['account.move'].with_context({}, allowed_company_ids=[self.company_id.id], tt_payroll_generate=GENERATE).create({
            'move_type': 'entry', 'journal_id': cfg.journal_id.id, 'company_id': self.company_id.id,
            'date': self.date_end, 'ref': self.name, 'tt_payroll_run_id': self.id,
            'line_ids': vals, 'tt_payroll_snapshot': {'company': self.company_id.id,
                'journal': cfg.journal_id.id, 'fx_date': str(self.date_end) if currency != ledger_currency else False,
                'lines': sorted(signature)},
        })

    def action_approve(self):
        result = super().action_approve()
        for run in self.filtered(lambda item: item.state == 'approved'):
            # Approval and its draft entry commit together. Finance posts the entry separately.
            run.sudo().with_company(run.company_id)._tt_prepare_accrual()
        return result

    def action_tt_prepare_entry(self):
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group('account.group_account_manager'):
            raise UserError(_('An Accounting Administrator must prepare a historical or replacement entry.'))
        self._lock_calculation()
        if self.state != 'approved':
            raise UserError(_('An entry can only be prepared for an approved unpaid run.'))
        move = self._tt_latest_entry()
        if move and not move.reversal_move_ids.filtered(lambda m: m.state == 'posted'):
            return self.action_tt_entries()
        self.sudo().with_company(self.company_id)._tt_prepare_accrual()
        return self.action_tt_entries()

    def action_mark_paid(self):
        self._lock_calculation()
        for run in self:
            if run.tt_ledger_state not in ('settled', 'zero'):
                raise UserError(_('Post the payroll entry and settle all employee wages in Accounting first. Bank payments require a statement match.'))
        return super().action_mark_paid()

    def _tt_account_action(self, model, records, title):
        self.ensure_one()
        self.check_access('read')
        records.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': title, 'res_model': model,
                'view_mode': 'form' if len(records) == 1 else 'list,form',
                'res_id': records.id if len(records) == 1 else False, 'domain': [('id', 'in', records.ids)]}

    def action_tt_entries(self):
        moves = self.tt_entry_ids | self.tt_entry_ids.reversal_move_ids
        return self._tt_account_action('account.move', moves, _('Payroll Journal Entries'))

    def action_tt_liabilities(self):
        lines = self._tt_latest_entry().line_ids.filtered(lambda l: l.tt_payroll_role in ('remit', 'recovery'))
        action = self._tt_account_action('account.move.line', lines, _('Payroll Liabilities and Recoveries'))
        action.update(view_mode='list,form', res_id=False, context={'group_by': 'partner_id', 'create': False})
        return action

    def action_tt_payments(self):
        lines = self.tt_entry_ids.line_ids.filtered(lambda l: l.tt_payroll_role in ('net', 'remit'))
        payments = self._tt_counterparts(lines).move_id.origin_payment_id | lines.tt_registered_payment_ids
        pending = self._tt_pending_bank_payments(self._tt_latest_entry().line_ids & lines)
        action = self._tt_account_action('account.payment', payments, _('Payroll Payments'))
        if pending and len(payments) > 1:
            action['search_view_id'] = (self.env.ref('spx_tt_payroll_account.payroll_payment_search').id, 'Payroll payments')
            action['context'] = {'search_default_payroll_bank_matching': 1, 'payroll_pending_ids': pending.ids}
        return action

    def _tt_settle(self, role):
        self.ensure_one()
        self.check_access('read')
        move = self._tt_latest_entry()
        move.check_access('read')
        if move.state != 'posted' or move.reversal_move_ids.filtered(lambda m: m.state != 'cancel'):
            raise UserError(_('Post the payroll journal entry before registering payment.'))
        lines = move.line_ids.filtered(lambda l: l.tt_payroll_role == role and not l.reconciled and (role != 'remit' or l.credit))
        if role == 'net' and self._tt_rejected_wage_payments(move.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')):
            raise UserError(_('Reopen the rejected wage payment before registering its replacement.'))
        if not lines:
            raise UserError(_('There are no outstanding amounts to pay.'))
        if lines._tt_has_unapplied_payment():
            raise UserError(_('Open Payments and match or cancel the existing payment before creating another.'))
        action = lines.action_register_payment()
        payment_date = self.payment_date if role == 'net' else max(self.payment_date, fields.Date.context_today(self))
        action['context'] = dict(action['context'], default_payment_date=payment_date)
        return action

    def action_tt_pay_wages(self):
        return self._tt_settle('net')

    def action_tt_remit(self):
        return self._tt_settle('remit')
