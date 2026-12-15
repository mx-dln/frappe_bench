import {reactive} from 'vue/dist/vue.esm-bundler.js';
import {UserAgent, Registerer, SessionState, Inviter} from 'sip.js';

export const state = reactive({open:false, connected:false, connecting:false, status:'Offline',
    number:'', incoming:false, active:false, muted:false, seconds:0, error:'', recording:false,
    log:null, contact:null});
const api = (method,args={}) => frappe.call({method:'contact_hub.api.'+method,args}).then(r=>r.message);

class Softphone {
    constructor() {this.ua=null;this.registerer=null;this.session=null;this.timer=null;this.audio=null;}
    async connect() {
        state.open=true;
        if(state.connected || state.connecting) return;
        state.connecting=true;state.error='';
        try {
            if(!window.isSecureContext || !navigator.mediaDevices) throw new Error('Microphone access needs HTTPS or a localhost address.');
            const config=await api('sip_config');
            this.domain=config.domain;
            this.countryCode=config.country_code;
            this.audio ||= Object.assign(document.createElement('audio'),{autoplay:true});
            this.audio.setAttribute('playsinline','');
            const uri=UserAgent.makeURI(`sip:${config.username}@${config.domain}`);
            if(!uri) throw new Error('Your SIP address is invalid.');
            this.ua=new UserAgent({uri,transportOptions:{server:config.wss},
                authorizationUsername:config.auth_username,authorizationPassword:config.password,
                logLevel:'error', logBuiltinEnabled:false,
                sessionDescriptionHandlerFactoryOptions:{constraints:{audio:true,video:false},
                    peerConnectionConfiguration:{iceServers:config.ice_servers||[]}},
                delegate:{onInvite:session=>this.receive(session),
                    onDisconnect:()=>{state.connected=false;state.status='Disconnected';}}});
            await this.ua.start();
            this.registerer=new Registerer(this.ua);
            this.registerer.stateChange.addListener(registration=>{
                state.connected=registration==='Registered';
                state.status=state.connected?'Ready':'Offline';
            });
            await this.registerer.register({requestDelegate:{onReject:()=>{state.error='PBX registration was rejected. Check your extension settings.';}}});
            await api('set_presence',{presence:'Available'});
        } catch(error) {state.error=error.message||'Could not connect to your PBX.';state.status='Offline';}
        finally {state.connecting=false;}
    }
    async disconnect() {
        if(this.session) await this.hangup();
        try {await this.registerer?.unregister();await this.ua?.stop();} catch {}
        this.ua=null;state.connected=false;state.status='Offline';
        await api('set_presence',{presence:'Offline'}).catch(()=>{});
    }
    callId(session) {return session.request?.callId || session.outgoingRequestMessage?.callId || session.id || crypto.randomUUID();}
    async call(number,contact=null) {
        state.open=true;state.error='';
        if(!state.connected){state.error='Connect your agent extension first.';return;}
        if(this.session){state.error='Finish the current call first.';return;}
        number=(number||state.number).replace(/[\s().-]/g,'');
        if(!/^\+?\d{2,15}$/.test(number)){state.error='Enter a valid phone number or extension.';return;}
        if(number.length>6){
            if(number.startsWith('00'))number='+'+number.slice(2);
            else if(number.startsWith('0'))number=this.countryCode+number.slice(1);
            else if(!number.startsWith('+'))number=number.startsWith(this.countryCode.slice(1))?'+'+number:this.countryCode+number;
        }
        const target=UserAgent.makeURI(`sip:${number}@${this.domain}`);
        if(!target){state.error='Invalid call destination.';return;}
        const session=new Inviter(this.ua,target,{sessionDescriptionHandlerOptions:{constraints:{audio:true,video:false}}});
        try {
            const id=await api('start_call',{phone:number,contact,client_reference:crypto.randomUUID(),
                provider_reference:this.callId(session),direction:'Outbound'});
            this.begin(session,number,id,false,contact);
            await session.invite({requestDelegate:{onReject:response=>{this.endStatus=response.message.statusCode===486?'Busy':'Failed';}}});
        } catch(error) {state.error=error.message||'The call could not be placed.';await this.finish('Failed');}
    }
    async receive(session) {
        if(this.session){await session.reject({statusCode:486});return;}
        const number=session.remoteIdentity.uri.user || '';
        try {
            const id=await api('start_call',{phone:number,direction:'Inbound',
                client_reference:crypto.randomUUID(),provider_reference:this.callId(session)});
            this.begin(session,number,id,true,null);
        } catch {await session.reject({statusCode:480});state.error='The incoming call could not be logged.';}
    }
    begin(session,number,id,incoming,contact) {
        this.session=session;this.finished=false;this.endStatus=null;this.answered=false;
        Object.assign(state,{number,log:id,incoming,contact,active:true,seconds:0,muted:false,
            status:incoming?'Incoming call':'Calling',recording:false,open:true});
        session.stateChange.addListener(async status=>{
            if(status===SessionState.Established){
                this.answered=true;state.status='In call';state.incoming=false;
                const stream=new MediaStream();
                session.sessionDescriptionHandler?.peerConnection?.getReceivers().forEach(r=>{if(r.track)stream.addTrack(r.track);});
                this.audio.srcObject=stream;this.audio.play().catch(()=>{state.error='Click Answer or the audio control to enable call audio.';});
                this.timer=setInterval(()=>state.seconds++,1000);
                await api('call_state',{interaction:id,status:'In progress'}).catch(()=>{});
                await api('set_presence',{presence:'Busy'}).catch(()=>{});
            }
            if(status===SessionState.Terminated) await this.finish(this.endStatus || (this.answered?'Completed':incoming?'Missed':'Canceled'));
        });
    }
    async answer() {
        state.error='';
        try {await this.session?.accept({sessionDescriptionHandlerOptions:{constraints:{audio:true,video:false}}});}
        catch(error){state.error='Microphone or call negotiation failed.';await this.hangup();}
    }
    async hangup() {
        const session=this.session;
        if(!session)return;
        if(session.state===SessionState.Established) await session.bye();
        else if(state.incoming){this.endStatus='Missed';await session.reject();}
        else {this.endStatus='Canceled';await session.cancel();}
    }
    mute() {
        state.muted=!state.muted;
        this.session?.sessionDescriptionHandler?.peerConnection?.getSenders().forEach(s=>{if(s.track?.kind==='audio')s.track.enabled=!state.muted;});
    }
    tone(value) {
        if(this.session?.state!==SessionState.Established)return;
        const sender=this.session.sessionDescriptionHandler?.peerConnection?.getSenders().find(s=>s.dtmf);
        sender?.dtmf.insertDTMF(value,150,100);
    }
    async record(authorized=false) {
        try {const result=await api('record_call',{interaction:state.log,authorized:authorized?1:0,stop:state.recording?1:0});state.recording=result.status==='Recording';}
        catch(error){state.error='Recording was not started. Confirm PBX bridge, permissions, and authorization.';}
    }
    async finish(status) {
        if(this.finished)return;this.finished=true;
        clearInterval(this.timer);
        if(state.log)await api('call_state',{interaction:state.log,status}).catch(()=>{state.error='Call ended; history update needs attention.';});
        this.session=null;state.active=false;state.incoming=false;state.recording=false;state.status=status;
        if(this.audio)this.audio.srcObject=null;
        await api('set_presence',{presence:'Available'}).catch(()=>{});
        window.dispatchEvent(new CustomEvent('contact-hub-call-ended'));
    }
}
export const phone=new Softphone();
setInterval(()=>{if(state.connected)api('heartbeat').catch(()=>{});},30000);
