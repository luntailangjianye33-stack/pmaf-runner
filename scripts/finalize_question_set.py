"""Freeze reviewed question content; keep preregistration and runtime gates separate.

This script never starts model calls, changes a VM, or reports OSF registration.
"""
from collections import Counter
from datetime import datetime, timezone, timedelta
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys

from pmaf.resolve import extract
from pmaf.score import losses
from pmaf.tabular import read_target
from pmaf.build import reference_month


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)+'\n').encode()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded(obj))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(source, review, historical, destination):
    source,review,historical,destination=map(lambda p:Path(p).resolve(),(source,review,historical,destination))
    if destination.exists():raise ValueError('Destination must be new')
    collection=read(review/'collection.json')
    assert len(collection['availability_checks'])==12
    assert all(not row['value_present'] for row in collection['availability_checks'])
    shutil.copytree(source,destination,ignore=shutil.ignore_patterns('__pycache__','*.pyc','availability_check','replacement_sources'))
    root=destination/'dataset'; history=destination/'construction_history'
    shutil.copytree(review,root/'evidence/final_review')
    targets=read(root/'targets.json'); config=read(root/'experiment.json')
    events=read(review/'calendar_current.json')
    start,end=(datetime.fromisoformat(config[k]) for k in ('start_utc','end_utc'))
    fixture_records=[]; decisions=[]
    accounts=[read(p) for p in (historical/'qb/accounts').glob('*/account.json')]
    accounts=[a for a in accounts if a['forecast_format']=='point_conditional_mean']
    for t in targets:
        tid=t['target_id']; r=datetime.fromisoformat(t['time']['release_utc'])
        o=datetime.fromisoformat(t['time']['presentation_utc'])
        c=datetime.fromisoformat(t['time']['submission_deadline_utc'])
        d=datetime.fromisoformat(t['time']['scoring_deadline_utc'])
        assert start<=o<c<r<d<=end and r-o==timedelta(hours=168) and c-o==timedelta(hours=2) and d-r==timedelta(hours=24)
        route={}; refs=[]
        if tid.startswith(('ext_','sts_','une_','prc_')):
            match=[a for a in accounts if a['dataset']==t['dataset'] and a['series_key']['geo']==t['series_key']['geo']]
            assert len(match)==1,tid
            account=match[0]; route=dict(account['resolution']); route.pop('historical_fixture_evidence',None)
            for fixture in account['resolution']['historical_fixture_evidence']:
                assert fixture['status']=='PASS'
                path=historical/fixture['file']; actual=extract(path,route['kind'],fixture['geo'],fixture['reference_month'])
                assert abs(actual['value']-fixture['expected'])<1e-10,tid
                dest=root/'evidence/historical_releases'/path.name;dest.parent.mkdir(exist_ok=True);shutil.copy2(path,dest)
                fixture_records.append(dict(target_id=tid,method='exact_cell_extraction',expected=fixture['expected'],actual=actual,
                    source=dest.relative_to(root).as_posix(),sha256=digest(dest),url=fixture['url'],status='PASS'))
            title={'prc_hicp_minr':'Flash estimate inflation euro area'}.get(t['dataset'])
            matches=[e for e in events if e['start'][:10]==t['calendar_date'] and
                     (t['dataset'] in e.get('datasetCodes','').split(',') or e['title']==title)]
            assert len(matches)==1,(tid,'calendar mismatch')
            event=matches[0]
            assert reference_month(event['period'])==t['reference_period'],(tid,'reference period mismatch')
            refs=['evidence/final_review/calendar_current.json','evidence/eurostat_time_policy.html']
            rationale='Eurostat compiles this exact EU/euro-area aggregate. National component statistics are different targets. Adopt the official first-release calendar, with pre-opening recheck and early-publication exclusion.'
            t['calendar_record_id']=event['recordid'];t['calendar_url']=next(s['url'] for s in collection['sources'] if s['name']=='calendar_current.json')
            t['publisher']='Eurostat'
        elif tid.startswith('BS'):
            expected=-8.2 if tid=='BS01' else -14.5
            assert t['history'][-1]==dict(period='2026-09',value=expected)
            fixture_records.append(dict(target_id=tid,method='visual_transcription_compared_with_archived_series',
                source='evidence/final_review/bcs_september_annex.pdf',page=2,table=1,country='DE',
                row='Industry' if tid=='BS01' else 'Consumer',column='2026 September',expected=expected,
                actual=t['history'][-1]['value'],status='PASS',reviewer='Codex; not independent human review'))
            route=dict(kind='ecfin_statistical_annex',entrypoint='https://economy-finance.ec.europa.eu/economic-forecast-and-surveys/business-and-consumer-surveys/latest-business-and-consumer-surveys_en',
                locator='First full monthly statistical annex; Table 1, DE, '+('Industry' if tid=='BS01' else 'Consumer')+', target month; seasonally adjusted balance.',
                published_precision='Displayed annex precision',fallback_to_latest_api=False,
                execution='Reviewed transcription permitted; record page, row, column, value and reviewer. Automatic PDF extraction is not accepted yet.')
            refs=['evidence/ecfin_publication_dates_2026.pdf','evidence/final_review/bcs_metadata.html','evidence/final_review/bcs_methodology.html','evidence/final_review/nim_calendar.html']
            rationale='DG ECFIN calculates harmonised seasonally adjusted confidence balances. The EU/euro-area consumer flash is a different geographical target; national Ifo/NIM headline indices have different definitions. The exact DE harmonised balance is taken from the full statistical annex. Earlier equivalent disclosure, if found, triggers exclusion.'
            t['publisher']='European Commission, DG ECFIN'
        else:
            t['publisher']='UK Defra' if t['field']=='Agriculture' else 'UK DESNZ'
            if 'tabular_source' in t:
                rows=read_target(root/t['source_file'],t)
                assert rows[-24:]==t['history'] and all(x['period']<t['reference_period'] for x in rows)
                route=dict(kind=t['tabular_source']['kind'],table_spec=t['tabular_source'],
                    entrypoint='https://www.gov.uk/government/statistics/poultry-and-poultry-meat-statistics' if t['field']=='Agriculture' else 'https://www.gov.uk/government/statistics/electricity-section-5-energy-trends',
                    locator='Workbook attached to the target-month first release; match sheet, header, unit, year and month.',published_precision='Numeric workbook cell, without additional rounding',fallback_to_latest_api=False)
                expected={'AG01_UK_202610':95.868153,'AG02_UK_202610':182.1404940393377,'EN01_UK_202609':23.5263}[tid]
                assert abs(rows[-1]['value']-expected)<1e-10
                fixture_records.append(dict(target_id=tid,method='workbook_cell_extraction',source=t['source_file'],actual=rows[-1],expected=expected,status='PASS'))
            else:
                from openpyxl import load_workbook
                book=load_workbook(root/t['source_file'],read_only=True,data_only=True)
                sheet=book['Month (GWh)'];assert sheet['L8'].value=='Domestic'
                assert sheet['L375'].value==4024.42;book.close()
                fixture_records.append(dict(target_id=tid,method='workbook_cell_extraction',source=t['source_file'],sheet='Month (GWh)',cell='L375',period='2026-07',expected=4024.42,actual=4024.42,status='PASS'))
                route=dict(kind='uk_gas_xlsx',entrypoint='https://www.gov.uk/government/statistics/gas-section-4-energy-trends',
                    locator='ET 4.2; Month (GWh), Domestic column; match target year and month, not fixed row number.',published_precision='Numeric workbook cell, without additional rounding',fallback_to_latest_api=False)
            refs=['evidence/uk_poultry_calendar.html','evidence/final_review/uk_poultry_latest.html'] if t['field']=='Agriculture' else ['evidence/uk_energy_calendar.html','evidence/final_review/uk_energy_release_policy.html','evidence/uk_electricity_definition.html' if tid!='EN02R' else 'evidence/final_review/uk_gas_definition.html']
            rationale='Direct originating-agency monthly publication and official timed announcement. The archived source ends before the target month. Energy tables have a two-month reporting lag. Accept the planned first official release, subject to pre-opening recheck.'
        for ref in refs:assert (root/ref).is_file(),ref
        t['resolution']=route;t['eligibility_status']='PASS';t['blockers']=[]
        t['publication_assessment']=dict(status='accepted_on_official_schedule_evidence',basis=rationale,evidence=refs,
            absolute_earliest_worldwide_proven=False,pre_opening_check_required=True)
        if 'planned_time_evidence' in t:t['planned_time_evidence'].pop('earliest_publication_verified',None)
        decisions.append(dict(target_id=tid,questions=2,planned_time_check='PASS',data_check='PASS',publication_basis=rationale,evidence=refs,decision='ACCEPT'))
    assert len(targets)==16 and len(Counter(t['field'] for t in targets))==8
    write(root/'targets.json',targets)
    write(root/'acceptance_review.json',dict(decisions=decisions,review_date='2026-10-29',
        criterion='Official originating-agency first-release schedule for the precisely defined target, checked against known related channels. This is a prospective judgement, not proof against all future early disclosures.',
        original_three_status='pending_evidence_not_proven_previously_published',
        operational_acceptance=False))
    write(root/'historical_resolution_checks.json',fixture_records)
    # Retrospective fixtures check extraction and the existing scoring implementation.
    score_checks=[]
    for fmt in ('binary_probability','point_conditional_mean'):
        account=dict(forecast_format=fmt,resolution=dict(value_operator='>',threshold=10),normalization=dict(scale_s=2))
        result=losses(account,.5 if fmt=='binary_probability' else 11,10)
        assert result['brier_score']==.25 if fmt=='binary_probability' else result['normalized_squared_error']==.25
        score_checks.append(dict(format=fmt,input_outcome=10,result=result))
    write(root/'scoring_checks.json',score_checks)
    now=datetime.now(timezone.utc).isoformat()
    assert datetime.fromisoformat(now)<min(datetime.fromisoformat(t['time']['presentation_utc']) for t in targets)
    config.update(version='1.0.0',status='content_frozen_pending_preregistration_and_runtime_acceptance',
                  content_frozen=True,content_frozen_at_utc=now,formal_freeze=False,dispatch_enabled=False,
                  preregistration=dict(provider='OSF',status='not_registered',registration_id=None))
    write(root/'experiment.json',config)
    # Preserve reproducibility: make status and resolution fields follow the frozen input.
    p=history/'build.py';text=p.read_text(encoding='utf-8')
    text=text.replace("'Status: selected scope; operational acceptance pending.'", "'Status: content frozen; preregistration and runtime acceptance tracked separately.'")
    text=text.replace("eligibility_status='HOLD',dispatch_enabled=False,blockers=t['blockers'])", "eligibility_status=t['eligibility_status'],dispatch_enabled=False,blockers=t['blockers'],resolution=t['resolution'],publisher=t['publisher'])")
    text=text.replace("Status: HOLD.", "Status: PASS; dispatch disabled.")
    text=text.replace('selected=32,eligible=0,held=32,formal_freeze=False,','selected=32,eligible=32,held=0,content_frozen=True,formal_freeze=False,')
    text=text.replace("remaining=['Official release-time and earliest-publication verification',\n        'Historical release retrieval and extraction tests','Runner account conversion and acceptance tests']", "remaining=['OSF preregistration', 'Runner conversion and operational acceptance', 'Immediately-before-opening publication recheck']")
    p.write_text(text,encoding='utf-8')
    sys.path.insert(0,str(history));spec=importlib.util.spec_from_file_location('frozen_build',p);build=importlib.util.module_from_spec(spec);spec.loader.exec_module(build)
    first=build.generate(root);second=build.generate(root);assert first==second
    for name,data in first.items():(root/name).write_bytes(data)
    write(root/'content_freeze.json',dict(version='1.0.0',content_frozen_at_utc=now,questions=32,targets=16,fields=8,
        regeneration_files=len(first),regeneration='byte_identical',formal_protocol_freeze_complete=False,
        outstanding=['OSF registration required by the manuscript', 'Production runtime acceptance'],
        residual_risks=['Unscheduled early disclosure','Release postponement','Changed source layout','Missing first-vintage evidence']))
    shutil.copy2(__file__,history/'finalize_question_set.py')
    # This copied validator checks both immutable content and regenerated outputs.
    validator='''"""Verify the frozen content; does not authorize runtime activation."""
import hashlib, importlib.util, json, sys
from pathlib import Path
root=Path(sys.argv[1]).resolve()
manifest=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and p.name!='manifest.json'}
assert actual==set(manifest['files'])
for name,sha in manifest['files'].items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==sha,name
spec=importlib.util.spec_from_file_location('build',Path(__file__).with_name('build.py'));build=importlib.util.module_from_spec(spec);spec.loader.exec_module(build)
generated=build.generate(root)
for name,data in generated.items():assert (root/name).read_bytes()==data,name
qs=json.loads((root/'questions.json').read_text());assert len(qs)==32 and len({q['question_id'] for q in qs})==32
assert all(q['eligibility_status']=='PASS' and q['dispatch_enabled'] is False for q in qs)
print(json.dumps(dict(content_integrity='PASS',regenerated_files=len(generated),questions=32,dispatch_enabled=False)))
'''
    (history/'validate.py').write_text(validator,encoding='utf-8')
    # Manifest is produced after final documentation edits by seal_content.py.
    print(json.dumps(dict(destination=str(destination),accepted_questions=32,retrospective_checks=len(fixture_records),formal_freeze=False)))


if __name__=='__main__':main(*sys.argv[1:])
