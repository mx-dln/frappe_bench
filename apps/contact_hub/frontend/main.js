import {createApp, reactive, ref, computed, onMounted, onBeforeUnmount, nextTick} from 'vue/dist/vue.esm-bundler.js';
import {state as phoneState,phone} from './phone';

const call=(method,args={})=>frappe.call({method:method.includes('.')?method:'contact_hub.api.'+method,args}).then(r=>r.message);
const time=value=>value?frappe.datetime.str_to_user(value):'';
const initial=value=>(value||'?').split(/\s+/).map(v=>v[0]).slice(0,2).join('').toUpperCase();
const icons={Call:'↗',SMS:'▤',Email:'✉',Chat:'◌',Note:'≡'};
const Dock={setup(){
    const config=ref({});call('bootstrap').then(r=>config.value=r).catch(()=>{});
    function digit(value){if(phoneState.active)phone.tone(value);else phoneState.number+=value;}
    function record(){if(phoneState.recording)return phone.record();frappe.confirm(__('I confirm that this call has the required recording authorization and notice.'),()=>phone.record(true));}
    return {s:phoneState,phone,digit,record,config,keys:['1','2','3','4','5','6','7','8','9','*','0','#'],
        clock:computed(()=>`${Math.floor(phoneState.seconds/60)}:${String(phoneState.seconds%60).padStart(2,'0')}`)};
},template:`<aside v-if="s.open" class="ch-dock"><div class="ch-dock-head"><b>Agent phone</b><button class="ch-icon" @click="s.open=false" v-if="!s.active" aria-label="Close dialer">×</button></div>
<div class="ch-phone-status"><span class="ch-dot" :class="{ready:s.connected}"></span>{{s.status}}<span v-if="s.active"> · {{clock}}</span></div>
<div v-if="s.error" class="ch-alert">{{s.error}}</div><input class="ch-number" aria-label="Phone number or extension" v-model="s.number" :readonly="s.active" placeholder="+63 phone or extension" @keyup.enter="phone.call(s.number)">
<div class="ch-keypad"><button v-for="key in keys" :key="key" @click="digit(key)">{{key}}</button></div>
<div class="ch-phone-actions"><template v-if="s.incoming"><button class="ch-btn primary" @click="phone.answer()">Answer</button><button class="ch-btn danger" @click="phone.hangup()">Decline</button></template>
<template v-else-if="s.active"><button class="ch-btn" @click="phone.mute()">{{s.muted?'Unmute':'Mute'}}</button><button class="ch-btn danger" @click="phone.hangup()">End call</button></template>
<button v-else-if="!s.connected" class="ch-btn primary" :disabled="s.connecting||!config.sip" @click="phone.connect()">{{s.connecting?'Connecting…':'Connect extension'}}</button>
<button v-else class="ch-btn primary" @click="phone.call(s.number)">Call</button></div>
<button v-if="s.active&&config.can_record&&config.recording" class="ch-btn ch-wide" @click="record">{{s.recording?'Stop recording':'Record with authorization'}}</button>
<button v-if="s.connected&&!s.active" class="ch-link" @click="phone.disconnect()">Disconnect</button>
<p v-if="!config.sip" class="ch-muted">Configure your PBX connection and agent profile to call.</p></aside>`};

