"""Immutable evidence receipts for external research; never stores credentials.

Acquired bytes are quarantined until a source/content review approves disclosure.
This module is a tool boundary, not a model scheduler or a Python sandbox.
"""
import hashlib
import ipaddress
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .accounts import json_bytes
from .configuration import utc_time
from .store import immutable
from .flight_recorder import FlightRecorder
from .document_reader import ROUTER, document_kind, selector_kind


BLOCKED = ('metaculus.com', 'manifold.markets', 'polymarket.com', 'kalshi.com',
           'predictit.org', 'goodjudgment.com', 'gjopen.com', 'foretell.com')
PROHIBITED = ('crowd_forecast', 'prediction_market', 'republication_of_prohibited')


def check_url(url):
    parts = urlsplit(url)
    host = (parts.hostname or '').lower().rstrip('.')
    if (parts.scheme != 'https' or not host or parts.username or parts.password
            or parts.fragment or parts.port not in (None, 443)):
        raise ValueError('Only credential-free public HTTPS source URLs are accepted')
    if host == 'localhost' or host.endswith(('.local', '.internal')):
        raise ValueError('Private source URL')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError('Private source URL')
    if any(host == d or host.endswith('.' + d) for d in BLOCKED):
        raise ValueError('Prohibited source')
    return url


