from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class SubcontractorRetentionEarlyConfirmWizard(models.TransientModel):
    _name = 'subcontractor.retention.early.confirm.wizard'
    _description = 'تأكيد فك الضمان قبل الاستحقاق'

    billing_id = fields.Many2one(
        'subcontractor.billing', string='المستخلص', required=True,
        readonly=True)
    partner_id = fields.Many2one(
        related='billing_id.partner_id', string='مقاول الباطن',
        readonly=True)
    amount = fields.Float(string='مبلغ فك الضمان', readonly=True)
    billing_date = fields.Date(
        related='billing_id.billing_date', string='تاريخ المستخلص',
        readonly=True)
    retention_months = fields.Integer(
        related='billing_id.retention_months',
        string='فترة الضمان المسجلة بالشهور', readonly=True)
    retention_due_date = fields.Date(
        related='billing_id.retention_due_date',
        string='تاريخ استحقاق فك الضمان', readonly=True)
    elapsed_period = fields.Char(
        string='الفترة المنقضية منذ المستخلص',
        compute='_compute_periods', readonly=True)
    remaining_period = fields.Char(
        string='الفرق المتبقي حتى الاستحقاق',
        compute='_compute_periods', readonly=True)
    warning = fields.Text(
        string='تنبيه وتأكيد', compute='_compute_periods', readonly=True)
    confirm_early_release = fields.Boolean(
        string='أؤكد صراحة فك الضمان قبل انقضاء الفترة المتفق عليها')

    @api.depends('billing_id')
    def _compute_periods(self):
        for wizard in self:
            if not wizard.billing_id:
                wizard.elapsed_period = ''
                wizard.remaining_period = ''
                wizard.warning = ''
                continue
            info = wizard.billing_id._retention_early_info()
            wizard.elapsed_period = '%s (%s يوم)' % (
                info['elapsed_text'], info['elapsed_days'])
            wizard.remaining_period = '%s (%s يوم)' % (
                info['remaining_text'], info['remaining_days'])
            wizard.warning = wizard.billing_id._retention_early_warning()

    def action_confirm_early_release(self):
        self.ensure_one()
        if not self.env.user.has_group(
                'subcontractor_billing_farah.group_retention_release_approver'):
            raise ValidationError('اعتماد فك الضمان من صلاحية معتمد فك الضمان فقط.')
        if not self.confirm_early_release:
            raise ValidationError(
                'لازم تعلّم على التأكيد الصريح قبل فك الضمان '
                'قبل انقضاء الفترة المتفق عليها.')
        billing = self.billing_id
        if float_compare(
                self.amount, billing.retention_release_request_amount,
                precision_digits=2) != 0:
            raise ValidationError(
                'طلب فك الضمان اتغير؛ اقفل الرسالة واعتمد الطلب من جديد.')
        info = billing._retention_early_info()
        token = '%s|%s|%s' % (
            billing.id, self.amount, info['due_date'])
        billing.with_context(
            early_retention_release_confirmed=token
        ).action_approve_retention_release()
        return {'type': 'ir.actions.act_window_close'}
