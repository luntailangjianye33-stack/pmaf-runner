"""Fresh official-source checks for the frozen English evaluation set.

Eurostat's all-day date is combined with the separately archived official 11:00
Luxembourg release policy. Unsupported source mappings produce a review request.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import calendar
import re
from html import unescape
from urllib.parse import urljoin,urlsplit
from .live_collection import Links
from .tabular import read_target
import uuid
from .national_releases import (
    AGRESTE_CALENDAR, AGRESTE_HOSTS, AGRESTE_LISTING, AGRESTE_SERIES, CZSO_ARCHIVE, CZSO_HOSTS,
    agreste_listing_status, agreste_schedule_matches, agreste_series_status, czso_latest_announcement_matches,
    czso_policy_matches, czso_release_url, public_calendar_snapshot, workbook_links,
)
from .accounts import digest,json_bytes
from .configuration import read_json,loads,utc_time
from .public_research import fetch_public
from .operations import atomic_json
from .store import immutable
from .resolution_metadata import with_resolution


def eurostat_decision(target,events,data,stamp):
    matches=[x for x in events if str(x.get('recordid'))==str(target['calendar_record_id'])]
    if len(matches)!=1: return 'calendar_missing_or_ambiguous'
    event=matches[0]
    if event.get('preliminary') is not False: return 'calendar_preliminary'
    date=event.get('start','')[:10]
    expected=utc_time(target['time']['release_utc'])
    if date!=target['calendar_date']: return 'release_date_changed'
    if event.get('allDay') is True:
        policy=target.get('planned_time_evidence',{})
        if (policy.get('timezone'),policy.get('local_time'))!=('Europe/Luxembourg','11:00:00'):
            return 'release_time_policy_missing'
        scheduled=datetime.fromisoformat(date+'T11:00:00').replace(tzinfo=ZoneInfo('Europe/Luxembourg'))
    elif event.get('allDay') is False:
        scheduled=utc_time(event['start'])
    else: return 'release_time_unknown'
    if scheduled!=expected or scheduled<=utc_time(stamp): return 'release_time_changed'
    codes=event.get('datasetCodes','').split(',')
    flash_mapping=(target['dataset']=='prc_hicp_minr' and target.get('resolution',{}).get('kind')=='hicp_flash'
                   and 'prc_hicp_fp' in codes and event.get('title')=='Flash estimate inflation euro area')
    if target['dataset'] not in codes and not flash_mapping: return 'calendar_series_mismatch'
    y,m=map(int,target['reference_period'].split('-'))
    period=event.get('period','')
    monthly_label=period.split(' - ')[0].replace('Sept ', 'September ')
    if monthly_label!=f'{calendar.month_name[m]} {y}': return 'calendar_period_mismatch'
    return statistics_decision(target,data)


def statistics_decision(target,data):
    if data.get('class')!='dataset' or data.get('version')!='2.0': return 'statistics_format_changed'
    if set(data['id'])!=set(target['series_key'])|{'time'}: return 'statistics_dimensions_changed'
    for key,size in zip(data['id'],data['size']):
        index=data['dimension'][key]['category']['index']
        if isinstance(index,list): index={v:i for i,v in enumerate(index)}
        if sorted(index.values())!=list(range(size)): return 'statistics_index_invalid'
        if key!='time' and (size!=1 or index!={target['series_key'][key]:0}):
            return 'statistics_target_mismatch'
    index=data['dimension']['time']['category']['index']
    if isinstance(index,list): index={v:i for i,v in enumerate(index)}
    values=data['value']
    present=lambda i: values[i] if isinstance(values,list) else values.get(str(i))
    if any(period>=target['reference_period'] and present(i) is not None for period,i in index.items()):
        return 'target_or_later_value_already_available'
    if not any(present(i) is not None for i in index.values()): return 'statistics_history_empty'
    return None


def uk_calendar_decision(target,raw,stamp):
    text=' '.join(unescape(re.sub(r'<[^>]+>',' ',raw.decode('utf-8'))).split())
    if target['publisher']=='UK Defra':
        matches=re.findall(r'next release of this notice is at (\d{2}:\d{2}) on [A-Za-z]+, (\d{1,2} [A-Za-z]+ \d{4})',text)
        dates=[datetime.strptime(d+' '+t,'%d %B %Y %H:%M') for t,d in matches]
    else:
        matches=re.findall(r'(\d{1,2} [A-Za-z]+ \d{4}) (\d{1,2}:\d{2}[ap]m) \(confirmed\)',text)
        dates=[datetime.strptime(d+' '+t,'%d %B %Y %I:%M%p') for d,t in matches]
    dates={d.replace(tzinfo=ZoneInfo('Europe/London')) for d in dates}
    if len(dates)!=1 or next(iter(dates))!=utc_time(target['time']['release_utc']):
        return 'release_time_missing_or_changed'
    if next(iter(dates))<=utc_time(stamp): return 'release_already_due'
    return None


def uk_workbook_links(target,raw):
    parser=Links();parser.feed(raw.decode('utf-8'))
    kind=target['resolution']['kind']
    patterns={'uk_gas_xlsx':r'/ET[_ ]4\.2[^/]*\.xlsx$',
              'uk_electricity_xlsx':r'/ET[_ ]5\.5[^/]*\.xlsx$'}
    if kind=='uk_poultry_ods':
        pattern=r'/Hatcheries_dataset_[^/]*\.ods$' if target['dataset']=='UK_Placings_Monthly' else r'/Poultry_slaughter_dataset_[^/]*\.ods$'
    else: pattern=patterns[kind]
    links={urljoin(target['resolution']['entrypoint'],u) for u in parser.links}
    return sorted(u for u in links if urlsplit(u).hostname=='assets.publishing.service.gov.uk' and re.search(pattern,urlsplit(u).path,re.I))


def check_target(dataset,root,target,questions,manifest_sha,*,fetch=fetch_public,clock=None):
    clock=clock or (lambda:datetime.now(timezone.utc).isoformat())
    folder=Path(root)/'preflight-evidence'/target['target_id']/uuid.uuid4().hex
    folder.mkdir(parents=True)
    files={};reason='manual_source_review_required'
    def acquire(name,url,*,allow_missing=False,redact=False,allowed=None):
        try:
            raw,mime,route=fetch(url,max_bytes=10*1024*1024,timeout=15 if allowed else 45)
        except ValueError as exc:
            if not allow_missing or str(exc) != 'Source HTTP status 404':
                raise
            raw,mime,route=json_bytes({'requested_url':url,'http_status':404}), 'application/json', [url]
        if allowed and any(urlsplit(u).scheme!='https' or urlsplit(u).hostname not in allowed for u in route):
            raise ValueError('Unofficial source redirect')
        if redact:
            raw=public_calendar_snapshot(raw)
            # Some public pages issue a transient JSF session in redirect paths.
            route=[re.split(r'(?:;|%3B)jsessionid', u, flags=re.I)[0] for u in route]
        immutable(folder/name,raw);files[name]=digest(raw)
        immutable(folder/(name+'.provenance.json'),json_bytes(dict(url=url,route=route,
            acquired_at_utc=clock(),sha256=files[name],content_type=mime)))
        return raw
    try:
        target=with_resolution(dataset,target,questions)
        if target['publisher']=='Eurostat':
            events=loads(acquire('calendar.json',target['calendar_url']).decode('utf-8'))
            data=loads(acquire('statistics.json',target['source_url']).decode('utf-8'))
            policy=target['planned_time_evidence']['path']
            raw=(Path(dataset)/policy).read_bytes()
            if digest(raw)!=read_json(Path(dataset)/'manifest.json')['files'][policy]:
                raise ValueError('Frozen release policy changed')
            immutable(folder/'time-policy.html',raw);files['time-policy.html']=digest(raw)
            reason=eurostat_decision(target,events,data,clock())
        elif target['publisher'].startswith('UK '):
            calendar_raw=acquire('calendar.html',target['calendar_url'])
            reason=uk_calendar_decision(target,calendar_raw,clock())
            index=acquire('index.html',target['resolution']['entrypoint'])
            links=uk_workbook_links(target,index)
            if len(links)!=1: reason=reason or 'workbook_missing_or_ambiguous'
            else:
                suffix=urlsplit(links[0]).path.rsplit('.',1)[-1]
                acquire('statistics.'+suffix,links[0])
                history=read_target(folder/('statistics.'+suffix),target)
                if not history: reason=reason or 'statistics_history_empty'
                elif any(r['period']>=target['reference_period'] for r in history):
                    reason=reason or 'target_or_later_value_already_available'
        elif target['publisher']=='European Commission, DG ECFIN':
            policy=target['planned_time_evidence']
            current=acquire('calendar.pdf',policy['url'])
            expected=read_json(Path(dataset)/'manifest.json')['files'][policy['path']]
            if digest(current)!=expected: reason='ecfin_calendar_changed_requires_review'
            else: reason=None
            acquire('index.html',target['resolution']['entrypoint'])
            data=loads(acquire('statistics.json',target['source_url']).decode('utf-8'))
            reason=reason or statistics_decision(target,data)
        elif target.get('resolution',{}).get('kind') == 'reviewed_manual_agreste_workbook':
            current=acquire('calendar.html',AGRESTE_CALENDAR,redact=True,allowed=AGRESTE_HOSTS)
            listing=acquire('index.html',AGRESTE_LISTING,redact=True,allowed=AGRESTE_HOSTS)
            previous=target['resolution']['example_release_url']
            known=acquire('known-issue.html',previous,redact=True,allowed=AGRESTE_HOSTS)
            if not agreste_schedule_matches(target,current):
                reason='agreste_schedule_missing_or_changed'
            elif len(workbook_links(target,known,previous)) != 1:
                reason='agreste_source_layout_changed'
            else:
                reason=agreste_listing_status(target,listing)
                if reason is None:
                    archive=acquire('statistics.zip',AGRESTE_SERIES,allowed=AGRESTE_HOSTS)
                    reason=agreste_series_status(target,archive)
        elif target.get('resolution',{}).get('kind') == 'reviewed_manual_czso_first_release_annex':
            calendar_path='evidence/czso/release_calendar.pdf'
            expected=read_json(Path(dataset)/'manifest.json')['files'][calendar_path]
            pdf=acquire('calendar.pdf',target['calendar_url'],allowed=CZSO_HOSTS)
            policy=acquire('time-policy.html','https://csu.gov.cz/providing-of-news-releases',allowed=CZSO_HOSTS)
            acquire('archive.html',CZSO_ARCHIVE,allowed=CZSO_HOSTS)
            release=acquire('target-status.json',czso_release_url(target['reference_period']),allow_missing=True,allowed=CZSO_HOSTS)
            y,m=map(int,target['reference_period'].split('-'))
            previous=f'{y if m>1 else y-1}-{m-1 if m>1 else 12:02}'
            latest=acquire('preceding-issue.html',czso_release_url(previous),allowed=CZSO_HOSTS)
            if not czso_policy_matches(target,pdf,policy,expected):
                reason='czso_schedule_or_policy_changed'
            elif not release.startswith(b'{') or loads(release).get('http_status') != 404:
                reason='target_release_already_available'
            elif not czso_latest_announcement_matches(target,latest):
                reason='czso_next_release_missing_or_changed'
            else: reason=None
        else: reason='unsupported_publisher'
    except Exception as exc:
        reason='source_check_failed:'+type(exc).__name__
    checked=clock()
    immutable(folder/'assessment.json',json_bytes(dict(target_id=target['target_id'],
        status='PASS' if reason is None else 'HOLD',reason=reason,checked_at_utc=checked,
        evidence=files,scope='named official sources; worldwide absence is not asserted')))
    for q in questions:
        dest=Path(root)/'preflight'/q['question_id'];dest.mkdir(parents=True,exist_ok=True)
        # Each decision references an immutable acquisition directory under itself.
        local=dest/folder.name;local.mkdir()
        copied={}
        for name in files:
            raw=(folder/name).read_bytes();immutable(local/name,raw)
            copied[f'{folder.name}/{name}']=digest(raw)
        record=dict(question_id=q['question_id'],dataset_manifest_sha256=manifest_sha,
            status='PASS' if reason is None else 'HOLD',checked_at_utc=checked,
            reviewer='official-source-rules-v1',reason=reason or 'official_calendar_unchanged_and_target_absent',
            evidence=copied)
        immutable(local/'decision.json',json_bytes(record))
        atomic_json(dest/'decision.json',record)
    return reason


def collect_due(dataset,root,manifest_sha,*,clock=None):
    clock=clock or (lambda:datetime.now(timezone.utc).isoformat())
    at=utc_time(clock());qs=read_json(Path(dataset)/'questions.json');jobs=[]
    for target in read_json(Path(dataset)/'targets.json'):
        remaining=(utc_time(target['time']['presentation_utc'])-at).total_seconds()
        if not 180<=remaining<=300: continue
        selected=[q for q in qs if q['target_id']==target['target_id']]
        marker=Path(root)/'preflight'/selected[0]['question_id']/'decision.json'
        if marker.exists() and (at-utc_time(read_json(marker)['checked_at_utc'])).total_seconds()<120: continue
        jobs.append((target,selected))
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip((t['target_id'] for t,q in jobs),pool.map(
            lambda pair:check_target(dataset,root,*pair,manifest_sha,clock=clock),jobs)))


def collect_early(dataset,root,manifest_sha,*,clock=None):
    """Check at T-24h and T-1h, separate from the mandatory T-5min decision."""
    clock=clock or (lambda:datetime.now(timezone.utc).isoformat())
    at=utc_time(clock());questions=read_json(Path(dataset)/'questions.json');jobs=[]
    for target in read_json(Path(dataset)/'targets.json'):
        remaining=(utc_time(target['time']['presentation_utc'])-at).total_seconds()
        if not 300<remaining<=86400:continue
        stage='1h' if remaining<=3600 else '24h'
        destination=Path(root)/'early-checks'/stage
        selected=[q for q in questions if q['target_id']==target['target_id']]
        marker=destination/'preflight'/selected[0]['question_id']/'decision.json'
        if marker.exists():
            old=read_json(marker)
            if old['status']=='PASS':continue
            if (at-utc_time(old['checked_at_utc'])).total_seconds()<900:continue
        jobs.append((target,selected,destination))
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(zip((t['target_id'] for t,q,d in jobs),pool.map(
            lambda job:check_target(dataset,job[2],job[0],job[1],manifest_sha,clock=clock),jobs)))
