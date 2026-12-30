from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class SubcontractorPaymentWizard(models.TransientModel):
    _name = 'subcontractor.payment.wizard'
    _description = 'سداد مستخلص / صرف ضمان'

    billing_id = fields.Many2one(
        'subcontractor.billing', string='المستخلص', required=True)
    payment_date = fields.Date(
        string='تاريخ السداد', default=fields.Date.today)
    payment_type = fields.Selection(
        [('payment', 'سداد مستخلص'), ('retention', 'صرف ضمان')],
        string='نوع العملية', default='payment', required=True)
    partner_id = fields.Many2one(
        related='billing_id.partner_id', string='مقاول الباطن', readonly=True)
    other_billing_ids = fields.Many2many(
        'subcontractor.billing', string='مستخلصات إضافية')
    paid_amount = fields.Float(string='المبلغ المدفوع', readonly=True)
    remaining_amount = fields.Float(
        string='متبقي المستخلصات للسداد', readonly=True)
    retention_remaining = fields.Float(
        string='متبقي الضمان المحجوز', readonly=True)
    retention_due_amount = fields.Float(
        string='ضمان مفكوك مستحق الصرف', readonly=True)
    # Contractor account position, shown BEFORE paying so an advance taken
    # earlier is never missed (and paid twice). Credit-positive balance:
    # positive = owed to the contractor, negative = advance he has taken.
    account_balance = fields.Float(
        string='رصيد حساب المقاول الحالي (دائن موجب)', readonly=True)
    owed_amount = fields.Float(
        string='رصيد دائن مستحق للمقاول', readonly=True)
    advance_amount = fields.Float(
        string='رصيد مدين (دفعة مقدمة)', readonly=True)
    balance_difference = fields.Float(
        string='الفرق بين متبقي المستخلصات ورصيد الحساب', readonly=True,
        help='موجب يعني أن جزءًا من متبقي المستخلصات سبق تغطيته بدفعة '
             'مقدمة في حساب المقاول؛ صافي المستحق فعليًا هو رصيد الحساب.')
    account_name = fields.Char(string='حساب المقاول', readonly=True)
    early_retention_warning = fields.Text(
        string='تنبيه صرف الضمان قبل الاستحقاق', readonly=True)
    confirm_early_retention = fields.Boolean(
        string='أؤكد صراحة صرف الضمان قبل انقضاء الفترة المتفق عليها')
    line_ids = fields.One2many(
        'subcontractor.payment.wizard.line', 'wizard_id',
        string='بنود القيمة المسددة')
    unpaid_line_ids = fields.One2many(
        'subcontractor.payment.wizard.unpaid.line', 'wizard_id',
        string='مستخلصات قديمة غير مسددة بالكامل')

    def _real_billings(self):
        ids = [b._origin.id or b.id
               for b in (self.billing_id | self.other_billing_ids)]
        return self.env['subcontractor.billing'].browse(
            [i for i in ids if isinstance(i, int)])

    def _fill_totals_and_balance(self):
        billings = self._real_billings()
        self.paid_amount = sum(b.paid_amount for b in billings)
        self.remaining_amount = sum(b.remaining_amount for b in billings)
        self.retention_remaining = sum(
            b.retention_remaining for b in billings)
        self.retention_due_amount = sum(
            b.retention_due_amount for b in billings)
        balance = 0.0
        account_name = False
        billing = self.billing_id._origin if self.billing_id else False
        if billing and isinstance(billing.id, int):
            account = billing.payable_account_id or billing.partner_id.with_company(
                billing.company_id).subcontractor_payable_account_id
            if account:
                account_name = account.display_name
                lines = self.env['account.move.line'].search([
                    ('account_id', '=', account.id),
                    ('partner_id', '=', billing.partner_id.id),
                    ('company_id', '=', billing.company_id.id),
                    ('parent_state', '=', 'posted'),
                ])
                balance = -sum(lines.mapped('balance'))
        self.account_balance = balance
        self.account_name = account_name
        self.owed_amount = balance if float_compare(
            balance, 0.0, precision_digits=2) > 0 else 0.0
        self.advance_amount = -balance if float_compare(
            balance, 0.0, precision_digits=2) < 0 else 0.0
        self.balance_difference = self.remaining_amount - balance
        warnings = []
        if self.payment_type == 'retention':
            for billing in billings:
                if (float_compare(billing.retention_due_amount, 0.0,
                                  precision_digits=2) > 0
                        and not billing.retention_early_confirmed_date):
                    warning = billing._retention_early_warning(
                        self.payment_date or fields.Date.today())
                    if warning:
                        warnings.append('%s: %s' % (billing.name, warning))
        self.early_retention_warning = '\n'.join(warnings)

    @api.onchange('billing_id', 'other_billing_ids', 'payment_type', 'payment_date')
    def _onchange_billings(self):
        self._fill_totals_and_balance()

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create(vals_list)
        for wizard in wizards:
            wizard._fill_totals_and_balance()
            wizard._fill_unpaid_billings()
        return wizards

    def _fill_unpaid_billings(self):
        self.ensure_one()
        billing = self.billing_id._origin if self.billing_id else False
        if not billing or not isinstance(billing.id, int):
            return
        unpaid = self.env['subcontractor.billing'].search([
            ('partner_id', '=', billing.partner_id.id),
            ('company_id', '=', billing.company_id.id),
            ('state', '=', 'posted'),
            ('id', '!=', billing.id),
            ('remaining_amount', '>', 0.0),
        ], order='billing_date, id')
        selected_ids = set(self.other_billing_ids.ids)
        self.unpaid_line_ids = [(5, 0, 0)] + [
            (0, 0, {'billing_id': item.id,
                    'selected': item.id in selected_ids})
            for item in unpaid
            if float_compare(item.remaining_amount, 0.0,
                             precision_digits=2) > 0]

    def action_add_selected_unpaid(self):
        self.ensure_one()
        self.other_billing_ids = [
            (6, 0, self.unpaid_line_ids.filtered('selected')
             .mapped('billing_id').ids)]
        self._fill_totals_and_balance()
        return {
            'type': 'ir.actions.act_window',
            'name': 'سداد مستخلص',
            'res_model': 'subcontractor.payment.wizard',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }

    def action_confirm_payment(self):
        self.ensure_one()
        if not self.env.user.has_group(
                'subcontractor_billing_farah.group_billing_finance'):
            raise ValidationError('السداد من صلاحية المحاسب/المدير المالي فقط.')
        if not self.line_ids or any(line.amount <= 0 for line in self.line_ids):
            raise ValidationError('كل سطر سداد يجب أن يكون بمبلغ أكبر من صفر.')
        total = sum(line.amount for line in self.line_ids)
        if self.billing_id in self.other_billing_ids:
            raise ValidationError('المستخلص الأساسي مكرر داخل المستخلصات الإضافية.')
        # Oldest billing first (date, then id for same-day billings), so a
        # partial combined payment settles the oldest debt before newer
        # billings regardless of which billing the wizard was opened from.
        billings = (self.billing_id | self.other_billing_ids).sorted(
            key=lambda b: (b.billing_date or fields.Date.today(), b.id))
        if any(b.state != 'posted' for b in billings):
            raise ValidationError('لا يمكن السداد إلا على مستخلصات مرحلة.')
        if any(b.partner_id != self.partner_id for b in billings):
            raise ValidationError('كل المستخلصات لازم تكون لنفس المقاول.')
        if not self.billing_id.journal_id:
            raise ValidationError('حدد دفتر اليومية في المستخلص قبل السداد.')
        # Always the subcontractor's OWN account (auto-created under the
        # main account if needed); never the main/group account.
        for b in billings:
            b._resolve_payable_account()
        payable_account_id = self.billing_id.payable_account_id.id
        currency_id = self.billing_id.company_id.currency_id.id
        partner_id = self.billing_id.partner_id.id

        # Allocation plan first (oldest first), then one annotated debit
        # line per billing so the contractor statement shows exactly what
        # each part settled.
        if self.payment_type == 'retention':
            # Retention was already released into the contractor's payable
            # account; paying it now debits that same account.
            due_total = sum(b.retention_due_amount for b in billings)
            if float_compare(due_total, 0.0, precision_digits=2) <= 0:
                raise ValidationError(
                    'لا يوجد ضمان مفكوك مستحق الصرف؛ اطلب فك الضمان واعتمده أولًا.')
            if float_compare(total, due_total, precision_digits=2) > 0:
                raise ValidationError(
                    'مبلغ صرف الضمان (%s) أكبر من الضمان المفكوك المستحق (%s).'
                    % (total, due_total))
            payable_part = total
            excess = 0.0
            caps = [(b, max(0.0, b.retention_due_amount)) for b in billings]
            label = 'صرف ضمان مستخلص رقم %s'
        else:
            payable_part = max(0.0, min(
                total, sum(b.remaining_amount for b in billings)))
            excess = total - payable_part
            caps = [(b, max(0.0, b.remaining_amount)) for b in billings]
            label = 'سداد مستخلص رقم %s'

        allocation = []
        remaining_to_allocate = payable_part
        for billing, cap in caps:
            part = min(remaining_to_allocate, cap)
            if float_compare(part, 0.0, precision_digits=2) > 0:
                allocation.append((billing, part))
            remaining_to_allocate -= part

        early_unconfirmed = []
        if self.payment_type == 'retention':
            for billing, part in allocation:
                if not billing.retention_early_confirmed_date:
                    warning = billing._retention_early_warning(
                        self.payment_date or fields.Date.today())
                    if warning:
                        early_unconfirmed.append((billing, warning))
            if early_unconfirmed and not self.confirm_early_retention:
                raise ValidationError(
                    'لا يمكن صرف الضمان قبل الاستحقاق من غير تأكيد صريح.\n'
                    + '\n'.join('%s: %s' % (b.name, w)
                                 for b, w in early_unconfirmed))
        line_vals = []
        for billing, part in allocation:
            line_vals.append((0, 0, {
                'account_id': payable_account_id,
                'name': label % billing.name,
                'debit': part, 'credit': 0.0,
                'partner_id': partner_id,
                'currency_id': currency_id,
            }))
        if excess > 0:
            # Advance on account of work: debit the contractor's own
            # payable account so his balance shows what he has taken.
            line_vals.append((0, 0, {
                'account_id': payable_account_id,
                'name': 'دفعة تحت حساب الشغل',
                'debit': excess, 'credit': 0.0,
                'partner_id': partner_id,
                'currency_id': currency_id,
            }))
        debit_name = label % ', '.join(billings.mapped('name'))
        for line in self.line_ids:
            line_vals.append((0, 0, {
                'account_id': line.account_id.id,
                'name': debit_name,
                'debit': 0.0, 'credit': line.amount,
                'partner_id': partner_id,
                'currency_id': currency_id,
            }))

        move = self.env['account.move'].sudo().create({
            'move_type': 'entry',
            'company_id': self.billing_id.journal_id.company_id.id,
            'journal_id': self.billing_id.journal_id.id,
            'date': self.payment_date,
            'ref': debit_name,
            'subcontractor_billing_id': self.billing_id.id,
            'line_ids': line_vals,
        })
        move.action_post()
        for billing, part in allocation:
            if self.payment_type == 'retention':
                vals = {'retention_paid': billing.retention_paid + part}
            else:
                vals = {'paid_amount': billing.paid_amount + part}
            billing.with_context(
                subcontractor_billing_internal=True).write(vals)
        for billing, warning in early_unconfirmed:
            billing.with_context(
                subcontractor_billing_internal=True).write({
                    'retention_early_confirmed_by': self.env.user.id,
                    'retention_early_confirmed_date': fields.Datetime.now(),
                    'retention_early_confirmation_note': warning,
                })
            billing.message_post(
                body='تم تأكيد صرف الضمان قبل الاستحقاق صراحة. ' + warning)
        return {'type': 'ir.actions.act_window_close'}


