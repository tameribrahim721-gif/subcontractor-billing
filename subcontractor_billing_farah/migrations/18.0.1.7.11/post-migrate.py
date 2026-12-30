import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Give existing finance users full accounting features.

    The Journal Items tab on a posted journal entry is restricted to
    account.group_account_readonly, which only
    account.group_account_user (Show Full Accounting Features) implies.
    On a fresh database nobody has it, so opening the posted entry
    showed Other Info only, with no entry lines.

    security.xml now makes the finance group imply
    account.group_account_user for new installs/assignments. Force the
    same on existing installs and add the current finance users to the
    accounting group directly, so the tab appears after upgrade
    without anyone hunting through general settings.
    """
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    finance = env.ref('subcontractor_billing_farah.group_billing_finance')
    accounting = env.ref('account.group_account_user')
    if accounting not in finance.implied_ids:
        finance.write({'implied_ids': [(4, accounting.id)]})
    missing = finance.users - accounting.users
    if missing:
        accounting.write({'users': [(4, user.id) for user in missing]})
    _logger.info(
        'subcontractor_billing_farah: finance group implies %s; '
        '%s existing finance user(s) added to it',
        accounting.name, len(missing))
