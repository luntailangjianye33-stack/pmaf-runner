"""Bounded live acceptance using a synthetic question, never the experiment set."""
import argparse
import json
from datetime import datetime,timezone,timedelta
from pathlib import Path
from pmaf.accounts import json_bytes,digest
from pmaf.configuration import read_json
from pmaf.credentials import from_config
from pmaf.research_audit import ResearchAudit
from pmaf.research_budget import ResearchBudget
from pmaf.research_pricing import PricedBudget
from pmaf.research_loop import run_assignment,Limits
from pmaf.research_tools import ResearchTools
from pmaf.providers.http import HttpTransport


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--models',type=Path,required=True)
    p.add_argument('--credentials',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--allow-paid-probe',action='store_true')
    p.add_argument('--model',action='append')
    a=p.parse_args()
    if not a.allow_paid_probe: p.error('Paid probe flag required')
    a.out.mkdir(parents=True,exist_ok=False)
    models=read_json(a.models)['models']
    if a.model: models=[m for m in models if m['config_id'] in a.model]
    keys=from_config(a.credentials); budget=ResearchBudget(a.out/'budget',2500*1000000)
    results=[]
    for m in models:
        stamp=datetime.now(timezone.utc); folder=a.out/m['config_id']
        identity=dict(experiment_id='research-integration-acceptance',
            question_id='synthetic-gdp-definition',model_config_id=m['config_id'],
            repetition=1,dataset_manifest_sha256=digest(a.models.read_bytes()))
        audit=ResearchAudit(folder/'audit',identity=identity,opening=stamp.isoformat(),
            closing=(stamp+timedelta(minutes=20)).isoformat())
        transport=HttpTransport(enable_paid_calls=True,key_source=keys,recorder=audit.recorder)
        pricing=PricedBudget(budget)
        question=('This is a synthetic integration test, not an economic forecast. '
            'First use the search tool once with query "site:ec.europa.eu Eurostat GDP definition" '
            'and your own provider backend. If the evidence is approved, return final value 0.5 '
            'and cite its approved event ID. If withheld, return final value 0.5 with empty sources. '
            'Do not search again. Do not use calculation or download in this test.')
        result={'model_config_id':m['config_id'],'at_utc':stamp.isoformat()}
        try:
            response=run_assignment(root=folder/'run',audit=audit,model={
                'provider':m['provider'],'api_model_id':m['api_model_id']},
                question_text=question,forecast_format='binary_probability',transport=transport,
                tool_operation=ResearchTools(audit),reserve=pricing.reserve,settle=pricing.settle,
                limits=Limits(model_calls=4,tool_calls=1,output_tokens=2048))
            reviews=list((audit.root/'events').glob('*/review.json'))
            result.update(passed=bool(reviews) and response['value']==0.5,
                approved_sources=len(response['sources']),reviews=[read_json(x)['classification'] for x in reviews])
        except Exception as error:
            result.update(passed=False,error_type=type(error).__name__)
        result['budget_committed_micros']=budget.committed()
        results.append(result)
        (a.out/'summary.json').write_bytes(json_bytes(results))
        print(json.dumps(result),flush=True)
    return 0 if results and all(r['passed'] for r in results) else 1


if __name__=='__main__': raise SystemExit(main())
