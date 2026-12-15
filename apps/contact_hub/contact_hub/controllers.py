import re

import frappe
from frappe import _
from frappe.model.document import Document

from contact_hub.security import MANAGER_ROLES, audit, validate_url


class CHSettings(Document):
    def before_validate(self):
        from contact_hub.providers.sms import provider_classes
        self.meta.get_field('sms_provider').options='\n'.join(['Disabled',*provider_classes()])

    def validate(self):
        if self.sip_enabled:
            validate_url(self.sip_wss_url, websocket=True)
            if not re.fullmatch(r'[a-zA-Z0-9.-]+(?::\d{1,5})?', self.sip_domain or ''):
                frappe.throw(_('Enter your PBX SIP domain.'))
        if self.sms_provider != 'Disabled':
            validate_url(self.sms_api_url)
        if self.sms_provider == 'Semaphore' and self.sms_inbound_enabled:
            frappe.throw(_('Semaphore is outbound-only in this adapter. Configure a two-way adapter before enabling inbound SMS.'))
        if not re.fullmatch(r'\+[1-9]\d{0,3}', self.country_code or ''):
            frappe.throw(_('Enter a valid country calling code, such as +63.'))
        if self.ami_host and not re.fullmatch(r'[a-zA-Z0-9.:-]+', self.ami_host):
            frappe.throw(_('Enter an AMI hostname or IP address.'))
        if self.recording_enabled and not self.ami_tls:
            frappe.throw(_('Recording control requires a verified TLS connection to AMI.'))
        for key in ('stun_url','turn_url'):
            value=self.get(key)
            if value and not re.fullmatch(r'(?:stuns?|turns?):[A-Za-z0-9.\[\]:-]+(?:\?transport=(?:udp|tcp))?',value):
                frappe.throw(_('Enter a valid STUN/TURN URL without embedded credentials.'))

    def on_update(self):
        audit('Provider settings updated', details='Connection settings changed; secret values omitted.')


class CHAgent(Document):
    def validate(self):
        manager = bool(set(frappe.get_roles()) & MANAGER_ROLES)
        if manager and self.is_new():
            self.owner=self.user
        if self.get_doc_before_save() and self.user!=self.get_doc_before_save().user:
            frappe.throw(_('The assigned user cannot be changed. Create a new agent profile.'))
        if not manager and (self.user != frappe.session.user or self.owner != frappe.session.user):
            frappe.throw(_('You can configure only your own agent profile.'), frappe.PermissionError)
        for value in (self.sip_username, self.sip_auth_username):
            if value and not re.fullmatch(r'[a-zA-Z0-9_.+%-]+', value):
                frappe.throw(_('Use a valid SIP username or extension.'))

    def on_update(self):
        audit('Agent profile updated', details=f'Agent: {self.user}')


class CHInteraction(Document):
    def validate(self):
        if self.direction not in ('Inbound', 'Outbound', 'Internal'):
            frappe.throw(_('Invalid communication direction.'))
        if self.content and len(self.content) > 20000:
            frappe.throw(_('Message is too long.'))

    def on_update(self):
        if not self.is_new():
            audit('Interaction updated', contact=self.contact, interaction=self.name,
                  details=f'{self.channel}: {self.status}')


class CHChatSession(Document):
    pass


class CHAudit(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw(_('Audit records cannot be edited.'))

    def on_trash(self):
        if not frappe.flags.in_uninstall and not frappe.flags.in_test:
            frappe.throw(_('Audit records cannot be deleted.'))


class CHRecording(Document):
    pass


class CHEventReceipt(Document):
    pass
