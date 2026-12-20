from collections import defaultdict
from copy import deepcopy

from odoo import api, Command, fields, models, _
from odoo.exceptions import UserError

from odoo.addons.spx_tt_payroll.models.calculation_security import WORKFLOW
from .refund import STATUTORY

# Only an in-process calculation may exclude the original payment from a replay.
REPLAY = object()


class PayrollRefundWizard(models.TransientModel):
    _name = 'spx.tt.payroll.refund.wizard'
    _description = 'Employee payroll refund'

    run_id = fields.Many2one('spx.tt.payroll.run', required=True, readonly=True)
    company_id = fields.Many2one(related='run_id.company_id')
    currency_id = fields.Many2one(related='run_id.currency_id')
    receipt_id = fields.Many2one('account.bank.statement.line', string='Incoming bank transaction', required=True)
    gross_return = fields.Monetary(string='Gross earnings returned', required=True)

    reference = fields.Char(related='run_id.name')
    receipt_label = fields.Char(related='receipt_id.payment_ref', string='Bank label')
    receipt_amount = fields.Monetary(related='receipt_id.amount', currency_field='currency_id', string='Net received')

    authority_ids = fields.Many2many('res.partner', compute='_compute_authorities')
    authority_receipt_ids = fields.Many2many('account.bank.statement.line', string='Authority bank repayments')

    settlement = fields.Selection([('bank', 'Repaid to company bank'), ('credit', 'Credit issued to employer'),
                                   ('employee', 'Refund issued to employee'), ('pending', 'Awaiting authority decision')],
                                  required=True, default='bank', string='Authority decision')
    credit_input_ids = fields.One2many('spx.tt.payroll.credit.input', 'wizard_id', string='Employer credit notices')

    @api.depends('run_id')
    def _compute_authorities(self):
        for wizard in self:
            wizard.authority_ids = wizard.run_id._refund_remittance_partners() if wizard.run_id else False

    def action_record(self):
        self.ensure_one()
        if self.settlement in ('pending', 'employee'):
            raise UserError(_('Only a repayment to the company or a credit issued to this employer can settle its remittance. A pending claim or personal refund creates no employer credit.'))
        credit = self.settlement == 'credit'
        return self.run_id._record_partial_refund(self.receipt_id, self.gross_return,
            None if credit else self.authority_receipt_ids, self.credit_input_ids if credit else None)


