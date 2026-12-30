import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Force menu groups for the retention approver.

    Menu ``groups`` in XML data do not reliably overwrite ``groups_id``
    on an already-existing ir.ui.menu record during upgrade, so the
    retention approver alone never saw the root menu. Write it directly.
    """
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    preparer = env.ref(
        'subcontractor_billing_farah.group_billing_preparer')
    approver = env.ref(
        'subcontractor_billing_farah.group_retention_release_approver')
    # Approver must be an internal user to see backend menus at all.
    internal = env.ref('base.group_user')
    if internal not in approver.implied_ids:
        approver.write({'implied_ids': [(4, internal.id)]})
    for xmlid in ('menu_subcontractor_root', 'menu_subcontractor_billing'):
        menu = env.ref('subcontractor_billing_farah.' + xmlid)
        menu.write({'groups_id': [(6, 0, [preparer.id, approver.id])]})
        _logger.info(
            'subcontractor_billing_farah: menu %s groups set to %s',
            xmlid, menu.groups_id.mapped('name'))
