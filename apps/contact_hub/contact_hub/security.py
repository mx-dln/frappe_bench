import hashlib
import hmac
import time
from urllib.parse import urlparse

import frappe
from frappe import _

AGENT_ROLES = {'System Manager', 'Communications Manager', 'Communications Agent'}
MANAGER_ROLES = {'System Manager', 'Communications Manager'}
RECORDING_ROLES = MANAGER_ROLES | {'Recording Supervisor'}


def require_agent():
    if frappe.session.user == 'Guest' or not (set(frappe.get_roles()) & AGENT_ROLES):
        frappe.throw(_('A communications role is required.'), frappe.PermissionError)


def require_manager():
    if not (set(frappe.get_roles()) & MANAGER_ROLES) or frappe.session.user == 'Guest':
        frappe.throw(_('A communications manager role is required.'), frappe.PermissionError)


def contact_access(name, write=False):
    require_agent()
    doc = frappe.get_doc('Contact', name)
    doc.check_permission('write' if write else 'read')
    return doc


def interaction_access(name, own=False):
    require_agent()
    doc = frappe.get_doc('CH Interaction', name)
    if doc.contact:
        contact_access(doc.contact)
    elif doc.agent != frappe.session.user and not (set(frappe.get_roles()) & MANAGER_ROLES):
        frappe.throw(_('This call belongs to another agent.'), frappe.PermissionError)
    if own and doc.agent != frappe.session.user:
        frappe.throw(_('Only the assigned agent can control this call.'), frappe.PermissionError)
    return doc


def recording_permission(doc, user=None, permission_type=None):
    user = user or frappe.session.user
    if user == 'Guest' or not (set(frappe.get_roles(user)) & RECORDING_ROLES):
        return False
    if permission_type not in (None, 'read', 'select'):
        return False
    return bool(frappe.has_permission('Contact', doc=doc.contact, user=user))


def validate_url(value, websocket=False):
    parsed = urlparse(value or '')
    schemes = ('wss',) if websocket else ('https', 'http')
    if parsed.scheme not in schemes or not parsed.hostname or parsed.username or parsed.password:
        frappe.throw(_('Enter a valid URL without embedded credentials.'))
    if parsed.fragment:
        frappe.throw(_('URL fragments are not supported.'))
    return value


def signed_payload(raw, timestamp, signature, secret, now=None):
    if not secret or not timestamp or not signature:
        frappe.throw(_('Webhook authentication failed.'), frappe.AuthenticationError)
    try:
        age = abs((now or time.time()) - int(timestamp))
    except (TypeError, ValueError):
        age = 301
    expected = hmac.new(secret.encode(), timestamp.encode() + b'.' + raw, hashlib.sha256).hexdigest()
    if age > 300 or not hmac.compare_digest(expected, signature.removeprefix('sha256=')):
        frappe.throw(_('Webhook authentication failed.'), frappe.AuthenticationError)


def audit(action, contact=None, interaction=None, details=None, actor=None):
    frappe.get_doc(dict(doctype='CH Audit', action=action, contact=contact,
        interaction=interaction, actor=actor or frappe.session.user,
        details=(details or '')[:1000])).insert(ignore_permissions=True)


def notify(contact):
    if contact:
        frappe.publish_realtime('contact_hub_update', {'contact':contact},
            doctype='Contact', docname=contact, after_commit=True)
        users=set(frappe.get_all('Has Role',filters={'parenttype':'User','role':['in',list(AGENT_ROLES)]},pluck='parent'))
        users.add('Administrator')
        for user in users:
            if frappe.has_permission('Contact',doc=contact,user=user):
                frappe.publish_realtime('contact_hub_inbox_update',{'contact':contact},user=user,after_commit=True)
