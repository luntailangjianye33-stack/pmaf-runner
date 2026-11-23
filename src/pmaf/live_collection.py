"""Archive scheduled official releases and resolve supported Eurostat tables.

Other official formats enter the reviewed-transcription queue specified in the
protocol. Acquisition retries stop at the question's resolution deadline.
"""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urljoin,urlsplit
import uuid
from .national_releases import (AGRESTE_ARCHIVE, NATIONAL_KINDS, agreste_release_links,
                                czso_release_url, public_calendar_snapshot, workbook_links)
from .accounts import digest,json_bytes
from .configuration import read_json,utc_time
from .public_research import fetch_public
from .resolve import inspect_release
from .store import immutable
from .operations import atomic_json
from .live_dispatch import now
from .resolution_metadata import with_resolution


class Links(HTMLParser):
    def __init__(self): super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a':
            href=dict(attrs).get('href')
            if href: self.links.append(href)


def collect_target(dataset,root,target,manifest_sha,*,fetch=fetch_public,clock=now):
    root=Path(root);target_id=target['target_id'];at=clock()
    out=root/'outcomes'/target_id
    if (out/'outcome.json').exists(): return 'resolved'
    folder=out/'acquisitions'/uuid.uuid4().hex;folder.mkdir(parents=True)
    sources=[]
    def acquire(name,url,*,allowed=None,redact=False):
        raw,mime,route=fetch(url,timeout=45,max_bytes=10*1024*1024)
        if allowed and any(urlsplit(u).scheme!='https' or urlsplit(u).hostname not in allowed for u in route):
            raise ValueError('Unofficial document redirect')
        if redact:
            import re
            raw=public_calendar_snapshot(raw)
            route=[re.split(r'(?:;|%3B)jsessionid', u, flags=re.I)[0] for u in route]
        immutable(folder/name,raw)
        source=dict(url=url,final_url=route[-1],route=route,path=(folder/name).relative_to(out).as_posix(),
                    acquired_at_utc=clock(),sha256=digest(raw),content_type=mime)
        sources.append(source);immutable(folder/(name+'.provenance.json'),json_bytes(source))
        return raw,source
    status='review_required';error=None
    try:
        target=with_resolution(dataset,target)
        kind=target['resolution'].get('kind')
        if kind in NATIONAL_KINDS:
            hosts=NATIONAL_KINDS[kind]
            agreste=kind=='reviewed_manual_agreste_workbook'
            if agreste:
                raw,_=acquire('index.html',AGRESTE_ARCHIVE,allowed=hosts,redact=True)
                issues=agreste_release_links(target,raw)
            else:
                issues=[czso_release_url(target['reference_period'])]
            for i,url in enumerate(issues[:5]):
                release,source=acquire(f'release-{i}.html',url,allowed=hosts,redact=agreste)
                for j,document in enumerate(workbook_links(target,release,source['final_url'])[:5]):
                    acquire(f'release-{i}-workbook-{j}.xlsx',document,allowed=hosts)
        else:
            raw,index_source=acquire('index.html',target['resolution']['entrypoint'])
        if kind not in NATIONAL_KINDS:
            parser=Links();parser.feed(raw.decode('utf-8'))
            links=list(dict.fromkeys(urljoin(index_source['final_url'],href) for href in parser.links))
        if target['publisher']=='Eurostat':
            date=utc_time(target['time']['release_utc']).strftime('%d%m%Y')
            links=[url for url in links if '/products-euro-indicators/w/' in url and '-'+date+'-' in url]
            matches=[]
            for i,url in enumerate(links[:30]):
                # Canonical equivalent accepted by the existing strict resolver.
                canonical=url.replace('/eurostat/en/web/','/eurostat/web/')
                if urlsplit(canonical).hostname!='ec.europa.eu': continue
                raw,source=acquire(f'release-{i}.html',canonical)
                if kind=='reviewed_official_release_table':
                    # The latest EU27 protocol requires reviewed table identification.
                    # Never apply a historical parser/offset or latest-API substitute.
                    continue
                account=dict(dataset=target['dataset'],series_key=target['series_key'],
                    reference_month=target['reference_period'],unit=target['unit'],
                    resolution=dict(target['resolution'],unit=target['unit'],vintage=target['vintage']))
                try: extracted=inspect_release(folder/f'release-{i}.html',account,source['final_url'].replace('/eurostat/en/web/','/eurostat/web/'))
                except (ValueError,KeyError,IndexError,TypeError): continue
                matches.append((extracted,source))
            if len(matches)==1:
                extracted,source=matches[0]
                record=dict(status='resolved',dataset_manifest_sha256=manifest_sha,target_id=target_id,
                    unit=target['unit'],vintage=target['vintage'],reference_period=target['reference_period'],
                    value=extracted['value'],initial_publication_utc=extracted['publisher_declared_publication_utc'],
                    resolved_at_utc=clock(),reviewer='strict-eurostat-release-parser-v1',locator=extracted,
                    sources=[source],publication_time_basis='publisher-declared, not earliest-worldwide proof')
                immutable(out/'outcome.json',json_bytes(record));status='resolved'
            else: status='review_required' if kind=='reviewed_official_release_table' else 'official_release_not_yet_resolved'
        elif kind not in NATIONAL_KINDS:
            allowed={'assets.publishing.service.gov.uk','economy-finance.ec.europa.eu','ec.europa.eu'}
            documents=[u for u in links if urlsplit(u).hostname in allowed and any(
                term in u.lower() for term in ('.xlsx','.ods','statistical_annex','.pdf'))]
            for i,url in enumerate(documents[:12]): acquire(f'document-{i}.bin',url)
    except Exception as exc: error=type(exc).__name__;status='acquisition_failed'
    record=dict(target_id=target_id,status=status,at_utc=at,finished_at_utc=clock(),error_type=error,sources=sources)
    immutable(folder/'receipt.json',json_bytes(record));atomic_json(out/'last-collection.json',record)
    return status


def collect_due(dataset,root,manifest_sha,*,clock=now):
    at=utc_time(clock());results={}
    for t in read_json(Path(dataset)/'targets.json'):
        if not utc_time(t['time']['release_utc'])<=at<=utc_time(t['time']['scoring_deadline_utc']): continue
        path=Path(root)/'outcomes'/t['target_id']/'last-collection.json'
        if path.exists() and (at-utc_time(read_json(path)['finished_at_utc'])).total_seconds()<900: continue
        results[t['target_id']]=collect_target(dataset,root,t,manifest_sha,clock=clock)
    return results
