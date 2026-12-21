from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.spx_tt_payroll.tests import test_calculation_fixes as calc


@tagged('post_install', '-at_install')
class TestPayrollAccounting(AccountTestInvoicingCommon):
    new_run = calc.TestCalculationFixes.new_run
    full_pay = calc.TestCalculationFixes.full_pay

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.monthly = cls.env.ref('spx_tt_payroll.pay_frequency_monthly')
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'QA Wages', 'company_id': cls.env.company.id, 'birthday': '1980-01-01',
            'tt_payroll_status': 'active', 'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': cls.monthly.id, 'tt_payment_method': 'cash',
            'tt_bir_number': 'TEST-BIR', 'tt_nis_number': 'TEST-NIS',
        })
        cls.authority = cls.env['res.partner'].create({'name': 'QA statutory authority'})
        expense = cls.company_data['default_account_expense']
        payable = cls.company_data['default_account_payable']
        rules = []
        for code in ('paye', 'health_surcharge', 'employee_nis', 'employer_nis'):
            rules.append(Command.create({'pay_item_id': cls.env.ref('spx_tt_payroll.pay_item_' + code).id,
                                         'debit_id': expense.id if code == 'employer_nis' else False,
                                         'credit_id': payable.id, 'partner_id': cls.authority.id}))
        cls.cfg = cls.env['spx.tt.payroll.account.setup'].create({
            'company_id': cls.env.company.id, 'journal_id': cls.company_data['default_journal_misc'].id,
            'wage_account_id': expense.id, 'net_account_id': payable.id, 'rule_ids': rules})

    def register(self, action, amount=None):
        bank = self.company_data['default_journal_bank']
        vals = {'journal_id': bank.id, 'payment_date': '2026-01-31',
                'payment_method_line_id': self.outbound_payment_method_line.id}
        if amount is not None:
            vals['amount'] = amount
        wizard = self.env['account.payment.register'].with_context(**action['context']).create(vals)
        return wizard._create_payments()

    def match_bank(self, payment, actor=None):
        bank = self.company_data['default_journal_bank']
        clearing = payment.move_id.line_ids.filtered(lambda l: l.account_id == payment.outstanding_account_id)
        foreign = payment.currency_id != self.env.company.currency_id
        statements = self.env['account.bank.statement.line']
        if actor:
            statements = statements.with_user(actor)
        stmt = statements.create({
            'journal_id': bank.id, 'date': '2026-01-31', 'payment_ref': 'QA transfer',
            'amount': sum(clearing.mapped('balance')), 'partner_id': payment.partner_id.id,
            'foreign_currency_id': payment.currency_id.id if foreign else False,
            'amount_currency': sum(clearing.mapped('amount_currency')) if foreign else 0,
            'counterpart_account_id': payment.outstanding_account_id.id})
        bank_line = stmt.move_id.line_ids.filtered(lambda l: l.account_id == payment.outstanding_account_id)
        (bank_line | clearing).reconcile()
        self.env.invalidate_all()
        return stmt

    def test_approval_to_bank_and_statutory_remittance(self):
        run, employee = self.full_pay()
        run.action_approve()
        move = run.tt_entry_ids
        self.assertEqual(len(move), 1)
        self.assertEqual(move.state, 'draft')
        self.assertAlmostEqual(sum(move.line_ids.mapped('balance')), 0)
        self.assertAlmostEqual(sum(move.line_ids.filtered(lambda l: l.tt_payroll_role == 'expense').mapped('debit')),
                               employee.gross_pay + employee.employer_contribution_total)
        self.assertEqual(run.action_tt_prepare_entry()['res_id'], move.id)
        with self.assertRaises(UserError):
            run.action_mark_paid()
        move.action_post()
        self.assertAlmostEqual(run.tt_wages_due, employee.net_pay)
        due = employee.total_deductions + employee.employer_contribution_total
        self.assertAlmostEqual(run.tt_remit_due, due)
        self.assertEqual(run.tt_ledger_state, 'posted')
        self.assertEqual(run.action_tt_pay_wages()['context']['default_payment_date'], run.payment_date)
        first = self.register(run.action_tt_pay_wages(), 100)
        self.assertAlmostEqual(run.tt_wages_bank, 100)
        self.assertAlmostEqual(run.tt_wages_due, employee.net_pay - 100)
        self.match_bank(first)
        self.assertAlmostEqual(run.tt_wages_bank, 0)
        last = self.register(run.action_tt_pay_wages())
        self.assertEqual(run.tt_ledger_state, 'registered')
        self.assertAlmostEqual(run.tt_wages_bank, employee.net_pay - 100)
        self.assertAlmostEqual(run.tt_wages_due, 0)
        with self.assertRaises(UserError):
            run.action_mark_paid()
        self.match_bank(last)
        self.assertEqual(run.tt_ledger_state, 'settled')
        run.action_mark_paid()
        self.assertEqual(run.state, 'paid')
        self.assertAlmostEqual(run.tt_remit_due, due)
        with self.assertRaises(UserError):
            run.action_tt_pay_wages()
        remittances = self.register(run.action_tt_remit())
        self.assertAlmostEqual(sum(remittances.mapped('amount')), due)
        self.assertAlmostEqual(run.tt_remit_bank, due)
        for payment in remittances:
            self.match_bank(payment)
        self.assertAlmostEqual(run.tt_remit_bank, 0)
        self.assertAlmostEqual(run.tt_remit_due, 0)
        self.assertEqual(run.tt_payment_count, len(first | last | remittances))

    def test_payroll_backup_checks_reconciled_wages(self):
        from odoo.addons.spx_tt_payroll.payroll_archive import PayrollArchive
        run, employee = self.full_pay()
        run.action_approve()
        run.tt_entry_ids.action_post()
        payment = self.register(run.action_tt_pay_wages())
        stmt = self.match_bank(payment)
        companies = self.env['res.company'].sudo().with_context(active_test=False).search([])
        admin = self.env.ref('base.user_admin')
        admin.sudo().company_ids = [Command.set(companies.ids)]
        archive = PayrollArchive(self.env(user=admin))
        password = 'Isolated fixture password'
        raw = archive.export(password)
        count = self.env['account.move'].search_count([])
        self.assertFalse(archive.restore(raw, password))
        self.assertEqual(self.env['account.move'].search_count([]), count)
        self.assertTrue(stmt.is_reconciled)
        self.assertAlmostEqual(run.tt_wages_due, 0)
        stmt.move_id.line_ids.filtered(lambda line: line.account_id == payment.outstanding_account_id).remove_move_reconcile()
        self.env.flush_all()
        with self.assertRaisesRegex(UserError, 'reconciliations have changed'):
            archive.inspect(raw, password)

    def test_rejected_wage_reopens_once_without_disturbing_accepted_payment(self):
        run, employee = self.full_pay()
        run.action_approve()
        run.tt_entry_ids.action_post()
        accepted = self.register(run.action_tt_pay_wages(), 100)
        accepted_stmt = self.match_bank(accepted)
        rejected = self.register(run.action_tt_pay_wages())
        owing = employee.net_pay - 100
        # Existing Odoo rejections (before the payroll integration) left the posting intact.
        rejected.state = 'rejected'
        self.assertEqual(run.tt_ledger_state, 'rejected')
        self.assertAlmostEqual(run.tt_wages_due, owing)
        with self.assertRaises(UserError):
            run.action_mark_paid()
        run.action_tt_reopen_rejected_wages()
        run.action_tt_reopen_rejected_wages()
        self.assertEqual(len(rejected.move_id.reversal_move_ids), 1)
        self.assertEqual(rejected.move_id.reversal_move_ids.state, 'posted')
        self.assertEqual(run.tt_ledger_state, 'posted')
        self.assertEqual(rejected.state, 'rejected')
        self.assertAlmostEqual(run.tt_wages_due, owing)
        retry = self.register(run.action_tt_pay_wages())
        self.assertAlmostEqual(retry.amount, owing)
        retry.action_reject()
        self.assertEqual(retry.state, 'rejected')
        self.assertEqual(len(retry.move_id.reversal_move_ids), 1)
        self.assertAlmostEqual(run.tt_wages_due, owing)
        replacement = self.register(run.action_tt_pay_wages())
        self.match_bank(replacement)
        self.assertEqual(accepted.reconciled_statement_line_ids, accepted_stmt)
        self.assertFalse(rejected.reconciled_statement_line_ids)
        self.assertAlmostEqual(run.tt_wages_due, 0)
        self.assertAlmostEqual(run.tt_wages_bank, 0)
        self.assertEqual(run.tt_ledger_state, 'settled')
        with self.assertRaisesRegex(UserError, 'bank match'), self.env.cr.savepoint():
            replacement.action_reject()
        run.action_mark_paid()
        self.assertEqual(run.state, 'paid')

    def test_bank_transfer_uses_only_the_approved_recipient(self):
        self.employee.write({'tt_payment_method': 'bank', 'tt_bank_name': 'QA Bank',
                             'tt_bank_account_number': '00990005'})
        run, _employee = self.full_pay()
        run.action_approve()
        run.tt_entry_ids.action_post()
        action = run.action_tt_pay_wages()
        with self.assertRaisesRegex(UserError, 'contact'), self.env.cr.savepoint():
            self.register(action)
        bank = self.env['res.bank'].create({'name': 'QA Bank'})
        payee = self.employee.work_contact_id
        account = self.env['res.partner.bank'].create({'partner_id': payee.id, 'bank_id': bank.id,
                                                      'acc_number': '00990005'})
        payment = self.register(action)
        self.assertEqual(payment.partner_bank_id, account)
        with self.assertRaisesRegex(UserError, 'approved payroll'), self.env.cr.savepoint():
            payment.partner_bank_id = False

    def test_mapping_failure_rolls_back_and_reversal_allows_one_replacement(self):
        run, _employee = self.full_pay()
        rule = self.cfg.rule_ids.filtered(lambda r: r.pay_item_id.statutory_code == 'employer_nis')
        vals = {'setup_id': self.cfg.id, 'pay_item_id': rule.pay_item_id.id, 'credit_id': rule.credit_id.id,
                'debit_id': rule.debit_id.id, 'partner_id': rule.partner_id.id}
        rule.unlink()
        with self.assertRaisesRegex(UserError, 'Map'), self.env.cr.savepoint():
            run.action_approve()
        self.assertFalse(run.tt_entry_ids)
        self.assertNotEqual(run.state, 'approved')
        self.env['spx.tt.payroll.account.rule'].create(vals)
        run.action_approve()
        move = run.tt_entry_ids
        move.action_post()
        reverse = move._reverse_moves([{'date': move.date}], cancel=True)
        self.assertEqual(reverse.state, 'posted')
        self.assertEqual(run.tt_ledger_state, 'reversed')
        with self.assertRaises(UserError):
            run.action_mark_paid()
        run.action_tt_prepare_entry()
        self.assertEqual(len(run.tt_entry_ids), 2)
        run.action_tt_prepare_entry()
        self.assertEqual(len(run.tt_entry_ids), 2)
        self.assertEqual(run.tt_ledger_state, 'draft')

    def test_protect_origin_and_approved_amounts(self):
        run, _employee = self.full_pay()
        run.action_approve()
        move = run.tt_entry_ids
        with self.assertRaises(UserError):
            move.write({'tt_payroll_run_id': False})
        with self.assertRaises(UserError):
            move.unlink()
        move.line_ids.filtered(lambda l: l.tt_payroll_role == 'net').partner_id = self.authority
        with self.assertRaisesRegex(UserError, 'Restore'):
            move.action_post()

    def test_frozen_foreign_currency_needs_historical_rate_and_retains_source_amounts(self):
        run, employee = self.full_pay()
        source = self.env.ref('base.TTD')
        source.active = True
        self.assertNotEqual(source, run.company_id.currency_id)
        # Isolate the rate table from demo data inside this rolled-back test transaction.
        self.env['res.currency.rate'].sudo().search([('currency_id', '=', source.id),
            ('company_id', 'in', [False, run.company_id.root_id.id])]).unlink()
        # Reproduce a real upgrade case: installing a chart changed the company's currency
        # after the original payroll amounts had already been frozen.
        run.flush_recordset(['currency_id'])
        self.env.cr.execute('UPDATE spx_tt_payroll_run SET currency_id=%s WHERE id=%s', [source.id, run.id])
        run.invalidate_recordset(['currency_id'])
        self.env['res.currency.rate'].create({'currency_id': source.id, 'company_id': run.company_id.id,
                                              'name': '2026-02-01', 'rate': 20})
        with self.assertRaisesRegex(UserError, 'dated'), self.env.cr.savepoint():
            run.action_approve()
        self.assertFalse(run.tt_entry_ids)
        self.env['res.currency.rate'].create({'currency_id': source.id, 'company_id': run.company_id.id,
                                              'name': '2026-01-01', 'rate': 6.75})
        run.action_approve()
        move = run.tt_entry_ids
        move.action_post()
        wage = move.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
        self.assertEqual(wage.currency_id, source)
        self.assertAlmostEqual(wage.amount_currency, -employee.net_pay)
        self.assertAlmostEqual(run.tt_wages_due, employee.net_pay)
        self.assertAlmostEqual(wage.balance, source._convert(-employee.net_pay, run.company_id.currency_id,
                                                             run.company_id, run.date_end))
        self.assertAlmostEqual(sum(move.line_ids.mapped('balance')), 0.0)
        payment = self.register(run.action_tt_pay_wages())
        self.match_bank(payment)
        self.assertEqual(run.tt_ledger_state, 'settled')
        run.action_mark_paid()
        self.assertEqual(run.state, 'paid')
        self.assertGreater(run.tt_remit_due, 0)

    def test_loan_credits_employee_receivable_and_is_not_a_remittance(self):
        run, employee = self.full_pay()
        loan = self.env.ref('spx_tt_payroll.pay_item_loan')
        self.env['spx.tt.payroll.account.rule'].create({'pay_item_id': loan.id, 'setup_id': self.cfg.id,
                                                       'credit_id': self.company_data['default_account_receivable'].id})
        self.env['spx.tt.payroll.run.item'].create({'run_employee_id': employee.id, 'pay_item_id': loan.id,
            'description': 'QA loan instalment', 'calculation_method': 'manual', 'manual_amount': 100, 'source': 'manual'})
        employee.action_mark_reviewed()
        run.action_approve()
        move = run.tt_entry_ids
        move.action_post()
        recovered = move.line_ids.filtered(lambda l: l.tt_payroll_role == 'recovery')
        self.assertAlmostEqual(recovered.credit, 100)
        self.assertEqual(recovered.partner_id, employee.employee_id.work_contact_id)
        self.assertNotIn(recovered.id, run.action_tt_remit()['context']['active_ids'])

    def test_reopened_payment_cannot_overpay_or_reverse_settled_lines(self):
        run, employee = self.full_pay()
        run.action_approve()
        run.tt_entry_ids.action_post()
        with self.assertRaisesRegex(UserError, 'exceeds'), self.env.cr.savepoint():
            self.register(run.action_tt_pay_wages(), employee.net_pay + 5)
        pay = self.register(run.action_tt_pay_wages())
        with self.assertRaisesRegex(UserError, 'Undo payroll'), self.env.cr.savepoint():
            run.tt_entry_ids._reverse_moves(cancel=True)
        self.match_bank(pay)
        run.action_mark_paid()
        net = run.tt_entry_ids.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
        net.remove_move_reconcile()
        self.assertEqual(run.tt_ledger_state, 'review')
        self.assertEqual(run.action_tt_payments()['res_id'], pay.id)
        with self.assertRaisesRegex(UserError, 'existing payment'):
            run.action_tt_pay_wages()

    def test_clerk_reviewer_manager_and_accountant_handoffs(self):
        from odoo.tests.common import new_test_user
        from odoo.exceptions import AccessError

        def user(login, groups):
            return new_test_user(self.env, login=login, groups=groups, company_id=self.env.company.id,
                                 company_ids=[Command.set(self.env.company.ids)])

        clerk = user('payroll_flow_clerk', 'spx_tt_payroll.group_tt_payroll_officer')
        reviewer = user('payroll_flow_reviewer', 'spx_tt_payroll.group_tt_payroll_reviewer')
        finance = user('payroll_flow_accountant', 'spx_tt_payroll.group_tt_payroll_user,account.group_account_user')
        run, line = self.new_run()
        self.env['spx.tt.payroll.hours.adjustment.wizard'].with_user(clerk).create({
            'run_employee_id': line.id, 'adjustment_hours': line.scheduled_hours,
            'reason': 'QA payroll attendance verification',
        }).action_apply_adjustment()
        line.with_user(clerk).action_confirm_attendance()
        run.with_user(clerk).action_calculate()
        with self.assertRaises(AccessError):
            line.with_user(clerk).action_mark_reviewed()
        line.with_user(reviewer).action_mark_reviewed()
        run.with_user(clerk).action_submit_for_review()
        self.assertEqual(run.next_owner, 'Payroll Manager')
        self.assertFalse(run.with_user(clerk).can_take_next_step)
        self.assertFalse(run.with_user(reviewer).can_take_next_step)
        with self.assertRaises(UserError):
            run.with_user(reviewer).action_approve()
        run.action_approve()
        self.assertEqual(run.next_owner, 'Accountant')
        self.assertTrue(run.with_user(finance).can_take_next_step)
        self.assertFalse(run.with_user(clerk).can_take_next_step)
        run.tt_entry_ids.with_user(finance).action_post()
        def pay_and_match(action):
            journal = self.company_data['default_journal_bank']
            wizard = self.env['account.payment.register'].with_user(finance).with_context(**action['context']).create({
                'journal_id': journal.id, 'payment_method_line_id': self.outbound_payment_method_line.id})
            payments = wizard._create_payments()
            for payment in payments:
                self.match_bank(payment, actor=finance)

        pay_and_match(run.with_user(finance).action_tt_pay_wages())
        self.assertEqual(run.tt_ledger_state, 'settled')
        self.assertEqual(run.next_owner, 'Payroll Manager')
        run.action_mark_paid()
        pay_and_match(run.with_user(finance).action_tt_remit())
        self.assertFalse(any((run.tt_wages_due, run.tt_wages_bank, run.tt_remit_due, run.tt_remit_bank)))
        self.assertEqual(run.next_step, 'Payroll Complete')

    def test_matched_supplement_return_posts_only_to_payroll(self):
        base, regular_line = self.full_pay()
        base.action_approve()
        supplement = self.env['spx.tt.payroll.run'].create({
            'regular_run_id': base.id, 'pay_frequency_id': self.env.ref('spx_tt_payroll.pay_frequency_off_cycle').id,
            'date_start': base.date_start, 'date_end': base.date_end,
            'payment_date': base.payment_date, 'supplement_reason': 'Test additional pay'})
        line = supplement.employee_line_ids
        self.env['spx.tt.payroll.run.item'].create({
            'run_employee_id': line.id, 'pay_item_id': self.env.ref('spx_tt_payroll.pay_item_phone_allowance').id,
            'category': 'earning', 'calculation_method': 'manual', 'manual_amount': 100,
            'exclude_from_paye': True, 'nis_applicable': False})
        supplement.action_calculate()
        line.action_confirm_supplement()
        line.action_mark_reviewed()
        supplement.action_approve()
        self.assertEqual(line.net_pay, 100)
        saved = line._payslip_summary_values()
        entry = supplement.tt_entry_ids
        entry.action_post()
        payment = self.register(supplement.action_tt_pay_wages())
        self.match_bank(payment)
        supplement.action_mark_paid()
        with self.assertRaises(UserError):
            supplement.action_tt_record_refund()
        payable = entry.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
        payable.remove_move_reconcile()
        reverse = entry._reverse_moves([{'date': entry.date}], cancel=True)
        with self.assertRaisesRegex(UserError, 'bank debit'):
            supplement.action_tt_record_refund()
        receipt = self.env['account.bank.statement.line'].create({
            'journal_id': payment.journal_id.id, 'date': '2026-02-01',
            'payment_ref': 'Employee returned bonus', 'amount': 100, 'partner_id': payable.partner_id.id,
            'counterpart_account_id': payable.account_id.id})
        return_line = receipt.move_id.line_ids.filtered(lambda l: l.account_id == payable.account_id)
        (payment._seek_for_lines()[1] | return_line).reconcile()
        count = self.env['account.move'].search_count([])
        action = supplement.action_tt_record_refund()
        correction = self.env['spx.tt.payroll.run'].browse(action['res_id'])
        self.assertEqual(correction.tt_refund_of_id, supplement)
        self.assertEqual(correction.payment_date, receipt.date)
        self.assertEqual(correction.net_pay, -100)
        self.assertEqual(correction.employee_line_ids.locked_summary['ytd']['net'], regular_line.locked_summary['ytd']['net'])
        self.assertEqual(line._payslip_summary_values(), saved)
        self.assertEqual(supplement.action_tt_record_refund()['res_id'], correction.id)
        self.assertEqual(entry.reversal_move_ids, reverse)
        self.assertEqual(self.env['account.move'].search_count([]), count)
        self.assertFalse(correction.tt_entry_ids)
        report = self.env['spx.tt.payroll.reporting'].create({
            'company_id': base.company_id.id, 'currency_id': base.currency_id.id,
            'date_from': base.payment_date, 'date_to': receipt.date,
            'run_ids': [Command.set((base | supplement | correction).ids)]})
        data = report._report_data()
        self.assertEqual(data['totals']['net'], base.net_pay)
        refund_row = next(row for row in data['rows'] if row['run_id'] == correction.id)
        self.assertEqual(refund_row['status'], 'Refund received')
        self.assertEqual(refund_row['correction_of'], supplement.name)
        self.assertEqual(correction.employee_line_ids._get_payslip_report_values()['payment_state'], 'Refund received')
        with self.assertRaises(UserError):
            correction.write({'tt_refund_of_id': False})

    def _bonus(self, base, amount):
        supplement = self.env['spx.tt.payroll.run'].create({
            'regular_run_id': base.id, 'pay_frequency_id': self.env.ref('spx_tt_payroll.pay_frequency_off_cycle').id,
            'date_start': base.date_start, 'date_end': base.date_end, 'payment_date': base.payment_date,
            'supplement_reason': 'QA taxable bonus'})
        self.env['spx.tt.payroll.run.item'].create({'run_employee_id': supplement.employee_line_ids.id,
            'pay_item_id': self.env.ref('spx_tt_payroll.pay_item_bonus').id,
            'calculation_method': 'manual', 'manual_amount': amount})
        supplement.action_calculate()
        return supplement

    def _pay_bonus(self, base):
        source = self._bonus(base, 20000)
        line = source.employee_line_ids
        line.action_confirm_supplement()
        line.action_mark_reviewed()
        source.action_approve()
        source.tt_entry_ids.action_post()
        payment = self.register(source.action_tt_pay_wages())
        self.match_bank(payment)
        source.action_mark_paid()
        self.assertGreater(line.paye_amount, 0)
        self.assertGreater(line.employee_nis_amount, 0)
        return source, payment

    def test_returned_taxed_bonus_preserves_ytd_and_single_reversal(self):
        base, regular = self.full_pay()
        base.action_approve()
        source, payment = self._pay_bonus(base)
        original = source.employee_line_ids
        snapshot = original.locked_summary
        entry = source.tt_entry_ids
        wage = entry.line_ids.filtered(lambda l: l.tt_payroll_role == 'net')
        wage.remove_move_reconcile()
        reversal = entry._reverse_moves([{'date': entry.date}], cancel=True)
        receipt = self.env['account.bank.statement.line'].create({
            'journal_id': payment.journal_id.id, 'date': source.payment_date, 'partner_id': payment.partner_id.id,
            'payment_ref': source.name, 'amount': source.net_pay, 'counterpart_account_id': wage.account_id.id})
        (receipt._seek_for_lines()[2] | payment._seek_for_lines()[1]).reconcile()
        count = self.env['account.move'].search_count([])
        refund = self.env[source._name].browse(source.action_tt_record_refund()['res_id'])
        self.assertEqual(entry.reversal_move_ids, reversal)
        self.assertEqual(self.env['account.move'].search_count([]), count)
        for field in ('gross_pay', 'net_pay', 'paye_amount', 'employee_nis_amount', 'employer_nis_amount'):
            self.assertAlmostEqual(refund.employee_line_ids[field], -original[field])
        self.assertEqual(refund.employee_line_ids.locked_summary['ytd']['net'], regular.locked_summary['ytd']['net'])
        self.assertEqual(original.locked_summary, snapshot)

    def test_partial_taxed_refund_recalculates_retained_bonus_and_matches_bank(self):
        self.env.ref('base.TTD').active = True
        self.env.company.currency_id = self.env.ref('base.TTD')
        base, regular = self.full_pay()
        base.action_approve()
        retained = self._bonus(base, 100).employee_line_ids
        retained_second = self._bonus(base, 60).employee_line_ids
        source, payment = self._pay_bonus(base)
        original = source.employee_line_ids
        snapshot = original.locked_summary
        net_received = source.currency_id.round(source.net_pay - retained.net_pay)
        receipt = self.env['account.bank.statement.line'].create({
            'journal_id': payment.journal_id.id, 'date': source.payment_date, 'partner_id': payment.partner_id.id,
            'payment_ref': 'Returned part of ' + source.name, 'amount': net_received})
        wizard = self.env['spx.tt.payroll.refund.wizard'].create({
            'run_id': source.id, 'receipt_id': receipt.id, 'gross_return': 19999})
        with self.assertRaisesRegex(UserError, 'net refund'), self.env.cr.savepoint():
            wizard.action_record()
        wizard.gross_return = 19900
        correction = self.env[source._name].browse(wizard.action_record()['res_id'])
        self.assertEqual(wizard.action_record()['res_id'], correction.id)
        self.assertTrue(receipt.is_reconciled)
        self.assertEqual(correction.tt_entry_ids.state, 'posted')
        self.assertFalse(source.tt_entry_ids.reversal_move_ids)
        self.assertEqual(original.locked_summary, snapshot)
        result = correction.employee_line_ids
        for field in ('gross_pay', 'paye_amount', 'employee_nis_amount', 'employer_nis_amount', 'net_pay'):
            self.assertAlmostEqual(original[field] + result[field], retained[field])
        self.assertAlmostEqual(result.locked_summary['ytd']['net'], regular.net_pay + retained.net_pay)
        self.assertAlmostEqual(source.tt_remit_due, retained.total_deductions + retained.employer_contribution_total)
        self.assertAlmostEqual(source.tt_wages_due, 0.0)
        self.assertTrue(all(l.reconciled for l in correction.tt_entry_ids.line_ids if l.tt_payroll_role in ('remit','net')))
        report = self.env['spx.tt.payroll.reporting'].create({
            'company_id': base.company_id.id, 'currency_id': base.currency_id.id,
            'date_from': base.payment_date, 'date_to': receipt.date,
            'run_ids': [Command.set((base | source | correction).ids)]})
        self.assertAlmostEqual(report._report_data()['totals']['net'], regular.net_pay + retained.net_pay)

        report.write({'report_kind': 'nis', 'payroll_status': 'completed', 'date_from': '2026-01-01',
                      'date_to': '2026-01-31'})
        nis = report._report_data()
        detail = [row for row in nis['details'] if row['run'] == correction.name]
        self.assertTrue(detail)
        self.assertTrue(all(row['correction'] == source.name and row['status'] == 'Refund received' for row in detail))
        self.assertAlmostEqual(nis['totals']['employee_nis'], regular.employee_nis_amount + retained.employee_nis_amount)
        self.assertAlmostEqual(nis['totals']['employer_nis'], regular.employer_nis_amount + retained.employer_nis_amount)

        second = self.env['account.bank.statement.line'].create({
            'journal_id': payment.journal_id.id, 'date': '2026-02-01', 'partner_id': payment.partner_id.id,
            'payment_ref': 'Second return ' + source.name, 'amount': source.currency_id.round(retained.net_pay - retained_second.net_pay)})
        wizard.write({'receipt_id': second.id, 'gross_return': 101})
        with self.assertRaisesRegex(UserError, 'remaining'), self.env.cr.savepoint():
            wizard.action_record()
        wizard.gross_return = 40
        second_run = self.env[source._name].browse(wizard.action_record()['res_id'])
        self.assertEqual(second_run.payment_date, second.date)
        self.assertEqual(len(source.tt_refund_ids), 2)
        self.assertAlmostEqual(second_run.employee_line_ids.locked_summary['ytd']['net'], regular.net_pay + retained_second.net_pay)
        for field in ('gross_pay', 'net_pay', 'paye_amount', 'employee_nis_amount', 'employer_nis_amount'):
            self.assertAlmostEqual(original[field] + result[field] + second_run.employee_line_ids[field], retained_second[field])

    def test_employee_refund_after_cleared_remittances_needs_separate_bank_repayments(self):
        self.env.ref('base.TTD').active = True
        self.env.company.currency_id = self.env.ref('base.TTD')
        insurance = self.env['res.partner'].create({'name': 'QA National Insurance'})
        self.cfg.rule_ids.filtered(lambda rule: rule.pay_item_id.statutory_code in
                                   ('employee_nis', 'employer_nis')).partner_id = insurance
        base, regular = self.full_pay()
        base.action_approve()
        source, wage = self._pay_bonus(base)
        original = source.employee_line_ids
        frozen = original.locked_summary
        payments = self.register(source.action_tt_remit())
        for payment in payments:
            self.match_bank(payment)
        accrual = source.tt_entry_ids
        remits = accrual.line_ids.filtered(lambda l: l.tt_payroll_role == 'remit')
        before = remits.matched_debit_ids
        self.assertTrue(all(l.reconciled for l in remits))
        self.assertFalse(any((source.tt_wages_due, source.tt_wages_bank, source.tt_remit_due, source.tt_remit_bank)))

        def receipt(partner, amount, label):
            return self.env['account.bank.statement.line'].create({
                'journal_id': wage.journal_id.id, 'date': '2026-02-01', 'partner_id': partner.id,
                'payment_ref': label + ' ' + source.name, 'amount': amount})

        employee_return = receipt(wage.partner_id, original.net_pay, 'Employee return')
        wizard = self.env['spx.tt.payroll.refund.wizard'].create({
            'run_id': source.id, 'receipt_id': employee_return.id, 'gross_return': original.gross_pay})
        count = self.env['account.move'].search_count([])
        with self.assertRaisesRegex(UserError, 'original remittances were paid'), self.env.cr.savepoint():
            wizard.action_record()
        self.assertFalse(source.tt_refund_ids)
        self.assertFalse(employee_return.is_reconciled)
        self.assertEqual(self.env['account.move'].search_count([]), count)
        paye_return = receipt(self.authority, original.paye_amount, 'Authority repayment')
        nis_total = original.employee_nis_amount + original.employer_nis_amount
        nis_return = receipt(insurance, nis_total, 'Authority repayment')
        wizard.authority_receipt_ids = paye_return
        with self.assertRaisesRegex(UserError, 'QA National Insurance'), self.env.cr.savepoint():
            wizard.action_record()
        wizard.authority_receipt_ids = nis_return | paye_return
        correction = self.env[source._name].browse(wizard.action_record()['res_id'])
        self.assertEqual(wizard.action_record()['res_id'], correction.id)
        self.assertEqual(correction.tt_authority_return_ids, nis_return | paye_return)
        self.assertTrue(all(s.is_reconciled for s in (employee_return | nis_return | paye_return)))
        self.assertEqual(remits.matched_debit_ids, before)
        self.assertTrue(all(p.is_matched for p in payments | wage))
        self.assertFalse(accrual.reversal_move_ids)
        self.assertEqual(original.locked_summary, frozen)
        for key in ('gross', 'net', 'paye', 'nis', 'hsur'):
            self.assertAlmostEqual(correction.employee_line_ids.locked_summary['ytd'][key], regular.locked_summary['ytd'][key])
        self.assertEqual(correction.tt_entry_ids.state, 'posted')
        self.assertFalse(any((correction.tt_wages_due, correction.tt_wages_bank,
                              correction.tt_remit_due, correction.tt_remit_bank)))

    def test_authorized_statutory_credit_survives_partial_use_and_retry(self):
        self.env.ref('base.TTD').active = True
        self.env.company.currency_id = self.env.ref('base.TTD')
        insurance = self.env['res.partner'].create({'name': 'QA Insurance'})
        self.cfg.rule_ids.filtered(lambda r: r.pay_item_id.statutory_code in
                                   ('employee_nis', 'employer_nis')).partner_id = insurance
        base, regular = self.full_pay()
        base.action_approve()
        source, wage = self._pay_bonus(base)
        original = source.employee_line_ids
        frozen = original.locked_summary
        for payment in self.register(source.action_tt_remit()):
            self.match_bank(payment)
        booked = source.tt_entry_ids.line_ids.filtered(lambda l: l.tt_payroll_role == 'remit')
        original_matches = booked.matched_debit_ids
        receipt = self.env['account.bank.statement.line'].create({
            'journal_id': wage.journal_id.id, 'date': source.payment_date, 'partner_id': wage.partner_id.id,
            'payment_ref': 'QA Employee return '+source.name, 'amount': source.net_pay})
        wiz = self.env['spx.tt.payroll.refund.wizard'].create({
            'run_id': source.id, 'receipt_id': receipt.id, 'gross_return': original.gross_pay})
        for decision in ('pending', 'employee'):
            wiz.settlement = decision
            with self.assertRaisesRegex(UserError, 'no employer credit'), self.env.cr.savepoint():
                wiz.action_record()
            self.assertFalse(source.tt_refund_ids)
        wiz.settlement = 'credit'
        paye = original.paye_amount
        nis = original.employee_nis_amount + original.employer_nis_amount
        wiz.credit_input_ids = [
            Command.create({'partner_id': partner.id, 'reference': ref, 'notice_date': source.payment_date, 'amount': amount})
            for partner, ref, amount in [(self.authority, 'QA-TAX', paye), (insurance, 'QA-INS', nis)]]
        tax = wiz.credit_input_ids.filtered(lambda n: n.partner_id == self.authority)
        tax.amount = paye + 0.01
        with self.assertRaisesRegex(UserError, 'authorized amount'), self.env.cr.savepoint():
            wiz.action_record()
        tax.amount = paye
        refund = self.env[source._name].browse(wiz.action_record()['res_id'])
        self.assertEqual(wiz.action_record()['res_id'], refund.id)
        self.assertFalse(refund.tt_authority_return_ids)
        self.assertEqual(len(refund.tt_credit_ids), 2)
        self.assertAlmostEqual(sum(refund.tt_credit_ids.mapped('remaining')), paye + nis)
        self.assertTrue(receipt.is_reconciled)
        self.assertFalse(refund.tt_remit_due)
        self.assertEqual(original_matches, booked.matched_debit_ids)
        self.assertEqual(frozen, original.locked_summary)
        self.assertEqual(refund.employee_line_ids.locked_summary['ytd']['net'], regular.locked_summary['ytd']['net'])
        self.assertFalse(list(base._tt_available_credit_pairs(booked)))
        with self.assertRaisesRegex(UserError, 'no outstanding'):
            refund.action_tt_remit()

        for month, end, salary in [('02', '28', 9500), ('03', '31', 30000)]:
            self.employee.tt_monthly_salary = salary
            run = self.env[source._name].with_context(skip_tt_payroll_auto_load=True).create({
                'company_id': self.env.company.id, 'pay_frequency_id': self.monthly.id,
                'date_start': f'2026-{month}-01', 'date_end': f'2026-{month}-{end}',
                'payment_date': f'2026-{month}-{end}'})
            line = self.env[original._name].create({'run_id': run.id, 'employee_id': self.employee.id})
            self.env['spx.tt.payroll.hours.adjustment.wizard'].create({
                'run_employee_id': line.id, 'adjustment_hours': line.scheduled_hours,
                'reason': 'QA credit test'}).action_apply_adjustment()
            line.action_confirm_attendance()
            run.action_calculate()
            line.action_mark_reviewed()
            run.action_approve()
            run.tt_entry_ids.action_post()
            full = run.tt_remit_due
            slip = line.locked_summary
            starting_credit = sum(refund.tt_credit_ids.mapped('remaining'))
            entries = self.env['account.move'].search_count([])
            statements = self.env['account.bank.statement.line'].search_count([])
            action = run.action_tt_remit()
            self.assertEqual(action['context']['default_payment_date'], max(run.payment_date, fields.Date.context_today(run)))
            remainder = sum(refund.tt_credit_ids.mapped('remaining'))
            applied = starting_credit - remainder
            self.assertGreater(applied, 0)
            self.assertAlmostEqual(run.tt_applied_credit, applied)
            if month == '02':
                self.assertGreater(remainder, 0)
            self.assertAlmostEqual(run.tt_remit_due, full - applied)
            self.assertEqual(self.env['account.move'].search_count([]), entries)
            self.assertEqual(self.env['account.bank.statement.line'].search_count([]), statements)
            self.assertEqual(line.locked_summary, slip)
            self.assertIn(run, refund.tt_credit_ids.applied_run_ids)
            run.action_tt_remit()
            self.assertAlmostEqual(sum(refund.tt_credit_ids.mapped('remaining')), remainder)
            self.assertAlmostEqual(run.tt_remit_due, full - applied)
        self.assertAlmostEqual(sum(refund.tt_credit_ids.mapped('remaining')), 0)
        self.assertEqual(booked.matched_debit_ids, original_matches)

    def test_recurring_allowance_dues_and_loan_final_instalment(self):
        self.env.ref('base.TTD').active = True
        self.env.company.currency_id = self.env.ref('base.TTD')
        loan = self.env.ref('spx_tt_payroll.pay_item_loan')
        union = self.env.ref('spx_tt_payroll.pay_item_union_dues')
        phone = self.env.ref('spx_tt_payroll.pay_item_phone_allowance')
        receivable = self.company_data['default_account_receivable']
        union_partner = self.env['res.partner'].create({'name': 'QA Membership'})
        self.env['spx.tt.payroll.account.rule'].create([
            {'setup_id': self.cfg.id, 'pay_item_id': loan.id, 'credit_id': receivable.id},
            {'setup_id': self.cfg.id, 'pay_item_id': union.id, 'credit_id': self.cfg.net_account_id.id,
             'partner_id': union_partner.id}])
        assignments = self.env['spx.tt.employee.pay.item']
        for item, values in [(loan, {'amount': 250, 'remaining_balance': 275}),
                             (phone, {'amount': 300}), (union, {'amount': 75, 'end_date': '2026-02-28'})]:
            assignments |= assignments.create(dict(values, employee_id=self.employee.id, pay_item_id=item.id,
                                                    start_date='2026-01-01', pay_frequency_ids=[Command.set(self.monthly.ids)]))
        plan = assignments.filtered(lambda assignment: assignment.pay_item_id == loan)
        partner = self.employee.work_contact_id
        journal = self.company_data['default_journal_misc']
        advance = self.env['account.move'].create({'journal_id': journal.id, 'date': '2026-01-01',
            'ref': 'QA loan advance', 'line_ids': [
                Command.create({'name': 'Loan advanced', 'partner_id': partner.id, 'account_id': receivable.id,
                                'debit': 275, 'date_maturity': '2026-01-01'}),
                Command.create({'name': 'Loan disbursement', 'account_id': self.company_data['default_journal_bank'].default_account_id.id,
                                'credit': 275})]})
        advance.action_post()
        opening = advance.line_ids.filtered(lambda l: l.account_id == receivable)
        slips = []
        for month, end, payment, remaining, dues in [('01', '31', 250, 25, 75), ('02', '28', 25, 0, 75), ('03', '31', 0, 0, 0)]:
            run = self.env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
                'pay_frequency_id': self.monthly.id, 'date_start': f'2026-{month}-01',
                'date_end': f'2026-{month}-{end}', 'payment_date': f'2026-{month}-{end}'})
            line = self.env['spx.tt.payroll.run.employee'].create({'run_id': run.id,'employee_id': self.employee.id})
            self.env['spx.tt.payroll.hours.adjustment.wizard'].create({'run_employee_id': line.id,
                'adjustment_hours': line.scheduled_hours, 'reason': 'QA full schedule'}).action_apply_adjustment()
            line.action_confirm_attendance()
            run.action_calculate()
            line.action_mark_reviewed()
            row = line.item_line_ids.filtered(lambda i: i.pay_item_id == loan)
            self.assertEqual(len(row), int(bool(payment)))
            self.assertAlmostEqual(sum(row.mapped('amount')), payment)
            self.assertAlmostEqual(sum(row.mapped('loan_payslip_balance')), remaining)
            self.assertAlmostEqual(plan.remaining_balance, remaining + payment)
            self.assertAlmostEqual(line.gross_pay, 9800)
            self.assertAlmostEqual(line.taxable_earnings, 9800)
            self.assertAlmostEqual(sum(line.item_line_ids.filtered(lambda i: i.pay_item_id == union).mapped('amount')), dues)
            run.action_approve()
            self.assertEqual(run.state, 'approved')
            self.assertAlmostEqual(plan.remaining_balance, remaining)
            self.assertEqual(plan.auto_include, bool(remaining))
            with self.assertRaises(UserError), self.env.cr.savepoint():
                run.action_approve()
            self.assertAlmostEqual(plan.remaining_balance, remaining)
            run.tt_entry_ids.action_post()
            recovery = run.tt_entry_ids.line_ids.filtered(lambda l:l.tt_payroll_role == 'recovery')
            self.assertAlmostEqual(sum(recovery.mapped('credit')), payment)
            if recovery:
                self.assertEqual(recovery.partner_id, partner)
                self.assertEqual(recovery.account_id, receivable)
                self.assertNotIn(recovery.id, run.action_tt_remit()['context']['active_ids'])
                (opening | recovery).reconcile()
            self.assertAlmostEqual(opening.amount_residual, remaining)
            remits = run.tt_entry_ids.line_ids.filtered(lambda l: l.partner_id == union_partner)
            self.assertAlmostEqual(sum(remits.mapped('credit')), dues)
            self.assertAlmostEqual(line.net_pay, line.gross_pay - line.paye_amount - line.health_surcharge_amount
                                   - line.employee_nis_amount - payment - dues)
            slips.append(line)
        self.assertAlmostEqual(slips[0].loan_item_ids.loan_payslip_balance, 25)
        self.assertAlmostEqual(slips[-1].locked_summary['ytd']['loans'], 275)
