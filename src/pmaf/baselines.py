"""Offline baseline preparation from a frozen English dataset; never dispatches."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
import re

from .score import losses, number


def baseline(question, material):
    """Return a baseline value in the material's already converted target unit."""
    target = material['target']
    if any(question[k] != target[k] for k in ('target_id', 'unit', 'vintage')):
        raise ValueError('Question/material target mismatch')
    kind = question['forecast_format']
    if kind == 'binary_probability':
        return {'method': 'constant_probability_0_5_v1', 'value': 0.5}
    if kind != 'point_conditional_mean':
        raise ValueError('Unsupported forecast format')
    history = target['history']
    if not history:
        raise ValueError('Missing historical observations')
    # Current English datasets use monthly periods. Reject other frequencies
    # until their ordering and observation policy have been specified.
    periods = [row['period'] for row in history]
    reference = target['reference_period']
    if any(not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', p) for p in periods + [reference]):
        raise ValueError('Expected monthly periods')
    if len(set(periods)) != len(periods) or any(p >= reference for p in periods):
        raise ValueError('Duplicate or target/future observation')
    latest = max(history, key=lambda row: row['period'])
    value = float(number(latest['value']))
    return {'method': 'naive_last_observation_v1', 'value': value,
            'observation_period': latest['period']}


def baseline_losses(question, record, outcome_value):
    """Compute losses only; this does not certify submission timing or eligibility."""
    if record['question_id'] != question['question_id']:
        raise ValueError('Question mismatch')
    account = {'forecast_format': question['forecast_format'],
               'resolution': {'value_operator': '>', 'threshold': question['threshold']},
               'normalization': {'scale_s': question['scale']}}
    return losses(account, record['value'], outcome_value)


def prepare(dataset):
    root = Path(dataset).resolve()
    manifest_raw = (root / 'manifest.json').read_bytes()
    files = json.loads(manifest_raw)['files']
    verified = {}
    for name, expected in files.items():
        relative = PurePosixPath(name)
        path = root / name
        if (relative.is_absolute() or '..' in relative.parts or '\\' in name
                or ':' in name or not path.resolve().is_relative_to(root)):
            raise ValueError('Unsafe manifest path')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError('Dataset hash mismatch: ' + name)
        verified[name] = raw
    questions = json.loads(verified['questions.json'])
    records, ids = [], set()
    for q in questions:
        if q['question_id'] in ids:
            raise ValueError('Duplicate question ID')
        ids.add(q['question_id'])
        record = baseline(q, json.loads(verified[q['materials']]))
        record.update(question_id=q['question_id'], target_id=q['target_id'],
                      forecast_format=q['forecast_format'], unit=q['unit'],
                      material_sha256=files[q['materials']],
                      status='prepared_only', dispatch_enabled=False)
        records.append(record)
    return {'schema_version': '1.0', 'scope': 'offline_baseline_preparation',
            'created_at_utc': datetime.now(timezone.utc).isoformat(),
            'dataset_manifest_sha256': hashlib.sha256(manifest_raw).hexdigest(),
            'implementation_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'submission_status': 'not_submitted', 'records': records}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.resolve().is_relative_to(args.dataset.resolve()):
        raise ValueError('Output must be outside the frozen dataset')
    result = prepare(args.dataset)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open('x', encoding='utf-8') as handle:
        json.dump(result, handle, ensure_ascii=True, indent=2, allow_nan=False)
        handle.write('\n')
    print(json.dumps({'records': len(result['records']), 'output': str(args.out)}))


if __name__ == '__main__':
    main()
