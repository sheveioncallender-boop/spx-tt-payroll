from copy import deepcopy

from odoo import fields, models, _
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

    def action_record(self):
        self.ensure_one()
        return self.run_id._record_partial_refund(self.receipt_id, self.gross_return)


class PartialPayrollRefund(models.Model):
    _inherit = 'spx.tt.payroll.run'

    def action_tt_partial_refund(self):
        self.ensure_one()
        contacts = self.employee_line_ids.employee_id.work_contact_id
        used = self.tt_refund_ids.tt_refund_receipt_id
        candidates = self.env['account.bank.statement.line'].search([
            ('company_id', '=', self.company_id.id), ('amount', '>', 0), ('date', '>=', self.payment_date),
            ('partner_id', 'in', contacts.ids), ('payment_ref', 'ilike', self.name), ('id', 'not in', used.ids)], limit=2)
        return {'type': 'ir.actions.act_window', 'name': _('Record Employee Refund'),
                'res_model': 'spx.tt.payroll.refund.wizard', 'view_mode': 'form',
                'target': 'new', 'context': {'default_run_id': self.id,
                    'default_receipt_id': candidates.id if len(candidates) == 1 else False}}

    def _completed_allocation_runs(self):
        runs = super()._completed_allocation_runs()
        if self.env.context.get('tt_refund_replay') is REPLAY:
            runs -= self.tt_refund_of_id | self.tt_refund_of_id.tt_refund_ids
        return runs

    def _record_partial_refund(self, receipt, amount):
        self._check_refund_access()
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
        # Verify the original accounts even if the payroll configuration has changed since payment.
        for entry in adjustment.line_ids:
            original_entries = move.line_ids.filtered(lambda l: l.tt_payroll_role == entry.tt_payroll_role
                and l.partner_id == entry.partner_id and l.account_id == entry.account_id and l.name == entry.name)
            if not original_entries:
                raise UserError(_('The refund accounts differ from the original posting. Review the payroll mappings.'))
            if entry.tt_payroll_role == 'remit' and currency.compare_amounts(
                    entry.balance, -sum(original_entries.mapped('amount_residual'))) > 0:
                raise UserError(_('Part of this remittance was already settled. Review the authority credit before posting.'))
        adjustment.action_post()
        debit = adjustment.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
        if suspense:
            counterpart.write({'account_id': wage.account_id.id, 'partner_id': wage.partner_id.id, 'date_maturity': receipt.date})
        if counterpart.partner_id != wage.partner_id:
            raise UserError(_('The bank counterpart must identify the original employee.'))
        (debit | counterpart).reconcile()
        for entry in adjustment.line_ids.filtered(lambda l: l.tt_payroll_role == 'remit'):
            source = move.line_ids.filtered(lambda l: l.tt_payroll_role == 'remit' and l.name == entry.name
                and l.account_id == entry.account_id and l.partner_id == entry.partner_id and not l.reconciled)
            (entry | source).reconcile()
        if not debit.reconciled or not receipt.is_reconciled:
            raise UserError(_('The refund journal and bank return must reconcile in full.'))
        correction._set_state('paid')
        evidence = dict(source=self.name, correction=correction.name, original_entry=move.name,
                        adjustment=adjustment.name, receipt=receipt.id, gross=amount, net=receipt.amount)
        correction._record_change(_('Employee bank refund matched'), evidence)
        self._record_change(_('Employee bank refund matched'), evidence)
        return self._tt_account_action(self._name, correction, _('Payroll Refund'))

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
