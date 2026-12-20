from odoo import _, models


class AnnualReportingLink(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'
    def action_td4_returns(self):
        self.ensure_one()
        self.check_access('read')
        action = self.env['ir.actions.actions']._for_xml_id('spx_tt_payroll.action_td4_returns')
        year = self.date_from.year
        action['help'] = _('Load saved payroll to prepare annual employee certificates.')
        action.update(context={'default_company_id': self.company_id.id, 'default_income_year': year},
                      domain=[('company_id', '=', self.company_id.id), ('income_year', '=', year)])
        return action
