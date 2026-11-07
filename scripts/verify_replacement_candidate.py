"""Verify archived candidate outputs without enabling dispatch or freezing."""
import argparse
from datetime import datetime, timedelta
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


def verify(candidate):
    root = Path(candidate).resolve()
    dataset = root / 'dataset'
    history = root / 'construction_history'
    sys.path.insert(0, str(history))
    spec = importlib.util.spec_from_file_location('candidate_build', history / 'build.py')
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    generated = build.generate(dataset)
    assert generated == build.generate(dataset), 'Regeneration differs'
    for name, contents in generated.items():
        assert (dataset / name).read_bytes() == contents, name
    read = lambda name: json.loads((dataset / name).read_text(encoding='utf-8'))
    config = read('experiment.json')
    start, end = (datetime.fromisoformat(config[k]) for k in ('start_utc', 'end_utc'))
    targets = read('targets.json')
    for target in targets:
        times = target['time']
        opening, closing, release, deadline = (datetime.fromisoformat(times[k]) for k in
            ('presentation_utc', 'submission_deadline_utc', 'release_utc', 'scoring_deadline_utc'))
        assert start <= opening < closing < release < deadline <= end, target['target_id']
        assert release - opening == timedelta(hours=168)
        assert closing - opening == timedelta(hours=2)
        assert deadline - release == timedelta(hours=24)
        periods = [p['period'] for p in target['history']]
        months = [int(p[:4])*12 + int(p[5:]) for p in periods]
        assert len(months) == 24 and all(b-a == 1 for a,b in zip(months,months[1:]))
        assert max(periods) < target['reference_period']
    manifest = read('manifest.json')
    assert manifest['formal_freeze'] is False
    for name, digest in manifest['files'].items():
        assert hashlib.sha256((dataset / name).read_bytes()).hexdigest() == digest, name
    return dict(generated_files=len(generated), byte_identical=True,
                timed_targets=len(targets), history_checks='PASS', formal_freeze=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate')
    print(json.dumps(verify(parser.parse_args().candidate)))
