import json
import re
import secrets
from datetime import datetime

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_datetime, now_datetime, strip_html

from contact_hub.security import (
    AGENT_ROLES, MANAGER_ROLES, RECORDING_ROLES, audit, contact_access,
    interaction_access, notify, require_agent, require_manager,
)

TERMINAL_CALL = {'Completed', 'Missed', 'Busy', 'Failed', 'Canceled'}


def settings():
    return frappe.get_single('CH Settings')


def normalize_phone(value, country_code=None):
    value = re.sub(r'[\s().-]', '', value or '')
    if value.startswith('00'):
        value = '+' + value[2:]
    country_code = country_code or settings().country_code
    if value.startswith('0'):
        value = country_code + value[1:]
    if not value.startswith('+'):
        if value.startswith(country_code.lstrip('+')):
            value = '+' + value
        else:
            value = country_code + value
    if not re.fullmatch(r'\+[1-9]\d{6,14}', value):
        frappe.throw(_('Enter a valid international phone number.'))
    return value


def contact_phone(doc, phone=None):
    allowed = {normalize_phone(row.phone) for row in doc.phone_nos if row.phone}
    for value in (doc.phone, doc.mobile_no):
        if value:
            allowed.add(normalize_phone(value))
    if not allowed:
        frappe.throw(_('Add a phone number to this contact first.'))
    number = normalize_phone(phone) if phone else sorted(allowed)[0]
    if number not in allowed:
        frappe.throw(_('Choose one of this contact\'s phone numbers.'))
    return number


def message_text(value, limit=5000):
    value = (value or '').strip()
    if not value or len(value) > limit:
        frappe.throw(_('Enter a message between 1 and {0} characters.').format(limit))
    return value


def reference(value):
    if not re.fullmatch(r'[a-zA-Z0-9_.:@+-]{8,180}', value or ''):
        frappe.throw(_('Invalid message reference.'))
    return value


def create_interaction(**data):
    data.setdefault('agent', frappe.session.user)
    doc = frappe.get_doc(dict(doctype='CH Interaction', **data)).insert(ignore_permissions=True)
    audit('Communication created', contact=doc.contact, interaction=doc.name,
          details=f'{doc.channel}: {doc.direction}')
    notify(doc.contact)
    return doc


@frappe.whitelist()
def bootstrap():
    require_agent()
    conf = settings()
    account = frappe.get_doc('Email Account', conf.email_account) if conf.email_account else None
    agent = frappe.db.get_value('CH Agent', {'user':frappe.session.user},
        ['name','enabled','presence','sip_username'], as_dict=True)
    roles = set(frappe.get_roles())
    return dict(sip=bool(conf.sip_enabled and agent and agent.enabled and agent.sip_username),
        sms=conf.sms_provider != 'Disabled', sms_provider=conf.sms_provider,
        sms_inbound=bool(conf.sms_inbound_enabled and conf.sms_provider != 'Semaphore'),
        email=bool(account and account.enable_outgoing),
        email_incoming=bool(account and account.enable_incoming),
        email_address=conf.email_address, chat=bool(conf.chat_enabled),
        manager=bool(roles & MANAGER_ROLES), recording=bool(conf.recording_enabled),
        can_record=bool(roles & RECORDING_ROLES or conf.agent_recording_enabled),
        can_play_recordings=bool(roles & RECORDING_ROLES), agent=agent,
        country_code=conf.country_code, user=frappe.session.user)


@frappe.whitelist()
def contacts(query='', start=0):
    require_agent()
    filters = [['name','like',f'%{query[:120]}%'], ['full_name','like',f'%{query[:120]}%'],
               ['email_id','like',f'%{query[:120]}%'], ['mobile_no','like',f'%{query[:120]}%']]
    return frappe.get_list('Contact', or_filters=filters if query else None,
        fields=['name','full_name','email_id','mobile_no','phone','image','modified'],
        order_by='modified desc', start=max(0,cint(start)), page_length=40)


@frappe.whitelist()
def thread(contact):
    doc = contact_access(contact)
    rows = frappe.get_all('CH Interaction', filters={'contact':contact},
        fields=['name','channel','direction','status','agent','phone','content','creation',
                'duration','recording_authorized','chat_session','error_detail','server_verified'],
        order_by='creation desc', limit_page_length=150)
    for row in rows:
        row.recordings = []
        if set(frappe.get_roles()) & RECORDING_ROLES:
            row.recordings = frappe.get_all('CH Recording', filters={'interaction':row.name},
                fields=['name'], limit_page_length=10)
    emails = frappe.get_list('Communication', filters={'reference_doctype':'Contact',
        'reference_name':contact, 'communication_medium':'Email'},
        fields=['name','subject','content','sender','recipients','sent_or_received',
                'creation','delivery_status','email_status'], order_by='creation desc', page_length=100)
    for email in emails:
        rows.append(dict(name=email.name, channel='Email',
            direction='Inbound' if email.sent_or_received == 'Received' else 'Outbound',
            status=email.delivery_status or ('Received' if email.sent_or_received=='Received' else 'Queued'),
            agent=email.sender, content=strip_html(email.content or ''),
            subject=email.subject, creation=email.creation, recordings=[]))
    rows.sort(key=lambda row: str(row.get('creation')))
    phones = [dict(phone=r.phone, primary=bool(r.is_primary_mobile_no or r.is_primary_phone))
              for r in doc.phone_nos if r.phone]
    return dict(contact=dict(name=doc.name, full_name=doc.full_name or doc.name,
        email_id=doc.email_id, phones=phones), messages=rows)


