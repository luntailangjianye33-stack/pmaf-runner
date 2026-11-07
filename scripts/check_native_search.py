"""One bounded, non-experimental native-search probe per configured model."""
import argparse
import json
from datetime import datetime, timezone
from pmaf.accounts import digest
from pmaf.credentials import from_config
from pmaf.flight_recorder import FlightRecorder
from pmaf.native_search import search_request, decode_search
from pmaf.providers.http import HttpTransport
from pathlib import Path


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--models',type=Path,required=True)
    p.add_argument('--credentials',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--allow-paid-probe',action='store_true')
    p.add_argument('--model',action='append')
    a=p.parse_args()
    if not a.allow_paid_probe: p.error('Explicit paid probe flag required')
    models=json.loads(a.models.read_text(encoding='utf-8'))['models']
    if a.model: models=[m for m in models if m['config_id'] in a.model]
    if not 1<=len(models)<=6: p.error('Select 1..6 models')
    a.out.mkdir(exist_ok=False,parents=True)
    keys=from_config(a.credentials)
    secrets=tuple(keys.get(m['provider']) for m in models)
    results=[]
    for model in models:
        identity=dict(experiment_id='native-search-acceptance',question_id='synthetic-definition',
            model_config_id=model['config_id'],repetition=1,
            dataset_manifest_sha256=digest(a.models.read_bytes()))
        recorder=FlightRecorder(a.out/model['config_id'],identity=identity,secrets=secrets)
        result=dict(config_id=model['config_id'],provider=model['provider'],
                    model=model['api_model_id'],at_utc=datetime.now(timezone.utc).isoformat())
        try:
            wire=search_request(model,'site:ec.europa.eu Eurostat GDP definition',2048)
            response=HttpTransport(enable_paid_calls=True,key_source=keys,recorder=recorder).send(wire,timeout=90)
            result['http_status']=response.status
            evidence=decode_search(wire,response)
            result.update(passed=True,source_count=len(evidence['source_urls']))
        except Exception as error:
            result.update(passed=False,error_type=type(error).__name__)
        result['checkpoint']=recorder.append('checkpoint',data={'acceptance':result['passed']})
        results.append(result)
        (a.out/'summary.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
        print(json.dumps(result),flush=True)
    return 0 if all(r['passed'] for r in results) else 1


if __name__=='__main__': raise SystemExit(main())
