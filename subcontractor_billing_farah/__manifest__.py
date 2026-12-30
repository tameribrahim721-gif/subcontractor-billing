{
    'name' : 'إدارة مستخلصات مقاولي الباطن',
    'version' : "18.0.1.7.18",
    'summary' : 'مستخلصات مقاولي الباطن من بند العقد حتى السداد وفك الضمان، بقيود محاسبية تلقائية',
    'description' : """
إدارة مستخلصات مقاولي الباطن لأودو 18: بنود عقد تُسجَّل مرة واحدة وكمية الفترة
فقط في كل مستخلص، اعتماد هندسي ومالي، ترحيل محاسبي بعد فاتورة المقاول
الضريبية، حساب مستحقات خاص لكل مقاول، ضمان حسن تنفيذ بفك معتمد، سداد مجمّع،
كشف حساب وملخص موقف وطباعة PDF، وأدوار قابلة للتعيين وإعادة التسمية.
""",
    'category' : "accounting",
    'author' : 'المعجزات للحلول',
    'depends' : ['base', 'account', 'mail', 'project'],
    'data' : [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/sequence.xml',
        'views/progress_billing_view.xml',
        'views/contract_item_view.xml',
        'views/billing_settings_view.xml',
        'views/res_partner_view.xml',
        'report/subcontractor_billing_report.xml',  # تسجيل أمر الطباعة ليربط زر Print بشاشة المستخلص (يُكتب أولاً)
        'report/subcontractor_billing_template.xml',  # تسجيل قالب QWeb الذي يرسم شكل المستخلص وأرقامه داخل ملف PDF
        'wizard/payment_wizard_views.xml',
        'wizard/retention_release_wizard_views.xml',
        'wizard/retention_early_confirm_wizard_views.xml',
        'wizard/partner_summary_wizard_views.xml',
        'wizard/partner_statement_wizard_views.xml',
        'report/partner_statement_template.xml',

    ],
    'price' : 79.00,
    'currency' : 'USD',
    'license' : 'OPL-1',
    'images' : [
        'static/description/main_screenshot.png',
        'static/description/screenshot_billing.png',
        'static/description/screenshot_statement.png',
        'static/description/screenshot_retention.png',
    ],
    'application' : True,
    'installable': True,
    
}
