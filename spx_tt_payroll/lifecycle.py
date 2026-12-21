"""The removable launcher owns no business records. Retention never copies or replays payroll."""
import json
from urllib.parse import urlsplit

from odoo import _
from odoo.exceptions import ValidationError

CORE = 'spx_tt_payroll'
APP = 'spx_tt_payroll_app'
BRIDGE = 'spx_tt_payroll_account'
RETAINED = CORE + '.retained_workspace'
BACKUP_PORTAL = CORE + '.backup_portal_url'
SURFACES = (
    CORE + '.menu_tt_payroll_root',
    CORE + '.res_config_settings_view_form_tt_payroll',
    CORE + '.view_employee_form_tt_payroll',
    CORE + '.view_employee_tree_tt_payroll',
    CORE + '.view_employee_search_tt_payroll',
    BRIDGE + '.finance_setup_menu',
    BRIDGE + '.move_payroll_origin_form',
)


def validate_backup_portal(url):
    if not url:
        return
    try:
        parts = urlsplit(url)
        valid = (parts.scheme == 'https' and parts.hostname and parts.username is None
                 and parts.password is None and '\\' not in url and not any(ch.isspace() for ch in url))
    except ValueError:
        valid = False
    if not valid:
        raise ValidationError(_('Enter an HTTPS link to the hosting backup page without credentials.'))


def hide_workspace(env):
    params = env['ir.config_parameter'].sudo()
    saved = set(json.loads(params.get_param(RETAINED, '[]')))
    for xid in SURFACES:
        record = env.ref(xid, raise_if_not_found=False)
        if record and record.active:
            saved.add(xid)
            record.active = False
    params.set_param(RETAINED, json.dumps(sorted(saved)))


def restore_workspace(env):
    params = env['ir.config_parameter'].sudo()
    for xid in json.loads(params.get_param(RETAINED, '[]')):
        if xid in SURFACES:
            record = env.ref(xid, raise_if_not_found=False)
            if record:
                record.active = True
    params.set_param(RETAINED, False)


def install_launcher(env):
    # Also support upgrades and integrations which still install the original technical name.
    launcher = env['ir.module.module'].search([('name', '=', APP)], limit=1)
    if not launcher:
        env['ir.module.module'].update_list()
        launcher = env['ir.module.module'].search([('name', '=', APP)], limit=1)
    if launcher.state == 'uninstalled':
        launcher.button_install()


def purge_owned_data(env):
    # Odoo drops model tables. Polymorphic links (including binary attachments and
    # chatter) can outlive a table because their resource ID has no database FK.
    owned = env['ir.model.data'].search([
        ('module', 'in', [CORE, BRIDGE]), ('model', '=', 'ir.model'),
    ])
    models = [m for m in env['ir.model'].browse(owned.mapped('res_id')).exists().mapped('model')
              if m.startswith('spx.tt.')]
    for model, field in [('mail.activity', 'res_model'), ('mail.followers', 'res_model'),
                         ('mail.message', 'model'), ('ir.attachment', 'res_model')]:
        env[model].sudo().with_context(active_test=False).search([(field, 'in', models)]).unlink()
    for model, field in [('ir.filters', 'model_id'), ('ir.exports', 'resource'), ('base_import.mapping', 'res_model')]:
        if model in env:
            env[model].sudo().with_context(active_test=False).search([(field, 'in', models)]).unlink()
    # Shared employees keep their own documents and chatter. Remove only payroll
    # field attachments and payroll tracking values on these shared records.
    data = env['ir.model.data'].search([('module', 'in', [CORE, BRIDGE]), ('model', '=', 'ir.model.fields')])
    shared = env['ir.model.fields'].browse(data.mapped('res_id')).exists().filtered(
        lambda f: f.model not in models and f.name.startswith('tt_'))
    env['mail.tracking.value'].sudo().search([('field_id', 'in', shared.ids)]).unlink()
    for model, fields in shared.grouped('model').items():
        env['ir.attachment'].sudo().search([('res_model', '=', model), ('res_field', 'in', fields.mapped('name'))]).unlink()
    env['ir.config_parameter'].sudo().set_param(RETAINED, False)
    env['ir.config_parameter'].sudo().set_param(BACKUP_PORTAL, False)
