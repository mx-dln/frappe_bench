#!/usr/bin/env python3
"""Forward explicit Asterisk UserEvents to Contact Hub with signed, durable delivery."""
import base64
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import socket
import ssl
import time
import threading
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler
import uuid

log=logging.getLogger('contact-hub-bridge')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        return None


def required(name):
    value=os.environ.get(name)
    if not value:
        raise ValueError(f'{name} is required')
    if '\r' in value or '\n' in value:
        raise ValueError(f'{name} contains invalid characters')
    return value


def normalize(event):
    if event.get('Event')!='UserEvent':
        return None
    if event.get('UserEvent')=='ContactHubCall':
        status=event.get('State','').lower()
        status={'answer':'answered','answered':'answered','no answer':'missed',
            'answered_end':'completed','cancel':'canceled','congestion':'failed'}.get(status,status)
        return dict(id=str(uuid.uuid4()),kind='call',call_id=event.get('CallID'),
            extension=event.get('Extension'),number=event.get('Number'),
            direction=event.get('Direction','Outbound'),state=status,
            channel=event.get('Channel'),timestamp=event.get('Timestamp') or None)
    if event.get('UserEvent')=='ContactHubRecording':
        root=Path(required('CH_RECORDINGS_DIR')).resolve()
        path=Path(event.get('File','')).resolve()
        if root not in path.parents or path.suffix.lower()!='.wav' or path.stat().st_size>20*1024*1024:
            raise ValueError('Recording path or size is invalid')
        return dict(id=str(uuid.uuid4()),kind='recording',interaction=event.get('Interaction'),
            audio_base64=base64.b64encode(path.read_bytes()).decode())
    return None


class Outbox:
    def __init__(self):
        self.path=Path(required('CH_SPOOL_DIR'))
        self.path.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.url=required('CH_SITE_URL').rstrip('/')+'/api/method/contact_hub.events.receive'
        if not self.url.startswith('https://'):
            raise ValueError('CH_SITE_URL must use HTTPS with a valid certificate')
        self.secret=required('CH_WEBHOOK_SECRET')
        self.http=build_opener(NoRedirect())

    def add(self,event):
        name=hashlib.sha256(event['id'].encode()).hexdigest()
        temp=self.path/(name+'.tmp')
        temp.write_text(json.dumps(event,separators=(',',':')))
        temp.chmod(0o600)
        temp.replace(self.path/(name+'.json'))

    def flush(self):
        for path in sorted(self.path.glob('*.json'),key=lambda p:p.stat().st_mtime_ns)[:100]:
            body=path.read_bytes()
            timestamp=str(int(time.time()))
            signature=hmac.new(self.secret.encode(),timestamp.encode()+b'.'+body,hashlib.sha256).hexdigest()
            request=Request(self.url,data=body,method='POST',headers={'Content-Type':'application/json',
                'X-CH-Timestamp':timestamp,'X-CH-Signature':signature})
            try:
                with self.http.open(request,timeout=20) as response:
                    result=json.loads(response.read())
                    if result.get('exc') or 'message' not in result:
                        raise ValueError('Event was not acknowledged')
                path.unlink()
            except (HTTPError,URLError,ValueError,OSError):
                log.warning('Provider event remains queued; verify endpoint, signing key, and connectivity.')
                break


def read_event(stream):
    values={}
    while True:
        line=stream.readline(65536)
        if not line:
            raise ConnectionError('AMI connection closed')
        if line in (b'\n',b'\r\n'):
            return values
        if b': ' in line:
            key,value=line.decode(errors='replace').strip().split(': ',1)
            values[key]=value


def run():
    outbox=Outbox()
    def deliver():
        while True:
            outbox.flush()
            time.sleep(5)
    threading.Thread(target=deliver,daemon=True).start()
    while True:
        try:
            host=required('AMI_HOST')
            raw=socket.create_connection((host,int(os.environ.get('AMI_PORT','5039'))),timeout=10)
            context=ssl.create_default_context(cafile=os.environ.get('AMI_CA_FILE') or None)
            with context.wrap_socket(raw,server_hostname=host) as sock:
                sock.settimeout(15)
                stream=sock.makefile('rb');stream.readline(8192)
                credentials=f"Action: Login\r\nUsername: {required('AMI_USERNAME')}\r\nSecret: {required('AMI_PASSWORD')}\r\nEvents: user\r\n\r\n"
                sock.sendall(credentials.encode())
                login=read_event(stream)
                if login.get('Response')!='Success':
                    raise ConnectionError('AMI login rejected')
                sock.settimeout(None)
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE,1)
                while True:
                    event=read_event(stream)
                    payload=normalize(event)
                    if payload:
                        outbox.add(payload)
        except (OSError,ValueError,ConnectionError):
            log.warning('AMI bridge disconnected; reconnecting in 5 seconds.')
            time.sleep(5)


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    run()
