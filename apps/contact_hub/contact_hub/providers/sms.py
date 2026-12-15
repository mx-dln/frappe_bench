from dataclasses import dataclass

import frappe
import requests
from frappe import _

from contact_hub.security import validate_url


@dataclass
class SendResult:
    reference: str
    status: str = 'Accepted'


class SMSProvider:
    supports_inbound = False

    def __init__(self, config):
        self.config = config

    def validate(self):
        validate_url(self.config.sms_api_url)

    def send(self, interaction):
        raise NotImplementedError

    def status(self, reference):
        return None


class Semaphore(SMSProvider):
    def validate(self):
        super().validate()
        if not self.config.get_password('sms_api_key', raise_exception=False):
            frappe.throw(_('Add your Semaphore API key in Contact Hub Settings.'))

    def send(self, interaction):
        payload = dict(apikey=self.config.get_password('sms_api_key'),
            number=interaction.phone.lstrip('+'), message=interaction.content)
        if self.config.sms_sender:
            payload['sendername'] = self.config.sms_sender
        response = requests.post(self.config.sms_api_url, data=payload, timeout=(5,20), allow_redirects=False)
        if not 200 <= response.status_code < 300:
            raise ProviderError('The SMS provider rejected the request. Check the provider account and settings.')
        result = response.json()
        if not isinstance(result,list) or len(result)!=1 or not isinstance(result[0],dict) or not result[0].get('message_id'):
            raise ProviderError('The provider did not return a message ID. Check the provider dashboard before retrying.')
        row = result[0]
        state = str(row.get('status','')).lower()
        if state in ('failed','rejected','invalid','refunded'):
            raise ProviderError('The SMS provider rejected the message.')
        return SendResult(str(row['message_id']), 'Sent to network' if state in ('success','sent') else 'Accepted')

    def status(self, reference):
        result = requests.get(self.config.sms_api_url.rstrip('/')+'/'+str(reference),
            params={'apikey':self.config.get_password('sms_api_key')}, timeout=(5,15), allow_redirects=False)
        if result.status_code != 200:
            return None
        data = result.json()
        row = data[0] if isinstance(data,list) and data else data
        state = str(row.get('status','')).lower() if isinstance(row,dict) else ''
        return {'success':'Sent to network','sent':'Sent to network','failed':'Failed','rejected':'Failed','refunded':'Failed'}.get(state)


class GenericJSON(SMSProvider):
    supports_inbound = True

    def validate(self):
        super().validate()
        if self.config.sms_auth_mode != 'None' and not self.config.get_password('sms_api_key', raise_exception=False):
            frappe.throw(_('Add the SMS gateway credential in Contact Hub Settings.'))

    def send(self, interaction):
        headers = {'Accept':'application/json'}
        auth = None
        if self.config.sms_auth_mode == 'Bearer':
            headers['Authorization'] = 'Bearer '+self.config.get_password('sms_api_key')
        elif self.config.sms_auth_mode == 'Basic':
            auth = (self.config.sms_username, self.config.get_password('sms_api_key'))
        response = requests.post(self.config.sms_api_url, json=dict(to=interaction.phone,
            message=interaction.content, sender=self.config.sms_sender or None,
            client_reference=interaction.name), headers=headers, auth=auth, timeout=(5,20), allow_redirects=False)
        if not 200 <= response.status_code < 300:
            raise ProviderError('The SMS gateway rejected the request.')
        data = response.json()
        if not isinstance(data,dict) or not data.get('id') or data.get('status') not in ('accepted','queued','delivered'):
            raise ProviderError('The SMS gateway response did not match the configured adapter contract.')
        return SendResult(str(data['id']), 'Delivered' if data['status']=='delivered' else 'Accepted')


class ProviderError(Exception):
    pass


def provider_classes():
    adapters = {'Semaphore':Semaphore, 'Generic JSON':GenericJSON}
    for key,paths in (frappe.get_hooks('contact_hub_sms_providers') or {}).items():
        adapters[key]=frappe.get_attr(paths[-1] if isinstance(paths,list) else paths)
    return adapters


def get_provider(config):
    adapters=provider_classes()
    adapter = adapters.get(config.sms_provider)
    if not adapter:
        frappe.throw(_('The selected SMS adapter is unavailable.'))
    return adapter(config)
