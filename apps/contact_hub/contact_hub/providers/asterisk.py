import re
import socket
import ssl
import uuid

import frappe
from frappe import _


def packet(values):
    for value in values.values():
        if '\r' in str(value) or '\n' in str(value):
            raise ValueError('AMI values cannot contain newlines')
    return ''.join(f'{key}: {value}\r\n' for key,value in values.items())+'\r\n'


def response(stream, action_id):
    for _ in range(100):
        lines=[]
        while True:
            line=stream.readline(8192)
            if not line:
                raise ConnectionError('AMI connection closed')
            if line in (b'\r\n',b'\n'):
                break
            lines.append(line.decode(errors='replace').strip())
        fields=dict(line.split(': ',1) for line in lines if ': ' in line)
        if fields.get('ActionID')==action_id:
            return fields.get('Response')=='Success'
    raise ConnectionError('AMI response not received')


def recording_action(config, interaction, stop=False):
    if not config.ami_host or not config.ami_username or not config.get_password('ami_password', raise_exception=False):
        frappe.throw(_('Configure a restricted AMI account before recording.'))
    if not config.ami_tls:
        frappe.throw(_('AMI TLS verification is required.'))
    channel=interaction.pbx_channel
    if not re.fullmatch(r'[A-Za-z0-9_./@+-]{1,160}', channel or ''):
        frappe.throw(_('The PBX channel is invalid.'))
    try:
        raw=socket.create_connection((config.ami_host,int(config.ami_port or 5039)),timeout=8)
        with ssl.create_default_context().wrap_socket(raw, server_hostname=config.ami_host) as sock:
            sock.settimeout(8)
            stream=sock.makefile('rb')
            stream.readline(8192)
            login=uuid.uuid4().hex
            sock.sendall(packet(dict(Action='Login',ActionID=login,Username=config.ami_username,
                Secret=config.get_password('ami_password'),Events='off')).encode())
            if not response(stream,login):
                raise ConnectionError('AMI authentication failed')
            action=uuid.uuid4().hex
            fields=dict(Action='StopMixMonitor' if stop else 'MixMonitor',ActionID=action,Channel=channel)
            if not stop:
                fields.update(File=f'contact-hub-{interaction.name}.wav',Options='b')
            sock.sendall(packet(fields).encode())
            if not response(stream,action):
                raise ConnectionError('AMI recording action was rejected')
            sock.sendall(packet(dict(Action='Logoff')).encode())
    except (OSError,ConnectionError,ValueError):
        frappe.throw(_('The PBX could not confirm the recording action. Check AMI access and connectivity.'))