class PartialPayrollRefund(models.Model):
    _inherit = 'spx.tt.payroll.run'

    tt_authority_return_ids = fields.Many2many('account.bank.statement.line', string='Authority bank repayments',
                                                 compute='_compute_authority_returns')

    @api.depends('tt_refund_receipt_id', 'tt_entry_ids.line_ids.matched_credit_ids.credit_move_id')
    def _compute_authority_returns(self):
        for run in self:
            remits = run.tt_entry_ids.line_ids.filtered(lambda line: line.tt_payroll_role == 'remit')
            run.tt_authority_return_ids = (remits.matched_credit_ids.credit_move_id.move_id.statement_line_id
                                           if run.tt_refund_receipt_id else False)

    def _refund_remittance_partners(self):
        remits = self._tt_latest_entry().line_ids.filtered(lambda line: line.tt_payroll_role == 'remit')
        return remits.tt_registered_payment_ids.filtered(lambda p: p.state not in ('canceled', 'rejected')).partner_id

    def action_tt_partial_refund(self):
        self.ensure_one()
        contacts = self.employee_line_ids.employee_id.work_contact_id
        used = self.tt_refund_ids.tt_refund_receipt_id
        candidates = self.env['account.bank.statement.line'].search([
            ('company_id', '=', self.company_id.id), ('amount', '>', 0), ('date', '>=', self.payment_date),
            ('partner_id', 'in', contacts.ids), ('payment_ref', 'ilike', self.name), ('id', 'not in', used.ids)], limit=2)
        authorities = self._refund_remittance_partners()
        returns = self.env['account.bank.statement.line'].search([
            ('company_id', '=', self.company_id.id), ('amount', '>', 0), ('date', '>=', self.payment_date),
            ('partner_id', 'in', authorities.ids), ('payment_ref', 'ilike', self.name),
            ('is_reconciled', '=', False)]) if authorities else self.env['account.bank.statement.line']
        return {'type': 'ir.actions.act_window', 'name': _('Record Employee Refund'),
                'res_model': 'spx.tt.payroll.refund.wizard', 'view_mode': 'form',
                'target': 'new', 'context': {'default_run_id': self.id,
                    'default_receipt_id': candidates.id if len(candidates) == 1 else False,
                    'default_authority_receipt_ids': [Command.set(returns.ids)]}}

    def _completed_allocation_runs(self):
        runs = super()._completed_allocation_runs()
        if self.env.context.get('tt_refund_replay') is REPLAY:
            runs -= self.tt_refund_of_id | self.tt_refund_of_id.tt_refund_ids
        return runs

    def _record_partial_refund(self, receipt, amount, authority_receipts=None, notices=None):
        self._check_refund_access()
        if authority_receipts is None:
            authority_receipts = self.env['account.bank.statement.line']
        authority_receipts.check_access('read')
        receipt.ensure_one()
        receipt.check_access('read')
        existing = self.search([('tt_refund_receipt_id', '=', receipt.id)], limit=1)
        if existing:
            if existing.tt_refund_of_id != self:
                raise UserError(_('This bank return already belongs to another payroll.'))
            return self._tt_account_action(self._name, existing, _('Payroll Refund'))
        currency = self.currency_id
        move = self._tt_latest_entry()
        if (self.state != 'paid' or not self.is_off_cycle or self.tt_refund_of_id or not self.regular_run_id
                or self.tt_ledger_state != 'settled' or move.state != 'posted'
                or move.reversal_move_ids.filtered(lambda m: m.state != 'cancel')
                or self.company_id.currency_id != currency):
            raise UserError(_('Select a paid additional payroll with settled wages and an unreversed accrual.'))
        if (receipt.company_id != self.company_id or receipt.currency_id != currency or receipt.foreign_currency_id
                or receipt.journal_id.type != 'bank' or receipt.move_id.state != 'posted'
                or receipt.amount <= 0 or not receipt.partner_id or self.name not in (receipt.payment_ref or '')
                or receipt.date < self.payment_date or receipt.date.year != self.payment_date.year):
            raise UserError(_('Select a positive same-year bank return from the employee. Include the original payroll number in its label.'))
        original = self._refund_original_lines().filtered(lambda l: l.employee_id.work_contact_id == receipt.partner_id)
        if len(original) != 1:
            raise UserError(_('The return must identify one employee from this additional payroll.'))
        earning = original.item_line_ids.filtered(lambda i: i.category == 'earning' and not currency.is_zero(i.amount))
        if len(earning) != 1 or original.statutory_direction_id:
            raise UserError(_('An item allocation or statutory determination needs a separately reviewed correction.'))
        previous = self.tt_refund_ids.employee_line_ids.filtered(lambda l: l.employee_id == original.employee_id)
        remaining = currency.round(earning.amount + sum(previous.mapped('gross_pay')))
        if currency.compare_amounts(amount, 0) <= 0 or currency.compare_amounts(amount, remaining) > 0:
            raise UserError(_('Enter gross earnings greater than zero and no more than the remaining %s.', remaining))
        if any(line.run_id.payment_date > receipt.date for line in previous):
            raise UserError(_('Record employee returns in bank-date order.'))
        subsequent = self.env['spx.tt.payroll.run.employee'].search_count([
            ('employee_id', '=', original.employee_id.id), ('company_id', '=', self.company_id.id),
            ('run_id.state', 'in', ('approved', 'paid')), ('review_state', 'not in', ('excluded', 'on_hold')),
            ('run_id.payroll_year', '=', self.payroll_year), ('run_id', 'not in', (self | self.tt_refund_ids).ids),
            '|', ('run_id.payment_date', '>', self.payment_date), '&',
            ('run_id.payment_date', '=', self.payment_date), ('run_id', '>', self.id)])
        if subsequent:
            raise UserError(_('A later payroll is already approved for this employee. Review its withholding before adjusting this payment.'))
        wage = move.line_ids.filtered(lambda l: l.tt_payroll_role == 'net' and l.partner_id == receipt.partner_id)
        payments = wage.tt_registered_payment_ids.filtered(lambda p: p.state not in ('canceled', 'rejected'))
        if (len(wage) != 1 or not payments or not wage.reconciled
                or self._tt_counterparts(wage).move_id != payments.move_id
                or any(p.payment_type != 'outbound' or p.journal_id.type != 'bank' or not p.is_matched
                       or not p.reconciled_statement_line_ids or p.date > receipt.date for p in payments)):
            raise UserError(_('Match the original wage payment to its bank withdrawal first.'))
        liquidity, suspense, other = receipt._seek_for_lines()
        counterpart = suspense | other
        if (len(liquidity) != 1 or len(counterpart) != 1 or counterpart.account_id not in
                (receipt.journal_id.suspense_account_id, wage.account_id) or counterpart.matched_credit_ids
                or counterpart.matched_debit_ids or currency.compare_amounts(-counterpart.balance, receipt.amount)
                or currency.compare_amounts(liquidity.balance, receipt.amount)):
            raise UserError(_('Use an unmatched bank receipt or a single open credit on the original wage payable.'))
        correction = self._new_refund(self.payment_date, receipt)
        line = correction._calculate_partial_return(original, earning, remaining, currency.round(amount), previous)
        if currency.compare_amounts(-line.net_pay, receipt.amount):
            raise UserError(_('The net refund after recalculating deductions is %(net).2f. The bank receipt is %(bank).2f.',
                              net=-line.net_pay, bank=receipt.amount))
        line.with_context(tt_payroll_workflow=WORKFLOW).write({
            'locked_summary': line._payslip_summary_values(), 'attendance_confirmed': True, 'review_state': 'reviewed'})
        correction.sudo().with_company(self.company_id)._tt_prepare_accrual()
        adjustment = correction._tt_latest_entry()
        adjustment.write({'date': receipt.date})
        sources = {}
        for entry in adjustment.line_ids:
            booked = move.line_ids.filtered(lambda l: l.tt_payroll_role == entry.tt_payroll_role
                and l.partner_id == entry.partner_id and l.account_id == entry.account_id and l.name == entry.name)
            if not booked:
                raise UserError(_('The refund accounts differ from the original posting. Review the payroll mappings.'))
            if entry.tt_payroll_role == 'remit':
                sources[entry] = booked
        returns = self._authority_return_matches(sources, authority_receipts, receipt, notices)
        adjustment.action_post()
        debit = adjustment.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
        if suspense:
            counterpart.write({'account_id': wage.account_id.id, 'partner_id': wage.partner_id.id, 'date_maturity': receipt.date})
        if counterpart.partner_id != wage.partner_id:
            raise UserError(_('The bank counterpart must identify the original employee.'))
        (debit | counterpart).reconcile()
        for entry, booked in sources.items():
            unpaid = booked.filtered(lambda l: not l.reconciled)
            if unpaid:
                (entry | unpaid).reconcile()
        for (partner, account), bank_returns in returns.items():
            entries = adjustment.line_ids.filtered(lambda l: l.tt_payroll_role == 'remit' and
                l.partner_id == partner and l.account_id == account and not l.reconciled)
            for statement, credit in bank_returns:
                if credit.account_id != account:
                    credit.write({'account_id': account.id, 'partner_id': partner.id, 'date_maturity': statement.date})
                entries |= credit
            entries.reconcile()
        if notices is not None:
            for notice in notices:
                lines = adjustment.line_ids.filtered(lambda line: line.tt_payroll_role == 'remit'
                    and line.partner_id == notice.partner_id and not line.reconciled)
                if currency.compare_amounts(sum(lines.mapped('amount_residual_currency')), notice.amount):
                    raise UserError(_('The credit must equal the outstanding refund journal items.'))
                self.env['spx.tt.payroll.authority.credit'].sudo().create({
                    'correction_id': correction.id, 'partner_id': notice.partner_id.id,
                    'reference': notice.reference.strip().upper(), 'notice_date': notice.notice_date,
                    'amount': notice.amount, 'line_ids': [Command.set(lines.ids)]})
        elif any(not entry.reconciled for entry in sources) or any(not s.is_reconciled for s in authority_receipts):
            raise UserError(_('The statutory refund and its bank repayments must reconcile in full.'))
        if not debit.reconciled or not receipt.is_reconciled:
            raise UserError(_('The refund journal and bank return must reconcile in full.'))
        correction._set_state('paid')
        evidence = dict(source=self.name, correction=correction.name, original_entry=move.name,
                        adjustment=adjustment.name, receipt=receipt.id, gross=amount, net=receipt.amount,
                        authority_returns=[dict(statement=s.id, partner=s.partner_id.id, amount=s.amount)
                                           for s in authority_receipts])
        correction._record_change(_('Employee bank refund matched'), evidence)
        self._record_change(_('Employee bank refund matched'), evidence)
        return self._tt_account_action(self._name, correction, _('Payroll Refund'))

    def _authority_return_matches(self, sources, receipts, employee_receipt, notices=None):
        """Match only cash actually returned to the company. Keep original outgoing matches intact."""
        currency = self.currency_id
        required = defaultdict(float)
        paid_on = {}
        for debit, booked in sources.items():
            if booked._tt_has_unapplied_payment():
                raise UserError(_('Finish the original remittance payment match before recording the refund.'))
            needed = currency.round(debit.balance + sum(booked.mapped('amount_residual')))
            if needed <= 0:
                continue
            key = (debit.partner_id, debit.account_id)
            cleared = 0.0
            for match in booked.matched_debit_ids:
                payment = match.debit_move_id.move_id.origin_payment_id
                if not payment or payment not in booked.tt_registered_payment_ids:
                    continue
                liquidity, payable, _other = payment._seek_for_lines()
                if (payment.state in ('draft', 'canceled', 'rejected') or payment.move_id.state != 'posted'
                        or payment.payment_type != 'outbound' or payment.journal_id.type != 'bank'
                        or payment.currency_id != currency or payment.partner_id != debit.partner_id
                        or match.debit_move_id not in payable or not payment.is_matched
                        or not liquidity or any(not l.reconciled for l in liquidity)):
                    continue
                opposite = self._tt_counterparts(liquidity)
                bank = opposite.move_id.statement_line_id
                if (not bank or any(not l.move_id.statement_line_id for l in opposite)
                        or any(s.amount >= 0 or s.company_id != self.company_id for s in bank)):
                    continue
                cleared += match.credit_amount_currency
                latest = max(bank.mapped('date'))
                paid_on[key] = max(paid_on.get(key, latest), latest)
            if currency.compare_amounts(cleared, needed) < 0:
                raise UserError(_('Match the original %(name)s remittance to its outbound bank transaction first.',
                                  name=debit.partner_id.display_name))
            required[key] += needed

        if notices is not None:
            expected = defaultdict(float)
            for (partner, account), amount in required.items():
                expected[partner] += amount
            if not expected or len(notices) != len(expected) or set(notices.partner_id) != set(expected):
                raise UserError(_('Enter one employer credit notice for each authority with a settled overpayment.'))
            for notice in notices:
                if (not (notice.reference or '').strip() or not notice.notice_date
                        or any(notice.notice_date < date for key, date in paid_on.items() if key[0] == notice.partner_id)
                        or currency.compare_amounts(notice.amount, expected[notice.partner_id])):
                    raise UserError(_('Verify the credit reference, date and authorized amount for %s.', notice.partner_id.display_name))
            return {}
        grouped = defaultdict(list)
        for statement in receipts:
            partner = statement.partner_id
            keys = [k for k in required if k[0] == partner]
            if (len(keys) != 1 or statement == employee_receipt or statement.company_id != self.company_id
                    or statement.journal_id.type != 'bank' or statement.currency_id != currency
                    or statement.foreign_currency_id or statement.move_id.state != 'posted' or statement.amount <= 0
                    or self.name not in (statement.payment_ref or '') or statement.date < paid_on[keys[0]]):
                raise UserError(_('Choose an incoming company bank repayment from the original authority, dated on or after its cleared remittance and labelled with this payroll number.'))
            account = keys[0][1]
            liquidity, suspense, other = statement._seek_for_lines()
            credit = suspense | other
            if (len(liquidity) != 1 or len(credit) != 1
                    or credit.account_id not in (statement.journal_id.suspense_account_id, account)
                    or credit.matched_debit_ids or credit.matched_credit_ids or (other and credit.partner_id != partner)
                    or currency.compare_amounts(liquidity.balance, statement.amount)
                    or currency.compare_amounts(-credit.balance, statement.amount)):
                raise UserError(_('Choose an unallocated bank repayment or an open credit on the original authority account.'))
            grouped[keys[0]].append((statement, credit))
        missing = []
        for key, expected in required.items():
            received = sum(st.amount for st, _credit in grouped.get(key, []))
            if currency.compare_amounts(received, expected):
                missing.append(_('%(name)s: expected %(expected).2f, selected %(received).2f',
                                 name=key[0].display_name, expected=expected, received=received))
        if missing:
            raise UserError(_('The original remittances were paid. Select the corresponding authority bank repayments in %(currency)s.\n%(details)s',
                              currency=currency.name, details='\n'.join(missing)))
        return grouped

    def _calculate_partial_return(self, original, earning, remaining, amount, previous):
        # Replay positive retained earnings under the original pay date and period. Freeze only
        # the difference. PAYE uses its normal marginal calculation and NIS its weekly classes.
        line = self.env['spx.tt.payroll.run.employee'].with_context(tt_refund_replay=REPLAY).create({
            'employee_id': original.employee_id.id, 'run_id': self.id, 'department_id': original.department_id.id})
        item = self.env['spx.tt.payroll.run.item'].with_env(line.env).create({
            'run_employee_id': line.id, 'pay_item_id': earning.pay_item_id.id, 'description': earning.description,
            'category': 'earning', 'calculation_method': 'manual', 'manual_amount': remaining,
            'taxable': earning.taxable, 'exclude_from_paye': earning.exclude_from_paye,
            'nis_applicable': earning.nis_applicable, 'one_off': earning.one_off, 'sequence': earning.sequence})
        line._calculate_statutory_items()
        statutory = line.item_line_ids.filtered(lambda i: i.statutory_code in STATUTORY)
        booked = (original | previous).item_line_ids
        baseline = {code: self.currency_id.round(sum(booked.filtered(lambda i: i.statutory_code == code).mapped('amount')))
                    for code in STATUTORY}
        if any(self.currency_id.compare_amounts(i.amount, baseline[i.statutory_code]) for i in statutory):
            raise UserError(_('The original statutory treatment cannot be reproduced. Review the employee history before posting.'))
        before = line._build_nis_reporting_snapshot()
        item.write({'manual_amount': self.currency_id.round(remaining - amount)})
        line._calculate_statutory_items()
        after = line._build_nis_reporting_snapshot()
        if not before.get('complete') or not after.get('complete'):
            raise UserError(_('Verify the original weekly NIS allocation before recording this refund.'))
        booked_weeks = {}
        for saved_line in original | previous:
            data = saved_line._nis_reporting_data()
            if not data.get('complete'):
                raise UserError(_('Verify the saved weekly NIS allocation on the original payroll and earlier refunds.'))
            for week in data['weeks']:
                totals = booked_weeks.setdefault(week['monday'], dict(salary=0, employee=0, employer=0))
                for key in totals:
                    totals[key] += week[key]
        if set(booked_weeks) != {w['monday'] for w in before['weeks']} or any(
                self.currency_id.compare_amounts(value, week[key]) for week in before['weeks']
                for key, value in booked_weeks[week['monday']].items()):
            raise UserError(_('The weekly allocation differs from the original. Review the contribution weeks first.'))
        prior_weeks = {r['monday']: r for r in before['weeks']}
        for week in after['weeks']:
            for key in ('salary', 'employee', 'employer'):
                week[key] = self.currency_id.round(week[key] - prior_weeks[week['monday']][key])
        deltas = {stat.statutory_code: self.currency_id.round(stat.amount - baseline[stat.statutory_code]) for stat in statutory}
        if self.payment_date != self.tt_refund_receipt_id.date:
            self.write({'payment_date': self.tt_refund_receipt_id.date})
        item.write({'manual_amount': -amount, 'description': _('Refund · %s', earning.description), 'reference': original.run_id.name})
        for stat in statutory:
            delta = deltas[stat.statutory_code]
            if delta > 0:
                raise UserError(_('A refund produces an additional statutory charge. Review the calculation.'))
            stat.write({'calculation_method': 'manual', 'manual_amount': delta, 'reference': original.run_id.name})
        identity = deepcopy(original._payslip_identity())
        identity['nis_reporting'] = after
        line.with_context(tt_payroll_workflow=WORKFLOW).write({'locked_identity': identity})
        return line.with_env(self.env)


class PayrollRefundEmployee(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'

    def _get_ytd_values(self, include_current=False):
        values = super()._get_ytd_values(include_current)
        if self.env.context.get('tt_refund_replay') is REPLAY:
            source = self.run_id.tt_refund_of_id
            excluded = (source | source.tt_refund_ids).employee_line_ids.filtered(lambda l:
                l.employee_id == self.employee_id and l.run_id.state in ('approved', 'paid')
                and l.run_id.payment_date <= self.run_id.payment_date and l.review_state not in ('excluded', 'on_hold'))
            values['taxable'] -= sum(excluded.mapped('taxable_earnings'))
            for code in ('paye', 'employee_nis', 'health_surcharge'):
                values[code] -= sum(excluded.item_line_ids.filtered(lambda i: i.statutory_code == code).mapped('amount'))
            values['period_count'] -= len(excluded)
        return values
