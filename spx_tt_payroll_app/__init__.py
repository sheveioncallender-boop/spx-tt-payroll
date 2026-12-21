from odoo.addons.spx_tt_payroll.lifecycle import hide_workspace, restore_workspace


def post_init_hook(env):
    restore_workspace(env)


def uninstall_hook(env):
    hide_workspace(env)
