from odoo import models


class AnnualReportingLink(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'
    def action_td4_returns(self):
        return self.env['ir.actions.actions']._for_xml_id('spx_tt_payroll.action_td4_returns')
