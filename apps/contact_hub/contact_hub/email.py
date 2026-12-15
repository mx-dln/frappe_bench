from email.utils import parseaddr

import frappe

from contact_hub.security import notify


def ensure_inbox(doc, method=None):
    if not doc.use_imap or doc.imap_folder:
        return
    settings=frappe.get_single('CH Settings')
    if not ((settings.email_account and doc.name==settings.email_account) or
            (settings.email_address and doc.email_id and doc.email_id.lower()==settings.email_address.lower())):
        return
    doc.append('imap_folder',dict(folder_name='INBOX',append_to='Communication'))


def repair_configured_inbox():
    from contact_hub.security import audit, require_manager
    require_manager()
    settings=frappe.get_single('CH Settings')
    names=set()
    if settings.email_account:
        names.add(settings.email_account)
    if settings.email_address:
        names.update(frappe.get_all('Email Account',filters={'email_id':settings.email_address},pluck='name'))
    changed=[]
    for name in names:
        doc=frappe.get_doc('Email Account',name)
        if doc.imap_folder or not doc.use_imap:
            continue
        ensure_inbox(doc)
        for row in doc.imap_folder:
            # Preserve the parent's modified timestamp so an already-open form
            # can still save its unsaved connection settings.
            row.insert(ignore_permissions=True)
        changed.append(name)
        audit('Email IMAP folder initialized',details=f'{name}: INBOX → Communication')
    return dict(updated=changed,folder='INBOX',append_to='Communication')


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
