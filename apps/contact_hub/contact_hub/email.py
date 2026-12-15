from email.utils import parseaddr

import frappe

from contact_hub.security import notify


def link_incoming(doc, method=None):
    if doc.communication_medium != 'Email':
        return
    if doc.sent_or_received == 'Received' and not doc.reference_doctype:
        address = parseaddr(doc.sender or '')[1].lower()
        contacts = frappe.get_all('Contact Email', filters={'email_id':address}, pluck='parent', limit=2)
        if len(set(contacts)) == 1:
            doc.db_set({'reference_doctype':'Contact', 'reference_name':contacts[0]}, update_modified=False)
    if doc.reference_doctype == 'Contact' and doc.reference_name:
        notify(doc.reference_name)
