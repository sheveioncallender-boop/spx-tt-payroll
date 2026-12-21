from odoo import api, SUPERUSER_ID
from odoo.addons.spx_tt_payroll.lifecycle import install_launcher


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    company_ids = env['spx.tt.payroll.run'].search([]).company_id.ids
    env['res.company'].browse(company_ids).write({'tt_setup_step': 'existing'})
    install_launcher(env)
