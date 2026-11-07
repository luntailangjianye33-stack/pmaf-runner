"""Create a new review candidate with sourced planned times; retain HOLD status.

Dates come from the archived target calendar. Times use separately archived
official policy/calendar documents. This does not verify earliest availability.
"""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


SOURCES = {
    'eurostat_time_policy.html': 'https://ec.europa.eu/eurostat/about-us/impartiality-protocol',
    'ecfin_publication_dates_2026.pdf': 'https://ec.europa.eu/economy_finance/db_indicators/surveys/documents/calendar/Publication%20dates%202026.pdf',
}


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)+'\n').encode()


def revise(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError('Use a new candidate directory outside the source')
    # Fetch evidence before creating the candidate, so failed acquisition leaves no partial copy.
    evidence = {}
    for name, url in SOURCES.items():
        with urlopen(Request(url, headers={'User-Agent': 'PMAF research evidence/1.0'}), timeout=30) as r:
            raw = r.read(5*1024*1024+1)
            if len(raw)>5*1024*1024 or r.status != 200:
                raise ValueError('Unexpected evidence response')
            evidence[name] = (raw, dict(url=url, final_url=r.url,
                acquired_at_utc=datetime.now(timezone.utc).isoformat(),
                sha256=hashlib.sha256(raw).hexdigest(), status=r.status))
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    root = destination/'dataset'
    for name, (raw, provenance) in evidence.items():
        (root/'evidence'/name).write_bytes(raw)
        (root/'evidence'/(name+'.provenance.json')).write_bytes(encode(provenance))
    targets = json.loads((root/'targets.json').read_text(encoding='utf-8'))
    changed = []
    for t in targets:
        # Euro-indicator news releases, not every Eurostat database update.
        if t['target_id'] in ('BS01', 'BS02'):
            document = 'ecfin_publication_dates_2026.pdf'
            if t['calendar_date'] != '2026-11-27':
                raise ValueError('The manually checked ECFIN date differs')
        elif t['dataset'] in ('ext_st_easitc', 'ext_st_eu27_2020sitc', 'prc_hicp_minr',
                             'sts_copr_m', 'sts_inppd_m', 'sts_inpr_m', 'sts_sepr_m',
                             'sts_trtu_m', 'une_rt_m'):
            document = 'eurostat_time_policy.html'
        else:
            continue
        release = datetime.fromisoformat(t['calendar_date']+'T11:00:00').replace(
            tzinfo=ZoneInfo('Europe/Luxembourg')).astimezone(timezone.utc)
        opening = release-timedelta(hours=168)
        t['time'] = dict(presentation_utc=opening.isoformat(),
            submission_deadline_utc=(opening+timedelta(hours=2)).isoformat(),
            release_utc=release.isoformat(),
            scoring_deadline_utc=(release+timedelta(hours=24)).isoformat())
        t['planned_time_evidence'] = dict(path='evidence/'+document,
            url=SOURCES[document], local_time='11:00:00', timezone='Europe/Luxembourg',
            date_basis='Archived calendar_date; recheck the final weekly calendar before dispatch.',
            earliest_publication_verified=False)
        t['blockers'] = [b for b in t['blockers'] if 'allDay=true' not in b]
        t['eligibility_status'] = 'HOLD'
        changed.append(t['target_id'])
    (root/'targets.json').write_bytes(encode(targets))
    config=json.loads((root/'experiment.json').read_text(encoding='utf-8'))
    config.update(version='0.3.1-review',formal_freeze=False,dispatch_enabled=False)
    (root/'experiment.json').write_bytes(encode(config))
    (root/'schedule_review.json').write_bytes(encode(dict(changed_targets=changed,
        formal_freeze=False, remaining='Earliest-publication and extraction acceptance; live execution integration.')))
    spec=importlib.util.spec_from_file_location('candidate_build',destination/'construction_history/build.py')
    build=importlib.util.module_from_spec(spec); spec.loader.exec_module(build)
    for name, raw in build.generate(root).items():
        (root/name).write_bytes(raw)
    files={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
           for p in sorted(root.rglob('*')) if p.is_file() and p.name!='manifest.json'}
    (root/'manifest.json').write_bytes(encode(dict(kind='selected_scope_snapshot',formal_freeze=False,files=files)))
    return dict(candidate=str(destination), planned_times_added=len(changed)*2,
                held_questions=32, formal_freeze=False)


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source');p.add_argument('destination');a=p.parse_args()
    print(json.dumps(revise(a.source,a.destination)))
