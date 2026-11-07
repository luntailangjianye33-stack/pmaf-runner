"""Bounded public acquisition and network-isolated Python execution.

The fixed container receives code and approved input bytes on stdin only. No host
mount, environment credential, Docker socket or network is exposed to model code.
"""
import json
import base64
import re
import subprocess
import threading
import uuid
import socket
from pathlib import Path
from .accounts import json_bytes, digest
from .workspace_files import MAX_WIRE_BYTES, validated_files
from .configuration import read_json, utc_time
from .public_research import fetch_public
from .document_reader import MAX_DOCUMENT, MAX_DOCUMENT_WIRE, ROUTER, document_kind, selector_kind

IMAGE = 'python@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159'
BOOTSTRAP = (Path(__file__).with_name('workspace_files.py').read_text(encoding='utf-8') + '\n' +
             Path(__file__).with_name('calculation_supervisor.py').read_text(encoding='utf-8'))


def isolated_python(code, inputs, *, workspace=None, timeout=20, docker=('sudo','-n','docker')):
    if not isinstance(code,str) or not 0 < len(code.encode()) <= 16000:
        raise ValueError('Calculation code exceeds limit')
    payload=json_bytes({'code':code,'inputs':inputs})
    if len(payload)>256000:
        raise ValueError('Calculation inputs exceed limit')
    if workspace is not None:
        validated_files(workspace)
        payload=json_bytes({'code':code,'inputs':inputs,'workspace':workspace})
    if len(payload)>MAX_WIRE_BYTES or not 0<timeout<=30:
        raise ValueError('Calculation inputs or deadline exceed limit')
    return _run_container(payload,IMAGE,['python','-I','-c',BOOTSTRAP],timeout,docker,MAX_WIRE_BYTES)


def isolated_document(raw, selector, *, timeout=20, docker=('sudo','-n','docker')):
    if len(raw)>MAX_DOCUMENT or not selector_kind(selector) or document_kind(raw)!=selector_kind(selector):
        raise ValueError('Invalid document request')
    image = Path('/etc/pmaf/document-image-id').read_text().strip()
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', image):
        raise ValueError('Document reader image must be pinned by ID')
    payload=json_bytes({'original':base64.b64encode(raw).decode('ascii'),'selector':selector})
    return _run_container(payload,image,['python','-I','/opt/pmaf-document-reader.py'],timeout,docker,80000)


def _run_container(payload,image,command_args,timeout,docker,output_limit):
    name='pmaf-calc-'+uuid.uuid4().hex
    command=[*docker,'run','--rm','-i','--name',name,'--pull','never',
        '--network','none','--read-only','--cap-drop','ALL',
        '--security-opt','no-new-privileges','--user','65534:65534',
        '--pids-limit','32','--memory','256m','--memory-swap','256m',
        '--cpus','0.5','--ulimit','nofile=64:64','--log-driver','none',
        '--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=16777216',
        image,*command_args]
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
    output=bytearray(); overflow=threading.Event()
    def read():
        while True:
            block=process.stdout.read(4096)
            if not block: break
            if len(output)+len(block)>output_limit:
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
        if process.returncode:
            raise RuntimeError('Sandbox supervisor failed')
        receipt=json.loads(output)
        return json_bytes(dict(receipt,image=image))
    finally:
        if process.poll() is None: process.kill()
        process.wait(timeout=5)
        subprocess.run([*docker,'rm','-f',name],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,timeout=10,check=False)


