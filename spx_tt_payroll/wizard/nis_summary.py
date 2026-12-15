from odoo import models


class NISSummaryLink(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'

    def action_nis_summaries(self):
        self.ensure_one()
        self.check_access('read')
        action = self.env['ir.actions.actions']._for_xml_id('spx_tt_payroll.action_nis_summaries')
        action['context'] = dict(self.env.context, default_company_id=self.company_id.id,
                                 default_date_from=self.date_from, default_date_to=self.date_to)
        return action
