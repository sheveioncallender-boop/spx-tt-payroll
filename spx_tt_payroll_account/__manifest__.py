{
    'name': 'TT Payroll Accounting',
    'version': '19.0.1.0.13',
    'summary': 'Post TT payroll and settle employee and statutory liabilities in Accounting',
    'author': 'Spxcorp Limited',
    'license': 'LGPL-3',
    'category': 'Accounting/Accounting',
    'depends': ['spx_tt_payroll', 'account'],
    'data': ['security/security.xml', 'security/ir.model.access.csv', 'views/accounting.xml'],
    'post_init_hook': 'post_init_hook',
    'auto_install': True,
    'installable': True,
}
