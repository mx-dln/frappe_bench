import requests
import frappe

from contact_hub.providers.sms import ProviderError, get_provider
from contact_hub.security import audit, notify


def process_sms(interaction):
    item = frappe.get_doc('CH Interaction', interaction)
    # Lock only while claiming the message. Never retry an ambiguous carrier request.
    locked=frappe.db.sql('SELECT status FROM `tabCH Interaction` WHERE name=%s FOR UPDATE', item.name)
    if not locked or locked[0][0]!='Queued':
        return
    config=frappe.get_single('CH Settings')
    if config.sms_provider != item.provider:
        item.db_set({'status':'Failed','error_detail':'SMS provider changed before dispatch.'})
        frappe.db.commit()
        return
    item.db_set('status','Sending')
    frappe.db.commit()
    try:
        provider=get_provider(config)
        provider.validate()
        result=provider.send(item)
        updates=dict(status=result.status,provider_reference=result.reference,error_detail=None)
    except requests.RequestException:
        updates=dict(status='Delivery unknown',error_detail='No confirmed provider response. Check the gateway before sending again.')
    except (ProviderError, ValueError) as error:
        updates=dict(status='Failed',error_detail=str(error)[:500])
    except Exception:
        updates=dict(status='Delivery unknown',error_detail='Dispatch could not be confirmed. Check the gateway before sending again.')
    item.db_set(updates)
    audit('SMS dispatch result',contact=item.contact,interaction=item.name,details=updates['status'],actor=item.agent)
    notify(item.contact)


def sync_sms_status():
    config=frappe.get_single('CH Settings')
    if config.sms_provider=='Disabled':
        return
    provider=get_provider(config)
    for item in frappe.get_all('CH Interaction',filters={'channel':'SMS','direction':'Outbound',
        'provider':config.sms_provider,'status':'Accepted'},fields=['name','provider_reference','contact'],limit=25):
        if not item.provider_reference:
            continue
        try:
            state=provider.status(item.provider_reference)
        except Exception:
            continue
        if state:
            frappe.db.set_value('CH Interaction',item.name,'status',state)
            audit('SMS status updated',contact=item.contact,interaction=item.name,details=state)
            notify(item.contact)
