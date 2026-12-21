from . import models


def post_init_hook(env):
    from odoo.addons.spx_tt_payroll.lifecycle import RETAINED, hide_workspace
    if env['ir.config_parameter'].sudo().get_param(RETAINED):
        hide_workspace(env)
