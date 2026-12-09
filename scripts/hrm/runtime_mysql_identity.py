"""Read-only, fail-closed binding of SQL gate migrations to the JDBC target."""
import json
import os
import re
import subprocess

NAME = 'codex-ruoyi-mysql'  # Legacy fixture scripts still address this exact name.
QUERY = 'SELECT @@server_uuid'
UUID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'


def child_container(environ=None):
    """Only standalone historical invocations may use the named development container."""
    env=os.environ if environ is None else environ
    cid=env.get('HRM_GATE_VERIFIED_MYSQL_ID')
    if cid is None and 'HRM_GATE_ACTIVE' not in env:
        return NAME
    if not isinstance(cid,str) or not re.fullmatch(r'[a-f0-9]{64}',cid):
        raise ValueError('missing or invalid verified gate container ID')
    return cid


def read(cmd):
    cp=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,
                      stdin=subprocess.DEVNULL,timeout=8,check=True)
    return cp.stdout.strip()


def verify(container_id, port, *, invoke=read, environ=None):
    environ=os.environ if environ is None else environ
    if not isinstance(container_id,str) or not re.fullmatch(r'[a-f0-9]{64}',container_id):
        raise ValueError('explicit full disposable container ID required')
    if type(port) is not int or not 1<=port<=65535:
        raise ValueError('invalid MySQL port')
    # No remote daemons. Reject remote environment overrides even when an
    # also-configured Docker context might take precedence.
    host=environ.get('DOCKER_HOST','')
    if host and not host.startswith('unix:///'):
        raise ValueError('local Docker socket required')
    context=invoke(['docker','context','show'])
    if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]*',context):
        raise ValueError('unexpected Docker context')
    endpoint=invoke(['docker','context','inspect',context,'--format','{{.Endpoints.docker.Host}}'])
    if not endpoint.startswith('unix:///'):
        raise ValueError('local Docker context required')
    # Ask for exactly these fields: never read container env, secrets or mounts.
    fmt='{{.Id}}|{{.Name}}|{{.State.Running}}|{{json (index .NetworkSettings.Ports "3306/tcp")}}'
    parts=invoke(['docker','inspect','--type','container','--format',fmt,NAME]).split('|',3)
    if len(parts)!=4 or parts[:3]!=[container_id,'/'+NAME,'true']:
        raise ValueError('container ownership mismatch')
    mapping=json.loads(parts[3])
    if mapping!=[{'HostIp':'127.0.0.1','HostPort':str(port)}]:
        raise ValueError('require dedicated exact IPv4 loopback MySQL publication')
    # Same full id over the Docker socket; independently read identity via JDBC's
    # exact host+port, without reading client defaults or disclosing a password.
    # No DB selection, table reads, SQL writes or auth retries.
    inner=invoke(['docker','exec',container_id,'mysql','--no-defaults','--user=root',
                  '--skip-password','--batch','--skip-column-names','-e',QUERY]).lower()
    outer=invoke(['mysql','--no-defaults','--protocol=TCP','--host=127.0.0.1',
                  '--port='+str(port),'--connect-timeout=3','--user=root','--skip-password',
                  '--batch','--skip-column-names','-e',QUERY]).lower()
    if not re.fullmatch(UUID,inner) or inner!=outer:
        raise ValueError('SQL endpoints do not prove the same MySQL server UUID')
    return container_id
