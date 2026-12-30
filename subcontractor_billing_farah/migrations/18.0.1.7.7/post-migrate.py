import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Force the root menu name on existing installs.

    The menu name is a translatable field, so an XML rename does not
    reliably overwrite the stored translation of an already-existing
    ir.ui.menu record during upgrade. Write it directly, and only
    for languages that are actually installed/active in this
    database (writing with an inactive language code raises
    "Invalid language code").
    """
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    menu = env.ref('subcontractor_billing_farah.menu_subcontractor_root')
    new_name = 'إدارة مستخلصات مقاولي الباطن'
    menu.write({'name': new_name})
    active_langs = env['res.lang'].search([('active', '=', True)]).mapped('code')
    for lang in active_langs:
        if lang.startswith('ar'):
            menu.with_context(lang=lang).write({'name': new_name})
    _logger.info(
        'subcontractor_billing_farah: root menu renamed to %s (langs: %s)',
        new_name, active_langs)
