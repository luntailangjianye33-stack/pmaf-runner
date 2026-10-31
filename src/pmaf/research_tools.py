"""Bounded public acquisition and network-isolated Python execution.

The fixed container receives code and approved input bytes on stdin only. No host
mount, environment credential, Docker socket or network is exposed to model code.
"""
import json
import subprocess
import threading
import uuid
import socket
from .accounts import json_bytes
from .configuration import read_json, utc_time
from .public_research import fetch_public

IMAGE = 'python@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159'
BOOTSTRAP = '''import json,sys
p=json.load(sys.stdin)
inputs=p["inputs"]
exec(compile(p["code"],"<pmaf-calculation>","exec"),{"inputs":inputs,"__name__":"__main__"})
'''


def isolated_python(code, inputs, *, timeout=20, docker=('sudo','-n','docker')):
    if not isinstance(code,str) or not 0 < len(code.encode()) <= 16000:
        raise ValueError('Calculation code exceeds limit')
    payload=json_bytes({'code':code,'inputs':inputs})
    if len(payload)>256000 or not 0<timeout<=30:
        raise ValueError('Calculation inputs or deadline exceed limit')
    name='pmaf-calc-'+uuid.uuid4().hex
    command=[*docker,'run','--rm','-i','--name',name,'--pull','never',
        '--network','none','--read-only','--cap-drop','ALL',
        '--security-opt','no-new-privileges','--user','65534:65534',
        '--pids-limit','32','--memory','256m','--memory-swap','256m',
        '--cpus','0.5','--ulimit','nofile=64:64','--log-driver','none',
        '--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=16777216',
        IMAGE,'python','-I','-c',BOOTSTRAP]
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
    output=bytearray(); overflow=threading.Event()
    def read():
        while True:
            block=process.stdout.read(4096)
            if not block: break
            if len(output)+len(block)>64000:
                overflow.set(); process.kill(); break
            output.extend(block)
    reader=threading.Thread(target=read,daemon=True); reader.start()
    write_failed=threading.Event()
    def write():
        try:
            process.stdin.write(payload);process.stdin.close()
        except (OSError,ValueError): write_failed.set()
    writer=threading.Thread(target=write,daemon=True);writer.start()
    try:
        process.wait(timeout=timeout)
        writer.join(timeout=2)
        reader.join(timeout=2)
        if writer.is_alive() or write_failed.is_set(): raise RuntimeError('Calculation input delivery failed')
        if overflow.is_set(): raise ValueError('Calculation output exceeds limit')
        if reader.is_alive(): raise RuntimeError('Calculation output did not close')
        # Output and failure status remain reviewable evidence, not a fabricated value.
        return json_bytes({'exit_code':process.returncode,
            'stdout':output.decode('utf-8',errors='replace'),'image':IMAGE})
    finally:
        if process.poll() is None: process.kill()
        process.wait(timeout=5)
        subprocess.run([*docker,'rm','-f',name],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,timeout=10,check=False)


class ResearchTools:
    def __init__(self,audit,*,calculator=isolated_python,fetch=fetch_public):
        self.audit,self.calculator,self.fetch=audit,calculator,fetch

    def __call__(self,kind,request):
        remaining=(self.audit.closing-utc_time(self.audit._time())).total_seconds()
        if kind in ('fetch','download'):
            return self.fetch(request['url'],timeout=min(30,remaining),max_bytes=1024*1024)
        if kind=='calculation':
            if request['environment']!='python-stdlib':
                raise ValueError('Supported environment is python-stdlib')
            inputs={}; urls=[]
            for event in request['inputs']:
                path,receipt,raw=self.audit._event(event)
                if read_json(path/'review.json')['classification']!='allowed':
                    raise ValueError('Calculation input was not approved')
                inputs[event]=raw.decode('utf-8')
                urls.extend(receipt['source_urls'])
            result=self.calculator(request['code'],inputs,timeout=min(20,remaining))
            return result,'application/json',list(dict.fromkeys(urls))
        if kind=='extraction':
            # Only approved UTF-8 input is supported here. Binary parsing requires
            # a separate quarantined converter and full derived-content review.
            path,receipt,raw=self.audit._event(request['source_event_id'])
            if read_json(path/'review.json')['classification']!='allowed':
                raise ValueError('Extraction input was not approved')
            if request['extractor']!='utf8': raise ValueError('Unsupported extractor')
            raw.decode('utf-8')
            return raw,'text/plain; charset=utf-8',receipt['source_urls']
        raise ValueError('Unsupported research tool')


def socket_calculator(code,inputs,*,timeout=20):
    """Use the fixed sandbox service; the forecasting user has no Docker access."""
    payload=json_bytes(dict(code=code,inputs=inputs,timeout=timeout))
    if len(payload)>256000: raise ValueError('Calculation input exceeds limit')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(min(35,timeout+12));client.connect('/run/pmaf-calc.sock')
        client.sendall(payload);client.shutdown(socket.SHUT_WR)
        chunks=[];size=0
        while True:
            block=client.recv(65536)
            if not block: break
            chunks.append(block);size+=len(block)
            if size>512000: raise ValueError('Sandbox response exceeds limit')
    raw=b''.join(chunks);result=json.loads(raw)
    if result.get('sandbox_error'): raise RuntimeError('Sandbox execution failed')
    if result.get('image')!=IMAGE or type(result.get('exit_code')) is not int:
        raise ValueError('Invalid sandbox receipt')
    return raw


def sandbox_main():
    import sys
    try:
        raw=sys.stdin.buffer.read(256001)
        if len(raw)>256000: raise ValueError('Oversized input')
        request=json.loads(raw)
        if set(request)!={'code','inputs','timeout'}: raise ValueError('Invalid sandbox request')
        result=isolated_python(request['code'],request['inputs'],timeout=request['timeout'],docker=('docker',))
        sys.stdout.buffer.write(result)
    except Exception as exc:
        sys.stdout.buffer.write(json_bytes({'sandbox_error':type(exc).__name__}))


if __name__=='__main__': sandbox_main()
