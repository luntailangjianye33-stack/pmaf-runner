"""Bounded, independent model connectivity test; never uses experimental questions."""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone
from pmaf.credentials import from_config
from pmaf.flight_recorder import FlightRecorder
from pmaf.providers.http import HttpTransport
from pmaf.providers.protocol import build_request, parse_reply
from pmaf.accounts import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--models', required=True, type=Path)
    parser.add_argument('--credentials', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--allow-paid-probe', action='store_true')
    parser.add_argument('--model', action='append', help='Probe only these config IDs')
    args = parser.parse_args()
    if not args.allow_paid_probe:
        parser.error('Explicit paid probe flag required')
    args.out.mkdir(parents=True, exist_ok=False)
    keys = from_config(args.credentials)
    # Redact every configured provider credential if it appears in any response.
    models = json.loads(args.models.read_text(encoding='utf-8'))['models']
    if args.model:
        models = [m for m in models if m['config_id'] in args.model]
        if {m['config_id'] for m in models} != set(args.model):
            raise ValueError('Unknown model config ID')
    secrets = tuple(keys.get(p) for p in {m['provider'] for m in models})
    results = []
    for model in models:
        identity = dict(experiment_id='connectivity-only', question_id='synthetic-ping',
                        model_config_id=model['config_id'], repetition=1,
                        dataset_manifest_sha256=digest(args.models.read_bytes()))
        recorder = FlightRecorder(args.out / model['config_id'], identity=identity, secrets=secrets)
        wire = build_request(model['provider'], model['api_model_id'],
            [{'role':'system','content':'Connectivity check. Follow the requested output exactly.'},
             {'role':'user','content':'Reply with exactly OK.'}], 1024, {})
        result = dict(config_id=model['config_id'], api_model_id=model['api_model_id'],
                      checked_at_utc=datetime.now(timezone.utc).isoformat())
        try:
            response = HttpTransport(enable_paid_calls=True, key_source=keys, recorder=recorder).send(wire, timeout=90)
            reply = parse_reply(wire, response)
            result.update(http_status=response.status, response_model=reply.response_model,
                          usage=reply.usage, parse_error=reply.error,
                          answer_ok=reply.answer.strip()=='OK')
        except Exception as error:
            result.update(error_type=type(error).__name__, answer_ok=False)
        (args.out / (model['config_id']+'.json')).write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result), flush=True)
        results.append(result)
    (args.out/'summary.json').write_text(json.dumps(results,indent=2)+'\n')
    return 0 if all(r['answer_ok'] for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
