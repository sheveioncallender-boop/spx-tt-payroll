from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PayrollAccountingSetup(models.Model):
    _name = 'spx.tt.payroll.account.setup'
    _description = 'Payroll Accounting Setup'
    _rec_name = 'company_id'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    journal_id = fields.Many2one('account.journal', required=True, check_company=True,
                                 domain="[('type', '=', 'general')]")
    wage_account_id = fields.Many2one('account.account', string='Wage expense', required=True, check_company=True,
                                      domain="[('account_type', 'in', ['expense', 'expense_direct_cost'])]")
    net_account_id = fields.Many2one('account.account', string='Net wages payable', required=True, check_company=True,
                                     domain="[('account_type', '=', 'liability_payable')]")
    rule_ids = fields.One2many('spx.tt.payroll.account.rule', 'setup_id', string='Pay item accounts')

    _unique_company = models.Constraint('unique(company_id)', 'Use one payroll accounting setup per company.')

    @api.constrains('company_id', 'journal_id', 'net_account_id', 'wage_account_id')
    def _check_configuration(self):
        for cfg in self:
            if cfg.journal_id.type != 'general' or cfg.journal_id.company_id != cfg.company_id:
                raise ValidationError(_('Select a miscellaneous journal belonging to this payroll company.'))
            if cfg.net_account_id.account_type != 'liability_payable' or not cfg.net_account_id.reconcile:
                raise ValidationError(_('Net wages need a reconcilable payable account.'))
            if cfg.wage_account_id.account_type not in ('expense', 'expense_direct_cost'):
                raise ValidationError(_('Select a wage expense or direct cost account.'))
            if cfg.journal_id.currency_id and cfg.journal_id.currency_id != cfg.company_id.currency_id:
                raise ValidationError(_('The payroll journal must use the company currency.'))


class PayrollAccountingRule(models.Model):
    _name = 'spx.tt.payroll.account.rule'
    _description = 'Payroll Pay Item Account Mapping'
    _check_company_auto = True
    _rec_name = 'pay_item_id'

    setup_id = fields.Many2one('spx.tt.payroll.account.setup', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='setup_id.company_id', store=True)
    pay_item_id = fields.Many2one('spx.tt.pay.item', required=True, check_company=True, ondelete='restrict')
    debit_id = fields.Many2one('account.account', string='Expense account', check_company=True)
    credit_id = fields.Many2one('account.account', string='Payable or recovery account', check_company=True)
    partner_id = fields.Many2one('res.partner', string='Remit to', check_company=True,
                                 help='Payee for deductions and employer contributions. Employee recoveries use the employee contact.')

    _unique_item = models.Constraint('unique(setup_id, pay_item_id)', 'Map each pay item only once per company.')

    @api.constrains('pay_item_id', 'debit_id', 'credit_id', 'partner_id', 'company_id')
    def _check_mapping(self):
        for rule in self:
            item = rule.pay_item_id
            expense = item.category in ('earning', 'employer')
            if expense != bool(rule.debit_id) or (rule.debit_id and rule.debit_id.account_type not in ('expense', 'expense_direct_cost')):
                raise ValidationError(_('Map an expense account for earnings and employer contributions only.'))
            if item.category == 'earning':
                if rule.credit_id or rule.partner_id:
                    raise ValidationError(_('An earning needs only an expense account.'))
                continue
            recovery = rule.credit_id.account_type in ('asset_receivable', 'asset_current') and rule.credit_id.reconcile
            payable = rule.credit_id.account_type == 'liability_payable' and rule.credit_id.reconcile
            if payable and rule.partner_id:
                continue
            if recovery and item.category == 'deduction' and item.statutory_code in (False, 'none') and not rule.partner_id:
                continue
            raise ValidationError(_('Choose a reconcilable payable and payee, or a reconcilable employee receivable for a non-statutory recovery.'))
