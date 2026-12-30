from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class SubcontractorRetentionReleaseWizard(models.TransientModel):
    _name = 'subcontractor.retention.release.wizard'
    _description = 'طلب فك ضمان مستخلص'

    billing_id = fields.Many2one(
        'subcontractor.billing', string='المستخلص', required=True)
    partner_id = fields.Many2one(
        related='billing_id.partner_id', string='مقاول الباطن', readonly=True)
    retention_remaining = fields.Float(
        related='billing_id.retention_remaining',
        string='متبقي الضمان المحجوز', readonly=True)
    billing_date = fields.Date(
        related='billing_id.billing_date', string='تاريخ المستخلص',
        readonly=True)
    retention_months = fields.Integer(
        related='billing_id.retention_months',
        string='فترة الضمان المسجلة بالشهور', readonly=True)
    retention_due_date = fields.Date(
        related='billing_id.retention_due_date',
        string='تاريخ استحقاق فك الضمان', readonly=True)
    early_warning = fields.Text(
        string='تنبيه الفك قبل الاستحقاق',
        compute='_compute_early_warning', readonly=True)
    amount = fields.Float(
        string='مبلغ فك الضمان', required=True,
        help='الافتراضي هو متبقي الضمان كله؛ قلّله فقط عند فك جزء من الضمان.')

    @api.depends('billing_id')
    def _compute_early_warning(self):
        for wizard in self:
            wizard.early_warning = (
                wizard.billing_id._retention_early_warning()
                if wizard.billing_id else '')

    @api.onchange('billing_id')
    def _onchange_billing(self):
        if self.billing_id:
            self.amount = self.billing_id.retention_remaining

    def action_confirm_request(self):
        self.ensure_one()
        billing = self.billing_id
        if not self.env.user.has_group(
                'subcontractor_billing_farah.group_billing_finance'):
            raise ValidationError('طلب فك الضمان من صلاحية المحاسب/المدير المالي فقط.')
        if billing.state != 'posted':
            raise ValidationError('لا يمكن طلب فك الضمان قبل ترحيل المستخلص.')
        if billing.retention_release_request_amount > 0:
            raise ValidationError('يوجد طلب فك ضمان بانتظار الاعتماد لهذا المستخلص.')
        if float_compare(self.amount, 0.0, precision_digits=2) <= 0:
            raise ValidationError('مبلغ فك الضمان يجب أن يكون أكبر من الصفر.')
        if float_compare(self.amount, billing.retention_remaining,
                         precision_digits=2) > 0:
            raise ValidationError(
                'مبلغ فك الضمان (%s) أكبر من متبقي الضمان المحجوز (%s).'
                % (self.amount, billing.retention_remaining))
        billing.with_context(subcontractor_billing_internal=True).write({
            'retention_release_request_amount': self.amount,
            'retention_release_requested_by': self.env.user.id,
            'retention_release_request_date': fields.Datetime.now(),
        })
        billing.message_post(
            body='تم طلب فك ضمان بمبلغ %s من المستخلص %s بانتظار الاعتماد.'
                 % (self.amount, billing.name))
        return {'type': 'ir.actions.act_window_close'}
