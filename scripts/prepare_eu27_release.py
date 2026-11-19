"""Seal reviewed EU27 content in Runner format; never activate or send forecasts."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from pmaf.accounts import digest, json_bytes
from pmaf.configuration import read_json, utc_time
from pmaf.review_policy import fingerprint, policy
from pmaf.runtime_plan import build_plan, prompt_for


def prepare(source, output, stamp):
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(source):
        raise ValueError('Use a new output directory outside the candidate')
    manifest = read_json(source/'content_manifest.json')
    for name, expected in manifest['files'].items():
        path = (source/name).resolve()
        if not path.is_relative_to(source) or digest(path.read_bytes()) != expected:
            raise ValueError('Candidate content changed: '+name)
    report = read_json(source/'build_report.json')
    scope = read_json(source/'scope_rules.json')
    if not report['content_ready'] or report['historical_fixtures_passed'] != 16:
        raise ValueError('Construction review incomplete')
    if utc_time(stamp) > utc_time(scope['rules']['freeze_deadline_utc']):
        raise ValueError('Freeze deadline elapsed; revise the protocol explicitly')
    if scope['rules']['source_review_policy_sha256'] != fingerprint():
        raise ValueError('Candidate and Runner reviewer policies differ')
    targets = read_json(source/'targets.json')
    questions = read_json(source/'questions.json')
    if len(targets)!=16 or len(questions)!=32 or any(t['geography']!='EU27_2020' for t in targets):
        raise ValueError('Unexpected EU27 scope')
    if utc_time(stamp) >= min(utc_time(q['time']['presentation_utc']) for q in questions):
        raise ValueError('Cannot seal after opening')
    output.mkdir(parents=True)
    for name in manifest['files']:
        dst = output/name; dst.parent.mkdir(parents=True,exist_ok=True)
        dst.write_bytes((source/name).read_bytes())
    def write(name, value): (output/name).write_bytes(json_bytes(value))
    calendar_url = read_json(source/'evidence/calendar_true.json.provenance.json')['url']
    for t in targets:
        t['calendar_url'] = calendar_url
        t['calendar_date'] = utc_time(t['time']['release_utc']).astimezone(ZoneInfo('Europe/Luxembourg')).date().isoformat()
        name = 'ecfin_calendar.pdf' if t['publisher']=='European Commission, DG ECFIN' else 'eurostat_time_policy.html'
        provenance = read_json(source/'evidence'/(name+'.provenance.json'))
        t['planned_time_evidence'] = {'path':'evidence/'+name,'url':provenance['url'],
            'timezone':'Europe/Brussels' if name.endswith('.pdf') else 'Europe/Luxembourg','local_time':'11:00:00'}
        # Existing baseline/prompt interfaces expect a target wrapper. Values are unchanged.
        material = 'materials/'+t['target_id']+'.json'
        write(material, {'target':t, 'archived_material':read_json(source/material)})
    write('targets.json',targets)
    config = read_json(source/'experiment.json')
    config.update(version='2.1.1',content_frozen=True,content_frozen_at_utc=stamp,
        status='content_sealed_registration_and_live_acceptance_pending',
        total_answers_planned=192,source_review_policy_sha256=fingerprint())
    write('experiment.json',config)
    write('source_review_policy.json',policy())
    write('readiness.json',{'content_ready':True,'eligible':32,'held':0,'dispatch_enabled':False,
        'source_review_policy_sha256':fingerprint(),
        'outstanding':['OSF registration','fresh common-review live acceptance','VM deployment'],
        'resolution':'reviewed official first-release tables; no latest-API fallback'})
    write('candidate_origin.json',{'candidate_manifest_sha256':digest((source/'content_manifest.json').read_bytes()),
        'sealed_at_utc':stamp,'conversion':'Runner material wrapper and operational metadata; question text and numeric data unchanged'})
    write('manifest.json',{'content_frozen':True,'formal_freeze':False,'dispatch_enabled':False,
        'content_frozen_at_utc':stamp,'files':{p.relative_to(output).as_posix():digest(p.read_bytes())
        for p in sorted(output.rglob('*')) if p.is_file()}})
    plan=build_plan(output)
    for assignment in plan['assignments']: prompt_for(output,assignment)
    return {k:v for k,v in plan.items() if k not in ('assignments','baseline_records')}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    print(json_bytes(prepare(args.candidate,args.out,datetime.now(timezone.utc).isoformat())).decode())
