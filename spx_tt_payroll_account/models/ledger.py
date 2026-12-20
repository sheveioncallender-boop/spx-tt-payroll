from odoo import api, fields, models, _, Command
from odoo.exceptions import UserError
from odoo.addons.base.models.res_bank import sanitize_account_number

# Only the approved payroll workflow can bind an entry to a run.
GENERATE = object()
LINK_FIELDS = {'tt_payroll_run_id', 'tt_payroll_snapshot'}


class AccountMove(models.Model):
    _inherit = 'account.move'

    tt_payroll_run_id = fields.Many2one('spx.tt.payroll.run', string='TT Payroll Run', index='btree_not_null',
                                        readonly=True, copy=False, ondelete='restrict')
    tt_payroll_snapshot = fields.Json(readonly=True, copy=False, groups='base.group_no_one')

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('tt_payroll_generate') is not GENERATE:
            if any(vals.get(key) for vals in vals_list for key in LINK_FIELDS) or any(
                    self.env.context.get('default_' + key) for key in LINK_FIELDS):
                raise UserError(_('Create payroll entries from the payroll run.'))
        return super().create(vals_list)

    def write(self, vals):
        if LINK_FIELDS.intersection(vals):
            raise UserError(_('The source of a payroll journal entry is permanent.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_payroll_history(self):
        if self.filtered('tt_payroll_run_id'):
            raise UserError(_('Keep the payroll entry for audit. Reverse a posted entry to correct it.'))

    def button_draft(self):
        if self.filtered(lambda m: m.tt_payroll_run_id or (m.state == 'posted' and m.reversed_entry_id.tt_payroll_run_id)):
            raise UserError(_('Use Reverse Entry to correct a posted payroll.'))
        return super().button_draft()

    def button_cancel(self):
        if self.filtered(lambda m: m.tt_payroll_run_id or (m.state == 'posted' and m.reversed_entry_id.tt_payroll_run_id)):
            raise UserError(_('Use Reverse Entry to correct a posted payroll.'))
        return super().button_cancel()

    def _tt_signature(self):
        self.ensure_one()
        return sorted([[line.account_id.id, line.partner_id.id or 0, line.tt_payroll_role or '',
                        self.company_currency_id.round(line.balance), line.currency_id.id,
                        line.currency_id.round(line.amount_currency), str(line.date_maturity or '')]
                       for line in self.line_ids])

    def _tt_check_reversible(self):
        if self.filtered(lambda move: move.reversed_entry_id.tt_payroll_run_id):
            raise UserError(_('Create a replacement from the payroll run instead of reversing its reversal.'))
        for move in self.filtered('tt_payroll_run_id'):
            if move.tt_payroll_run_id.tt_refund_receipt_id or move.tt_payroll_run_id.tt_refund_ids.tt_refund_receipt_id:
                raise UserError(_('This payroll has a bank-linked refund. Use the original payroll to return any remaining amount.'))
            if move.reversal_move_ids.filtered(lambda rev: rev.state != 'cancel'):
                raise UserError(_('A reversal already exists for this payroll entry.'))
            if any(line.matched_debit_ids or line.matched_credit_ids for line in move.line_ids):
                raise UserError(_('Undo payroll payment and recovery matches before reversing the accrual.'))

    def _reverse_moves(self, default_values_list=None, cancel=False):
        self._tt_check_reversible()
        return super()._reverse_moves(default_values_list, cancel)

    def _post(self, soft=True):
        for move in self.filtered('tt_payroll_run_id'):
            snap = move.sudo().tt_payroll_snapshot
            if (move.move_type != 'entry' or move.journal_id.id != snap['journal']
                    or (snap.get('fx_date') and str(move.date) != snap['fx_date'])
                    or move.company_id.id != snap['company'] or move._tt_signature() != snap['lines']):
                raise UserError(_('Restore the approved payroll accounts, amounts, partners and due dates before posting.'))
        # The reversal wizard can also schedule a reversal for a later date.
        for move in self.filtered(lambda m: m.reversed_entry_id.tt_payroll_run_id):
            original = move.reversed_entry_id
            if (original.reversal_move_ids - move).filtered(lambda other: other.state == 'posted'):
                raise UserError(_('A posted reversal already exists for this payroll.'))
            def totals(lines, sign):
                result = {}
                for line in lines:
                    key = (line.account_id.id, line.partner_id.id, line.currency_id.id)
                    amount, foreign = result.get(key, (0, 0))
                    result[key] = (line.company_currency_id.round(amount + sign * line.balance),
                                   line.currency_id.round(foreign + sign * line.amount_currency))
                return result
            if totals(move.line_ids, -1) != totals(original.line_ids, 1):
                raise UserError(_('The reversal must exactly offset the payroll accounts, partners and amounts.'))
            if any(line.matched_debit_ids or line.matched_credit_ids for line in original.line_ids):
                raise UserError(_('Undo payroll payment and recovery matches before posting the reversal.'))
        return super()._post(soft)


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    tt_source_line_ids = fields.Many2many('account.move.line', 'spx_tt_payment_source_line_rel',
                                          'payment_id', 'line_id', copy=False, readonly=True, check_company=True)

    @api.model_create_multi
    def create(self, vals_list):
        if any(v.get('tt_source_line_ids') for v in vals_list) or self.env.context.get('default_tt_source_line_ids'):
            raise UserError(_('Payroll records the payment source when Finance registers payment.'))
        return super().create(vals_list)

    def write(self, vals):
        if 'tt_source_line_ids' in vals and self.env.context.get('tt_payroll_generate') is not GENERATE:
            raise UserError(_('The source of a registered payroll payment is permanent.'))
        return super().write(vals)

    @api.constrains('partner_bank_id', 'partner_id', 'tt_source_line_ids')
    def _tt_check_wage_beneficiaries(self):
        for pay in self.filtered(lambda p: p.payment_type == 'outbound' and p.tt_source_line_ids):
            bank = pay.tt_source_line_ids._tt_wage_beneficiary(pay.partner_id)
            if bank and pay.partner_bank_id != bank:
                raise UserError(_('The recipient bank account for %s must match the approved payroll.', pay.partner_id.display_name))

    def _tt_wage_transfers(self):
        return self.filtered(lambda p: p.payment_type == 'outbound' and p.journal_id.type == 'bank'
                             and p.tt_source_line_ids.filtered(lambda line: line.tt_payroll_role == 'net'))

    def _tt_reopen_rejected_wages(self):
        for pay in self._tt_wage_transfers().sorted('id'):
            sources = pay.tt_source_line_ids
            sources.flush_recordset()
            self.env.cr.execute('SELECT id FROM account_move_line WHERE id IN %s ORDER BY id FOR UPDATE',
                                [tuple(sources.ids)])
            pay.flush_recordset()
            self.env.cr.execute('SELECT id FROM account_payment WHERE id = %s FOR UPDATE', [pay.id])
            pay.invalidate_recordset(['state', 'move_id'])
            move = pay.move_id
            if pay.state != 'rejected' or move.state != 'posted':
                continue
            self.env.cr.execute('SELECT id FROM account_move_line WHERE move_id = %s ORDER BY id FOR UPDATE', [move.id])
            move.invalidate_recordset(['reversal_move_ids'])
            reversals = move.reversal_move_ids.filtered(lambda r: r.state != 'cancel')
            if reversals:
                if len(reversals) == 1 and reversals.state == 'posted':
                    continue
                raise UserError(_('Review the existing reversal of %s in Accounting before retrying.', pay.display_name))
            liquidity, counterpart, writeoff = pay._seek_for_lines()
            move.line_ids.invalidate_recordset(['matched_debit_ids', 'matched_credit_ids'])
            matched = counterpart.matched_debit_ids.debit_move_id | counterpart.matched_credit_ids.credit_move_id
            if (not liquidity or not counterpart or writeoff or matched - sources
                    or any(line.tt_payroll_role != 'net' for line in sources)
                    or liquidity.matched_debit_ids or liquidity.matched_credit_ids
                    or liquidity.account_id == pay.journal_id.default_account_id):
                raise UserError(_('Review %s in Accounting. A bank match, write-off or other settlement needs attention before this wage can be retried.', pay.display_name))
            move._reverse_moves([{'date': max(pay.date, fields.Date.context_today(pay)),
                                  'ref': _('Rejected wage payment %s', pay.display_name)}], cancel=True)

    def action_reject(self):
        result = super().action_reject()
        self._tt_reopen_rejected_wages()
        return result


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    tt_registered_payment_ids = fields.Many2many('account.payment', 'spx_tt_payment_source_line_rel',
                                                 'line_id', 'payment_id', readonly=True, copy=False)

    tt_payroll_role = fields.Selection([('expense', 'Expense'), ('net', 'Employee pay'),
                                        ('remit', 'Remittance'), ('recovery', 'Employee recovery'),
                                        ('rounding', 'Currency rounding')],
                                       readonly=True, copy=False)

    def _tt_wage_beneficiary(self, partner):
        wages = self.filtered(lambda line: line.tt_payroll_role == 'net')
        bank_model = self.env['res.partner.bank']
        if not wages:
            return bank_model
        expected = bank_model
        for line in wages:
            # Finance can settle this posted source without independent access to HR.
            people = line.move_id.tt_payroll_run_id.sudo().employee_line_ids.filtered(
                lambda p: p.employee_id.work_contact_id.id == line.partner_id.id and p.review_state not in ('excluded', 'on_hold'))
            if len(people) != 1 or line.partner_id != partner:
                raise UserError(_('Review the employee and payee on the posted wage for %s.', line.partner_id.display_name))
            if people.payment_method != 'bank':
                continue
            bank = bank_model.with_company(line.company_id).search([
                ('partner_id', '=', partner.id), ('company_id', 'in', [False, line.company_id.id]),
                ('sanitized_acc_number', '=', sanitize_account_number(people.bank_account_number))], limit=1)
            if (not bank or not bank.acc_holder_name or not bank.bank_id or
                    bank.bank_id.name.strip().casefold() != (people.bank_name or '').strip().casefold()):
                raise UserError(_('On the contact for %s, add the bank and account from the approved payroll, then register the wage again.', partner.display_name))
            expected |= bank
        if len(expected) > 1:
            raise UserError(_('Register wages with different approved bank accounts separately.'))
        return expected

    def _tt_has_unapplied_payment(self):
        # An unreconciled transfer may already have left the bank. Keep its link
        # until Finance matches it again or explicitly cancels the payment.
        for payment in self.tt_registered_payment_ids.filtered(lambda p: p.state not in ('canceled', 'rejected')):
            if payment.state == 'draft' or any(not l.reconciled for l in payment._seek_for_lines()[1]):
                return True
        return False

    def write(self, vals):
        if 'tt_registered_payment_ids' in vals:
            raise UserError(_('Manage payroll payments through the payment wizard.'))
        protected = {'account_id', 'partner_id', 'move_id', 'balance', 'debit', 'credit',
                     'amount_currency', 'currency_id', 'date_maturity', 'tt_payroll_role'}
        if protected.intersection(vals) and any(
                line.move_id.state == 'posted' and (line.move_id.tt_payroll_run_id or line.move_id.reversed_entry_id.tt_payroll_run_id)
                for line in self):
            raise UserError(_('Reverse the payroll journal entry to change posted payroll lines.'))
        return super().write(vals)


class PaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    def _init_payments(self, to_process, edit_mode=False):
        for batch in to_process:
            lines = batch['to_reconcile']
            if not lines.filtered(lambda line: line.move_id.tt_payroll_run_id):
                continue
            vals = batch['create_vals']
            if vals.get('payment_type') == 'outbound':
                bank = lines._tt_wage_beneficiary(self.env['res.partner'].browse(vals['partner_id']))
                if bank:
                    if vals.get('partner_bank_id') and vals['partner_bank_id'] != bank.id:
                        raise UserError(_('Select the recipient bank account from the approved payroll for %s.', bank.partner_id.display_name))
                    vals['partner_bank_id'] = bank.id
            currency = self.env['res.currency'].browse(vals['currency_id'])
            # Native Odoo handles conversion between payment and source currencies.
            # For a same-currency payroll batch, decline stale partial or excess amounts.
            if all(line.currency_id == currency for line in lines):
                outstanding = abs(sum(lines.mapped('amount_residual_currency')))
                if currency.compare_amounts(vals['amount'], outstanding) > 0:
                    raise UserError(_('The payment exceeds the outstanding payroll balance. Reopen the payment wizard.'))
        result = super()._init_payments(to_process, edit_mode)
        for batch in to_process:
            source = batch['to_reconcile'].filtered(lambda line: line.move_id.tt_payroll_run_id)
            if source:
                batch['payment'].with_context(tt_payroll_generate=GENERATE).write({
                    'tt_source_line_ids': [Command.set(source.ids)]})
        return result

    def _create_payments(self):
        lines = self.line_ids.filtered(lambda line: line.move_id.tt_payroll_run_id)
        if lines:
            # Two open payment dialogs must never spend the same payroll balance.
            lines.flush_recordset()
            self.env.cr.execute('SELECT id FROM account_move_line WHERE id IN %s ORDER BY id FOR UPDATE', [tuple(lines.ids)])
            lines.invalidate_recordset(['amount_residual', 'reconciled'])
            if any(line.reconciled or line.move_id.state != 'posted' or line.tt_payroll_role not in ('net', 'remit')
                   or line.move_id.reversal_move_ids.filtered(lambda m: m.state != 'cancel') for line in lines):
                raise UserError(_('Reopen the payment from the run to use the current unpaid payroll lines.'))
            statutory = lines.filtered(lambda line: line.tt_payroll_role == 'remit')
            if any(line.debit for line in statutory):
                raise UserError(_('Apply employer credits to the next remittance from Payroll.'))
            for run in statutory.move_id.tt_payroll_run_id:
                dues = statutory.filtered(lambda line: line.move_id.tt_payroll_run_id == run)
                if next(run._tt_available_credit_pairs(dues), None):
                    raise UserError(_('Reopen Register Remittance from Payroll to apply the available employer credit.'))
            if lines._tt_has_unapplied_payment():
                raise UserError(_('Match or cancel the existing payroll payment before registering another.'))
            if self.payment_difference_handling == 'reconcile' and not self.currency_id.is_zero(self.payment_difference):
                raise UserError(_('Keep the remaining payroll balance open when making a partial payment.'))
        payments = super()._create_payments()
        if lines:
            for payment in payments:
                if not payment.move_id or not payment.outstanding_account_id:
                    raise UserError(_('Configure an outstanding payments account on the selected payment method.'))
                if payment.journal_id.type == 'bank' and payment.outstanding_account_id == payment.journal_id.default_account_id:
                    raise UserError(_('Use a separate outstanding payments account so Finance can match the bank statement.'))
        return payments


class PayrollBatchReport(models.Model):
    _inherit = 'ir.actions.report'

    def _get_rendering_context(self, report, docids, data):
        if report.model == 'account.batch.payment' and docids:
            # Older manual payroll batches can lack native beneficiary details.
            # Do not print a transfer instruction with a template's sample account.
            self.env[report.model].browse(docids).payment_ids._tt_check_wage_beneficiaries()
        return super()._get_rendering_context(report, docids, data)
