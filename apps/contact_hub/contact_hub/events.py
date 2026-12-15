import base64
import hashlib
import json
import re

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import get_datetime, now_datetime

from contact_hub.api import create_interaction, normalize_phone, settings
from contact_hub.security import audit, notify, signed_payload


def match_contact(phone):
    contacts=frappe.get_all('Contact Phone',fields=['parent','phone'],limit_page_length=0)
    found=set()
    for row in contacts:
        try:
            if normalize_phone(row.phone)==phone:
                found.add(row.parent)
        except frappe.ValidationError:
            continue
    return next(iter(found)) if len(found)==1 else None


def authenticated_event():
    request=frappe.local.request
    raw=request.get_data()
    if len(raw)>28*1024*1024:
        frappe.throw(_('Event is too large.'))
    secret=settings().get_password('webhook_secret',raise_exception=False)
    signed_payload(raw,request.headers.get('X-CH-Timestamp'),request.headers.get('X-CH-Signature'),secret)
    try:
        data=json.loads(raw)
    except (ValueError,TypeError):
        frappe.throw(_('Invalid event payload.'))
    if not isinstance(data,dict) or not re.fullmatch(r'[\w.:+-]{8,180}',str(data.get('id',''))):
        frappe.throw(_('A unique provider event ID is required.'))
    return data,hashlib.sha256(raw).hexdigest()


def incoming_contact(phone):
    name=match_contact(phone)
    if name:
        return name
    return frappe.get_doc(dict(doctype='Contact',first_name=phone,
        phone_nos=[dict(phone=phone,is_primary_mobile_no=1)])).insert(ignore_permissions=True).name


@frappe.whitelist(allow_guest=True,methods=['POST'])
@rate_limit(limit=300,seconds=60)
def receive():
    data,digest=authenticated_event()
    existing=frappe.db.get_value('CH Event Receipt',{'event_id':data['id']},['payload_hash','interaction'],as_dict=True)
    if existing:
        if existing.payload_hash!=digest:
            frappe.throw(_('Provider event ID was reused with different content.'))
        return dict(duplicate=True,interaction=existing.interaction)
    receipt=frappe.get_doc(dict(doctype='CH Event Receipt',event_id=data['id'],payload_hash=digest))
    try:
        receipt.insert(ignore_permissions=True)
    except frappe.DuplicateEntryError:
        return dict(duplicate=True)
    kind=data.get('kind')
    if kind=='sms':
        item=inbound_sms(data)
    elif kind=='sms_status':
        item=sms_status(data)
    elif kind=='call':
        item=call_event(data)
    elif kind=='recording':
        item=recording_event(data)
    else:
        frappe.throw(_('Unsupported provider event.'))
    receipt.db_set('interaction',item.name)
    audit('Signed provider event received',contact=item.contact,interaction=item.name,details=kind)
    notify(item.contact)
    return dict(interaction=item.name)


def inbound_sms(data):
    conf=settings()
    from contact_hub.providers.sms import get_provider
    if not conf.sms_inbound_enabled or not get_provider(conf).supports_inbound:
        frappe.throw(_('Inbound SMS is not enabled for this provider.'))
    phone=normalize_phone(data.get('from'))
    from contact_hub.api import message_text
    return create_interaction(contact=incoming_contact(phone),channel='SMS',direction='Inbound',
        content=message_text(data.get('text')),phone=phone,provider=conf.sms_provider,
        provider_reference=str(data.get('message_id') or '')[:180],status='Received',agent=None)


def sms_status(data):
    name=frappe.db.get_value('CH Interaction',{'channel':'SMS','direction':'Outbound',
        'provider_reference':str(data.get('message_id') or ''),'provider':settings().sms_provider},'name')
    if not name or data.get('status') not in ('Accepted','Delivered','Failed'):
        frappe.throw(_('SMS status could not be matched.'))
    item=frappe.get_doc('CH Interaction',name)
    if item.status!='Delivered':
        item.db_set('status',data['status'])
    return item


def call_event(data):
    conf=settings()
    if not conf.sip_enabled:
        frappe.throw(_('Calling is not enabled.'))
    call_id=str(data.get('call_id') or '')[:180]
    if not call_id:
        frappe.throw(_('A SIP call ID is required.'))
    statuses={'ringing':'Ringing','answered':'In progress','completed':'Completed','missed':'Missed',
              'busy':'Busy','failed':'Failed','canceled':'Canceled'}
    status=statuses.get(data.get('state'))
    if not status:
        frappe.throw(_('Invalid PBX call state.'))
    agent=frappe.db.get_value('CH Agent',{'sip_username':str(data.get('extension') or ''),'enabled':1},'user')
    if not agent:
        frappe.throw(_('The PBX event extension is not assigned to an enabled agent.'))
    name=frappe.db.get_value('CH Interaction',{'channel':'Call','provider_reference':call_id,'agent':agent},'name')
    if name:
        item=frappe.get_doc('CH Interaction',name)
    else:
        number=str(data.get('number') or '')
        phone=number if re.fullmatch(r'\d{2,6}',number) else normalize_phone(number)
        contact=incoming_contact(phone) if data.get('direction')=='Inbound' else match_contact(phone)
        item=create_interaction(contact=contact,channel='Call',
            direction='Inbound' if data.get('direction')=='Inbound' else 'Outbound',status=status,
            phone=phone,agent=agent,provider='SIP WebRTC',provider_reference=call_id,started_at=now_datetime())
    if item.server_verified and item.status in ('Completed','Missed','Busy','Failed','Canceled'):
        return item
    if item.server_verified and item.status=='In progress' and status=='Ringing':
        return item
    item.status=status
    item.server_verified=1
    channel=str(data.get('channel') or '')
    if channel and re.fullmatch(r'[A-Za-z0-9_./@+-]{1,160}',channel):
        item.pbx_channel=channel
    timestamp=get_datetime(data['timestamp']) if data.get('timestamp') else now_datetime()
    if status=='In progress' and not item.answered_at:
        item.answered_at=timestamp
    if status in ('Completed','Missed','Busy','Failed','Canceled'):
        item.ended_at=timestamp
        item.duration=max(0,int((timestamp-get_datetime(item.answered_at)).total_seconds())) if item.answered_at else 0
    item.save(ignore_permissions=True)
    return item


def recording_event(data):
    item=frappe.get_doc('CH Interaction',data.get('interaction'))
    if not settings().recording_enabled or not item.recording_authorized or not item.contact:
        frappe.throw(_('This call has no recording authorization.'))
    prior=frappe.db.get_value('CH Recording',{'interaction':item.name},'name')
    if prior:
        return item
    try:
        content=base64.b64decode(data.get('audio_base64') or '',validate=True)
    except (ValueError,TypeError):
        frappe.throw(_('Invalid recording data.'))
    if not 44 <= len(content) <= 20*1024*1024 or content[:4]!=b'RIFF' or content[8:12]!=b'WAVE':
        frappe.throw(_('Upload a WAV recording no larger than 20 MiB.'))
    from frappe.utils.file_manager import save_file
    recording=frappe.get_doc(dict(doctype='CH Recording',interaction=item.name,contact=item.contact,
        recording_file='/private/files/pending',authorized_by=item.agent)).insert(ignore_permissions=True)
    file=save_file(f'call-{item.name}.wav',content,'CH Recording',recording.name,is_private=1)
    recording.db_set('recording_file',file.file_url)
    return item
