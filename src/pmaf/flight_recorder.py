"""Hash-linked, append-only observable agent events, one directory per run.

This records API-visible activity, not hidden model reasoning. Hash chaining
detects alteration relative to a separately saved checkpoint, not privileged
rewriting of the entire log. A VM backup must preserve checkpoints externally.
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .accounts import json_bytes
from .scheduler import RunnerLock
from .store import immutable, IntegrityError


KINDS = frozenset(('run_start', 'run_end', 'model_request', 'model_response',
    'tool_request', 'tool_result', 'search', 'download', 'source_review',
    'model_exposure', 'code_created', 'code_execution', 'file_change',
    'error', 'retry', 'timeout', 'budget', 'usage', 'decision_summary',
    'final_answer', 'checkpoint', 'recovery', 'interrupted'))
SECRET_FIELDS = frozenset(('authorization', 'proxy-authorization', 'x-api-key',
    'x-goog-api-key', 'api_key', 'apikey', 'password', 'secret', 'access_token',
    'refresh_token', 'cookie', 'set-cookie'))


def sha(data):
    return hashlib.sha256(data).hexdigest()


class FlightRecorder:
    def __init__(self, root, *, identity, secrets=(), clock=None):
        self.root = Path(root).resolve()
        required = {'experiment_id', 'question_id', 'model_config_id',
                    'repetition', 'dataset_manifest_sha256'}
        if set(identity) != required or not all(identity.values()):
            raise ValueError('Complete assignment identity required')
        self.secrets = tuple(s for s in secrets if isinstance(s, str) and s)
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        immutable(self.root / 'identity.json', json_bytes(identity))

    def redact(self, value):
        if isinstance(value, dict):
            return {k: '[REDACTED]' if k.lower() in SECRET_FIELDS else self.redact(v)
                    for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.redact(v) for v in value]
        if isinstance(value, str):
            for secret in sorted(self.secrets, key=len, reverse=True):
                value = value.replace(secret, '[REDACTED]')
        return value

    def verify(self, checkpoint=None):
        previous = sha((self.root / 'identity.json').read_bytes())
        paths = sorted((self.root / 'events').glob('*.json'))
        for number, path in enumerate(paths, 1):
            event = json.loads(path.read_text(encoding='utf-8'))
            if (path.name != f'{number:08d}.json' or event['sequence'] != number
                    or event['previous_sha256'] != previous):
                raise IntegrityError('Broken event sequence')
            expected = event.pop('event_sha256')
            if sha(json_bytes(event)) != expected:
                raise IntegrityError('Event content changed')
            for blob in event['artifacts'].values():
                data = (self.root / 'artifacts' / (blob['sha256'] + '.bin')).read_bytes()
                if len(data) != blob['bytes'] or sha(data) != blob['sha256']:
                    raise IntegrityError('Artifact content changed')
            previous = expected
        result = {'sequence': len(paths), 'head_sha256': previous}
        if checkpoint is not None and result != checkpoint:
            raise IntegrityError('Log differs from saved checkpoint')
        return result

    def append(self, kind, *, data, correlation_id=None, artifacts=None):
        if kind not in KINDS:
            raise ValueError('Unknown observable event kind')
        artifacts = artifacts or {}
        # Binary originals belong in the evidence archive. Recorder artifacts
        # are UTF-8 text (code, stdout, excerpts, request/response snapshots).
        if any(not isinstance(v, str) for v in artifacts.values()):
            raise ValueError('Recorder artifacts must be text')
        with RunnerLock(self.root):
            head = self.verify()
            refs = {}
            for name, text in artifacts.items():
                raw = self.redact(text).encode('utf-8')
                if len(raw) > 20 * 1024 * 1024:
                    raise ValueError('Recorder artifact exceeds 20 MiB')
                digest = sha(raw)
                immutable(self.root / 'artifacts' / (digest + '.bin'), raw)
                refs[name] = {'sha256': digest, 'bytes': len(raw), 'encoding': 'utf-8'}
            event = dict(sequence=head['sequence'] + 1,
                previous_sha256=head['head_sha256'], at_utc=self.clock(), kind=kind,
                correlation_id=self.redact(correlation_id), data=self.redact(data), artifacts=refs)
            event['event_sha256'] = sha(json_bytes(event))
            immutable(self.root / 'events' / f"{event['sequence']:08d}.json", json_bytes(event))
            return {'sequence': event['sequence'], 'head_sha256': event['event_sha256']}

    def invoke(self, kind, *, request, operation, summarize, correlation_id):
        """Capture a model/tool operation including a sanitized failure.

summarize(result) supplies explicit auditable response fields; never introspect
client objects that may contain credentials. Exceptions propagate without
their original message, which may contain secrets or signed URLs.
"""
        if kind not in ('model', 'tool'):
            raise ValueError('Expected model or tool operation')
        self.append(kind + '_request', data=request, correlation_id=correlation_id)
        try:
            result = operation()
            response = summarize(result)
        except Exception as error:
            self.append('error', data={'operation': kind, 'type': type(error).__name__},
                        correlation_id=correlation_id)
            raise RuntimeError('Recorded operation failed') from None
        self.append('model_response' if kind == 'model' else 'tool_result',
                    data=response, correlation_id=correlation_id)
        return result
