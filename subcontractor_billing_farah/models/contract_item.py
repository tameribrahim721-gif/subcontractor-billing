from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class SubcontractorContractItem(models.Model):
    _name = 'subcontractor.contract.item'
    _description = 'بند عقد مقاول باطن'
    _order = 'partner_id, project_id, id'

    name = fields.Char(string='اسم البند', required=True)
    partner_id = fields.Many2one(
        'res.partner', string='مقاول الباطن', required=True, index=True)
    project_id = fields.Many2one('project.project', string='المشروع')
    uom_name = fields.Char(string='وحدة القياس')
    contract_qty = fields.Float(string='كمية العقد', required=True)
    unit_price = fields.Float(string='سعر الوحدة', required=True)
    expense_account_id = fields.Many2one(
        'account.account', string='حساب المصروف', required=True,
        domain="[('account_type', '=', 'expense'), ('company_ids', 'in', company_id)]",
        help='الحساب الذي تُحمَّل عليه أعمال هذا البند؛ يختاره المحاسب حسب طبيعة الشغل.')
    company_id = fields.Many2one(
        'res.company', string='الشركة', required=True,
        default=lambda self: self.env.company)
    currency_id = fields.Many2one(
        'res.currency', string='العملة', related='company_id.currency_id',
        readonly=True)
    active = fields.Boolean(string='نشط', default=True)

    contract_value = fields.Float(
        string='قيمة البند بالعقد', compute='_compute_quantities')
    executed_qty = fields.Float(
        string='المنفذ المرحل', compute='_compute_quantities')
    remaining_qty = fields.Float(
        string='المتبقي من كمية العقد', compute='_compute_quantities')
    executed_value = fields.Float(
        string='قيمة المنفذ المرحل', compute='_compute_quantities')
    remaining_value = fields.Float(
        string='قيمة المتبقي', compute='_compute_quantities')

    def _posted_lines(self):
        return self.env['subcontractor.billing.line'].search([
            ('contract_item_id', 'in', self.ids),
            ('billing_id.state', '=', 'posted'),
        ])

    @api.depends('contract_qty', 'unit_price')
    def _compute_quantities(self):
        # Executed quantities come from posted billing lines only; the
        # compute is not stored so it always reflects the latest postings.
        posted = self._posted_lines() if self.ids else self.env[
            'subcontractor.billing.line']
        executed = {}
        for line in posted:
            executed[line.contract_item_id.id] = (
                executed.get(line.contract_item_id.id, 0.0) + line.period_qty)
        for item in self:
            done = executed.get(item.id, 0.0)
            item.contract_value = item.contract_qty * item.unit_price
            item.executed_qty = done
            item.remaining_qty = item.contract_qty - done
            item.executed_value = done * item.unit_price
            item.remaining_value = item.remaining_qty * item.unit_price

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            partner_id = vals.get('partner_id')
            if partner_id:
                company_id = vals.get('company_id') or self.env.company.id
                self.env['res.partner'].browse(
                    partner_id)._get_or_create_subcontractor_payable_account(
                        company_id)
        return super().create(vals_list)

    def write(self, vals):
        if 'partner_id' in vals or 'company_id' in vals:
            for item in self:
                partner_id = vals.get('partner_id', item.partner_id.id)
                company_id = vals.get('company_id', item.company_id.id)
                if partner_id:
                    self.env['res.partner'].browse(
                        partner_id)._get_or_create_subcontractor_payable_account(
                            company_id)
        return super().write(vals)

    @api.constrains('contract_qty', 'unit_price', 'expense_account_id', 'company_id')
    def _check_item(self):
        for item in self:
            if item.contract_qty < 0 or item.unit_price < 0:
                raise ValidationError('كمية العقد وسعر الوحدة لا يمكن أن يكونا سالبين.')
            if item.expense_account_id and (
                    item.company_id not in item.expense_account_id.company_ids):
                raise ValidationError('حساب المصروف يجب أن يكون تابعًا لنفس شركة البند.')
            if item.expense_account_id and item.expense_account_id.account_type != 'expense':
                raise ValidationError('حساب البند يجب أن يكون حساب مصروف.')
            if float_compare(item.executed_qty, item.contract_qty,
                             precision_digits=2) > 0:
                raise ValidationError(
                    'لا يمكن تخفيض كمية العقد للبند "%s" عن المنفذ المرحل (%s).'
                    % (item.name, item.executed_qty))
