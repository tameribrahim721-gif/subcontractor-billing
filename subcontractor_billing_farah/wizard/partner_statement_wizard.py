from odoo import api, fields, models
from odoo.exceptions import ValidationError


class SubcontractorPartnerStatementWizard(models.TransientModel):
    _name = 'subcontractor.partner.statement.wizard'
    _description = 'كشف حساب مقاول باطن'

    partner_id = fields.Many2one(
        'res.partner', string='مقاول الباطن', required=True)
    company_id = fields.Many2one(
        'res.company', string='الشركة', required=True,
        default=lambda self: self.env.company)
    billing_id = fields.Many2one(
        'subcontractor.billing', string='المستخلص', readonly=True)
    account_id = fields.Many2one(
        'account.account', string='حساب المقاول', readonly=True)
    date_from = fields.Date(
        string='من تاريخ',
        default=lambda self: fields.Date.today().replace(month=1, day=1))
    date_to = fields.Date(string='إلى تاريخ', default=fields.Date.today)
    # Credit-positive convention, stated on screen and on the PDF:
    # positive balance = amount owed TO the contractor.
    opening_balance = fields.Float(
        string='رصيد أول المدة (دائن موجب)', readonly=True)
    total_debit = fields.Float(string='إجمالي المدين', readonly=True)
    total_credit = fields.Float(string='إجمالي الدائن', readonly=True)
    closing_balance = fields.Float(
        string='رصيد آخر المدة (دائن موجب)', readonly=True)
    line_ids = fields.One2many(
        'subcontractor.partner.statement.wizard.line', 'wizard_id',
        string='حركات الحساب')

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create(vals_list)
        for wizard in wizards:
            wizard._fill_statement()
        return wizards

    def _resolve_account(self):
        self.ensure_one()
        account = self.partner_id.with_company(
            self.company_id).subcontractor_payable_account_id
        if not account and self.billing_id:
            account = self.billing_id.payable_account_id
        if not account:
            raise ValidationError(
                'لا يوجد حساب مستحقات خاص بهذا المقاول بعد؛ أنشئه من '
                'شاشة المقاول بزر «إنشاء حساب مستحقات المقاول» أو من أول '
                'مستخلص/بند عقد له.')
        return account

    def _move_lines(self, account, date_from=None, date_to=None):
        domain = [
            ('account_id', '=', account.id),
            ('partner_id', '=', self.partner_id.id),
            ('company_id', '=', self.company_id.id),
            ('parent_state', '=', 'posted'),
        ]
        if date_from:
            domain.append(('date', '>=', date_from))
        if date_to:
            domain.append(('date', '<=', date_to))
        # Order by accounting date, then by journal-item id (creation
        # order within the day). Ordering by move_id is wrong here:
        # Odoo expands a many2one ordering through account.move's own
        # _order (date/name/id descending), which displayed same-day
        # movements newest-first while the running balance followed
        # that reversed order.
        return self.env['account.move.line'].search(
            domain, order='date, id')

    def _fill_statement(self):
        self.ensure_one()
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValidationError('تاريخ البداية أكبر من تاريخ النهاية.')
        account = self._resolve_account()
        opening = 0.0
        if self.date_from:
            before = self._move_lines(
                account, date_to=fields.Date.subtract(self.date_from, days=1))
            opening = -sum(before.mapped('balance'))
        moves = self._move_lines(account, self.date_from, self.date_to)
        running = opening
        line_vals = []
        for sequence, move_line in enumerate(moves, start=1):
            # Credit increases what is owed to the contractor.
            running += move_line.credit - move_line.debit
            line_vals.append((0, 0, {
                'sequence': sequence,
                'date': move_line.date,
                'move_name': move_line.move_id.name or '',
                'description': move_line.name or move_line.move_id.ref or '',
                'debit': move_line.debit,
                'credit': move_line.credit,
                'running_balance': running,
            }))
        self.write({
            'account_id': account.id,
            'opening_balance': opening,
            'total_debit': sum(moves.mapped('debit')),
            'total_credit': sum(moves.mapped('credit')),
            'closing_balance': running,
            'line_ids': [(5, 0, 0)] + line_vals,
        })

    def action_refresh_statement(self):
        self.ensure_one()
        self._fill_statement()
        return {
            'type': 'ir.actions.act_window',
            'name': 'كشف حساب المقاول',
            'res_model': 'subcontractor.partner.statement.wizard',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }

    def action_print_statement(self):
        self.ensure_one()
        self._fill_statement()
        return self.env.ref(
            'subcontractor_billing_farah.'
            'action_report_subcontractor_partner_statement'
        ).report_action(self)


class SubcontractorPartnerStatementWizardLine(models.TransientModel):
    _name = 'subcontractor.partner.statement.wizard.line'
    _description = 'حركة في كشف حساب مقاول باطن'
    _order = 'sequence, id'

    wizard_id = fields.Many2one(
        'subcontractor.partner.statement.wizard', required=True,
        ondelete='cascade')
    sequence = fields.Integer(string='مسلسل', readonly=True)
    date = fields.Date(string='التاريخ', readonly=True)
    move_name = fields.Char(string='رقم القيد', readonly=True)
    description = fields.Char(string='البيان', readonly=True)
    debit = fields.Float(string='مدين', readonly=True)
    credit = fields.Float(string='دائن', readonly=True)
    running_balance = fields.Float(
        string='الرصيد (دائن موجب)', readonly=True)
