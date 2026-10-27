"""Compare an archived official calendar with QB; never invent an exact time."""
import argparse
from pathlib import Path
from pmaf.configuration import read_json, utc_time
from pmaf.operations import sha256, atomic_json
from pmaf.preflight import official_source


def check(experiment, events_path):
    events_path=Path(events_path)
    provenance=read_json(events_path.with_suffix(events_path.suffix+'.provenance.json'))
    if provenance['status']!=200 or provenance['sha256']!=sha256(events_path):
        raise ValueError('Calendar provenance or digest mismatch')
    official_source(provenance['url'], '/eurostat/o/calendars/eventsJson')
    official_source(provenance['final_url'], '/eurostat/o/calendars/eventsJson')
    events=read_json(events_path)
    targets={}
    for p in sorted((Path(experiment)/'qb/accounts').glob('*/account.json')):
        a=read_json(p)
        matches=[e for e in events if str(e.get('recordid'))==str(a['calendar_package_id'])]
        reasons=[]
        if len(matches)!=1: reasons.append('calendar_event_missing_or_ambiguous')
        else:
            e=matches[0]
            if e.get('allDay') is not False: reasons.append('exact_release_time_unverified')
            if e.get('preliminary') is not False: reasons.append('preliminary_release')
            if utc_time(e['start'])!=utc_time(a['time']['scheduled_release_utc']):
                reasons.append('calendar_start_differs_from_qb')
            if a['dataset'] not in e.get('datasetCodes','').split(','):
                reasons.append('calendar_dataset_mismatch')
            months=('January','February','March','April','May','June','July','August',
                    'September','October','November','December')
            year,month=map(int,a['reference_month'].split('-'))
            if e.get('period')!=f'{months[month-1]} {year}':
                reasons.append('calendar_reference_period_mismatch')
        targets[a['release_target_id']]={'reasons':reasons,'calendar_id':a['calendar_package_id']}
    if not targets: raise ValueError('No question accounts found')
    return {'scope':'calendar_comparison_only','status':'HOLD' if any(r['reasons'] for r in targets.values()) else 'MATCH',
            'source_url':provenance['url'],'retrieved_at':provenance.get('retrieved_at'),
            'calendar_sha256':sha256(events_path),'targets':targets,
            'qb_modified':False,'production_ready':False}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--experiment',type=Path,required=True)
    p.add_argument('--events',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    r=check(a.experiment,a.events)
    if a.out.exists(): raise ValueError('Evidence output already exists')
    atomic_json(a.out,r)
    print(r['status'],len(r['targets']))
