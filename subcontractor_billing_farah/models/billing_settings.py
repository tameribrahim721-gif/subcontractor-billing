from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class SubcontractorBillingSettings(models.Model):
    _name = 'subcontractor.billing.settings'
    _description = 'إعدادات مستخلصات مقاولي الباطن'
    _rec_name = 'company_id'

    company_id = fields.Many2one(
        'res.company', string='الشركة', required=True,
        default=lambda self: self.env.company)
    # Legacy field kept hidden for old data only: the expense account is
    # chosen on the contract item, never from settings.
    expense_account_id = fields.Many2one(
        'account.account', string='حساب المصروف (قديم - لا يستخدم)',
        domain="[('company_ids', 'in', company_id)]")
    # Main/group account: a title in the chart, never posted to directly.
    # Each subcontractor gets his own account under its code prefix.
    payable_account_id = fields.Many2one(
        'account.account',
        string='الحساب الرئيسي لمستحقات مقاولي الباطن',
        domain="[('company_ids', 'in', company_id)]",
        help='حساب رئيسي/عنوان في شجرة الحسابات لا يُرحَّل عليه مباشرة؛ '
             'كل مقاول له حسابه الخاص تحت كوده (مثال: 201031001).')
    retention_account_id = fields.Many2one(
        'account.account', string='حساب ضمان الأعمال المحجوزة',
        domain="[('company_ids', 'in', company_id)]")
    advance_account_id = fields.Many2one(
        'account.account', string='حساب دفعات مقدمة مقاولي الباطن',
        domain="[('company_ids', 'in', company_id)]")
    vat_account_id = fields.Many2one(
        'account.account', string='حساب مدخلات ضريبة القيمة المضافة',
        domain="[('company_ids', 'in', company_id)]")
    journal_id = fields.Many2one(
        'account.journal', string='دفتر يومية قيود المستخلصات',
        domain="[('company_id', '=', company_id), ('type', '=', 'general')]")
    default_retention_rate = fields.Float(
        string='نسبة ضمان حسن التنفيذ الافتراضية %', default=10.0)
    default_retention_months = fields.Integer(
        string='فترة الضمان الافتراضية بالشهور', default=12)
    default_vat_rate = fields.Float(
        string='نسبة ضريبة القيمة المضافة الافتراضية %', default=15.0)


    # Role assignment screen: these fields are windows onto the real
    # res.groups records, not a separate copy. Editing users or the
    # visible role name here updates the actual permission group.
    preparer_role_name = fields.Char(
        string='اسم دور معد المستخلصات',
        compute='_compute_role_fields', inverse='_inverse_preparer_role_name')
    preparer_user_ids = fields.Many2many(
        'res.users', string='معدو المستخلصات',
        compute='_compute_role_fields', inverse='_inverse_preparer_users',
        domain="[('share', '=', False)]",
        help='اختر مستخدمي أودو (حسابات الموظفين) الذين يعدّون المستخلصات.')
    engineer_role_name = fields.Char(
        string='اسم دور المهندس المراجع',
        compute='_compute_role_fields', inverse='_inverse_engineer_role_name')
    engineer_user_ids = fields.Many2many(
        'res.users', string='المهندسون المراجعون',
        compute='_compute_role_fields', inverse='_inverse_engineer_users',
        domain="[('share', '=', False)]",
        help='المهندس المراجع يرث صلاحية معد المستخلصات تلقائيًا.')
    finance_role_name = fields.Char(
        string='اسم دور المدير المالي / المحاسب',
        compute='_compute_role_fields', inverse='_inverse_finance_role_name')
    finance_user_ids = fields.Many2many(
        'res.users', string='المديرون الماليون / المحاسبون',
        compute='_compute_role_fields', inverse='_inverse_finance_users',
        domain="[('share', '=', False)]",
        help='المدير المالي يرث صلاحيتي المهندس المراجع ومعد المستخلصات. '
             'لا يمكن إزالة آخر مدير مالي.')
    retention_approver_role_name = fields.Char(
        string='اسم دور اعتماد فك الضمان',
        compute='_compute_role_fields',
        inverse='_inverse_retention_approver_role_name')
    retention_approver_user_ids = fields.Many2many(
        'res.users', string='معتمدو فك الضمان',
        compute='_compute_role_fields',
        inverse='_inverse_retention_approver_users',
        domain="[('share', '=', False)]",
        help='حسب سياسة الشركة: إدارة هندسية أو مدير مالي. '
             'لا يمكن إزالة آخر معتمد فك ضمان.')

    _ROLE_GROUPS = {
        'preparer': 'subcontractor_billing_farah.group_billing_preparer',
        'engineer': 'subcontractor_billing_farah.group_billing_engineer',
        'finance': 'subcontractor_billing_farah.group_billing_finance',
        'retention_approver':
            'subcontractor_billing_farah.group_retention_release_approver',
    }

    def _role_group(self, role):
        return self.env.ref(self._ROLE_GROUPS[role]).sudo()

    def _compute_role_fields(self):
        groups = {role: self._role_group(role) for role in self._ROLE_GROUPS}
        for record in self:
            record.preparer_role_name = groups['preparer'].name
            record.preparer_user_ids = groups['preparer'].users
            record.engineer_role_name = groups['engineer'].name
            record.engineer_user_ids = groups['engineer'].users
            record.finance_role_name = groups['finance'].name
            record.finance_user_ids = groups['finance'].users
            record.retention_approver_role_name = groups['retention_approver'].name
            record.retention_approver_user_ids = groups['retention_approver'].users

    def _check_role_manager(self):
        if not (self.env.user.has_group(
                'subcontractor_billing_farah.group_billing_finance')
                or self.env.user.has_group('base.group_system')):
            raise UserError(
                'تعيين أدوار المستخلصات متاح للمدير المالي / المحاسب فقط.')

    def _write_role_name(self, role, name):
        self._check_role_manager()
        name = (name or '').strip()
        if not name:
            raise UserError('اسم الدور لا يمكن أن يكون فارغًا.')
        self._role_group(role).write({'name': name})

    def _write_role_users(self, role, users, protected_label=None):
        self._check_role_manager()
        users = users.filtered(lambda user: not user.share)
        if protected_label and not users:
            raise UserError(
                'لا يمكن إزالة آخر %s؛ عيّن بديلًا أولًا حتى لا يقفل النظام.'
                % protected_label)
        self._role_group(role).write({'users': [(6, 0, users.ids)]})

    def _inverse_preparer_role_name(self):
        for record in self:
            record._write_role_name('preparer', record.preparer_role_name)

    def _inverse_preparer_users(self):
        for record in self:
            record._write_role_users('preparer', record.preparer_user_ids)

    def _inverse_engineer_role_name(self):
        for record in self:
            record._write_role_name('engineer', record.engineer_role_name)

    def _inverse_engineer_users(self):
        for record in self:
            record._write_role_users('engineer', record.engineer_user_ids)

    def _inverse_finance_role_name(self):
        for record in self:
            record._write_role_name('finance', record.finance_role_name)

    def _inverse_finance_users(self):
        for record in self:
            record._write_role_users(
                'finance', record.finance_user_ids,
                protected_label='مدير مالي / محاسب')

    def _inverse_retention_approver_role_name(self):
        for record in self:
            record._write_role_name(
                'retention_approver', record.retention_approver_role_name)

    def _inverse_retention_approver_users(self):
        for record in self:
            record._write_role_users(
                'retention_approver', record.retention_approver_user_ids,
                protected_label='معتمد فك ضمان')

    _sql_constraints = [
        ('unique_company_settings', 'unique(company_id)',
         'توجد إعدادات مستخلصات لهذه الشركة بالفعل.'),
    ]

    @api.model
    def _default_account(self, company, code):
        return self.env['account.account'].search([
            ('code', '=', code),
            ('company_ids', 'in', company.id),
        ], limit=1)

    @api.model
    def _default_vals(self, company):
        journal = self.env['account.journal'].search([
            ('code', '=', 'SUB'),
            ('company_id', '=', company.id),
        ], limit=1)
        return {
            'company_id': company.id,
            'payable_account_id': self._default_account(company, '201031').id,
            'retention_account_id': self._default_account(company, '201030').id,
            'advance_account_id': self._default_account(company, '104042').id,
            'vat_account_id': self._default_account(company, '104041').id,
            'journal_id': journal.id,
        }

    @api.model
    def get_for_company(self, company):
        company = company or self.env.company
        return self.search([('company_id', '=', company.id)], limit=1)

    @api.model
    def action_open_settings(self):
        company = self.env.company
        settings = self.get_for_company(company)
        if not settings:
            settings = self.create(self._default_vals(company))
        return {
            'type': 'ir.actions.act_window',
            'name': 'إعدادات المستخلصات',
            'res_model': 'subcontractor.billing.settings',
            'res_id': settings.id,
            'view_mode': 'form',
            'target': 'current',
        }

    @api.constrains(
        'company_id', 'expense_account_id', 'payable_account_id',
        'retention_account_id', 'advance_account_id', 'vat_account_id',
        'journal_id')
    def _check_company(self):
        for record in self:
            accounts = (
                record.expense_account_id | record.payable_account_id |
                record.retention_account_id | record.advance_account_id |
                record.vat_account_id)
            if any(record.company_id not in account.company_ids
                   for account in accounts):
                raise ValidationError(
                    'كل الحسابات في الإعدادات يجب أن تكون تابعة لنفس الشركة.')
            if record.journal_id and record.journal_id.company_id != record.company_id:
                raise ValidationError(
                    'دفتر اليومية في الإعدادات يجب أن يكون تابعًا لنفس الشركة.')
