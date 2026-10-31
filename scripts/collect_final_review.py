"""Archive official publication evidence and current availability checks."""
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen

SOURCES = {
    'sts_metadata.html': 'https://ec.europa.eu/eurostat/cache/metadata/en/sts_esms.htm',
    'bcs_metadata.html': 'https://ec.europa.eu/eurostat/cache/metadata/en/ei_bcs_esms.htm',
    'bcs_methodology.html': 'https://economy-finance.ec.europa.eu/economic-forecast-and-surveys/business-and-consumer-surveys/methodology-business-and-consumer-surveys/methodological-concepts_en',
    'bcs_september_annex.pdf': 'https://economy-finance.ec.europa.eu/document/download/67757055-585f-4928-a381-35f3f0dd5b97_en?filename=bcs_2026_09_statistical_annex_en.pdf',
    'german_hatcheries_policy.html': 'https://www.destatis.de/DE/Methoden/Revisionen/_inhalt.html',
    'german_milk_calendar.html': 'https://bmel-statistik.de/agrarmarkt/veroeffentlichungsplan-mvo-ergebnisse',
    'german_energy_metadata.html': 'https://www.smard.de/home/ueber-smard',
    'nim_calendar.html': 'https://www.nim.org/en/consumer-climate',
    'uk_gas_definition.html': 'https://www.gov.uk/government/statistics/gas-section-4-energy-trends',
    'uk_energy_release_policy.html': 'https://www.gov.uk/government/publications/standards-for-official-statistics-published-by-desnz/statistics-release-policy',
    'uk_poultry_latest.html': 'https://www.gov.uk/government/statistics/poultry-and-poultry-meat-statistics',
    'trade_calendar.pdf': 'https://ec.europa.eu/eurostat/documents/6842948/10520689/Release%2BCalendar',
    'industry_example.html': 'https://ec.europa.eu/eurostat/en/web/products-euro-indicators/w/4-15102026-ap',
    'unemployment_example.html': 'https://ec.europa.eu/eurostat/en/web/products-euro-indicators/w/3-01092026-bp',
}


def encode(data):
    return (json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)+'\n').encode()


def main(dataset, output):
    dataset, output = Path(dataset).resolve(), Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    sources = dict(SOURCES)
    targets = json.loads((dataset/'targets.json').read_text(encoding='utf-8'))
    for target in targets:
        if '/api/dissemination/' in target['source_url']:
            sources[target['target_id']+'.json'] = target['source_url']
    p = json.loads((dataset/'evidence/rechecked_euroindicator_events.provenance.json').read_text())
    sources['calendar_current.json'] = p['url']

    def fetch(item):
        name,url=item
        try:
            with urlopen(Request(url,headers={'User-Agent':'PMAF research source verification'}),timeout=45) as response:
                raw=response.read(); final_url=response.url
            (output/name).write_bytes(raw)
            result=dict(name=name,url=url,final_url=final_url,sha256=hashlib.sha256(raw).hexdigest(),
                        acquired_at_utc=datetime.now(timezone.utc).isoformat(),status='retrieved')
        except Exception as exc:
            result=dict(name=name,url=url,status='failed',error=str(exc))
        (output/(name+'.provenance.json')).write_bytes(encode(result))
        return result
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(fetch,sources.items()))
    checks=[]
    for target in targets:
        path=output/(target['target_id']+'.json')
        if path.exists():
            data=json.loads(path.read_text(encoding='utf-8'))
            assert data.get('class')=='dataset',target['target_id']
            assert all(size==1 for key,size in zip(data['id'],data['size']) if key!='time')
            index=data['dimension']['time']['category']['index']
            if isinstance(index,list):index={v:i for i,v in enumerate(index)}
            i=index.get(target['reference_period']);values=data['value']
            value=None if i is None else (values[i] if isinstance(values,list) else values.get(str(i)))
            checks.append(dict(target_id=target['target_id'],period=target['reference_period'],
                               value_present=value is not None,checked_source=str(path.name)))
    (output/'collection.json').write_bytes(encode(dict(sources=results,availability_checks=checks)))
    print(json.dumps(dict(retrieved=sum(x['status']=='retrieved' for x in results),
                          failed=[x['name'] for x in results if x['status']!='retrieved'],availability=checks)))


if __name__=='__main__':main(*sys.argv[1:])
