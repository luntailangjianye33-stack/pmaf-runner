"""Linux container entry point. Executed as a standalone script with python -I."""
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import time


CHILD = """import json,sys
p=json.load(sys.stdin)
exec(compile(p['code'],'<pmaf-calculation>','exec'),{'inputs':p['inputs'],'__name__':'__main__'})
"""


def cgroup_usage(root):
    cpu = dict(line.split() for line in (root / 'cpu.stat').read_text().splitlines())
    return int(cpu['usage_usec']), int((root / 'memory.peak').read_text())


def main():
    # Keep the supervisor's output descriptors inaccessible to the untrusted child.
    if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
        raise RuntimeError('Failed to isolate supervisor')
    payload = sys.stdin.buffer.read(MAX_WIRE_BYTES+1)
    if len(payload) > MAX_WIRE_BYTES:
        raise ValueError('Input limit exceeded')
    request = json.loads(payload)
    workspace = request.pop('workspace', None)
    directory = Path('/tmp')
    if workspace is not None:
        directory = directory / 'work'
        directory.mkdir()
        restore_workspace(directory, workspace)
    payload = json.dumps(request).encode()
    cgroup = Path('/sys/fs/cgroup')
    start_cpu, _ = cgroup_usage(cgroup)
    start = time.monotonic_ns()
    # A temporary input file avoids a deadlock if a child writes before reading.
    import tempfile
    with tempfile.TemporaryFile(dir='/tmp') as source:
        source.write(payload)
        source.seek(0)
        with subprocess.Popen([sys.executable, '-I', '-c', CHILD], stdin=source,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=directory if workspace is not None else None) as child:
            output = child.stdout.read(64001)
            if len(output) > 64000:
                child.kill()
                raise ValueError('Calculation output exceeds limit')
            status = child.wait()
    end_cpu, peak = cgroup_usage(cgroup)
    extra = {'workspace':snapshot_workspace(directory)} if workspace is not None else {}
    print(json.dumps(dict(**extra, exit_code=status, stdout=output.decode('utf-8', errors='replace'),
                          resources=dict(cpu_usec=end_cpu-start_cpu, memory_peak_bytes=peak,
                                         wall_ns=time.monotonic_ns()-start,
                                         scope='per-calculation-container-cgroup-v2'))))


if __name__ == '__main__':
    main()
