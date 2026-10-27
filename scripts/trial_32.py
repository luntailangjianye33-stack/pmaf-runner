"""Read-only 32-question preview and isolated offline endurance trial."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import signal
import tempfile

from pmaf.operations import atomic_json, now
from soak_step8 import run


def inspect_dataset(root, pinned):
    root = Path(root).resolve()
    raw = (root / 'manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != pinned:
        raise ValueError('Dataset manifest changed')
    files = json.loads(raw)['files']
    for name, expected in files.items():
        relative = PurePosixPath(name)
        path = root / name
        if relative.is_absolute() or '..' in relative.parts or '\\' in name or ':' in name:
            raise ValueError('Unsafe dataset path')
        if not path.resolve().is_relative_to(root) or path.is_symlink():
            raise ValueError('Linked dataset path')
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Dataset file changed: ' + name)
    questions = json.loads((root / 'questions.json').read_text(encoding='utf-8'))
    if len(questions) != 32 or len({q['question_id'] for q in questions}) != 32:
        raise ValueError('Expected 32 unique questions')
    previews = []
    for q in questions:
        if q['dispatch_enabled'] is not False or q['materials'] not in files:
            raise ValueError('Unexpected dispatch permission or material reference')
        kind = q['forecast_format']
        if kind not in ('binary_probability', 'point_conditional_mean'):
            raise ValueError('Unknown forecast format')
        previews.append({'question_id': q['question_id'], 'prompt': q['prompt'],
                         'material': json.loads((root / q['materials']).read_text(encoding='utf-8')),
                         'response_field': 'probability' if kind == 'binary_probability' else 'prediction',
                         'scope': 'read_only_input_preview', 'dispatch_enabled': False})
    return previews


def stopped(signum, frame):
    raise InterruptedError('Trial interrupted by signal')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset', type=Path, required=True)
    p.add_argument('--manifest-sha256', required=True)
    output = p.add_mutually_exclusive_group(required=True)
    output.add_argument('--out', type=Path)
    output.add_argument('--runs-root', type=Path,
                        help='Create a fresh evidence directory for each invocation')
    p.add_argument('--hours', type=float, default=72)
    p.add_argument('--interval', type=float, default=900)
    a = p.parse_args()
    signal.signal(signal.SIGTERM, stopped)
    signal.signal(signal.SIGINT, stopped)
    previews = inspect_dataset(a.dataset, a.manifest_sha256)
    if a.runs_root is not None:
        a.runs_root.mkdir(parents=True, exist_ok=True)
        a.out = Path(tempfile.mkdtemp(prefix='run-', dir=a.runs_root))
    else:
        a.out.mkdir(parents=True, exist_ok=False)
    print('TRIAL_OUTPUT=' + str(a.out), flush=True)
    atomic_json(a.out / 'input-previews.json', previews)
    report = {'status': 'RUNNING', 'scope': 'offline_vm_trial', 'started_at_utc': now().isoformat(),
              'question_previews': len(previews), 'dataset_manifest_sha256': a.manifest_sha256,
              'paid_calls': 0, 'production_ready': False, 'hours_requested': a.hours,
              'preview_scope': 'Original 32 questions; no dispatch or outcome assignment',
              'execution_scope': 'Synthetic fixtures from the existing acceptance matrix'}
    atomic_json(a.out / 'trial.json', report)
    if a.runs_root is not None:
        atomic_json(a.runs_root / 'latest.json', {'run_directory': str(a.out)})
    try:
        result = run(a.out / 'endurance', hours=a.hours, interval=a.interval)
        inspect_dataset(a.dataset, a.manifest_sha256)
        report.update(status='PASS', cycles=result['cycles'],
                      offline_72h_completed=result['offline_72h_completed'])
    except BaseException as exc:
        report.update(status='FAILED', error_type=type(exc).__name__)
        raise
    finally:
        report['finished_at_utc'] = now().isoformat()
        atomic_json(a.out / 'trial.json', report)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