class ResearchTools:
    def __init__(self,audit,*,calculator=isolated_python,fetch=fetch_public,document_converter=None,document_image=None):
        self.audit,self.calculator,self.fetch=audit,calculator,fetch
        self.document_image = document_image
        self.document_converter = document_converter or socket_document
        self.workspace = None
        self.pending_files = None

    def approve_workspace(self, event):
        if self.pending_files is not None:
            self.workspace.commit(event, self.pending_files)
            self.pending_files = None

    def __call__(self,kind,request):
        remaining=(self.audit.closing-utc_time(self.audit._time())).total_seconds()
        if kind in ('fetch','download'):
            return self.fetch(request['url'],timeout=min(30,remaining),max_bytes=MAX_DOCUMENT if kind=='download' and self.workspace is not None else 1024*1024)
        if kind=='calculation':
            environment=request['environment']
            if environment not in ('python-stdlib','posix-shell'):
                raise ValueError('Unsupported calculation environment')
            inputs={}; urls=[]
            for event in request['inputs']:
                path,receipt,raw=self.audit._event(event)
                if read_json(path/'review.json')['classification']!='allowed':
                    raise ValueError('Calculation input was not approved')
                inputs[event]=raw.decode('utf-8')
                urls.extend(receipt['source_urls'])
            code=request['code']
            if environment=='posix-shell':
                # Run only inside the existing network-isolated worker. The shell inherits
                # the container output streams and its exit status becomes the receipt status.
                cwd = None if self.workspace is not None else '/tmp'
                code=('import json, subprocess, sys\n'
                      f'sys.exit(subprocess.run(["/bin/sh","-c",{code!r}],'
                      f'input=json.dumps(inputs).encode(),cwd={cwd!r}).returncode)')
            options = {}
            self.pending_files = None
            if self.workspace is not None:
                options['workspace'] = self.workspace.files()
            result=self.calculator(code,inputs,timeout=min(20,remaining), **options)
            if self.workspace is not None:
                receipt=json.loads(result)
                files=receipt.pop('workspace')
                validated_files(files)
                self.pending_files=files
                receipt['workspace_sha256']=digest(json_bytes(files))
                result=json_bytes(receipt)
            return result,'application/json',list(dict.fromkeys(urls))
        if kind=='extraction':
            path,receipt,raw=self.audit._event(request['source_event_id'])
            selector=request['extractor']
            if selector_kind(selector):
                if not self.audit.can_extract(request['source_event_id'],selector):
                    raise ValueError('Original is not available for isolated extraction')
                derived=json.loads(self.document_converter(raw,selector,timeout=min(20,remaining)))
                if self.document_image is not None and derived.get('image')!=self.document_image:
                    raise ValueError('Document image differs from activation')
                derived.update(source_event_id=request['source_event_id'],source_sha256=receipt['sha256'],selector=selector)
                return json_bytes(derived),'application/json',receipt['source_urls']
            if read_json(path/'review.json')['classification']!='allowed':
                raise ValueError('Extraction input was not approved')
            if request['extractor']!='utf8': raise ValueError('Unsupported extractor')
            raw.decode('utf-8')
            return raw,'text/plain; charset=utf-8',receipt['source_urls']
        raise ValueError('Unsupported research tool')


def socket_calculator(code,inputs,*,workspace=None,timeout=20,socket_path='/run/pmaf-calc.sock'):
    """Use the fixed sandbox service; the forecasting user has no Docker access."""
    request=dict(code=code,inputs=inputs,timeout=timeout)
    if workspace is not None:
        request['workspace']=workspace
    payload=json_bytes(request)
    if len(payload)>MAX_WIRE_BYTES: raise ValueError('Calculation input exceeds limit')
    raw=_socket_request(payload,timeout,socket_path,MAX_WIRE_BYTES)
    result=json.loads(raw)
    if result.get('sandbox_error'): raise RuntimeError('Sandbox execution failed')
    if result.get('image')!=IMAGE or type(result.get('exit_code')) is not int:
        raise ValueError('Invalid sandbox receipt')
    return raw


def socket_document(raw, selector, *, timeout=20, socket_path='/run/pmaf-calc.sock'):
    if len(raw)>MAX_DOCUMENT:
        raise ValueError('Original too large')
    payload=json_bytes({'original':base64.b64encode(raw).decode('ascii'),'selector':selector,'timeout':timeout})
    result=_socket_request(payload,timeout,socket_path,96000)
    if 'sandbox_error' in json.loads(result):
        raise ValueError('Document extraction failed')
    return result


def _socket_request(payload,timeout,socket_path,output_limit):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(min(35,timeout+12));client.connect(str(socket_path))
        client.sendall(payload);client.shutdown(socket.SHUT_WR)
        chunks=[];size=0
        while True:
            block=client.recv(65536)
            if not block: break
            chunks.append(block);size+=len(block)
            if size>output_limit: raise ValueError('Sandbox response exceeds limit')
    return b''.join(chunks)


def sandbox_main():
    import sys
    try:
        raw=sys.stdin.buffer.read(MAX_DOCUMENT_WIRE+1)
        if len(raw)>MAX_DOCUMENT_WIRE: raise ValueError('Oversized input')
        request=json.loads(raw)
        if set(request)=={'original','selector','timeout'}:
            if not 0<request['timeout']<=20:
                raise ValueError('Invalid document time limit')
            result=isolated_document(base64.b64decode(request['original'],validate=True),request['selector'],
                                     timeout=request['timeout'],docker=('docker',))
            sys.stdout.buffer.write(result)
            return
        if len(raw)>MAX_WIRE_BYTES: raise ValueError('Oversized calculation')
        if set(request) not in ({'code','inputs','timeout'}, {'code','inputs','timeout','workspace'}): raise ValueError('Invalid sandbox request')
        result=isolated_python(request['code'],request['inputs'],timeout=request['timeout'],workspace=request.get('workspace'),docker=('docker',))
        sys.stdout.buffer.write(result)
    except Exception as exc:
        sys.stdout.buffer.write(json_bytes({'sandbox_error':type(exc).__name__}))


if __name__=='__main__': sandbox_main()