@frappe.whitelist(methods=['POST'])
@rate_limit(limit=30, seconds=60, user_based=True)
def send_sms(contact, content, client_reference, phone=None):
    doc = contact_access(contact, write=True)
    text = message_text(content)
    client_reference = reference(client_reference)
    existing = frappe.db.get_value('CH Interaction', {'client_reference':client_reference}, 'name')
    if existing:
        item = interaction_access(existing)
        if item.contact != contact or item.agent != frappe.session.user or item.channel != 'SMS' or item.content != text:
            frappe.throw(_('Message reference is already in use.'))
        return dict(name=item.name, status=item.status)
    conf = settings()
    if conf.sms_provider == 'Disabled':
        frappe.throw(_('Configure an SMS provider in Contact Hub Settings first.'))
    from contact_hub.providers.sms import get_provider
    get_provider(conf).validate()
    item = create_interaction(contact=contact, channel='SMS', direction='Outbound', status='Queued',
        content=text, phone=contact_phone(doc, phone), provider=conf.sms_provider,
        client_reference=client_reference)
    frappe.enqueue('contact_hub.jobs.process_sms', interaction=item.name, enqueue_after_commit=True)
    return dict(name=item.name, status='Queued')


@frappe.whitelist(methods=['POST'])
def send_email(contact, subject, content):
    doc = contact_access(contact, write=True)
    conf = settings()
    if not conf.email_account or not doc.email_id:
        frappe.throw(_('Configure an outgoing email account and add the contact\'s email address.'))
    account = frappe.get_doc('Email Account', conf.email_account)
    if not account.enable_outgoing:
        frappe.throw(_('Enable outgoing email on the configured Email Account first.'))
    from frappe.core.doctype.communication.email import make
    from frappe.utils import escape_html
    result = make(doctype='Contact', name=contact,
        subject=message_text(subject,200), content=escape_html(message_text(content,20000)).replace('\n','<br>'),
        recipients=[doc.email_id], sender=account.email_id, send_email=True)
    audit('Email queued', contact=contact, details='Queued through the configured Frappe Email Account.')
    notify(contact)
    return result


@frappe.whitelist(methods=['POST'])
def add_note(contact, content, client_reference):
    contact_access(contact, write=True)
    client_reference = reference(client_reference)
    existing = frappe.db.get_value('CH Interaction', {'client_reference':client_reference}, 'name')
    if existing:
        item = interaction_access(existing)
        if item.contact != contact or item.agent != frappe.session.user:
            frappe.throw(_('Note reference is already in use.'))
        return item.name
    return create_interaction(contact=contact, channel='Note', direction='Internal', status='Logged',
        content=message_text(content), client_reference=client_reference).name


@frappe.whitelist(methods=['POST'])
def sip_config():
    require_agent()
    conf = settings()
    name = frappe.db.get_value('CH Agent', {'user':frappe.session.user, 'enabled':1}, 'name')
    if not conf.sip_enabled or not name:
        frappe.throw(_('Enable calling and configure your own agent extension first.'))
    agent = frappe.get_doc('CH Agent', name)
    password = agent.get_password('sip_password', raise_exception=False)
    if not agent.sip_username or not password:
        frappe.throw(_('Your SIP extension or password is missing.'))
    audit('Softphone credentials accessed', details='Credentials returned only to the assigned agent.')
    ice=[]
    if conf.stun_url:
        ice.append({'urls':conf.stun_url})
    if conf.turn_url:
        credential=agent.get_password('turn_password',raise_exception=False)
        if not agent.turn_username or not credential:
            frappe.throw(_('Your agent profile needs TURN credentials for the configured relay.'))
        ice.append(dict(urls=conf.turn_url,username=agent.turn_username,credential=credential))
    return dict(domain=conf.sip_domain, wss=conf.sip_wss_url, username=agent.sip_username,
        auth_username=agent.sip_auth_username or agent.sip_username, password=password,country_code=conf.country_code,ice_servers=ice)


@frappe.whitelist(methods=['POST'])
def set_presence(presence):
    require_agent()
    if presence not in ('Available','Away','Busy','Offline'):
        frappe.throw(_('Invalid presence.'))
    name = frappe.db.get_value('CH Agent', {'user':frappe.session.user}, 'name')
    if not name:
        frappe.throw(_('Create your agent profile first.'))
    frappe.db.set_value('CH Agent', name, dict(presence=presence,last_seen=now_datetime()))
    audit('Agent presence changed', details=presence)