const Inbox={props:['full','initialContact'],setup(props){
    const selected=ref(props.initialContact||null), people=ref([]), search=ref(''), config=ref({}), data=ref(null), loading=ref(false),
        channel=ref('SMS'),filter=ref('All'),body=ref(''),subject=ref(''),sending=ref(false),phoneNumber=ref(''),error=ref(''), activity=ref(null),chatSession=ref('');
    let timer,searchTimer,poll;let subscribed=null;let currentRequest=0;
    const filtered=computed(()=>data.value?.messages.filter(m=>filter.value==='All'||m.channel===filter.value)||[]);
    const chatSessions=computed(()=>[...new Set((data.value?.messages||[]).filter(m=>m.channel==='Chat'&&m.chat_session).map(m=>m.chat_session))]);
    const canSend=computed(()=>!!body.value.trim()&&!sending.value&&(
        channel.value==='Note'||channel.value==='SMS'&&config.value.sms||channel.value==='Email'&&config.value.email&&!!data.value?.contact.email_id&&!!subject.value.trim()||channel.value==='Chat'&&!!chatSession.value));
    const connectionMessage=computed(()=>channel.value==='SMS'&&!config.value.sms?'Connect an SMS provider in Settings to send messages.':
        channel.value==='Email'&&!config.value.email?'Connect the Gmail Email Account to send and receive email.':
        channel.value==='Chat'&&!chatSession.value?'A visitor needs to start a chat before you can reply.':'');
    async function list(){people.value=await call('contacts',{query:search.value});}
    async function refresh(){
        if(!selected.value)return;
        const contact=selected.value,request=++currentRequest;
        try{const result=await call('thread',{contact});if(request!==currentRequest||selected.value!==contact)return;data.value=result;
            phoneNumber.value=result.contact.phones.find(p=>p.primary)?.phone||result.contact.phones[0]?.phone||'';
            if(!chatSession.value||!chatSessions.value.includes(chatSession.value))chatSession.value=chatSessions.value.at(-1)||'';
            await nextTick();const el=document.querySelector('.ch-thread[data-contact="'+CSS.escape(contact)+'"]');if(el)el.scrollTop=el.scrollHeight;
        }catch(e){error.value='This conversation could not be loaded.';}
    }
    async function select(name){
        if(!name||name===selected.value&&data.value)return;
        if(subscribed)frappe.realtime.doc_unsubscribe('Contact',subscribed);
        selected.value=name;data.value=null;body.value='';subject.value='';chatSession.value='';error.value='';loading.value=true;
        frappe.realtime.doc_subscribe('Contact',name);subscribed=name;
        await refresh();loading.value=false;
    }
    async function send(){
        if(!canSend.value)return;sending.value=true;error.value='';
        try{
            const args={contact:selected.value,content:body.value,client_reference:crypto.randomUUID()};
            if(channel.value==='Email')await call('send_email',{contact:selected.value,subject:subject.value,content:body.value});
            if(channel.value==='SMS')await call('send_sms',{...args,phone:phoneNumber.value});
            if(channel.value==='Note')await call('add_note',args);
            if(channel.value==='Chat')await call('contact_hub.chat.reply',{...args,session:chatSession.value});
            body.value='';subject.value='';await refresh();
        }catch(e){error.value='The message was not confirmed. Review the displayed error before trying again.';}
        finally{sending.value=false;}
    }
    function onUpdate(event){if(event.contact===selected.value)refresh();}
    function onInboxUpdate(){if(props.full)list();}
    function chooseChannel(value){channel.value=value;error.value='';}
    function searchChanged(){clearTimeout(searchTimer);searchTimer=setTimeout(list,250);}
    function settings(){frappe.set_route('Form','CH Settings');}
    function agent(){frappe.set_route('Form','CH Agent',frappe.session.user);}
    async function profile(){
        const exists=await frappe.db.exists('CH Agent',frappe.session.user);
        if(exists)agent();else frappe.new_doc('CH Agent',{user:frappe.session.user});
    }
    async function play(recording){const result=await call('recording',{name:recording.name});
        const dialog=new frappe.ui.Dialog({title:__('Call recording'),fields:[{fieldname:'audio',fieldtype:'HTML'}]});
        const audio=document.createElement('audio');audio.controls=true;audio.src=result.url;audio.style.width='100%';
        dialog.fields_dict.audio.$wrapper.append(audio);dialog.show();}
    async function showActivity(){activity.value=await call('agent_activity');}
    onMounted(async()=>{
        try{config.value=await call('bootstrap');if(props.full)await list();
            if(selected.value){const first=selected.value;selected.value=null;await select(first);}
        }catch(e){error.value='A communications role is required to open this inbox.';}
        frappe.realtime.on('contact_hub_update',onUpdate);
        frappe.realtime.on('contact_hub_inbox_update',onInboxUpdate);
        window.addEventListener('contact-hub-call-ended',refresh);
        poll=setInterval(()=>{if(!document.hidden&&selected.value)refresh();},15000);
    });
    onBeforeUnmount(()=>{clearTimeout(searchTimer);clearInterval(poll);frappe.realtime.off('contact_hub_update',onUpdate);
        frappe.realtime.off('contact_hub_inbox_update',onInboxUpdate);
        window.removeEventListener('contact-hub-call-ended',refresh);if(subscribed)frappe.realtime.doc_unsubscribe('Contact',subscribed);});
    return {selected,people,search,config,data,loading,channel,filter,body,subject,sending,phoneNumber,error,activity,chatSession,chatSessions,
        filtered,canSend,connectionMessage,list,refresh,select,send,chooseChannel,searchChanged,settings,profile,play,showActivity,
        initial,time,icons,phone,frappe,ps:phoneState,channels:['SMS','Email','Chat','Note'],filters:['All','Call','SMS','Email','Chat','Note'],
        openContact:()=>frappe.set_route('Form','Contact',selected.value),newContact:()=>frappe.new_doc('Contact'),
        openPhone:()=>phoneState.open=true,openChat:()=>window.open('/contact-chat','_blank')};
},template:`<div class="ch-shell" :class="{embedded:!full}">
<aside v-if="full" class="ch-people"><div class="ch-sidebar-title"><div><span class="ch-eyebrow">CONTACT HUB</span><h3>Inbox</h3></div><button class="ch-icon" @click="newContact" aria-label="Add contact">+</button></div>
<div class="ch-search"><input v-model="search" @input="searchChanged" placeholder="Search contacts…" aria-label="Search contacts"></div>
<div class="ch-person-list"><button class="ch-person" :class="{selected:selected===person.name}" v-for="person in people" :key="person.name" @click="select(person.name)"><span class="ch-avatar">{{initial(person.full_name||person.name)}}</span><span class="ch-person-copy"><b>{{person.full_name||person.name}}</b><small>{{person.email_id||person.mobile_no||person.phone||'Contact'}}</small></span><span class="ch-chevron">›</span></button>
<div v-if="!people.length" class="ch-empty small"><b>No contacts yet</b><p>Add a contact to start a conversation.</p><button class="ch-btn" @click="newContact">Add contact</button></div></div>
<div class="ch-sidebar-footer"><button class="ch-btn" @click="profile">My extension</button><button class="ch-icon" v-if="config.manager" @click="settings" aria-label="Communication settings">⚙</button></div></aside>
<main class="ch-main"><header class="ch-toolbar"><div class="ch-person-heading" v-if="data"><span class="ch-avatar large">{{initial(data.contact.full_name)}}</span><div><h3>{{data.contact.full_name}}</h3><button class="ch-link" @click="openContact">{{data.contact.email_id||'View contact details'}} ↗</button></div></div><div v-else><span class="ch-eyebrow">ONE CONTACT. EVERY CONVERSATION.</span><h3>Stay connected</h3></div>
<div class="ch-header-actions"><button class="ch-btn" @click="openPhone">Dial pad</button><button class="ch-btn primary" :disabled="!data||!phoneNumber||!config.sip" @click="phone.call(phoneNumber,selected)">↗ Call</button></div></header>
<div class="ch-filters"><button v-for="item in filters" :key="item" :class="{active:filter===item}" @click="filter=item">{{item==='All'?'All activity':item}}</button><button class="ch-icon ch-refresh" @click="refresh" :disabled="!selected" aria-label="Refresh conversation">↻</button></div>
<div class="ch-alert" v-if="error">{{error}}</div>
<div v-if="!selected" class="ch-empty"><span class="ch-empty-icon">✉</span><h3>Every conversation, in one place</h3><p>Choose a contact to see calls, SMS, email, chat, and notes.</p><button class="ch-btn" @click="openPhone">Open agent phone</button></div>
<div v-else-if="loading" class="ch-empty">Loading conversation…</div>
<div v-else class="ch-thread" :data-contact="selected"><div class="ch-thread-intro">Contact conversation history</div>
<div v-if="!filtered.length" class="ch-empty small"><h4>A fresh conversation</h4><p>Messages and calls will appear here automatically.</p></div>
<article v-for="msg in filtered" :key="msg.name" class="ch-message" :class="[msg.direction.toLowerCase(),msg.channel.toLowerCase()]"><div class="ch-event-icon">{{icons[msg.channel]}}</div><div class="ch-message-body"><div class="ch-message-meta"><b>{{msg.channel==='Call'?(msg.direction+' call'):msg.channel==='Note'?'Internal note':msg.direction==='Inbound'?'Contact':msg.agent||'Agent'}}</b><span>{{msg.channel}} · {{time(msg.creation)}}</span></div><div class="ch-bubble"><b v-if="msg.subject" class="ch-subject">{{msg.subject}}</b><p v-if="msg.content">{{msg.content}}</p><p v-else-if="msg.channel==='Call'">{{msg.phone}}<span v-if="msg.duration"> · {{Math.floor(msg.duration/60)}}m {{msg.duration%60}}s</span></p><small class="ch-message-state">{{msg.status}}<span v-if="msg.channel==='Call'&&!msg.server_verified"> · Agent reported</span></small><p v-if="msg.error_detail" class="ch-error-detail">{{msg.error_detail}}</p><button v-for="recording in msg.recordings||[]" class="ch-link" @click="play(recording)">Play authorized recording</button></div></div></article></div>
<section v-if="data" class="ch-composer"><div class="ch-compose-tabs"><button v-for="item in channels" :class="{active:channel===item}" @click="chooseChannel(item)">{{icons[item]}} {{item==='Note'?'Note':item}}</button></div>
<div v-if="connectionMessage" class="ch-connection-note">{{connectionMessage}} <button class="ch-link" v-if="config.manager" @click="settings">Open settings ↗</button></div>
<div class="ch-recipient" v-if="channel==='SMS'"><span>To</span><select v-model="phoneNumber" aria-label="Contact phone"><option v-for="number in data.contact.phones" :value="number.phone">{{number.phone}}</option></select><small v-if="config.sms&&!config.sms_inbound">Outbound SMS · replies not connected</small></div>
<div class="ch-recipient" v-if="channel==='Email'"><span>To</span><b>{{data.contact.email_id||'No email address on this contact'}}</b></div>
<div class="ch-recipient" v-if="channel==='Chat'&&chatSessions.length"><span>Chat session</span><select v-model="chatSession"><option v-for="session in chatSessions" :value="session">{{session}}</option></select></div>
<input v-if="channel==='Email'" class="ch-subject-input" v-model="subject" placeholder="Subject" aria-label="Email subject" maxlength="200">
<textarea v-model="body" :placeholder="channel==='Note'?'Add a note for your team…':'Write a message…'" :maxlength="channel==='Email'?20000:5000" @keydown.ctrl.enter.prevent="send" aria-label="Message body"></textarea>
<div class="ch-compose-footer"><span>{{channel==='Note'?'Visible to your team':channel==='Email'?'Sent through your connected mailbox':'Ctrl + Enter to send'}} · {{body.length}} characters</span><button class="ch-btn primary" :disabled="!canSend" @click="send">{{sending?'Sending…':channel==='Note'?'Save note':'Send '+channel}} <span>↗</span></button></div></section></main>
<aside v-if="full" class="ch-context"><span class="ch-eyebrow">YOUR WORKSPACE</span><h4>Agent desk</h4><div class="ch-agent-card"><span class="ch-avatar">{{initial(config.user)}}</span><div><b>{{config.agent?.sip_username?'Extension '+config.agent.sip_username:'No extension yet'}}</b><small><span class="ch-dot" :class="{ready:ps.connected}"></span>{{ps.connected?'Phone connected':'Phone offline'}}</small></div></div><button class="ch-btn ch-wide" @click="profile">Configure my extension</button>
<div class="ch-section-title">CHANNELS</div><div class="ch-channel-row"><span>Browser calls</span><span class="ch-badge" :class="{ok:config.sip}">{{config.sip?'Configured':'Setup needed'}}</span></div><div class="ch-channel-row"><span>SMS</span><span class="ch-badge" :class="{ok:config.sms}">{{config.sms?config.sms_provider:'Setup needed'}}</span></div><div class="ch-channel-row"><span>Gmail</span><span class="ch-badge" :class="{ok:config.email}">{{config.email?'Connected':'Setup needed'}}</span></div><div class="ch-channel-row"><span>Visitor chat</span><span class="ch-badge" :class="{ok:config.chat}">{{config.chat?'Enabled':'Disabled'}}</span></div>
<p class="ch-muted">Your contacts, messages, and call history stay in Frappe.</p><button v-if="config.manager" class="ch-link" @click="settings">Provider settings ↗</button><button v-if="config.chat" class="ch-link" @click="openChat">Open visitor chat ↗</button>
<template v-if="config.manager"><div class="ch-section-title">TEAM ACTIVITY</div><button class="ch-btn ch-wide" @click="showActivity">View today's activity</button><div v-if="activity" class="ch-activity"><div v-for="agent in activity.agents" :key="agent.user"><b>{{agent.user}}</b><span>{{agent.presence}}</span><small v-for="row in activity.activity.filter(r=>r.agent===agent.user)">{{row.channel}}: {{row.total}}<span v-if="row.seconds"> · {{row.seconds}}s</span></small></div></div><button class="ch-link" @click="frappe.set_route('List','CH Audit')">View audit trail ↗</button></template></aside></div>`};

window.ContactHub={mount(element,options={}){
    const app=createApp(Inbox,{full:!!options.full,initialContact:options.contact});
    const instance=app.mount(element);
    return {select:name=>instance.select(name),destroy:()=>app.unmount()};
}};
// A single softphone survives Desk navigation and can receive calls while a contact changes.
function mountPhone(){
    if(document.getElementById('contact-hub-phone')||!frappe.session?.user||frappe.session.user==='Guest')return;
    const roles=['System Manager','Communications Agent','Communications Manager'];
    if(!frappe.user_roles?.some(role=>roles.includes(role)))return;
    const element=document.createElement('div');element.id='contact-hub-phone';document.body.append(element);
    createApp(Dock).mount(element);
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>setTimeout(mountPhone,1000));else setTimeout(mountPhone,1000);
