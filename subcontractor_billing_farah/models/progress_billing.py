from dateutil.relativedelta import relativedelta

from odoo import models, fields, api
from odoo.exceptions import ValidationError
from odoo.tools import float_compare


class SubcontractorBilling(models.Model):
    _name = 'subcontractor.billing'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'مستخلص مقاول باطن'
    _order = 'billing_date desc, id desc'

    name = fields.Char(string='رقم المستخلص', required=True, default='مستخلص جديد', copy=False)
    partner_id = fields.Many2one('res.partner', string='مقاول الباطن', required=True, tracking=True)
    company_id = fields.Many2one(
        'res.company', string='الشركة', required=True,
        default=lambda self: self.env.company)
    currency_id = fields.Many2one(
        'res.currency', string='العملة', related='company_id.currency_id', readonly=True)
    billing_date = fields.Date(string='تاريخ المستخلص', default=fields.Date.today)
    state = fields.Selection([
        ('draft', 'مسودة'),
        ('engineer', 'مراجعة هندسية'),
        ('approved', 'اعتماد مالي / بانتظار الفاتورة'),
        ('posted', 'مرحل'),
    ], string='الحالة', default='draft', readonly=True, tracking=True)

    # Legacy field kept hidden for old data only: expense account comes
    # from the contract item / billing line, never from settings/header.
    expense_account_id = fields.Many2one(
        'account.account', string='حساب المصروف (قديم - لا يستخدم)',
        domain="[('company_ids', 'in', company_id)]")
    retention_account_id = fields.Many2one(
        'account.account', string='حساب ضمان الأعمال',
        domain="[('company_ids', 'in', company_id)]")
    advance_account_id = fields.Many2one(
        'account.account', string='حساب دفعات مقدمة مقاولي الباطن',
        domain="[('company_ids', 'in', company_id)]")
    # The subcontractor's OWN chart account (under the main account in
    # settings). Auto-filled/auto-created from the partner; the main
    # account itself must never receive a posting.
    payable_account_id = fields.Many2one(
        'account.account', string='حساب مستحقات المقاول (حسابه الخاص)',
        domain="[('account_type', '=', 'liability_payable'), "
               "('company_ids', 'in', company_id)]")
    journal_id = fields.Many2one(
        'account.journal', string='دفتر اليومية',
        domain="[('company_id', '=', company_id)]")
    move_id = fields.Many2one('account.move', string='قيد الترحيل', readonly=True, copy=False)

    tax_invoice_number = fields.Char(string='رقم الفاتورة الضريبية', tracking=True, copy=False)
    tax_invoice_date = fields.Date(string='تاريخ الفاتورة الضريبية')
    vat_rate = fields.Float(string='نسبة ضريبة القيمة المضافة %', default=15.0)
    vat_account_id = fields.Many2one(
        'account.account', string='حساب ضريبة المدخلات',
        domain="[('company_ids', 'in', company_id)]")
    awaiting_tax_invoice = fields.Boolean(
        string='بانتظار الفاتورة الضريبية', compute='_compute_flags', store=True)

    line_ids = fields.One2many('subcontractor.billing.line', 'billing_id', string='بنود الأعمال المنفذة')
    retention_rate = fields.Float(string='نسبة ضمان حسن التنفيذ %', default=10.0, tracking=True)
    retention_months = fields.Integer(string='فترة الضمان بالشهور', default=12)
    retention_due_date = fields.Date(
        string='تاريخ استحقاق فك الضمان', compute='_compute_retention_due_date', store=True)
    # Legacy field kept only so old posted billings keep their numbers.
    # New billings never deduct advances here: advances live directly in
    # the contractor's payable account and net off in his balance.
    advance_deduction = fields.Float(
        string='خصم الدفعة المقدمة (قديم)', default=0.0, tracking=True)

    total_executed = fields.Float(string='إجمالي المنفذ التراكمي', compute='_compute_totals', store=True)
    remaining_contract_value = fields.Float(
        string='الأعمال المتبقية من العقد', compute='_compute_totals', store=True,
        help='قيمة بنود العقد في هذا المستخلص ناقص إجمالي المنفذ التراكمي.')
    previous_executed = fields.Float(string='ما سبق تنفيذه (مرحل)', compute='_compute_totals', store=True)
    current_executed = fields.Float(string='أعمال الفترة الحالية', compute='_compute_totals', store=True)
    retention_amount = fields.Float(string='قيمة الضمان المحجوز', compute='_compute_totals', store=True)
    net_payable = fields.Float(string='صافي المستحق للمقاول', compute='_compute_totals', store=True, tracking=True)
    vat_amount = fields.Float(string='قيمة ضريبة القيمة المضافة', compute='_compute_totals', store=True)
    paid_amount = fields.Float(string='المبلغ المدفوع', default=0.0, tracking=True, readonly=True)
    # retention_released = amount moved (after approval) from the retention
    # account into the contractor's payable account. It is NOT cash paid yet.
    retention_released = fields.Float(
        string='الضمان المفكوك (منقول لحساب المقاول)', default=0.0,
        tracking=True, readonly=True)
    # retention_paid = cash actually paid out against released retention.
    retention_paid = fields.Float(
        string='الضمان المصروف فعليًا', default=0.0, tracking=True, readonly=True)
    remaining_amount = fields.Float(string='المتبقي للسداد', compute='_compute_totals', store=True, tracking=True)
    # Still held in the retention account:
    retention_remaining = fields.Float(string='متبقي الضمان المحجوز', compute='_compute_totals', store=True, tracking=True)
    # Released to the contractor account but not yet paid in cash:
    retention_due_amount = fields.Float(
        string='ضمان مفكوك مستحق الصرف', compute='_compute_totals', store=True)
    retention_state = fields.Selection([
        ('held', 'محجوز'),
        ('pending_release', 'بانتظار اعتماد الفك'),
        ('partially_released', 'تم فكه جزئيًا'),
        ('released', 'تم فكه'),
    ], string='حالة الضمان', compute='_compute_retention_state', store=True,
        tracking=True)
    retention_release_request_amount = fields.Float(
        string='مبلغ فك الضمان المطلوب', readonly=True, copy=False)
    retention_release_requested_by = fields.Many2one(
        'res.users', string='طالب فك الضمان', readonly=True, copy=False)
    retention_release_request_date = fields.Datetime(
        string='تاريخ طلب فك الضمان', readonly=True, copy=False)
    retention_release_approved_by = fields.Many2one(
        'res.users', string='معتمد فك الضمان', readonly=True, copy=False)
    retention_release_approved_date = fields.Datetime(
        string='تاريخ اعتماد فك الضمان', readonly=True, copy=False)
    retention_early_confirmed_by = fields.Many2one(
        'res.users', string='مؤكد فك/صرف الضمان قبل الاستحقاق',
        readonly=True, copy=False)
    retention_early_confirmed_date = fields.Datetime(
        string='تاريخ تأكيد الفك/الصرف قبل الاستحقاق',
        readonly=True, copy=False)
    retention_early_confirmation_note = fields.Text(
        string='نص تأكيد الفك/الصرف قبل الاستحقاق',
        readonly=True, copy=False)
    retention_release_move_ids = fields.Many2many(
        'account.move', 'subcontractor_billing_retention_release_rel',
        'billing_id', 'move_id', string='قيود فك الضمان', readonly=True,
        copy=False)
    payment_state = fields.Selection([
        ('unpaid', 'غير مدفوع'),
        ('partial', 'مدفوع جزئيًا'),
        ('paid', 'مدفوع بالكامل'),
    ], string='حالة السداد', compute='_compute_flags', store=True)

    # Duplicate tax invoice guard: same supplier + same invoice number.
    # Empty invoice numbers are excluded (awaiting-invoice billings may coexist).
    _sql_constraints = [
        ('unique_partner_tax_invoice',
         'unique(partner_id, tax_invoice_number)',
         'رقم الفاتورة الضريبية مكرر لنفس مقاول الباطن!'),
    ]

    @api.model
    def _get_settings(self, company=None):
        company = company or self.env.company
        if isinstance(company, int):
            company = self.env['res.company'].browse(company)
        return self.env['subcontractor.billing.settings'].get_for_company(company)

    @api.model
    def _settings_vals(self, company=None):
        settings = self._get_settings(company)
        if not settings:
            return {}
        # No expense account (chosen on the contract item) and no payable
        # account (the partner's own account) come from settings.
        return {
            'retention_account_id': settings.retention_account_id.id,
            'advance_account_id': settings.advance_account_id.id,
            'vat_account_id': settings.vat_account_id.id,
            'journal_id': settings.journal_id.id,
            'retention_rate': settings.default_retention_rate,
            'retention_months': settings.default_retention_months,
            'vat_rate': settings.default_vat_rate,
        }

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        company_id = vals.get('company_id') or self.env.company.id
        for field, value in self._settings_vals(company_id).items():
            if field in fields_list and value:
                vals[field] = value
        return vals

    @api.onchange('company_id')
    def _onchange_company_settings(self):
        if self.state == 'draft':
            for field, value in self._settings_vals(self.company_id).items():
                setattr(self, field, value or False)
            self._onchange_partner_payable_account()

    @api.onchange('partner_id')
    def _onchange_partner_payable_account(self):
        # Show the partner's own account if it already exists. Creation
        # happens on save (create/write), never inside an onchange, so
        # discarding the form creates nothing in the chart.
        account = False
        if self.partner_id and self.company_id:
            account = self.partner_id.with_company(
                self.company_id).subcontractor_payable_account_id
        self.payable_account_id = account or False

    def _resolve_payable_account(self):
        # Point the billing at the partner's own account (auto-creating it
        # under the main account if needed) and return it. This also
        # migrates old billings whose payable account is the old shared
        # main account, on their first posting/payment/release.
        self.ensure_one()
        account = self.partner_id._get_or_create_subcontractor_payable_account(
            self.company_id)
        if self.payable_account_id != account:
            self._internal_write({'payable_account_id': account.id})
        return account

    @api.constrains('payable_account_id', 'company_id')
    def _check_payable_not_main_account(self):
        for record in self:
            if not record.payable_account_id:
                continue
            settings = record._get_settings(record.company_id)
            if settings and record.payable_account_id == settings.payable_account_id:
                raise ValidationError(
                    'لا يجوز الترحيل على الحساب الرئيسي لمستحقات مقاولي '
                    'الباطن؛ الترحيل يكون على حساب المقاول نفسه تحته.')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            company_id = vals.get('company_id') or self.env.company.id
            for field, value in self._settings_vals(company_id).items():
                if not vals.get(field) and value:
                    vals[field] = value
            if vals.get('partner_id'):
                partner = self.env['res.partner'].browse(vals['partner_id'])
                vals['payable_account_id'] = (
                    partner._get_or_create_subcontractor_payable_account(
                        company_id).id)
            if vals.get('tax_invoice_number'):
                vals['tax_invoice_number'] = vals['tax_invoice_number'].strip() or False
            if vals.get('name', 'مستخلص جديد') == 'مستخلص جديد':
                vals['name'] = (
                    self.env['ir.sequence'].next_by_code('subcontractor.billing')
                    or 'مستخلص جديد')
        return super().create(vals_list)

    @api.constrains('partner_id', 'tax_invoice_number')
    def _check_duplicate_tax_invoice(self):
        for record in self:
            number = (record.tax_invoice_number or '').strip()
            if not number or not record.partner_id:
                continue
            duplicate = self.search([
                ('id', '!=', record.id),
                ('partner_id', '=', record.partner_id.id),
                ('tax_invoice_number', '=', number),
            ], limit=1)
            if duplicate:
                raise ValidationError(
                    'رقم الفاتورة الضريبية "%s" مسجل من قبل لنفس مقاول الباطن '
                    'في المستخلص %s.' % (number, duplicate.name))

    @api.constrains('retention_rate', 'vat_rate', 'advance_deduction',
                    'retention_months', 'paid_amount', 'retention_released',
                    'retention_paid')
    def _check_amounts_and_rates(self):
        for record in self:
            if not 0 <= record.retention_rate <= 100:
                raise ValidationError('نسبة الضمان يجب أن تكون بين صفر و100%.')
            if not 0 <= record.vat_rate <= 100:
                raise ValidationError('نسبة الضريبة يجب أن تكون بين صفر و100%.')
            if record.advance_deduction < 0:
                raise ValidationError('خصم الدفعة المقدمة لا يمكن أن يكون سالبًا.')
            if record.retention_months < 0:
                raise ValidationError('فترة الضمان بالشهور لا يمكن أن تكون سالبة.')
            if (record.paid_amount < 0 or record.retention_released < 0
                    or record.retention_paid < 0):
                raise ValidationError('المبالغ المدفوعة لا يمكن أن تكون سالبة.')

    @api.depends('billing_date', 'retention_months')
    def _compute_retention_due_date(self):
        for record in self:
            record.retention_due_date = (
                record.billing_date + relativedelta(months=record.retention_months)
                if record.billing_date else False)

    @api.depends('state', 'tax_invoice_number', 'net_payable', 'paid_amount', 'remaining_amount')
    def _compute_flags(self):
        for record in self:
            record.awaiting_tax_invoice = (
                record.state == 'approved' and not record.tax_invoice_number)
            if record.state != 'posted' or record.paid_amount <= 0:
                record.payment_state = 'unpaid'
            elif float_compare(record.remaining_amount, 0.0, precision_digits=2) <= 0:
                record.payment_state = 'paid'
            else:
                record.payment_state = 'partial'

    @api.onchange('partner_id', 'company_id', 'line_ids',
                  'retention_rate', 'vat_rate')
    def _onchange_preview_totals(self):
        # Preview before save: an unsaved billing must already show the
        # correct previous/cumulative/remaining figures.
        self._compute_totals()

    @api.depends('partner_id', 'company_id', 'state', 'line_ids.executed_amount',
                 'line_ids.contract_item_id', 'line_ids.contract_qty',
                 'line_ids.unit_price',
                 'retention_rate', 'advance_deduction', 'vat_rate',
                 'paid_amount', 'retention_released', 'retention_paid')
    def _compute_totals(self):
        for record in self:
            current = sum(record.line_ids.mapped('executed_amount'))
            previous = 0.0
            prev_bills = self.env['subcontractor.billing']
            if record.partner_id and record.company_id:
                # Only earlier posted billings count: later postings must
                # never move an earlier billing's numbers. An unsaved
                # (NewId) billing is later than every existing billing, so
                # all posted billings of the partner count as previous —
                # this is what makes the preview correct before save.
                domain = [
                    ('partner_id', '=', record.partner_id.id),
                    ('company_id', '=', record.company_id.id),
                    ('state', '=', 'posted'),
                ]
                if isinstance(record.id, int):
                    domain.append(('id', '<', record.id))
                prev_bills = self.env['subcontractor.billing'].search(domain)
                previous = sum(prev_bills.mapped('current_executed'))
            retention = current * (record.retention_rate / 100.0)
            vat = current * (record.vat_rate / 100.0)
            record.previous_executed = previous
            record.current_executed = current
            record.total_executed = previous + current
            # Contract value of this billing's items (each item once, even
            # if split over several lines; legacy lines without an item use
            # their own contract qty x price).
            contract_value = 0.0
            seen_items = set()
            for line in record.line_ids:
                item = line.contract_item_id
                if item and isinstance(item.id, int):
                    if item.id in seen_items:
                        continue
                    seen_items.add(item.id)
                    contract_value += item.contract_value
                else:
                    contract_value += line.contract_qty * line.unit_price
            if seen_items and all(
                    line.contract_item_id for line in record.line_ids):
                # Previous executed on THESE items only, so billings on
                # other contract items never distort the remaining value.
                previous_on_items = sum(
                    prev_bills.mapped('line_ids').filtered(
                        lambda l: l.contract_item_id.id in seen_items
                    ).mapped('executed_amount'))
                cumulative_on_items = previous_on_items + current
            else:
                cumulative_on_items = record.total_executed
            record.remaining_contract_value = (
                contract_value - cumulative_on_items)
            record.retention_amount = retention
            record.vat_amount = vat
            # Advances are recorded directly in the contractor's payable
            # account, so they are not deducted from the billing again.
            # Only legacy billings already posted with an advance deduction
            # keep it, so their posted numbers never move.
            legacy_advance = (
                record.advance_deduction if record.state == 'posted' else 0.0)
            record.net_payable = current + vat - retention - legacy_advance
            record.remaining_amount = record.net_payable - record.paid_amount
            record.retention_remaining = retention - record.retention_released
            record.retention_due_amount = (
                record.retention_released - record.retention_paid)

    @api.depends('retention_amount', 'retention_released',
                 'retention_release_request_amount')
    def _compute_retention_state(self):
        for record in self:
            if record.retention_release_request_amount > 0:
                record.retention_state = 'pending_release'
            elif float_compare(record.retention_released, 0.0,
                               precision_digits=2) <= 0:
                record.retention_state = 'held'
            elif float_compare(record.retention_released,
                               record.retention_amount,
                               precision_digits=2) < 0:
                record.retention_state = 'partially_released'
            else:
                record.retention_state = 'released'

    # --- write protection by state (Python, not only the form) ---
    _LOCKED_AFTER_DRAFT = {
        'name', 'partner_id', 'company_id', 'billing_date', 'retention_rate',
        'retention_months', 'advance_deduction', 'expense_account_id',
        'retention_account_id', 'advance_account_id', 'payable_account_id',
        'journal_id',
    }
    _TAX_INVOICE_FIELDS = {'tax_invoice_number', 'tax_invoice_date', 'vat_rate', 'vat_account_id'}

    def write(self, vals):
        if 'tax_invoice_number' in vals and vals['tax_invoice_number']:
            vals = dict(vals, tax_invoice_number=vals['tax_invoice_number'].strip() or False)
        # Internal/system writes (state transitions, payment allocation,
        # move link, chatter) stay allowed; user edits are guarded.
        if not self.env.context.get('subcontractor_billing_internal'):
            for record in self:
                if record.state == 'posted':
                    blocked = set(vals) & (self._LOCKED_AFTER_DRAFT | self._TAX_INVOICE_FIELDS)
                    if blocked:
                        raise ValidationError(
                            'لا يمكن تعديل بيانات مستخلص مرحل. الحقول المحظورة: %s'
                            % ', '.join(sorted(blocked)))
                elif record.state in ('engineer', 'approved'):
                    blocked = set(vals) & self._LOCKED_AFTER_DRAFT
                    if blocked:
                        raise ValidationError(
                            'لا يمكن تعديل بيانات المستخلص بعد إرساله للمراجعة؛ '
                            'أعده للمسودة أولًا. الحقول المحظورة: %s'
                            % ', '.join(sorted(blocked)))
                    tax_edit = set(vals) & self._TAX_INVOICE_FIELDS
                    if tax_edit and record.state == 'approved' and not self.env.user.has_group(
                            'subcontractor_billing_farah.group_billing_finance'):
                        raise ValidationError(
                            'إدخال بيانات الفاتورة الضريبية بعد الاعتماد المالي '
                            'من صلاحية المحاسب/المدير المالي فقط.')
            if 'partner_id' in vals or 'company_id' in vals:
                for record in self:
                    if record.state == 'draft':
                        partner_id = vals.get('partner_id', record.partner_id.id)
                        company_id = vals.get('company_id', record.company_id.id)
                        if partner_id:
                            vals = dict(vals, payable_account_id=self.env[
                                'res.partner'].browse(
                                    partner_id
                                )._get_or_create_subcontractor_payable_account(
                                    company_id).id)
        return super().write(vals)

    def _internal_write(self, vals):
        return self.with_context(subcontractor_billing_internal=True).write(vals)

    def _check_contract_quantities(self):
        # Re-checked at every transition: another billing may have been
        # posted after this draft was created.
        for record in self:
            by_item = {}
            for line in record.line_ids.filtered('contract_item_id'):
                by_item.setdefault(line.contract_item_id, 0.0)
                by_item[line.contract_item_id] += line.period_qty
            for item, period_qty in by_item.items():
                previous = item.executed_qty
                if record.state == 'posted':
                    previous -= period_qty
                if float_compare(previous + period_qty, item.contract_qty,
                                 precision_digits=2) > 0:
                    raise ValidationError(
                        'البند "%s": المنفذ السابق (%s) + كمية الفترة (%s) '
                        'يتجاوز كمية العقد (%s). المتبقي المتاح: %s.'
                        % (item.name, previous, period_qty, item.contract_qty,
                           item.contract_qty - previous))

    def action_send_engineer(self):
        for record in self:
            if record.state != 'draft':
                raise ValidationError('لا يمكن الإرسال إلى الإدارة الهندسية إلا من حالة مسودة.')
            if not record.line_ids:
                raise ValidationError('أضف بنود أعمال قبل الإرسال للمراجعة الهندسية.')
            record._check_contract_quantities()
            record._internal_write({'state': 'engineer'})

    def action_send_approved(self):
        for record in self:
            if record.state != 'engineer':
                raise ValidationError('لا يمكن الاعتماد المالي إلا من حالة المراجعة الهندسية.')
            record._check_contract_quantities()
            record._internal_write({'state': 'approved'})
        if len(self) == 1:
            return self.action_open_partner_summary()
        return True

    def action_open_partner_summary(self):
        self.ensure_one()
        wizard = self.env['subcontractor.partner.summary.wizard'].create({
            'billing_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': 'ملخص موقف المقاول',
            'res_model': 'subcontractor.partner.summary.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_open_partner_statement(self):
        self.ensure_one()
        wizard = self.env['subcontractor.partner.statement.wizard'].create({
            'partner_id': self.partner_id.id,
            'company_id': self.company_id.id,
            'billing_id': self.id,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': 'كشف حساب المقاول',
            'res_model': 'subcontractor.partner.statement.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }

    def action_post_billing(self):
        for record in self:
            if record.state != 'approved':
                raise ValidationError('لا يمكن ترحيل المستخلص إلا بعد الاعتماد المالي.')
            if record.move_id:
                raise ValidationError('تم ترحيل هذا المستخلص من قبل.')
            if not record.tax_invoice_number or not record.tax_invoice_date:
                raise ValidationError('لا يمكن الترحيل قبل استلام الفاتورة الضريبية.')
            record._check_duplicate_tax_invoice()
            record._check_contract_quantities()
            record._resolve_payable_account()
            if not all([record.retention_account_id,
                        record.journal_id, record.vat_account_id]):
                raise ValidationError('يجب ضبط حساب الضمان وحساب ضريبة المدخلات ودفتر اليومية في إعدادات المستخلصات قبل الترحيل.')
            missing_expense = record.line_ids.filtered(
                lambda line: not line.expense_account_id)
            if missing_expense:
                raise ValidationError(
                    'يوجد بند عمل بدون حساب مصروف: %s. حساب المصروف يُختار '
                    'عند تسجيل بند العقد، ولا يوجد حساب مصروف افتراضي في '
                    'الإعدادات.' % '، '.join(
                        missing_expense.mapped('work_description')))
            if not record.line_ids:
                raise ValidationError('لا توجد بنود أعمال في المستخلص.')
            if float_compare(record.current_executed, 0.0, precision_digits=2) <= 0:
                raise ValidationError('قيمة أعمال الفترة الحالية يجب أن تكون أكبر من الصفر.')
            if record.net_payable < 0:
                raise ValidationError('صافي المستخلص سالب؛ راجع الخصومات قبل الترحيل.')

            line_vals = []
            # One expense line per expense account (chosen on the contract
            # item / billing line), split further by project so project
            # analysis reaches the entry. No settings/header fallback.
            by_account_project = {}
            for line in record.line_ids:
                account = line.expense_account_id
                key = (account, line.project_id)
                by_account_project[key] = (
                    by_account_project.get(key, 0.0) + line.executed_amount)
            for (account, project), amount in by_account_project.items():
                if float_compare(amount, 0.0, precision_digits=2) == 0:
                    continue
                vals = {
                    'account_id': account.id,
                    'name': 'أعمال مقاول باطن - مستخلص %s%s' % (
                        record.name,
                        (' - %s' % project.name) if project else ''),
                    'debit': amount,
                    'credit': 0.0,
                    'partner_id': record.partner_id.id,
                }
                analytic = getattr(project, 'analytic_account_id', False) if project else False
                if analytic:
                    vals['analytic_distribution'] = {str(analytic.id): 100.0}
                line_vals.append((0, 0, vals))
            if record.vat_amount > 0:
                line_vals.append((0, 0, {
                    'account_id': record.vat_account_id.id,
                    'name': 'ضريبة القيمة المضافة - مستخلص %s' % record.name,
                    'debit': record.vat_amount, 'credit': 0.0,
                    'partner_id': record.partner_id.id}))
            if record.retention_amount > 0:
                line_vals.append((0, 0, {
                    'account_id': record.retention_account_id.id,
                    'name': 'ضمان أعمال محجوزة - مستخلص %s' % record.name,
                    'debit': 0.0, 'credit': record.retention_amount,
                    'partner_id': record.partner_id.id}))
            # No advance-deduction line: advances already sit as a debit in
            # the contractor's payable account and net off in his balance.
            if record.net_payable > 0:
                line_vals.append((0, 0, {
                    'account_id': record.payable_account_id.id,
                    'partner_id': record.partner_id.id,
                    'name': 'مستحقات مستخلص رقم %s' % record.name,
                    'debit': 0.0, 'credit': record.net_payable}))
            move = self.env['account.move'].create({
                'journal_id': record.journal_id.id,
                'date': fields.Date.today(),
                'ref': 'مستخلص مقاول باطن %s' % record.name,
                'subcontractor_billing_id': record.id,
                'line_ids': line_vals,
            })
            move.action_post()
            record._internal_write({
                'move_id': move.id, 'state': 'posted',
                'advance_deduction': 0.0})
            # Refresh "previous executed" on later unposted billings of the
            # same partner, whose stored totals would otherwise stay stale.
            later = self.search([
                ('partner_id', '=', record.partner_id.id),
                ('company_id', '=', record.company_id.id),
                ('state', '!=', 'posted'),
                ('id', '>', record.id),
            ])
            if later:
                later._compute_totals()

    def action_reset_draft(self):
        for record in self:
            if record.state not in ('engineer', 'approved'):
                raise ValidationError(
                    'لا يمكن الرجوع إلى المسودة إلا من المراجعة الهندسية أو الاعتماد المالي.')
            if record.move_id:
                raise ValidationError('لا يمكن إرجاع مستخلص له قيد مرحل إلى المسودة.')
            record._internal_write({'state': 'draft'})

    def unlink(self):
        for record in self:
            if record.state != 'draft':
                raise ValidationError('لا يمكن حذف مستخلص إلا في حالة المسودة فقط.')
        return super().unlink()

    @staticmethod
    def _format_retention_period(delta):
        years = delta.years
        months = delta.months
        days = delta.days
        parts = []
        if years:
            parts.append('%s سنة' % years)
        if months:
            parts.append('%s شهر' % months)
        if days or not parts:
            parts.append('%s يوم' % days)
        return ' و'.join(parts)

    def _retention_early_info(self, on_date=None):
        self.ensure_one()
        on_date = on_date or fields.Date.today()
        billing_date = self.billing_date or on_date
        due_date = self.retention_due_date or (
            billing_date + relativedelta(months=self.retention_months))
        elapsed = relativedelta(on_date, billing_date)
        remaining = relativedelta(due_date, on_date)
        return {
            'is_early': on_date < due_date,
            'billing_date': billing_date,
            'due_date': due_date,
            'retention_months': self.retention_months,
            'elapsed_text': (
                self._format_retention_period(elapsed)
                if on_date >= billing_date else 'لم تبدأ بعد'),
            'remaining_text': self._format_retention_period(remaining),
            'elapsed_days': max(0, (on_date - billing_date).days),
            'remaining_days': max(0, (due_date - on_date).days),
        }

    def _retention_early_warning(self, on_date=None):
        self.ensure_one()
        info = self._retention_early_info(on_date)
        if not info['is_early']:
            return ''
        return (
            'تنبيه: الضمان لم يمضِ عليه الفترة المتفق عليها بعد. '
            'تاريخ المستخلص %s، والفترة المنقضية حتى اليوم %s (%s يوم). '
            'فترة الضمان المسجلة %s شهر، وتاريخ الاستحقاق %s. '
            'الفرق المتبقي حتى الاستحقاق %s (%s يوم). '
            'لن يتم الفك/الصرف إلا بعد تأكيد صريح.'
            % (info['billing_date'], info['elapsed_text'],
               info['elapsed_days'], info['retention_months'],
               info['due_date'], info['remaining_text'],
               info['remaining_days']))

    # --- retention release: request (finance) -> approve (approver group)
    # --- -> entry moves retention into the contractor's payable account.
    def action_open_retention_release_wizard(self):
        self.ensure_one()
        if not self.env.user.has_group(
                'subcontractor_billing_farah.group_billing_finance'):
            raise ValidationError('طلب فك الضمان من صلاحية المحاسب/المدير المالي فقط.')
        if self.state != 'posted':
            raise ValidationError('لا يمكن طلب فك الضمان قبل ترحيل المستخلص.')
        if self.retention_release_request_amount > 0:
            raise ValidationError('يوجد طلب فك ضمان بانتظار الاعتماد لهذا المستخلص.')
        if float_compare(self.retention_remaining, 0.0, precision_digits=2) <= 0:
            raise ValidationError('لا يوجد ضمان محجوز متبقي لهذا المستخلص.')
        return {
            'type': 'ir.actions.act_window',
            'name': 'طلب فك ضمان',
            'res_model': 'subcontractor.retention.release.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_billing_id': self.id,
                'default_amount': self.retention_remaining,
            },
        }

    def action_approve_retention_release(self):
        for record in self:
            if not self.env.user.has_group(
                    'subcontractor_billing_farah.group_retention_release_approver'):
                raise ValidationError(
                    'اعتماد فك الضمان من صلاحية مجموعة «اعتماد فك الضمان» فقط، '
                    'حسب سياسة الشركة.')
            if record.state != 'posted':
                raise ValidationError('لا يمكن فك الضمان قبل ترحيل المستخلص.')
            amount = record.retention_release_request_amount
            if float_compare(amount, 0.0, precision_digits=2) <= 0:
                raise ValidationError('لا يوجد طلب فك ضمان بانتظار الاعتماد.')
            if float_compare(amount, record.retention_remaining,
                             precision_digits=2) > 0:
                raise ValidationError(
                    'مبلغ فك الضمان المطلوب (%s) أكبر من متبقي الضمان المحجوز (%s).'
                    % (amount, record.retention_remaining))
            early_info = record._retention_early_info()
            if early_info['is_early']:
                token = '%s|%s|%s' % (
                    record.id, amount, early_info['due_date'])
                if self.env.context.get(
                        'early_retention_release_confirmed') != token:
                    return {
                        'type': 'ir.actions.act_window',
                        'name': 'تأكيد فك الضمان قبل الاستحقاق',
                        'res_model': 'subcontractor.retention.early.confirm.wizard',
                        'view_mode': 'form',
                        'target': 'new',
                        'context': {
                            'default_billing_id': record.id,
                            'default_amount': amount,
                        },
                    }
            record._resolve_payable_account()
            if not all([record.retention_account_id, record.journal_id]):
                raise ValidationError(
                    'يجب ضبط حساب الضمان ودفتر اليومية في إعدادات '
                    'المستخلصات قبل فك الضمان.')
            label = 'فك ضمان مستخلص رقم %s' % record.name
            move = self.env['account.move'].sudo().create({
                'move_type': 'entry',
                'company_id': record.company_id.id,
                'journal_id': record.journal_id.id,
                'date': fields.Date.today(),
                'ref': label,
                'subcontractor_billing_id': record.id,
                'line_ids': [
                    (0, 0, {
                        'account_id': record.retention_account_id.id,
                        'name': label,
                        'debit': amount, 'credit': 0.0,
                        'partner_id': record.partner_id.id,
                        'currency_id': record.company_id.currency_id.id,
                    }),
                    (0, 0, {
                        'account_id': record.payable_account_id.id,
                        'name': label,
                        'debit': 0.0, 'credit': amount,
                        'partner_id': record.partner_id.id,
                        'currency_id': record.company_id.currency_id.id,
                    }),
                ],
            })
            move.action_post()
            write_vals = {
                'retention_released': record.retention_released + amount,
                'retention_release_request_amount': 0.0,
                'retention_release_approved_by': self.env.user.id,
                'retention_release_approved_date': fields.Datetime.now(),
                'retention_release_move_ids': [(4, move.id)],
            }
            if early_info['is_early']:
                write_vals.update({
                    'retention_early_confirmed_by': self.env.user.id,
                    'retention_early_confirmed_date': fields.Datetime.now(),
                    'retention_early_confirmation_note':
                        record._retention_early_warning(),
                })
            record._internal_write(write_vals)
            record.message_post(body='%s بمبلغ %s باعتماد %s.%s' % (
                label, amount, self.env.user.name,
                (' ' + record._retention_early_warning())
                if early_info['is_early'] else ''))

    def action_reject_retention_release(self):
        for record in self:
            if not (self.env.user.has_group(
                        'subcontractor_billing_farah.group_retention_release_approver')
                    or self.env.user.has_group(
                        'subcontractor_billing_farah.group_billing_finance')):
                raise ValidationError('رفض طلب فك الضمان من صلاحية المعتمد أو المالية فقط.')
            if record.retention_release_request_amount <= 0:
                raise ValidationError('لا يوجد طلب فك ضمان بانتظار الاعتماد.')
            record._internal_write({
                'retention_release_request_amount': 0.0,
                'retention_release_requested_by': False,
                'retention_release_request_date': False,
            })
            record.message_post(body='تم رفض طلب فك ضمان المستخلص %s.' % record.name)

    def action_open_payment_wizard(self):
        self.ensure_one()
        if self.state != 'posted':
            raise ValidationError('لا يمكن السداد إلا على مستخلص مرحل.')
        return {
            'type': 'ir.actions.act_window',
            'name': 'سداد مستخلص',
            'res_model': 'subcontractor.payment.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_billing_id': self.id,
                'default_paid_amount': self.paid_amount,
                'default_remaining_amount': self.remaining_amount,
                'default_retention_remaining': self.retention_remaining,
                'default_retention_due_amount': self.retention_due_amount,
                'dialog_size': 'extra-large',
            },
        }


class SubcontractorBillingLine(models.Model):
    _name = 'subcontractor.billing.line'
    _description = 'بنود مستخلص مقاول الباطن'

    billing_id = fields.Many2one(
        'subcontractor.billing', string='المستخلص', required=True, ondelete='cascade')
    contract_item_id = fields.Many2one(
        'subcontractor.contract.item', string='بند العقد', index=True,
        help='اختياري للتوافق مع المستخلصات القديمة؛ عند اختياره تمتلئ '
             'بيانات البند وحساب المصروف تلقائيًا.')
    work_description = fields.Char(string='بيان العمل', required=True)
    project_id = fields.Many2one('project.project', string='المشروع')
    expense_account_id = fields.Many2one(
        'account.account', string='حساب المصروف',
        domain="[('account_type', '=', 'expense'), ('company_ids', 'in', company_id)]",
        help='حساب مصروف هذا البند؛ يأتي من بند العقد ويمكن تغييره حسب طبيعة الشغل.')
    contract_amount = fields.Float(string='قيمة البند بالعقد (قديم)', default=0.0)
    contract_qty = fields.Float(string='كمية العقد', required=True)
    unit_price = fields.Float(string='سعر الوحدة', required=True)
    period_qty = fields.Float(string='كمية الفترة الحالية', required=True)
    completion_rate = fields.Float(string='نسبة الإنجاز % (قديم)', default=100.0)
    executed_amount = fields.Float(
        string='قيمة أعمال الفترة', compute='_compute_executed_amount', store=True)
    previous_qty = fields.Float(
        string='المنفذ السابق (مرحل)', compute='_compute_quantities')
    cumulative_qty = fields.Float(
        string='المنفذ التراكمي', compute='_compute_quantities')
    remaining_qty = fields.Float(
        string='المتبقي من كمية العقد', compute='_compute_quantities')
    # Related fields for pivot/graph analysis by partner / project / state.
    partner_id = fields.Many2one(
        'res.partner', string='مقاول الباطن', related='billing_id.partner_id', store=True)
    billing_state = fields.Selection(
        related='billing_id.state', string='حالة المستخلص', store=True)
    billing_date = fields.Date(
        related='billing_id.billing_date', string='تاريخ المستخلص', store=True)
    company_id = fields.Many2one(
        'res.company', string='الشركة', related='billing_id.company_id', store=True)

    @api.depends('period_qty', 'unit_price')
    def _compute_executed_amount(self):
        for line in self:
            line.executed_amount = line.period_qty * line.unit_price

    def _previous_posted_qty(self):
        self.ensure_one()
        if not self.contract_item_id:
            return 0.0
        domain = [
            ('contract_item_id', '=', self.contract_item_id.id),
            ('billing_id.state', '=', 'posted'),
        ]
        # Saved billing: only earlier billings. Unsaved (NewId) billing:
        # every existing posted billing is earlier, so the preview before
        # save already shows the true previous quantity.
        if isinstance(self.billing_id.id, int):
            domain.append(('billing_id.id', '<', self.billing_id.id))
        previous_lines = self.search(domain)
        return sum(previous_lines.mapped('period_qty'))

    @api.depends('contract_item_id', 'contract_qty', 'period_qty', 'billing_id')
    def _compute_quantities(self):
        for line in self:
            previous = line._previous_posted_qty()
            contract_qty = (
                line.contract_item_id.contract_qty
                if line.contract_item_id else line.contract_qty)
            # All lines of the same item inside this billing count toward
            # the cumulative/remaining preview.
            if line.contract_item_id and line.billing_id:
                period_total = sum(line.billing_id.line_ids.filtered(
                    lambda l: l.contract_item_id == line.contract_item_id
                ).mapped('period_qty'))
            else:
                period_total = line.period_qty
            line.previous_qty = previous
            line.cumulative_qty = previous + period_total
            line.remaining_qty = contract_qty - line.cumulative_qty

    @api.onchange('contract_item_id')
    def _onchange_contract_item(self):
        if self.contract_item_id:
            item = self.contract_item_id
            self.work_description = item.name
            self.project_id = item.project_id
            self.contract_qty = item.contract_qty
            self.unit_price = item.unit_price
            self.expense_account_id = item.expense_account_id

    @api.model
    def _fill_from_contract_item(self, vals, force=False):
        item_id = vals.get('contract_item_id')
        if item_id:
            item = self.env['subcontractor.contract.item'].browse(item_id)
            if force or not vals.get('work_description'):
                vals['work_description'] = item.name
            if (force or not vals.get('project_id')) and item.project_id:
                vals['project_id'] = item.project_id.id
            if force or not vals.get('contract_qty'):
                vals['contract_qty'] = item.contract_qty
            if force or not vals.get('unit_price'):
                vals['unit_price'] = item.unit_price
            if force or not vals.get('expense_account_id'):
                vals['expense_account_id'] = item.expense_account_id.id
        return vals

    @api.constrains('period_qty', 'contract_qty', 'unit_price',
                    'contract_item_id', 'billing_id')
    def _check_quantities(self):
        for line in self:
            if line.period_qty < 0 or line.contract_qty < 0 or line.unit_price < 0:
                raise ValidationError('الكميات وسعر الوحدة لا يمكن أن تكون سالبة.')
            if line.contract_qty > 0 and line.period_qty > line.contract_qty:
                raise ValidationError(
                    'كمية الفترة الحالية (%s) في البند "%s" تتجاوز كمية العقد (%s)!'
                    % (line.period_qty, line.work_description, line.contract_qty))
            if line.contract_item_id:
                item = line.contract_item_id
                if item.partner_id != line.billing_id.partner_id:
                    raise ValidationError(
                        'بند العقد "%s" يخص مقاولًا آخر غير مقاول هذا المستخلص.'
                        % item.name)
                if item.company_id != line.billing_id.company_id:
                    raise ValidationError(
                        'بند العقد "%s" يخص شركة أخرى غير شركة هذا المستخلص.'
                        % item.name)
                # All lines of the same item inside this billing count too.
                siblings = line.billing_id.line_ids.filtered(
                    lambda l: l.contract_item_id == item)
                period_total = sum(siblings.mapped('period_qty'))
                previous = line._previous_posted_qty()
                if float_compare(previous + period_total, item.contract_qty,
                                 precision_digits=2) > 0:
                    raise ValidationError(
                        'البند "%s": المنفذ السابق (%s) + كمية الفترة (%s) '
                        'يتجاوز كمية العقد (%s). المتبقي المتاح: %s.'
                        % (item.name, previous, period_total, item.contract_qty,
                           item.contract_qty - previous))

    def _check_billing_draft(self):
        for line in self:
            if line.billing_id.state != 'draft':
                raise ValidationError(
                    'لا يمكن تعديل بنود مستخلص بعد إرساله للمراجعة؛ أعده للمسودة أولًا.')

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._fill_from_contract_item(dict(vals))
                     for vals in vals_list]
        lines = super().create(vals_list)
        lines._check_billing_draft()
        return lines

    def write(self, vals):
        self._check_billing_draft()
        if vals.get('contract_item_id'):
            vals = self._fill_from_contract_item(dict(vals), force=True)
        return super().write(vals)

    def unlink(self):
        self._check_billing_draft()
        return super().unlink()


class AccountMove(models.Model):
    _inherit = 'account.move'

    subcontractor_billing_id = fields.Many2one(
        'subcontractor.billing', string='مستخلص مقاول الباطن', readonly=True)
