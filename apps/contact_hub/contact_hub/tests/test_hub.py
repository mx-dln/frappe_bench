import base64
import hashlib
import hmac
import json
import secrets
import time
import unittest
from unittest.mock import patch, Mock

import frappe
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from contact_hub import api, chat, events
from contact_hub.providers.sms import Semaphore, GenericJSON, ProviderError
from contact_hub.security import signed_payload, audit


class TestContactHub(unittest.TestCase):
    def setUp(self):
        frappe.set_user('Administrator')
        frappe.db.savepoint('hub_check')
        self.previous_request=getattr(frappe.local,'request',None)
        frappe.local.request=None
        self.config=frappe.get_single('CH Settings')
        self.config.update(dict(country_code='+63',sip_enabled=0,sms_provider='Disabled',
            chat_enabled=1,recording_enabled=0,webhook_secret='test-signature-key'))
        self.config.save(ignore_permissions=True)
        self.contact=frappe.get_doc(dict(doctype='Contact',first_name='Hub Test Contact',
            email_ids=[dict(email_id='visitor@example.invalid',is_primary=1)],
            phone_nos=[dict(phone='09171234567',is_primary_mobile_no=1)])).insert(ignore_permissions=True)

    def tearDown(self):
        frappe.set_user('Administrator')
        frappe.local.request=self.previous_request
        frappe.db.rollback(save_point='hub_check')
        frappe.clear_cache()

    def make_agent(self,email):
        if not frappe.db.exists('User',email):
            frappe.get_doc(dict(doctype='User',email=email,first_name='Test Agent',
                send_welcome_email=0,roles=[dict(role='Communications Agent')])).insert(ignore_permissions=True)
        return frappe.get_doc(dict(doctype='CH Agent',user=email,owner=email,
            sip_username=email.split('@')[0],sip_password='private-'+email,enabled=1)).insert(ignore_permissions=True)

    def enable_sms(self,provider='Semaphore'):
        self.config.update(dict(sms_provider=provider,sms_api_url='https://gateway.example.invalid/messages',
            sms_api_key='test-api-key',sms_auth_mode='Bearer'))
        self.config.save(ignore_permissions=True)
        return frappe.get_single('CH Settings')

    def test_phone_normalization(self):
        self.assertEqual(api.normalize_phone('0917 123 4567'),'+639171234567')
        self.assertEqual(api.normalize_phone('00639171234567'),'+639171234567')
        self.assertRaises(frappe.ValidationError,api.normalize_phone,'+63\r\nAction:Originate')

    def test_guest_cannot_access_inbox(self):
        frappe.set_user('Guest')
        self.assertRaises(frappe.PermissionError,api.contacts)
        self.assertRaises(frappe.PermissionError,api.thread,self.contact.name)
        self.assertRaises(frappe.PermissionError,api.sip_config)

    def test_note_logs_and_audits_without_external_dispatch(self):
        reference=secrets.token_hex(16)
        name=api.add_note(self.contact.name,'Internal follow-up',reference)
        self.assertEqual(api.add_note(self.contact.name,'Internal follow-up',reference),name)
        result=api.thread(self.contact.name)
        self.assertEqual(result['messages'][-1]['content'],'Internal follow-up')
        self.assertTrue(frappe.db.exists('CH Audit',{'interaction':name,'action':'Communication created'}))

    def test_sms_idempotency_and_contact_number_restriction(self):
        self.enable_sms()
        with patch('frappe.enqueue') as queue:
            reference=secrets.token_hex(16)
            first=api.send_sms(self.contact.name,'A requested update',reference)
            second=api.send_sms(self.contact.name,'A requested update',reference)
            self.assertEqual(first['name'],second['name'])
            self.assertEqual(queue.call_count,1)
            self.assertRaises(frappe.ValidationError,api.send_sms,self.contact.name,'Other',reference)
            self.assertRaises(frappe.ValidationError,api.send_sms,self.contact.name,'Other',secrets.token_hex(16),'+639181234567')

    def test_semaphore_response_is_not_claimed_as_handset_delivery(self):
        conf=self.enable_sms()
        provider=Semaphore(conf)
        item=Mock(phone='+639171234567',content='Requested appointment update')
        result=Mock(status_code=200)
        result.json.return_value=[{'message_id':123,'status':'Sent'}]
        with patch('contact_hub.providers.sms.requests.post',return_value=result) as request:
            sent=provider.send(item)
            self.assertEqual(sent.reference,'123')
            self.assertEqual(sent.status,'Sent to network')
            self.assertFalse(request.call_args.kwargs['allow_redirects'])
        result.json.return_value={'error':'Invalid key'}
        with patch('contact_hub.providers.sms.requests.post',return_value=result):
            self.assertRaises(ProviderError,provider.send,item)

    def test_generic_gateway_requires_explicit_acceptance(self):
        conf=self.enable_sms('Generic JSON')
        result=Mock(status_code=200)
        result.json.return_value={'success':True}
        with patch('contact_hub.providers.sms.requests.post',return_value=result):
            self.assertRaises(ProviderError,GenericJSON(conf).send,Mock())

    def test_signatures_reject_changed_body_and_expired_events(self):
        raw=b'{"id":"test-event"}'
        stamp=str(int(time.time()))
        signature=hmac.new(b'secret',stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
        signed_payload(raw,stamp,signature,'secret')
        self.assertRaises(frappe.AuthenticationError,signed_payload,raw+b' ',stamp,signature,'secret')
        self.assertRaises(frappe.AuthenticationError,signed_payload,raw,stamp,signature,'secret',int(stamp)+301)

    def test_visitor_cannot_read_another_session_or_internal_history(self):
        api.add_note(self.contact.name,'Private team note',secrets.token_hex(16))
        frappe.set_user('Guest')
        first=chat.start('Visitor','visitor@example.invalid')
        second=chat.start('Visitor','visitor@example.invalid')
        chat.send(first['token'],'Only session one',secrets.token_hex(16))
        chat.send(second['token'],'Only session two',secrets.token_hex(16))
        one=chat.messages(first['token'])['messages']
        two=chat.messages(second['token'])['messages']
        self.assertEqual([r.content for r in one],['Only session one'])
        self.assertEqual([r.content for r in two],['Only session two'])
        self.assertRaises(frappe.AuthenticationError,chat.messages,'a'*43)

    def test_agent_reply_stays_in_selected_chat(self):
        session=chat.start('Visitor','visitor@example.invalid')
        doc=chat.get_session(session['token'])
        chat.reply(doc.contact,doc.name,'Hello from our team',secrets.token_hex(16))
        self.assertEqual(chat.messages(session['token'])['messages'][0].content,'Hello from our team')
        other=frappe.get_doc(dict(doctype='Contact',first_name='Different contact')).insert(ignore_permissions=True)
        self.assertRaises(frappe.ValidationError,chat.reply,other.name,doc.name,'Bad link',secrets.token_hex(16))

    def test_agent_only_receives_their_own_sip_secret(self):
        first=self.make_agent('agentone@example.com')
        self.make_agent('agenttwo@example.com')
        self.config.update(dict(sip_enabled=1,sip_domain='pbx.example.invalid',sip_wss_url='wss://pbx.example.invalid/ws'))
        self.config.save(ignore_permissions=True)
        frappe.set_user(first.user)
        config=api.sip_config()
        self.assertEqual(config['password'],'private-'+first.user)
        self.assertEqual(config['username'],'agentone')
        other=frappe.get_doc('CH Agent','agenttwo@example.com')
        self.assertFalse(other.has_permission('read'))

    def test_signed_webhook_is_idempotent(self):
        self.enable_sms('Generic JSON')
        self.config.sms_inbound_enabled=1
        self.config.save(ignore_permissions=True)
        data=dict(id='test-event-'+secrets.token_hex(8),kind='sms',**{'from':'+639171234567'},text='Inbound hello')
        raw=json.dumps(data).encode();stamp=str(int(time.time()))
        signature=hmac.new(b'test-signature-key',stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
        frappe.local.request=Request(EnvironBuilder(method='POST',data=raw,headers={
            'Content-Type':'application/json','X-CH-Timestamp':stamp,'X-CH-Signature':signature}).get_environ())
        frappe.local.request_ip='127.0.0.1'
        first=events.receive.__wrapped__()
        second=events.receive.__wrapped__()
        self.assertEqual(first['interaction'],second['interaction'])
        self.assertTrue(second['duplicate'])

    def test_recording_requires_server_confirmation_and_authorization(self):
        item=api.create_interaction(contact=self.contact.name,channel='Call',direction='Outbound',
            status='In progress',agent='Administrator')
        self.config.recording_enabled=1
        self.config.save(ignore_permissions=True)
        with patch('contact_hub.providers.asterisk.recording_action') as action:
            self.assertRaises(frappe.ValidationError,api.record_call,item.name,True)
            self.assertEqual(action.call_count,0)
            item.db_set({'server_verified':1,'pbx_channel':'PJSIP/1001-00000001'})
            self.assertRaises(frappe.ValidationError,api.record_call,item.name,False)
            api.record_call(item.name,True)
            self.assertEqual(action.call_count,1)
            self.assertTrue(frappe.db.get_value('CH Interaction',item.name,'recording_authorized'))

    def test_recording_upload_is_private_and_playback_role_restricted(self):
        self.config.recording_enabled=1;self.config.save(ignore_permissions=True)
        item=api.create_interaction(contact=self.contact.name,channel='Call',direction='Outbound',
            status='Completed',recording_authorized=1)
        audio=b'RIFF'+b'\x00'*4+b'WAVE'+b'\x00'*40
        events.recording_event(dict(interaction=item.name,audio_base64=base64.b64encode(audio).decode()))
        recording=frappe.get_doc('CH Recording',{'interaction':item.name})
        self.assertTrue(recording.recording_file.startswith('/private/files/'))
        agent=self.make_agent('recordagent@example.com')
        frappe.set_user(agent.user)
        self.assertFalse(recording.has_permission('read'))
        self.assertRaises(frappe.PermissionError,api.recording,recording.name)

    def test_audit_is_append_only_and_does_not_store_secrets(self):
        audit('Test audit',contact=self.contact.name,details='Safe details')
        name=frappe.db.get_value('CH Audit',{'action':'Test audit'},'name')
        doc=frappe.get_doc('CH Audit',name)
        doc.details='Changed'
        self.assertRaises(frappe.ValidationError,doc.save,ignore_permissions=True)
        self.assertNotIn('test-api-key',doc.details)

    def test_user_permissions_restrict_other_contact_history(self):
        agent=self.make_agent('restrictedagent@example.com')
        other=frappe.get_doc(dict(doctype='Contact',first_name='Restricted Other')).insert(ignore_permissions=True)
        frappe.get_doc(dict(doctype='User Permission',user=agent.user,allow='Contact',
            for_value=self.contact.name,apply_to_all_doctypes=1)).insert(ignore_permissions=True)
        frappe.set_user(agent.user)
        self.assertEqual(api.thread(self.contact.name)['contact']['name'],self.contact.name)
        self.assertRaises(frappe.PermissionError,api.thread,other.name)

    def test_pbx_events_and_browser_log_share_one_call(self):
        agent=self.make_agent('callagent@example.com')
        self.config.update(dict(sip_enabled=1,sip_domain='pbx.example.invalid',sip_wss_url='wss://pbx.example.invalid/ws'))
        self.config.save(ignore_permissions=True)
        payload=dict(call_id='call-id-'+secrets.token_hex(8),extension=agent.sip_username,
            number='+639171234567',direction='Outbound',state='answered',channel='PJSIP/callagent-0001')
        server=events.call_event(payload)
        frappe.set_user(agent.user)
        browser=api.start_call('+639171234567',secrets.token_hex(16),self.contact.name,
            provider_reference=payload['call_id'])
        self.assertEqual(browser,server.name)
        api.call_state(browser,'Failed')
        self.assertEqual(frappe.db.get_value('CH Interaction',browser,'status'),'In progress')
        frappe.set_user('Administrator')
        payload['state']='ringing'
        events.call_event(payload)
        self.assertEqual(frappe.db.get_value('CH Interaction',browser,'status'),'In progress')

    def test_manager_created_profile_is_editable_by_assigned_agent(self):
        agent=self.make_agent('ownedagent@example.com')
        # Simulate a manager-created profile without supplying the owner field.
        frappe.db.delete('CH Agent',{'name':agent.name})
        profile=frappe.get_doc(dict(doctype='CH Agent',user=agent.user)).insert(ignore_permissions=True)
        self.assertEqual(profile.owner,agent.user)
        frappe.set_user(agent.user)
        self.assertTrue(profile.has_permission('write'))

    def test_configured_email_gets_an_inbox_without_replacing_custom_folders(self):
        from contact_hub.email import ensure_inbox
        self.config.email_address='imapuser@example.com'
        self.config.email_account=None
        self.config.save(ignore_permissions=True)
        account=frappe.get_doc(dict(doctype='Email Account',email_id='imapuser@example.com',use_imap=1))
        ensure_inbox(account)
        self.assertEqual([(row.folder_name,row.append_to) for row in account.imap_folder],[('INBOX','Communication')])
        account.imap_folder[0].folder_name='Custom Folder'
        ensure_inbox(account)
        self.assertEqual([row.folder_name for row in account.imap_folder],['Custom Folder'])
        other=frappe.get_doc(dict(doctype='Email Account',email_id='unrelated@example.com',use_imap=1))
        ensure_inbox(other)
        self.assertFalse(other.imap_folder)
