from odoo import api, fields, models
from odoo.tools import float_compare


class SubcontractorPartnerSummaryWizard(models.TransientModel):
    _name = 'subcontractor.partner.summary.wizard'
    _description = 'ملخص موقف مقاول الباطن'

    billing_id = fields.Many2one(
        'subcontractor.billing', string='المستخلص', required=True)
    partner_id = fields.Many2one(
        related='billing_id.partner_id', string='مقاول الباطن', readonly=True)
    company_id = fields.Many2one(
        related='billing_id.company_id', string='الشركة', readonly=True)
    # Credit balance in the payable account = owed to the contractor.
    # Debit balance = advance taken on account of work.
    payable_balance = fields.Float(
        string='رصيد حساب المقاول الحالي (دائن موجب)', readonly=True)
    # Balance clarity: what the account showed BEFORE this billing, this
    # billing's net, and the projected balance AFTER posting it — so nobody
    # reads the pre-posting balance as the final amount owed.
    previous_balance = fields.Float(
        string='الرصيد السابق قبل هذا المستخلص (دائن موجب)', readonly=True)
    projected_balance = fields.Float(
        string='الرصيد بعد ترحيل هذا المستخلص (دائن موجب)', readonly=True)
    owed_amount = fields.Float(
        string='رصيد دائن مستحق للمقاول', readonly=True)
    advance_amount = fields.Float(
        string='رصيد مدين (دفعة مقدمة)', readonly=True)
    balance_source = fields.Char(string='مصدر الرصيد', readonly=True)
    total_contract_value = fields.Float(
        string='إجمالي قيمة بنود العقد', readonly=True)
    total_executed_value = fields.Float(
        string='إجمالي قيمة المنفذ', readonly=True)
    total_remaining_value = fields.Float(
        string='إجمالي قيمة المتبقي', readonly=True)
    total_retention_held = fields.Float(
        string='إجمالي الضمان المحجوز', readonly=True)
    total_retention_due = fields.Float(
        string='إجمالي ضمان مفكوك مستحق الصرف', readonly=True)
    net_payable = fields.Float(
        related='billing_id.net_payable', string='صافي هذا المستخلص',
        readonly=True)
    remaining_amount = fields.Float(
        related='billing_id.remaining_amount',
        string='المتبقي للسداد من هذا المستخلص', readonly=True)
    line_ids = fields.One2many(
        'subcontractor.partner.summary.wizard.line', 'wizard_id',
        string='بنود العقد')

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create(vals_list)
        for wizard in wizards:
            wizard._fill_summary()
        return wizards

    def _fill_summary(self):
        self.ensure_one()
        billing = self.billing_id
        partner = billing.partner_id
        account = billing._resolve_payable_account()
        balance = 0.0
        source = 'لا يوجد حساب مستحقات مضبوط في المستخلص'
        if account:
            lines = self.env['account.move.line'].search([
                ('account_id', '=', account.id),
                ('partner_id', '=', partner.id),
                ('company_id', '=', billing.company_id.id),
                ('parent_state', '=', 'posted'),
            ])
            # balance = debit - credit; flip so credit (owed) is positive.
            balance = -sum(lines.mapped('balance'))
            source = 'رصيد حساب %s باسم المقاول من القيود المرحلة' % (
                account.display_name)
        items = self.env['subcontractor.contract.item'].search([
            ('partner_id', '=', partner.id),
            ('company_id', '=', billing.company_id.id),
        ])
        line_vals = []
        for item in items:
            executed_qty = item.executed_qty
            if billing.state != 'posted':
                # Include the just-approved billing so the position shown
                # already reflects it.
                executed_qty += sum(billing.line_ids.filtered(
                    lambda l: l.contract_item_id == item).mapped('period_qty'))
            remaining_qty = item.contract_qty - executed_qty
            line_vals.append((0, 0, {
                'contract_item_id': item.id,
                'project_id': item.project_id.id,
                'contract_qty': item.contract_qty,
                'executed_qty': executed_qty,
                'remaining_qty': remaining_qty,
                'contract_value': item.contract_value,
                'executed_value': executed_qty * item.unit_price,
                'remaining_value': remaining_qty * item.unit_price,
            }))
        partner_billings = self.env['subcontractor.billing'].search([
            ('partner_id', '=', partner.id),
            ('company_id', '=', billing.company_id.id),
            ('state', '=', 'posted'),
        ])
        # Before posting, the account balance does not yet include this
        # billing: previous = current balance, projected = previous + net
        # (e.g. 9,000 + 10,500 = 19,500). Once posted, the balance already
        # includes it, so previous/projected both show the live balance.
        if billing.state == 'posted':
            previous_balance = balance
            projected_balance = balance
        else:
            previous_balance = balance
            projected_balance = balance + billing.net_payable
        self.write({
            'payable_balance': balance,
            'previous_balance': previous_balance,
            'projected_balance': projected_balance,
            'owed_amount': projected_balance if float_compare(
                projected_balance, 0.0, precision_digits=2) > 0 else 0.0,
            'advance_amount': -projected_balance if float_compare(
                projected_balance, 0.0, precision_digits=2) < 0 else 0.0,
            'balance_source': source,
            'total_contract_value': sum(items.mapped('contract_value')),
            'total_executed_value': sum(
                v[2]['executed_value'] for v in line_vals),
            'total_remaining_value': sum(
                v[2]['remaining_value'] for v in line_vals),
            'total_retention_held': sum(
                partner_billings.mapped('retention_remaining')),
            'total_retention_due': sum(
                partner_billings.mapped('retention_due_amount')),
            'line_ids': line_vals,
        })


class SubcontractorPartnerSummaryWizardLine(models.TransientModel):
    _name = 'subcontractor.partner.summary.wizard.line'
    _description = 'بند عقد في ملخص موقف المقاول'

    wizard_id = fields.Many2one(
        'subcontractor.partner.summary.wizard', required=True,
        ondelete='cascade')
    contract_item_id = fields.Many2one(
        'subcontractor.contract.item', string='بند العقد', readonly=True)
    project_id = fields.Many2one(
        'project.project', string='المشروع', readonly=True)
    contract_qty = fields.Float(string='كمية العقد', readonly=True)
    executed_qty = fields.Float(string='المنفذ', readonly=True)
    remaining_qty = fields.Float(string='المتبقي', readonly=True)
    contract_value = fields.Float(string='قيمة العقد', readonly=True)
    executed_value = fields.Float(string='قيمة المنفذ', readonly=True)
    remaining_value = fields.Float(string='قيمة المتبقي', readonly=True)
