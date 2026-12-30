def migrate(cr, version):
    # Before 18.0.1.3.0, retention_released meant retention actually paid
    # out directly from the retention account. It now means released into
    # the contractor's payable account, with retention_paid tracking the
    # cash. Old released amounts were already paid, so mirror them.
    cr.execute("""
        UPDATE subcontractor_billing
           SET retention_paid = retention_released
         WHERE retention_paid IS NULL OR retention_paid = 0
    """)
