"""Replace three unverified national targets with timed UK-source candidates.

Run after revise_schedule_evidence and source acquisition. Preserve the old package.
The resulting set remains HOLD until production and vintage acceptance are complete.
"""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
from urllib.request import urlopen

from pmaf.tabular import read_target


def encode(x):
    return (json.dumps(x,ensure_ascii=False,indent=2,sort_keys=True,allow_nan=False)+'\n').encode()


def main(source, destination):
    source,destination=Path(source).resolve(),Path(destination).resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError('A fresh destination outside the source is required')
    definitions=[
        ('AG01__2026-10','AG01_UK_202610','Agriculture','hatcheries.ods','2026-10','2026-11-19T09:30:00+00:00',
         'Commercial broiler chicks placed in UK hatcheries, monthly total','million chicks',
         dict(kind='uk_poultry_ods',sheet='UK_Placings_Monthly',column=5,header='Commercial Broilers UK',unit_label='Million Chicks')),
        ('AG02','AG02_UK_202610','Agriculture','poultry.ods','2026-10','2026-11-19T09:30:00+00:00',
         'Total UK poultry meat production, monthly total','thousand tonnes carcase weight',
         dict(kind='uk_poultry_ods',sheet='Production_Monthly',column=7,header='Total[2]',unit_label='Thousand Tonnes Carcase Weight')),
        ('EN01','EN01_UK_202609','Energy','electricity.xlsx','2026-09','2026-11-26T09:30:00+00:00',
         'Total electricity available in the United Kingdom, monthly total','TWh',dict(kind='uk_electricity_xlsx'))]
    urls={
        'uk_poultry_calendar.html':'https://www.gov.uk/government/statistics/poultry-and-poultry-meat-statistics/monthly-statistics-on-the-activity-of-uk-hatcheries-and-uk-poultry-slaughterhouses-data-for-september-2026',
        'uk_energy_calendar.html':'https://www.gov.uk/government/statistics/announcements/energy-trends-and-prices-september-2026',
        'uk_electricity_definition.html':'https://www.gov.uk/government/statistics/electricity-section-5-energy-trends'}
    evidence={}
    for name,url in urls.items():
        with urlopen(url,timeout=30) as response:raw=response.read()
        evidence[name]=(raw,dict(url=url,sha256=hashlib.sha256(raw).hexdigest(),acquired_at_utc=datetime.now(timezone.utc).isoformat()))
    shutil.copytree(source,destination,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    root=destination/'dataset';history=destination/'construction_history'
    for name,(raw,prov) in evidence.items():
        (root/'evidence'/name).write_bytes(raw)
        (root/'evidence'/(name+'.provenance.json')).write_bytes(encode(prov))
    targets=json.loads((root/'targets.json').read_text(encoding='utf-8'))
    removed={d[0] for d in definitions}
    decisions=[]
    for old,tid,field,name,period,release,label,unit,spec in definitions:
        src=source/'replacement_sources'/name
        provenance=json.loads(src.with_name(name+'.provenance.json').read_text(encoding='utf-8'))
        if hashlib.sha256(src.read_bytes()).hexdigest()!=provenance['sha256']:
            raise ValueError('Replacement source hash mismatch')
        shutil.copy2(src,root/'evidence'/name)
        (root/'evidence'/(name+'.provenance.json')).write_bytes(encode(provenance))
        t=dict(target_id=tid,field=field,geography='United Kingdom',reference_period=period,
            unit=unit,label=label,dataset=spec.get('sheet','Energy Trends 5.5'),
            series_key=dict(geo='UK',freq='M',measure=tid.split('_')[0],adjustment='unadjusted'),
            dimension_labels={},input_multiplier=1,vintage='first_release',
            source_file='evidence/'+name,source_url=provenance['url'],tabular_source=spec,
            calendar_date=release[:10],calendar_url=urls['uk_poultry_calendar.html' if field=='Agriculture' else 'uk_energy_calendar.html'],
            eligibility_status='HOLD',blockers=['Validate release-vintage acquisition and production execution before acceptance.'])
        observations=read_target(src,t)
        if any(p['period']>=period for p in observations):
            raise ValueError('Replacement target already present in the source')
        t['history']=observations[-24:]
        r=datetime.fromisoformat(release);o=r-timedelta(hours=168)
        t['time']=dict(release_utc=r.isoformat(),presentation_utc=o.isoformat(),
            submission_deadline_utc=(o+timedelta(hours=2)).isoformat(),
            scoring_deadline_utc=(r+timedelta(hours=24)).isoformat())
        t['planned_time_evidence']=dict(path='evidence/'+('uk_poultry_calendar.html' if field=='Agriculture' else 'uk_energy_calendar.html'),timezone='Europe/London',earliest_publication_verified=False)
        targets=[t if x['target_id']==old else x for x in targets]
        decisions.append(dict(removed=old,replacement=tid,reason='Original national earliest-publication time unverified; replacement has an official timed calendar and direct source.',history_start=t['history'][0]['period'],history_end=t['history'][-1]['period']))
    # Only remove obsolete generated question/material files in the new copy.
    oldq=json.loads((root/'questions.json').read_text(encoding='utf-8'))
    for q in oldq:
        if q['target_id'] in removed:
            for rel in ('questions/'+q['question_id']+'.json',q['materials']):
                p=root/rel
                if not p.resolve().is_relative_to(root):raise ValueError('Unsafe obsolete output')
                if p.exists():p.unlink()
    (root/'targets.json').write_bytes(encode(targets))
    (root/'replacement_review.json').write_bytes(encode(dict(decisions=decisions,formal_freeze=False)))
    # Keep an independently runnable copy of the source parser with the construction code.
    import pmaf.tabular
    shutil.copy2(pmaf.tabular.__file__,history/'tabular_sources.py')
    buildpath=history/'build.py';text=buildpath.read_text(encoding='utf-8')
    text=text.replace("        if source.suffix=='.json':", "        if 'tabular_source' in t:\n            from tabular_sources import read_target\n            prov=read(source.with_name(source.name+'.provenance.json'))\n            assert hashlib.sha256(raw).hexdigest()==prov['sha256'].lower()\n            observations=read_target(source,t)\n            assert not any(p['period']>=t['reference_period'] for p in observations)\n            assert observations[-24:]==history\n        elif source.suffix=='.json':")
    buildpath.write_text(text,encoding='utf-8')
    import sys
    sys.path.insert(0,str(history))
    spec=importlib.util.spec_from_file_location('replacement_build',buildpath)
    build=importlib.util.module_from_spec(spec);spec.loader.exec_module(build)
    for name,raw in build.generate(root).items():(root/name).write_bytes(raw)
    files={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob('*')) if p.is_file() and p.name!='manifest.json'}
    (root/'manifest.json').write_bytes(encode(dict(kind='selected_scope_snapshot',formal_freeze=False,files=files)))
    (history/'script_inventory.json').write_bytes(encode({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(history.glob('*.py'))}))
    print(json.dumps(dict(candidate=str(destination),replaced_targets=3,questions=32,formal_freeze=False)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('destination');a=p.parse_args();main(a.source,a.destination)
