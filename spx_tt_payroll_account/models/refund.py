from copy import deepcopy

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.addons.spx_tt_payroll.models.calculation_security import INTERNAL, WORKFLOW


REFUND_LINKS = {'tt_refund_of_id', 'tt_refund_ids', 'tt_refund_receipt_id'}
STATUTORY = {'paye': 'deduction', 'employee_nis': 'deduction', 'health_surcharge': 'deduction', 'employer_nis': 'employer'}


class PayrollRefund(models.Model):
    _inherit = 'spx.tt.payroll.run'

    tt_refund_of_id = fields.Many2one('spx.tt.payroll.run', string='Refund of payroll',
        readonly=True, copy=False, index=True, check_company=True, ondelete='restrict')
    tt_refund_ids = fields.One2many('spx.tt.payroll.run', 'tt_refund_of_id', string='Payroll correction', readonly=True)
    tt_refund_receipt_id = fields.Many2one('account.bank.statement.line', string='Employee bank return',
        readonly=True, copy=False, check_company=True, ondelete='restrict')
    _full_refund = models.UniqueIndex('(tt_refund_of_id) WHERE tt_refund_receipt_id IS NULL')
    _unique_receipt = models.Constraint('UNIQUE(tt_refund_receipt_id)', 'This bank return is already in payroll.')

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('tt_payroll_internal_write') is not INTERNAL and (
                any(REFUND_LINKS & v.keys() for v in vals_list)
                or any(self.env.context.get('default_' + key) for key in REFUND_LINKS)):
            raise UserError(_('Record the refund from its paid additional payroll.'))
        return super().create(vals_list)

    def write(self, values):
        if REFUND_LINKS & values.keys():
            raise UserError(_('The link between a payroll and its refund is permanent.'))
        return super().write(values)

    @api.constrains('regular_run_id', 'pay_frequency_id', 'company_id', 'date_start', 'date_end', 'payment_date', 'tt_refund_of_id')
    def _check_regular_run(self):
        refunds = self.filtered('tt_refund_of_id')
        super(PayrollRefund, self - refunds)._check_regular_run()
        for run in refunds:
            source = run.tt_refund_of_id
            if (not run.is_off_cycle or not source.regular_run_id or run.regular_run_id != source.regular_run_id
                    or run.company_id != source.company_id or run.date_start != source.date_start
                    or run.date_end != source.date_end or run.payment_date < source.payment_date
                    or run.payment_date.year != source.payment_date.year):
                raise UserError(_('Use the original earning period and a same-year refund date after the payment.'))

    @api.depends('tt_refund_ids', 'tt_refund_of_id')
    def _compute_next_step(self):
        super()._compute_next_step()

    def _report_status_label(self, labels):
        if self.tt_refund_of_id:
            return _('Refund received')
        return super()._report_status_label(labels)

    def _workflow_step(self):
        if self.tt_refund_of_id or (self.tt_refund_ids and not self.tt_refund_ids.tt_refund_receipt_id):
            return _('Refund recorded'), False
        if self.state == 'paid' and self.is_off_cycle and self.tt_ledger_state == 'reversed':
            return _('Record Payroll Refund'), 'spx_tt_payroll.group_tt_payroll_manager'
        return super()._workflow_step()

    def _refund_bank_evidence(self, move, reversal):
        currency = self.currency_id
        returned = self.env['account.bank.statement.line']
        wages = move.line_ids.filtered(lambda line: line.tt_payroll_role == 'net')
        if not wages or currency.compare_amounts(-sum(wages.mapped('balance')), self.net_pay):
            raise UserError(_('The wage payable must match the original net payroll.'))
        for wage in wages:
            if not wage.reconciled or self._tt_counterparts(wage).move_id != reversal:
                raise UserError(_('Match the original wage payable to its posted reversal first.'))
            payments = wage.tt_registered_payment_ids.filtered(lambda p: p.state not in ('canceled', 'rejected'))
            if (not payments or any(p.tt_source_line_ids != wage or p.currency_id != currency for p in payments)
                    or currency.compare_amounts(sum(payments.mapped('amount')), -wage.balance)):
                raise UserError(_('Verify the original registered bank payments for each employee.'))
            for payment in payments:
                liquidity, payable, _unused = payment._seek_for_lines()
                if payment.move_id.state != 'posted' or payment.payment_type != 'outbound' or payment.journal_id.type != 'bank':
                    raise UserError(_('A posted outbound bank payment is required.'))
                for lines, sign in ((liquidity, -1), (payable, 1)):
                    counterparts = self._tt_counterparts(lines)
                    bank = counterparts.move_id.statement_line_id
                    if (not lines or any(not l.reconciled for l in lines) or not counterparts
                            or any(not l.move_id.statement_line_id for l in counterparts)
                            or any(s.company_id != self.company_id or s.amount * sign <= 0 for s in bank)
                            or currency.compare_amounts(sum(lines.mapped('balance')), sign * payment.amount)):
                        raise UserError(_('Match the bank debit and the incoming employee refund to the original payment.'))
                    if sign == 1:
                        if any(s.date < payment.date or s.partner_id != wage.partner_id for s in bank):
                            raise UserError(_('The refund must be received from the original payee on or after the payment date.'))
                        returned |= bank
        return returned

    def _check_refund_access(self):
        self.ensure_one()
        if not (self.env.user.has_group('spx_tt_payroll.group_tt_payroll_manager') and
                self.env.user.has_group('account.group_account_user')):
            raise UserError(_('Payroll Manager and Accounting access are required to record a refund.'))
        self._lock_calculation()

    def _refund_original_lines(self):
        employees = self.employee_line_ids.filtered(lambda line: line.review_state not in ('on_hold', 'excluded'))
        items = employees.item_line_ids.filtered(lambda item: not self.currency_id.is_zero(item.amount))
        if not items or any(i.amount < 0 or (i.category != 'earning' and STATUTORY.get(i.statutory_code) != i.category)
                            for i in items):
            raise UserError(_('Review loan recoveries and other non-statutory deductions separately.'))
        return employees

    def action_tt_record_refund(self):
        self._check_refund_access()
        if self.tt_refund_ids:
            return self.action_tt_open_refund()
        move = self._tt_latest_entry()
        reversal = move.reversal_move_ids.filtered(lambda m: m.state == 'posted')
        if (not self.is_off_cycle or not self.regular_run_id or self.state != 'paid' or self.tt_refund_of_id
                or move.state != 'posted' or len(reversal) != 1 or self.currency_id != self.company_id.currency_id):
            raise UserError(_('Open a paid additional payroll with its posted accounting reversal.'))
        employees = self._refund_original_lines()
        remittances = move.line_ids.filtered(lambda l: l.tt_payroll_role == 'remit')
        if any(line.tt_registered_payment_ids.filtered(lambda p: p.state not in ('canceled', 'rejected'))
               or (self._tt_counterparts(line) and self._tt_counterparts(line).move_id != reversal)
               for line in remittances):
            raise UserError(_('A remittance was paid. Record the authority repayment or credit separately.'))
        if any(line.net_pay <= 0 and line.gross_pay for line in employees):
            raise UserError(_('Review zero-net and negative-net employees separately.'))
        receipts = self._refund_bank_evidence(move, reversal)
        dates = set(receipts.mapped('date'))
        if len(dates) != 1:
            raise UserError(_('Refunds received on different dates need separate dated payroll corrections.'))
        refund_date = dates.pop()
        if any(s.date.year != self.payment_date.year for s in receipts):
            raise UserError(_('A prior-year refund requires a statutory amendment review.'))
        correction = self._new_refund(refund_date)
        for original in employees.filtered(lambda l: l.net_pay > 0):
            correction._refund_employee(original)
        if self.currency_id.compare_amounts(correction.net_pay, -self.net_pay):
            raise UserError(_('The correction must offset the entire original net payment.'))
        correction._set_state('paid')
        evidence = {'source': self.name, 'correction': correction.name, 'journal': move.name,
                    'reversal': reversal.name, 'bank_returns': receipts.ids, 'amount': self.net_pay,
                    'currency': self.currency_id.name, 'refund_date': refund_date}
        self._record_change(_('Employee refund recorded'), evidence)
        correction._record_change(_('Payroll refund linked to Accounting'), evidence)
        return self.action_tt_open_refund()

    def _new_refund(self, refund_date, receipt=None):
        model = self.env[self._name].with_context({}, skip_tt_payroll_auto_load=True,
            allowed_company_ids=[self.company_id.id], tt_payroll_internal_write=INTERNAL)
        return model.create({'tt_refund_of_id': self.id, 'regular_run_id': self.regular_run_id.id,
            'tt_refund_receipt_id': receipt.id if receipt else False,
            'company_id': self.company_id.id, 'pay_frequency_id': self.pay_frequency_id.id,
            'department_id': self.department_id.id, 'payroll_group_id': self.payroll_group_id.id,
            'date_start': self.date_start, 'date_end': self.date_end, 'payment_date': refund_date,
            'supplement_reason': _('Refund of %s', self.name)})

    def _refund_employee(self, original):
        line = self.env['spx.tt.payroll.run.employee'].create({
            'employee_id': original.employee_id.id, 'run_id': self.id,
            'department_id': original.department_id.id})
        line.item_line_ids.unlink()
        values = []
        for item in original.item_line_ids.filtered(lambda i: i.amount):
            values.append({'run_employee_id': line.id, 'pay_item_id': item.pay_item_id.id,
                'description': _('Refund · %s', item.description), 'category': item.category,
                'calculation_method': 'manual', 'manual_amount': -item.amount, 'one_off': item.one_off,
                'exclude_from_paye': item.exclude_from_paye, 'nis_applicable': item.nis_applicable,
                'taxable': item.taxable, 'show_on_payslip': item.show_on_payslip, 'reference': original.run_id.name,
                'statutory_code': item.statutory_code, 'source': item.source, 'sequence': item.sequence})
        self.env['spx.tt.payroll.run.item'].create(values)
        identity = deepcopy(original._payslip_identity())
        nis = deepcopy(original._nis_reporting_data())
        for week in nis.get('weeks', []):
            for key in ('salary', 'employee', 'employer'):
                week[key] = -week[key]
        identity['nis_reporting'] = nis
        line.with_context(tt_payroll_workflow=WORKFLOW).write({'review_state': 'reviewed',
            'attendance_confirmed': True, 'locked_summary': line._payslip_summary_values(), 'locked_identity': identity})

    def action_tt_open_refund(self):
        self.ensure_one()
        self.check_access('read')
        return self._tt_account_action(self._name, self.tt_refund_ids, _('Payroll Refund'))

    def action_open_reports(self):
        runs = self
        for run in self.filtered(lambda r: r.tt_refund_ids or r.tt_refund_of_id):
            base = run.regular_run_id
            runs |= base | self.search([('regular_run_id', '=', base.id), ('state', 'in', ['approved', 'paid'])])
        return super(PayrollRefund, runs).action_open_reports()


class PayrollRefundEmployee(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'

    def _report_correction_reference(self):
        return self.run_id.tt_refund_of_id.name or super()._report_correction_reference()

    def _get_payslip_report_values(self):
        result = super()._get_payslip_report_values()
        if self.run_id.tt_refund_of_id:
            result.update(payment_state=_('Refund received'), payment_label=_('Bank refund'))
        return result

    def _get_attention_items(self):
        if self.run_id.tt_refund_of_id:
            return []
        return super()._get_attention_items()
