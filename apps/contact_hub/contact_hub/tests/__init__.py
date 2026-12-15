def run_checks():
    import unittest
    import frappe
    if not frappe.local.site.startswith('test_'):
        raise RuntimeError('Run these checks on an isolated site named test_*.')
    frappe.flags.in_test=True
    frappe.set_user('Administrator')
    suite=unittest.defaultTestLoader.loadTestsFromName('contact_hub.tests.test_hub')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    frappe.db.rollback()
    if not result.wasSuccessful():
        raise RuntimeError('Contact Hub checks failed')
