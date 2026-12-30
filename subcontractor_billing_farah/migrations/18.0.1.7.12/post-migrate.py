import logging
import os
from xml.etree import ElementTree

_logger = logging.getLogger(__name__)

# Wizard form views whose footer confirm button must always be visible
# to whoever opened the wizard. The role check lives in the wizard
# method itself, not in a groups attribute on the footer button: a
# groups-gated footer button can disappear from the dialog (leaving
# only Cancel) even for the user who legitimately opened it.
_WIZARD_VIEWS = {
    'wizard/payment_wizard_views.xml': 'view_payment_wizard_form',
    'wizard/retention_release_wizard_views.xml':
        'view_retention_release_wizard_form',
    'wizard/retention_early_confirm_wizard_views.xml':
        'view_retention_early_confirm_wizard_form',
    'wizard/partner_statement_wizard_views.xml':
        'view_partner_statement_wizard_form',
}


def migrate(cr, version):
    """Force the corrected wizard footers onto existing installs.

    Rewrites each wizard view's arch from the module file so the
    confirm button (oe_highlight, no groups gate) reaches databases
    where the stored view still carries the old footer.
    """
    from odoo import api, SUPERUSER_ID
    from odoo.modules.module import get_module_path

    env = api.Environment(cr, SUPERUSER_ID, {})
    module_path = get_module_path('subcontractor_billing_farah')
    for rel_path, xmlid in _WIZARD_VIEWS.items():
        view = env.ref(
            'subcontractor_billing_farah.%s' % xmlid,
            raise_if_not_found=False)
        if not view:
            continue
        tree = ElementTree.parse(os.path.join(module_path, rel_path))
        arch = None
        for record in tree.getroot().iter('record'):
            if record.get('id') != xmlid:
                continue
            for field in record.iter('field'):
                if field.get('name') == 'arch':
                    arch = ''.join(
                        ElementTree.tostring(child, encoding='unicode')
                        for child in field)
                    break
        if arch:
            view.write({'arch': arch})
            _logger.info(
                'subcontractor_billing_farah: wizard view %s footer '
                'refreshed', xmlid)
