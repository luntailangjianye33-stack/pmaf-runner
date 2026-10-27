"""Independent, read-only watcher for an offline trial; no forecast API calls."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess


def inspect(root, state, at, max_age=2100):
    root = Path(root).resolve()
    run = Path(json.loads((root / 'latest.json').read_text())['run_directory']).resolve()
    if run.parent != root:
        raise ValueError('Run is outside runs root')
    trial = json.loads((run / 'trial.json').read_text())
    soak = json.loads((run / 'endurance/soak.json').read_text())
    if trial['status'] == 'PASS' and trial.get('offline_72h_completed') is True:
        return {}, str(run)
    problems = {}
    if trial['status'] != 'RUNNING' or soak['status'] == 'FAILED':
        problems['trial_failed'] = 1
    if state != 'active':
        problems['service_not_active'] = 1
    timestamp = soak.get('last_cycle_at_utc', soak['started_at_utc'])
    age = (at - datetime.fromisoformat(timestamp)).total_seconds()
    if not 0 <= age <= max_age:
        problems['progress_stale'] = 1
    return problems, str(run)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--project', required=True)
    p.add_argument('--state-dir', type=Path, required=True)
    a = p.parse_args()
    from pmaf.operations import Cloud, atomic_json
    at = datetime.now(timezone.utc)
    run = None
    try:
        state = subprocess.run(['systemctl', 'show', 'pmaf-trial-72h.service',
                                '-p', 'ActiveState', '--value'], check=True,
                               capture_output=True, text=True, timeout=10).stdout.strip()
        problems, run = inspect(a.root, state, at)
    except Exception as exc:
        problems = {'monitor_read_failure': type(exc).__name__}
    result = {'at_utc': at.isoformat(), 'issues': problems, 'run_directory': run,
              'forecast_calls': 0}
    with closing(Cloud()) as cloud:
        cloud.publish({'project': a.project, 'monitor_id': 'pmaf-trial-72h'}, problems)
    atomic_json(a.state_dir / 'last-health.json', result)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