@frappe.whitelist(methods=['POST'])
def start_call(phone, client_reference, contact=None, direction='Outbound', provider_reference=None):
    require_agent()
    if not bootstrap()['sip']:
        frappe.throw(_('Configure your browser calling connection first.'))
    if direction not in ('Inbound','Outbound'):
        frappe.throw(_('Invalid call direction.'))
    client_reference = reference(client_reference)
    if provider_reference:
        provider_reference=reference(provider_reference)
        prior=frappe.db.get_value('CH Interaction',{'channel':'Call','agent':frappe.session.user,
            'provider_reference':provider_reference},'name')
        if prior:
            item=interaction_access(prior,own=True)
            if contact and item.contact and contact!=item.contact:
                frappe.throw(_('The PBX call is already linked to a different contact.'))
            return item.name
    if contact:
        doc = contact_access(contact, write=True)
        phone = contact_phone(doc, phone)
    else:
        phone = phone if re.fullmatch(r'\d{2,6}',phone or '') else normalize_phone(phone)
    existing = frappe.db.get_value('CH Interaction', {'client_reference':client_reference}, 'name')
    if existing:
        return interaction_access(existing, own=True).name
    item = create_interaction(contact=contact, phone=phone, channel='Call', direction=direction,
        provider='SIP WebRTC', status='Dialing' if direction=='Outbound' else 'Ringing',
        client_reference=client_reference, provider_reference=reference(provider_reference) if provider_reference else None,
        started_at=now_datetime())
    return item.name


@frappe.whitelist(methods=['POST'])
def call_state(interaction, status):
    item = interaction_access(interaction, own=True)
    if item.channel != 'Call' or status not in ('Ringing','In progress',*TERMINAL_CALL):
        frappe.throw(_('Invalid call state.'))
    if item.server_verified:
        return dict(status=item.status)
    if item.status in TERMINAL_CALL:
        return dict(status=item.status)
    item.status = status
    if status == 'In progress' and not item.answered_at:
        item.answered_at = now_datetime()
    if status in TERMINAL_CALL:
        item.ended_at = now_datetime()
        item.duration = max(0,int((get_datetime(item.ended_at)-get_datetime(item.answered_at)).total_seconds())) if item.answered_at else 0
    item.save(ignore_permissions=True)
    audit('Call state reported by agent', contact=item.contact, interaction=item.name, details=status)
    notify(item.contact)
    return dict(status=item.status)


@frappe.whitelist(methods=['POST'])
def record_call(interaction, authorized=False, stop=False):
    item = interaction_access(interaction, own=True)
    conf = settings()
    if not conf.recording_enabled or not (set(frappe.get_roles()) & RECORDING_ROLES or conf.agent_recording_enabled):
        frappe.throw(_('Recording is not permitted.'), frappe.PermissionError)
    if item.status != 'In progress' or not item.server_verified or not item.pbx_channel:
        frappe.throw(_('Recording requires an active call confirmed by your PBX bridge.'))
    if not cint(stop) and not cint(authorized):
        frappe.throw(_('Confirm that recording has been authorized before starting.'))
    from contact_hub.providers.asterisk import recording_action
    recording_action(conf, item, stop=bool(cint(stop)))
    if not cint(stop):
        item.db_set('recording_authorized', 1)
    audit('Recording stopped' if cint(stop) else 'Recording authorized and started',
        contact=item.contact, interaction=item.name)
    return dict(status='Stopped' if cint(stop) else 'Recording')


@frappe.whitelist(methods=['POST'])
def recording(name):
    require_agent()
    doc = frappe.get_doc('CH Recording', name)
    doc.check_permission('read')
    audit('Recording accessed', contact=doc.contact, interaction=doc.interaction)
    return dict(url=doc.recording_file)


@frappe.whitelist()
def agent_activity():
    require_manager()
    agents = frappe.get_all('CH Agent', fields=['user','presence','last_seen','enabled'])
    for agent in agents:
        if not agent.last_seen or (now_datetime()-get_datetime(agent.last_seen)).total_seconds()>90:
            agent.presence='Offline'
    today = now_datetime().date()
    counts = frappe.get_all('CH Interaction', filters={'creation':['>=',str(today)]},
        fields=['agent','channel','count(name) as total','sum(duration) as seconds'], group_by='agent, channel')
    return dict(agents=agents, activity=counts)


@frappe.whitelist(methods=['POST'])
def heartbeat():
    require_agent()
    name=frappe.db.get_value('CH Agent',{'user':frappe.session.user,'enabled':1},'name')
    if name:
        frappe.db.set_value('CH Agent',name,'last_seen',now_datetime(),update_modified=False)


@frappe.whitelist(methods=['POST'])
def rotate_webhook_secret():
    require_manager()
    conf = settings()
    conf.webhook_secret = secrets.token_urlsafe(48)
    conf.save(ignore_permissions=True)
    audit('Webhook signing key rotated')
    return {'updated':True}


@frappe.whitelist()
def sms_providers():
    require_manager()
    from contact_hub.providers.sms import provider_classes
    return ['Disabled',*provider_classes()]
