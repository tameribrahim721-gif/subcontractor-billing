import re
import unicodedata

from odoo import api, fields, models
from odoo.exceptions import ValidationError

_ARABIC_VARIANTS = str.maketrans({
    'إ': 'ا', 'أ': 'ا', 'آ': 'ا', 'ٱ': 'ا',
    'ة': 'ه', 'ى': 'ي', 'ؤ': 'و', 'ئ': 'ي',
    'ـ': '',  # tatweel
    '٠': '0', '١': '1', '٢': '2', '٣': '3', '٤': '4',
    '٥': '5', '٦': '6', '٧': '7', '٨': '8', '٩': '9',
})
_DIACRITICS = re.compile(r'[ً-ٰٟ]')


def normalize_partner_name(name):
    """Normalize a supplier/contractor name for duplicate detection:
    whitespace collapsed, Latin lowercased, tatweel/diacritics removed,
    Arabic letter variants unified (إ/أ/آ→ا, ة→ه, ى→ي, ؤ→و, ئ→ي),
    punctuation dropped. «شركة النور» and «شركه النور » compare equal."""
    text = unicodedata.normalize('NFKC', name or '')
    text = _DIACRITICS.sub('', text.translate(_ARABIC_VARIANTS))
    text = re.sub(r'[^\w\s]', ' ', text, flags=re.UNICODE)
    return ' '.join(text.lower().split())


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # Each subcontractor has his OWN chart account under the main
    # مستحقات مقاولي الباطن account, so he appears by name in the trial
    # balance. Company-dependent: the same partner may have a different
    # account in another company. The main account itself is a group/title
    # account and must never receive direct postings.
    subcontractor_payable_account_id = fields.Many2one(
        'account.account', string='حساب مستحقات مقاول الباطن (حسابه الخاص)',
        company_dependent=True,
        domain="[('account_type', '=', 'liability_payable')]",
        help='حساب هذا المقاول في شجرة الحسابات تحت الحساب الرئيسي '
             'لمستحقات مقاولي الباطن. يُنشأ تلقائيًا عند أول مستخلص أو '
             'بند عقد له، أو بزر «إنشاء حساب مستحقات المقاول» من شاشته، '
             'ويمكن اختيار حساب موجود يدويًا.')

    # -- duplicate supplier/contractor name guard -------------------------
    def _is_supplier_or_contractor(self):
        """Scope of the duplicate-name guard: suppliers and partners used
        by the subcontractor module. Ordinary contacts/employees and
        child contacts (addresses under a company) are not blocked."""
        self.ensure_one()
        if self.parent_id:
            return False
        if self.supplier_rank or self.subcontractor_payable_account_id:
            return True
        return bool(
            self.env['subcontractor.billing'].sudo().search_count(
                [('partner_id', '=', self.id)])
            or self.env['subcontractor.contract.item'].sudo().search_count(
                [('partner_id', '=', self.id)]))

    def _duplicate_supplier_candidates(self):
        """All other partners in the guard scope, archived included, so an
        archived supplier cannot be recreated under a variant spelling."""
        Partner = self.env['res.partner'].sudo().with_context(
            active_test=False)
        candidates = Partner.search([
            ('id', '!=', self.id),
            ('parent_id', '=', False),
            ('supplier_rank', '>', 0),
        ])
        linked_ids = set()
        for model in ('subcontractor.billing',
                      'subcontractor.contract.item'):
            linked_ids.update(self.env[model].sudo().search(
                [('partner_id', '!=', self.id)]).mapped('partner_id').ids)
        if linked_ids:
            candidates |= Partner.browse(list(linked_ids)).filtered(
                lambda p: not p.parent_id)
        # Partners holding a subcontractor account in any company: the
        # company-dependent field cannot be searched across companies in
        # one domain, so check per company of the current user.
        for company in self.env.companies:
            candidates |= Partner.with_company(company).search([
                ('id', '!=', self.id),
                ('parent_id', '=', False),
                ('subcontractor_payable_account_id', '!=', False),
            ])
        return candidates - self

    def _check_no_duplicate_supplier_name(self):
        self.ensure_one()
        normalized = normalize_partner_name(self.name)
        if not normalized or not self._is_supplier_or_contractor():
            return
        for other in self._duplicate_supplier_candidates():
            if normalize_partner_name(other.name) == normalized:
                archived = '' if other.active else ' وهو مؤرشف حاليًا؛ ' \
                    'استعد أرشفته واستخدمه بدل إنشاء نسخة جديدة'
                raise ValidationError(
                    'يوجد مورد/مقاول مسجل من قبل باسم «%s»%s. لا يمكن '
                    'تكرار اسم المورد أو المقاول بصيغة كتابة مختلفة؛ '
                    'استخدم السجل الموجود.' % (other.name, archived))

    @api.constrains('name', 'supplier_rank', 'parent_id',
                    'subcontractor_payable_account_id')
    def _check_duplicate_supplier_name(self):
        # Python constraint on create/write only (no SQL unique), so an
        # upgrade on a database with pre-existing duplicates still passes;
        # the guard bites when a duplicate is created, renamed, marked
        # supplier, or first used in a billing/contract item.
        for partner in self:
            partner._check_no_duplicate_supplier_name()

    # -- Saudi VAT / commercial-register format guards --------------------
    # VAT number must be exactly 14 digits and the commercial register
    # (company_registry, shown as «رقم السجل التجاري») exactly 10 digits,
    # whenever either is filled in; empty stays allowed. Saving is
    # rejected with an Arabic message otherwise. Arabic-Indic digits,
    # spaces and hyphens are accepted and counted as digits.
    @staticmethod
    def _clean_number(value):
        text = (value or '').strip().replace(' ', '').replace('-', '')
        return text.translate(_ARABIC_VARIANTS)

    @api.constrains('vat')
    def _check_saudi_vat_number(self):
        for partner in self:
            if not partner.vat:
                continue
            raw = self._clean_number(partner.vat)
            if not raw.isdigit():
                raise ValidationError(
                    'الرقم الضريبي للمقاول «%s» يجب أن يكون أرقامًا فقط، '
                    'والمُدخل «%s» فيه أحرف أو رموز.'
                    % (partner.name, partner.vat))
            if len(raw) != 14:
                raise ValidationError(
                    'الرقم الضريبي للمقاول «%s» يجب أن يكون 14 رقمًا '
                    'بالضبط، والمُدخل %s رقم: «%s». راجع الرقم قبل الحفظ.'
                    % (partner.name, len(raw), partner.vat))

    @api.constrains('company_registry')
    def _check_saudi_cr_number(self):
        for partner in self:
            if not partner.company_registry:
                continue
            raw = self._clean_number(partner.company_registry)
            if not raw.isdigit():
                raise ValidationError(
                    'رقم السجل التجاري للمقاول «%s» يجب أن يكون أرقامًا '
                    'فقط، والمُدخل «%s» فيه أحرف أو رموز.'
                    % (partner.name, partner.company_registry))
            if len(raw) != 10:
                raise ValidationError(
                    'رقم السجل التجاري للمقاول «%s» يجب أن يكون 10 أرقام '
                    'بالضبط، والمُدخل %s رقم: «%s». راجع الرقم قبل الحفظ.'
                    % (partner.name, len(raw), partner.company_registry))

    @api.constrains('subcontractor_payable_account_id')
    def _check_subcontractor_account_not_shared(self):
        # The account carries the contractor's name in the trial balance,
        # so two partners must never share it in the same company.
        for partner in self:
            account = partner.subcontractor_payable_account_id
            if not account:
                continue
            for company in account.company_ids:
                others = self.env['res.partner'].sudo().with_company(
                    company).with_context(active_test=False).search([
                        ('id', '!=', partner.id),
                        ('subcontractor_payable_account_id', '=', account.id),
                    ], limit=1)
                if others:
                    raise ValidationError(
                        'الحساب «%s %s» مربوط بالمقاول «%s» من قبل؛ كل '
                        'مقاول له حسابه الخاص ولا يجوز مشاركته مع مقاول '
                        'آخر.' % (account.code or '', account.name,
                                  others.name))

    def _ensure_supplier_contractor(self):
        """Mark the partner as supplier on first subcontractor use (so he
        appears in supplier lists/reports) and run the duplicate guard."""
        self.ensure_one()
        if not self.supplier_rank:
            self.sudo().write({'supplier_rank': 1})
        self._check_no_duplicate_supplier_name()

    def action_create_subcontractor_payable_account(self):
        """Button on the partner (contractors) screen: create his own
        payable account now, without waiting for a first billing."""
        self.ensure_one()
        self._get_or_create_subcontractor_payable_account(self.env.company)
        return True

    def action_open_subcontractor_statement(self):
        self.ensure_one()
        wizard = self.env['subcontractor.partner.statement.wizard'].create({
            'partner_id': self.id,
            'company_id': self.env.company.id,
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

    def _get_or_create_subcontractor_payable_account(self, company=None):
        """Return this partner's own payable account, creating it under the
        main account code prefix (e.g. 201031 -> 201031001) if needed."""
        self.ensure_one()
        company = company or self.env.company
        if isinstance(company, int):
            company = self.env['res.company'].browse(company)
        self._ensure_supplier_contractor()
        settings = self.env['subcontractor.billing.settings'].get_for_company(
            company)
        main_account = settings.payable_account_id if settings else False
        existing = self.with_company(
            company).subcontractor_payable_account_id
        if (existing and company in existing.company_ids
                and existing != main_account):
            return existing
        if not main_account:
            raise ValidationError(
                'يجب ضبط «الحساب الرئيسي لمستحقات مقاولي الباطن» في '
                'إعدادات المستخلصات أولًا، حتى يُنشأ حساب خاص للمقاول '
                'تحته في شجرة الحسابات.')
        main_code = (main_account.code or '').strip()
        if not main_code:
            raise ValidationError(
                'الحساب الرئيسي لمستحقات مقاولي الباطن ليس له كود؛ '
                'ضع له كودًا في شجرة الحسابات أولًا.')
        # Next free sequence under the main code prefix. Search all
        # companies so a code already used elsewhere is never reused.
        used_codes = set(self.env['account.account'].sudo().search([
            ('code', 'like', main_code + '%'),
        ]).mapped('code'))
        code = False
        for sequence in range(1, 1000):
            candidate = '%s%03d' % (main_code, sequence)
            if candidate not in used_codes:
                code = candidate
                break
        if not code:
            raise ValidationError(
                'لا توجد أكواد متاحة تحت الحساب الرئيسي %s؛ راجع شجرة '
                'الحسابات.' % main_code)
        vals = {
            'name': self.name,
            'code': code,
            'account_type': 'liability_payable',
            'company_ids': [(6, 0, [company.id])],
        }
        if 'allow_reconciliation' in self.env['account.account']._fields:
            vals['allow_reconciliation'] = True
        # Sudo: a preparer creating the first billing/item for a contractor
        # may not have chart-of-accounts creation rights.
        account = self.env['account.account'].sudo().create(vals)
        self.with_company(company).sudo().write({
            'subcontractor_payable_account_id': account.id,
        })
        return account