class SubcontractorPaymentWizardLine(models.TransientModel):
    _name = 'subcontractor.payment.wizard.line'
    _description = 'سطر سداد مستخلص'

    wizard_id = fields.Many2one(
        'subcontractor.payment.wizard', string='المستخلص', ondelete='cascade')
    account_id = fields.Many2one(
        'account.account', string='طريقة السداد', required=True)
    amount = fields.Float(string='المبلغ', required=True)


class SubcontractorPaymentWizardUnpaidLine(models.TransientModel):
    _name = 'subcontractor.payment.wizard.unpaid.line'
    _description = 'مستخلص قديم غير مسدد بالكامل'
    _order = 'billing_date, id'

    wizard_id = fields.Many2one(
        'subcontractor.payment.wizard', required=True, ondelete='cascade')
    selected = fields.Boolean(string='اختيار')
    billing_id = fields.Many2one(
        'subcontractor.billing', string='رقم المستخلص', required=True,
        readonly=True)
    billing_date = fields.Date(
        related='billing_id.billing_date', string='التاريخ', readonly=True)
    net_payable = fields.Float(
        related='billing_id.net_payable', string='الصافي', readonly=True)
    paid_amount = fields.Float(
        related='billing_id.paid_amount', string='المدفوع', readonly=True)
    remaining_amount = fields.Float(
        related='billing_id.remaining_amount', string='المتبقي',
        readonly=True)
