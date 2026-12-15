import hashlib
import secrets

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import add_to_date, get_datetime, now_datetime, validate_email_address

from contact_hub.api import create_interaction, message_text, reference
from contact_hub.security import audit, contact_access, notify


def get_session(token):
    if not isinstance(token,str) or not 32 <= len(token) <= 100:
        frappe.throw(_('Chat session is invalid or expired.'),frappe.AuthenticationError)
    name=frappe.db.get_value('CH Chat Session',{'token_hash':hashlib.sha256(token.encode()).hexdigest()},'name')
    if not name:
        frappe.throw(_('Chat session is invalid or expired.'),frappe.AuthenticationError)
    doc=frappe.get_doc('CH Chat Session',name)
    if doc.status!='Open' or get_datetime(doc.expires_at)<now_datetime():
        frappe.throw(_('Chat session is invalid or expired.'),frappe.AuthenticationError)
    return doc


def chat_enabled():
    if not frappe.db.get_single_value('CH Settings','chat_enabled'):
        frappe.throw(_('Website chat is not enabled.'))


@frappe.whitelist(allow_guest=True,methods=['POST'])
@rate_limit(limit=6,seconds=3600)
def start(visitor_name,visitor_email='',website=''):
    chat_enabled()
    if website:
        frappe.throw(_('Chat could not be started.'))
    visitor_name=message_text(visitor_name,80)
    visitor_email=(visitor_email or '').strip().lower()
    if visitor_email:
        validate_email_address(visitor_email,throw=True)
    # A claimed email address is not proof of identity. Never attach a new guest
    # session to an existing client's history without identity verification.
    person=frappe.get_doc(dict(doctype='Contact',first_name=visitor_name))
    if visitor_email:
        person.append('email_ids',dict(email_id=visitor_email,is_primary=1))
    person.insert(ignore_permissions=True)
    contact=person.name
    token=secrets.token_urlsafe(32)
    session=frappe.get_doc(dict(doctype='CH Chat Session',contact=contact,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),expires_at=add_to_date(now_datetime(),days=7),
        visitor_name=visitor_name,visitor_email=visitor_email,status='Open')).insert(ignore_permissions=True)
    audit('Visitor chat started',contact=contact,details=f'Session: {session.name}')
    return dict(token=token,welcome=frappe.db.get_single_value('CH Settings','chat_welcome'))


@frappe.whitelist(allow_guest=True,methods=['POST'])
@rate_limit(limit=60,seconds=60)
def messages(token):
    chat_enabled()
    session=get_session(token)
    # Never return a contact's other conversations to an unauthenticated visitor.
    rows=frappe.get_all('CH Interaction',filters={'chat_session':session.name,'channel':'Chat'},
        fields=['name','content','direction','creation'],order_by='creation asc',limit_page_length=200)
    return dict(messages=rows)


@frappe.whitelist(allow_guest=True,methods=['POST'])
@rate_limit(limit=30,seconds=60)
def send(token,content,client_reference):
    chat_enabled()
    session=get_session(token)
    ref=reference(client_reference)
    existing=frappe.db.get_value('CH Interaction',{'client_reference':ref},['name','chat_session'],as_dict=True)
    if existing:
        if existing.chat_session!=session.name:
            frappe.throw(_('Message reference is already in use.'))
        return existing.name
    return create_interaction(contact=session.contact,channel='Chat',direction='Inbound',
        content=message_text(content),status='Received',agent=None,chat_session=session.name,
        client_reference=ref).name


@frappe.whitelist(methods=['POST'])
def reply(contact,session,content,client_reference):
    contact_access(contact,write=True)
    doc=frappe.get_doc('CH Chat Session',session)
    if doc.contact!=contact or doc.status!='Open' or get_datetime(doc.expires_at)<now_datetime():
        frappe.throw(_('This chat session is closed or belongs to another contact.'))
    ref=reference(client_reference)
    existing=frappe.db.get_value('CH Interaction',{'client_reference':ref},'name')
    if existing:
        from contact_hub.security import interaction_access
        prior=interaction_access(existing)
        if prior.chat_session!=session or prior.agent!=frappe.session.user:
            frappe.throw(_('Message reference is already in use.'))
        return existing
    return create_interaction(contact=contact,channel='Chat',direction='Outbound',
        content=message_text(content),status='Delivered',chat_session=session,client_reference=ref).name
