"""Durable prepaid reservations shared by research and review calls.

Amounts are integer micro-yen. The caller supplies a verified upper bound that
includes all billable input/output/tool charges. Unknown charges retain the bound.
"""
import re
import time
from contextlib import contextmanager
from pathlib import Path
from .accounts import json_bytes
from .configuration import loads
from .scheduler import RunnerLock
from .store import immutable


@contextmanager
def budget_lock(root):
    """Serialize short budget transactions across threads and processes."""
    deadline=time.monotonic()+300
    while True:
        lock=RunnerLock(root)
        try:
            lock.__enter__()
            break
        except RuntimeError:
            if time.monotonic()>=deadline: raise
            time.sleep(0.02)
    try: yield
    finally: lock.__exit__(None,None,None)


def amount(value):
    if type(value) is not int or value < 0:
        raise ValueError('Cost must be nonnegative integer micro-yen')
    return value


class ResearchBudget:
    def __init__(self, root, limit_micros):
        self.root = Path(root)
        with budget_lock(self.root):
            immutable(self.root/'policy.json', json_bytes({'limit_micros': amount(limit_micros)}))
        self.limit = limit_micros

    def _path(self, call_id):
        if not isinstance(call_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', call_id):
            raise ValueError('Invalid call ID')
        return self.root/'calls'/call_id

    def _total(self):
        total = 0
        for path in (self.root/'calls').glob('*/reservation.json'):
            reservation = loads(path.read_bytes())
            settlement = path.parent/'settlement.json'
            cost = loads(settlement.read_bytes())['actual_micros'] if settlement.exists() else None
            total += amount(reservation['upper_bound_micros'] if cost is None else cost)
        return total

    def reserve(self, call_id, upper_bound_micros, request_sha256):
        """A second reservation is rejected even if bytes match: no automatic resend."""
        bound = amount(upper_bound_micros)
        path = self._path(call_id)
        if not isinstance(request_sha256, str) or not re.fullmatch('[0-9a-f]{64}', request_sha256):
            raise ValueError('Expected SHA-256 of exact request')
        with budget_lock(self.root):
            for saved in (self.root/'calls').glob('*/settlement.json'):
                cost = loads(saved.read_bytes())['actual_micros']
                bound_saved = loads((saved.parent/'reservation.json').read_bytes())['upper_bound_micros']
                if cost is not None and cost > bound_saved:
                    raise ValueError('Price bound exceeded; pricing review required')
            if (path/'reservation.json').exists():
                raise ValueError('Call already reserved; review before any resend')
            if self._total() + bound > self.limit:
                raise ValueError('Research budget exhausted')
            immutable(path/'reservation.json', json_bytes({'upper_bound_micros':bound,
                      'request_sha256':request_sha256}))

    def settle(self, call_id, actual_micros, usage):
        """None retains the reservation. Overruns are recorded and stop the caller."""
        path = self._path(call_id)
        if actual_micros is not None:
            amount(actual_micros)
        with budget_lock(self.root):
            reservation = loads((path/'reservation.json').read_bytes())
            immutable(path/'settlement.json', json_bytes({'actual_micros':actual_micros,'usage':usage}))
            if actual_micros is not None and actual_micros > reservation['upper_bound_micros']:
                immutable(self.root/'overrun.json', json_bytes({'call_id':call_id}))
                raise ValueError('Price bound exceeded; pricing review required')

    def committed(self):
        with budget_lock(self.root):
            return self._total()
