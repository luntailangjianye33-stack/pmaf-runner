"""Submit deterministic local baselines at actual wall-clock times.

Run periodically after dataset acceptance and freezing. No forecast API is called.
The current HOLD dataset is rejected, rather than receiving fabricated timestamps.
"""
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .accounts import digest, json_bytes
from .baselines import prepare
from .configuration import read_json, utc_time
from .scheduler import RunnerLock
from .store import assess, immutable, IntegrityError


def now():
    return datetime.now(timezone.utc).isoformat()


def submit_due(dataset, output, expected_manifest_sha256, *, preflight=None, activation=None):
    root, out = Path(dataset).resolve(), Path(output).resolve()
    if out.is_relative_to(root):
        raise ValueError('Submission output must be outside the dataset')
    prepared = prepare(root)
    if prepared['dataset_manifest_sha256'] != expected_manifest_sha256:
        raise IntegrityError('Dataset differs from the pinned manifest')
    manifest = read_json(root / 'manifest.json')
    if not {'questions.json', 'experiment.json', 'readiness.json'} <= set(manifest['files']):
        raise IntegrityError('Operational settings must be covered by the manifest')
    config = read_json(root / 'experiment.json')
    readiness = read_json(root / 'readiness.json')
    questions = read_json(root / 'questions.json')
    from .runtime_plan import REGISTERED_EU_EXPERIMENTS
    if config.get('experiment_id') in REGISTERED_EU_EXPERIMENTS:
        from .live_dispatch import verify_eu_registration
        if not activation or activation.get('dataset_manifest_sha256') != expected_manifest_sha256 or activation.get('acceptance_passed') is not True or preflight is None:
            raise ValueError('EU baseline submission requires verified activation and pre-opening checks')
        first_opening=min((q['time']['presentation_utc'] for q in questions),key=utc_time)
        verify_eu_registration(manifest,config,activation,first_opening)
        frozen = utc_time(manifest['content_frozen_at_utc'])
    else:
        if not (manifest.get('formal_freeze') is True and config.get('formal_freeze') is True):
            raise ValueError('Baseline submission requires an accepted, formally frozen dataset')
        frozen = utc_time(manifest['frozen_at_utc'])
    if readiness.get('eligible') != len(questions) or readiness.get('held') != 0:
        raise ValueError('Baseline submission requires eligible questions')
    start, end = utc_time(config['start_utc']), utc_time(config['end_utc'])
    repeats = config['repetitions_planned']
    if type(repeats) is not int or repeats < 1:
        raise ValueError('Invalid repetition count')
    baseline_by_id = {r['question_id']: r for r in prepared['records']}
    # Validate the entire set before writing any submission.
    for q in questions:
        t = q['time']
        opening, closing, release, resolution = [utc_time(t[k]) for k in
            ('presentation_utc', 'submission_deadline_utc', 'release_utc', 'scoring_deadline_utc')]
        if not (q['eligibility_status'] == 'PASS' and frozen < opening
                and start <= opening < closing < release <= resolution <= end):
            raise ValueError('Question is not eligible within the frozen time window')
        if (release-opening, closing-opening, resolution-release) != tuple(
                timedelta(hours=config[k]) for k in
                ('lead_hours', 'response_hours', 'scoring_allowance_hours')):
            raise ValueError('Question timing differs from the experiment protocol')
    counts = {'submitted': 0, 'missed': 0, 'existing': 0, 'waiting': 0, 'held': 0}
    with RunnerLock(out):
        binding = {'dataset_manifest_sha256': expected_manifest_sha256,
                   'experiment_id': config['experiment_id'],
                   'baseline_implementation_sha256': prepared['implementation_sha256'],
                   'submission_implementation_sha256': digest(Path(__file__).read_bytes())}
        immutable(out / 'baseline-binding.json', json_bytes(binding))
        for q in questions:
            base = baseline_by_id[q['question_id']]
            field = 'probability' if q['forecast_format'] == 'binary_probability' else 'prediction'
            for rep in range(1, repeats + 1):
                identity = dict(binding, question_id=q['question_id'],
                                model_config_id=base['method'], repetition=rep)
                run_id = digest(json_bytes(identity))
                folder = out / 'baseline_submissions' / run_id
                receipt = folder / 'receipt.json'
                if receipt.exists():
                    old = read_json(receipt)
                    if old['identity'] != identity or old['run_id'] != run_id:
                        raise IntegrityError('Baseline receipt identity mismatch')
                    if old['status'] != 'unsubmitted':
                        if digest((folder / 'answer.json').read_bytes()) != old['answer_sha256']:
                            raise IntegrityError('Baseline answer changed')
                        saved_start = read_json(folder / 'start.json')
                        if (saved_start['identity'] != identity
                                or saved_start['started_at_utc'] != old['started_at_utc']):
                            raise IntegrityError('Baseline start changed')
                    counts['existing'] += 1
                    continue
                if (folder / 'start.json').exists():
                    raise IntegrityError('Interrupted baseline submission requires review')
                started = now()
                if utc_time(started) < utc_time(q['time']['presentation_utc']):
                    counts['waiting'] += 1
                    continue
                if (utc_time(started) > utc_time(q['time']['submission_deadline_utc'])
                        or (utc_time(started)-utc_time(q['time']['presentation_utc'])).total_seconds()>60):
                    immutable(receipt, json_bytes({'identity': identity, 'run_id': run_id,
                        'mode': 'local_baseline', 'status': 'unsubmitted',
                        'checked_at_utc': started, 'value': None, 'reason': 'deadline_elapsed'}))
                    counts['missed'] += 1
                    continue
                if preflight is not None:
                    try:
                        preflight(dict(q,dataset_manifest_sha256=expected_manifest_sha256),started)
                    except (OSError,ValueError,KeyError,TypeError):
                        immutable(receipt,json_bytes({'identity':identity,'run_id':run_id,
                            'mode':'local_baseline','status':'unsubmitted','checked_at_utc':started,
                            'value':None,'reason':'preflight_not_passed'}))
                        counts['held']+=1
                        continue
                body = {'schedule': q['time'], 'response_contract': {'field': field,
                        'minimum': 0 if field == 'probability' else None,
                        'maximum': 1 if field == 'probability' else None}}
                request = {'payload': {'messages': [{}, {'content': json_bytes(body).decode()}]}}
                immutable(folder / 'start.json', json_bytes({'identity': identity,
                          'started_at_utc': started, 'material_sha256': base['material_sha256']}))
                answer = json_bytes({field: base['value']}).decode()
                immutable(folder / 'answer.json', answer.encode())
                received = now()
                decision = assess(request, answer, started, received)
                # Actual publication and information-validity checks belong to outcome scoring.
                immutable(receipt, json_bytes({'identity': identity, 'run_id': run_id,
                    'mode': 'local_baseline', 'started_at_utc': started, 'received_at_utc': received,
                    'answer_sha256': digest(answer.encode()), 'decision': decision,
                    'status': 'received_pending_publication_validation',
                    'value': decision['value'], 'api_calls': 0}))
                counts['submitted'] += 1
    return counts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset', required=True, type=Path)
    p.add_argument('--out', required=True, type=Path)
    p.add_argument('--manifest-sha256', required=True)
    args = p.parse_args()
    print(json_bytes(submit_due(args.dataset, args.out, args.manifest_sha256)).decode())


if __name__ == '__main__':
    main()