class ResearchAudit:
    """One directory per assignment, with an independently bounded time window.

Transport integrations must check DNS/IP, redirects, timeouts and size limits
before handing bytes to this class. URL screening alone is not an SSRF guard.
"""
    def __init__(self, root, *, identity, opening, closing, clock=None, retry_of=None):
        self.root = Path(root)
        required = {'experiment_id', 'question_id', 'model_config_id', 'repetition',
                    'dataset_manifest_sha256'}
        if set(identity) != required or not all(identity.values()):
            raise ValueError('Complete assignment identity required')
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self.opening, self.closing = utc_time(opening), utc_time(closing)
        if self.opening >= self.closing:
            raise ValueError('Invalid research window')
        binding = dict(identity=identity, opening=opening, closing=closing)
        if retry_of is not None:
            binding['retry_of'] = retry_of
        immutable(self.root / 'binding.json', json_bytes(binding))
        self.recorder = FlightRecorder(self.root / 'flight', identity=identity, clock=self.clock)

    def _time(self):
        stamp = self.clock()
        if not self.opening <= utc_time(stamp) <= self.closing:
            raise ValueError('Outside response window')
        return stamp

    def execute(self, kind, *, request, operation):
        """Run an injected search/download/calculation adapter with attempt logs.

The adapter returns (bytes, content_type, source_urls). Search results remain
quarantined; model-controlled adapters must never approve their own output.
No live backend or arbitrary-code executor is enabled by this method.
"""
        stamp = self._time()
        schemas = {'search': {'query', 'backend'}, 'download': {'url'},
                   'fetch': {'url'}, 'calculation': {'code', 'environment', 'inputs'},
                   'extraction': {'source_event_id', 'extractor'}}
        if kind not in schemas or set(request) != schemas[kind]:
            raise ValueError('Invalid audited tool request')
        attempt = self.root / 'attempts' / uuid.uuid4().hex
        immutable(attempt / 'start.json', json_bytes(dict(kind=kind, request=request,
                                                          started_at_utc=stamp)))
        self.recorder.append('tool_request', data=dict(tool=kind, request=request),
                             correlation_id=attempt.name)
        try:
            if kind in ('fetch', 'download'):
                check_url(request['url'])
            payload, content_type, urls = operation()
            event = self.record(kind, request=request, payload=payload,
                                content_type=content_type, source_urls=urls)
        except Exception as error:
            immutable(attempt / 'finish.json', json_bytes(dict(status='failed_or_blocked', error_type=type(error).__name__,
                finished_at_utc=self.clock())))
            self.recorder.append('error', data=dict(tool=kind, status='failed_or_blocked', error_type=type(error).__name__),
                                 correlation_id=attempt.name)
            raise RuntimeError('Audited tool failed; inspect its receipt') from None
        immutable(attempt / 'finish.json', json_bytes(dict(status='quarantined',
            event_id=event, finished_at_utc=self.clock())))
        self.recorder.append('tool_result', data=dict(event_id=event, status='quarantined'),
                             correlation_id=attempt.name)
        return event

    def record(self, kind, *, request, payload, content_type, source_urls=()):
        """Archive exactly the response bytes received by a tool adapter.

Search request: query and backend; calculation: code, environment and input
artifact IDs; fetch/download: URL. No headers, API keys or hidden CoT.
"""
        stamp = self._time()
        schemas = {'search': {'query', 'backend'}, 'download': {'url'},
                   'fetch': {'url'}, 'calculation': {'code', 'environment', 'inputs'},
                   'extraction': {'source_event_id', 'extractor'}}
        if kind not in schemas or set(request) != schemas[kind]:
            raise ValueError('Invalid audited tool request')
        if not isinstance(payload, bytes) or len(payload) > 20 * 1024 * 1024:
            raise ValueError('Tool response exceeds 20 MiB')
        urls = list(source_urls)
        if kind in ('fetch', 'download'):
            urls.append(request['url'])
        for url in urls:
            check_url(url)
        event_id = uuid.uuid4().hex
        path = self.root / 'events' / event_id
        immutable(path / 'payload.bin', payload)
        immutable(path / 'receipt.json', json_bytes(dict(event_id=event_id,
            kind=kind, request=request, source_urls=urls, acquired_at_utc=stamp,
            content_type=content_type, bytes=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(), status='quarantined')))
        self.recorder.append('code_execution' if kind == 'calculation' else
                             'search' if kind == 'search' else 'download',
            data=dict(event_id=event_id, tool=kind, source_urls=urls,
                      payload_sha256=hashlib.sha256(payload).hexdigest(), status='quarantined'))
        return event_id

    def _event(self, event_id):
        if len(event_id) != 32 or any(c not in '0123456789abcdef' for c in event_id):
            raise ValueError('Invalid event ID')
        path = self.root / 'events' / event_id
        receipt = json.loads((path / 'receipt.json').read_text(encoding='utf-8'))
        payload = (path / 'payload.bin').read_bytes()
        if hashlib.sha256(payload).hexdigest() != receipt['sha256']:
            raise ValueError('Evidence changed')
        return path, receipt, payload

    def can_extract(self,event_id,selector):
        path,receipt,raw=self._event(event_id)
        review=json.loads((path/'review.json').read_text())
        return (receipt['kind'] in ('fetch','download') and review['classification']=='uncertain'
                and review['reviewer']==ROUTER and selector_kind(selector) is not None
                and selector_kind(selector)==document_kind(raw,receipt['content_type']))

    def review(self, event_id, *, classification, reviewer, reason):
        """Trusted reviewer, separate from the forecasting model, makes a decision."""
        stamp = self._time()
        if classification not in ('allowed', 'uncertain', *PROHIBITED):
            raise ValueError('Unknown source classification')
        if not reviewer.strip() or not reason.strip():
            raise ValueError('Review identity and evidence required')
        path, receipt, _ = self._event(event_id)
        if classification == 'allowed' and receipt['kind'] in ('calculation', 'extraction'):
            inputs = (receipt['request']['inputs'] if receipt['kind'] == 'calculation'
                      else [receipt['request']['source_event_id']])
            for input_id in inputs:
                input_path, _, _ = self._event(input_id)
                review = json.loads((input_path / 'review.json').read_text())
                if (receipt['kind']=='extraction'
                        and self.can_extract(input_id,receipt['request']['extractor'])):
                    continue
                if review['classification'] != 'allowed':
                    raise ValueError('Calculation used unapproved input')
        immutable(path / 'review.json', json_bytes(dict(classification=classification,
            reviewer=reviewer, reason=reason, reviewed_at_utc=stamp)))
        self.recorder.append('source_review', data=dict(event_id=event_id,
            classification=classification, reviewer=reviewer, reason=reason))

    def deliver(self, event_id, *, model_text):
        """Record exact extracted tool text approved for a model turn.

Extraction is reviewed separately: an approved binary file does not authorize
arbitrary replacement text. Caller must pass the reviewed extraction verbatim.
"""
        stamp = self._time()
        path, receipt, payload = self._event(event_id)
        review = json.loads((path / 'review.json').read_text())
        if review['classification'] != 'allowed':
            raise ValueError('Source is not approved for model exposure or citation')
        # Text exposure is byte-bound. PDFs/XLSX require a separately recorded,
        # reviewed extraction event so source bytes and actual model input survive.
        if model_text.encode('utf-8') != payload:
            raise ValueError('Model text differs from reviewed payload')
        immutable(path / 'delivery.json', json_bytes(dict(delivered_at_utc=stamp,
            model_text=model_text, payload_sha256=receipt['sha256'])))
        self.recorder.append('model_exposure', data=dict(event_id=event_id),
                             artifacts={'model_text':model_text})
        return model_text
