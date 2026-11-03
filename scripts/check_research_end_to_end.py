"""Bounded live acceptance using a synthetic question, never the experiment set."""
import argparse
import json
import re
from functools import partial
from datetime import datetime,timezone,timedelta
from pathlib import Path
from pmaf.accounts import json_bytes,digest
from pmaf.configuration import read_json
from pmaf.credentials import from_config
from pmaf.research_audit import ResearchAudit
from pmaf.research_budget import ResearchBudget
from pmaf.research_pricing import PricedBudget
from pmaf.research_loop import run_assignment,Limits
from pmaf.research_tools import ResearchTools, socket_calculator, isolated_python, socket_document, isolated_document
from pmaf.providers.http import HttpTransport
from pmaf.native_search import search_request
from check_document_worker import check as check_document_worker


NARRATED_TASK = """This is an environment check. Search for IANA's Example Domains page.
Fetch or download the official Example Domains help page from its returned source URL. Use the approved
page event ID as a calculation input. Hash the complete supplied page bytes with SHA-256.
Print the integer represented by its first six hexadecimal digits. Submit that integer
and cite the search, page and calculation events. Explain the evidence and uncertainty."""


def verify_narrated(audit, response):
    """Check the actual linked evidence bytes, not the agent's account of its actions."""
    cited = {}
    for ref in response['sources']:
        path, receipt, payload = audit._event(ref)
        if not (path/'delivery.json').is_file() or read_json(path/'review.json')['classification'] != 'allowed':
            return False
        cited[ref] = receipt, payload
    exposures = {}
    acquisitions = {}
    for path in sorted((audit.recorder.root/'events').glob('*.json')):
        event = read_json(path)
        event_id = event['data'].get('event_id')
        if event['kind']=='model_exposure':
            exposures[event_id] = event['sequence']
        elif event['kind']=='download':
            acquisitions[event_id] = event['sequence']
    for ref, (receipt, body) in cited.items():
        if receipt['kind'] not in ('download','fetch') or 'https://www.iana.org/help/example-domains' not in receipt['source_urls']:
            continue
        if not any(r['kind']=='search' and receipt['request']['url'] in r['source_urls']
                   and search in exposures and ref in acquisitions and exposures[search] < acquisitions[ref]
                   for search,(r,_) in cited.items()):
            continue
        page_hash=digest(body)
        expected = int(page_hash[:6],16)
        for calc, output in cited.values():
            if calc['kind'] != 'calculation' or ref not in calc['request']['inputs']:
                continue
            observed = json.loads(output)
            lines=observed['stdout'].strip().splitlines()
            printed=bool(lines and re.fullmatch(r'(?:result\s*[:=]\s*)?'+str(expected),lines[-1].strip(),re.I))
            if (observed['exit_code']==0 and printed
                    and response['value']==expected and observed.get('resources',{}).get('cpu_usec',0)>0
                    and response.get('rationale') and response.get('uncertainty')):
                return True
    return False


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--models',type=Path,required=True)
    p.add_argument('--credentials',type=Path)
    p.add_argument('--out',type=Path)
    p.add_argument('--allow-paid-probe',action='store_true')
    p.add_argument('--estimate-search-reservations',action='store_true',
                   help='print the individual native-search reservation amounts and exit without API calls')
    p.add_argument('--model',action='append')
    p.add_argument('--narrated',action='store_true',help='require search, page acquisition, calculation and a linked submission')
    p.add_argument('--budget-dir',type=Path,help='shared preparation budget ledger')
    p.add_argument('--budget-yen',type=int)
    p.add_argument('--sandbox-socket',type=Path,default=Path('/run/pmaf-calc.sock'),
                   help='calculation worker socket for the candidate under test')
    p.add_argument('--candidate-docker-worker',action='store_true',
                   help='use the candidate isolated Docker worker directly in a staging run')
    a=p.parse_args()
    models=read_json(a.models)['models']
    if a.model: models=[m for m in models if m['config_id'] in a.model]
    if a.estimate_search_reservations:
        for m in models:
            wire=search_request(m,'IANA Example Domains',Limits().output_tokens)
            amount=PricedBudget.reservation_terms(wire)[0]
            print(json.dumps(dict(model=m['config_id'],search_reservation_yen=amount/1_000_000)))
        return 0
    if not a.allow_paid_probe: p.error('Paid probe flag required')
    if not a.credentials or not a.out: p.error('Paid probes require credentials configuration and output directory')
    if a.narrated and (not a.budget_dir or not a.budget_yen or a.budget_yen < 1):
        p.error('Narrated probes require a shared budget directory and positive cumulative yen cap')
    calculator=isolated_python if a.candidate_docker_worker else partial(socket_calculator,socket_path=a.sandbox_socket)
    if a.narrated:
        converter=isolated_document if a.candidate_docker_worker else partial(socket_document,socket_path=a.sandbox_socket)
        document_image=check_document_worker(converter)
        # Check the worker version before purchasing a single provider request.
        first=json.loads(calculator("from pathlib import Path\nPath('notes/check.md').write_text('323')",{},workspace={}))
        receipt=json.loads(calculator("from pathlib import Path\nprint(Path('notes/check.md').read_text())",{},
                                      workspace=first['workspace']))
        if receipt['exit_code'] or receipt['stdout'].strip()!='323' or not receipt.get('resources',{}).get('cpu_usec'):
            p.error('Candidate worker did not return a measured calculation receipt')
    a.out.mkdir(parents=True,exist_ok=False)
    keys=from_config(a.credentials); budget=ResearchBudget(a.budget_dir or a.out/'budget',(a.budget_yen or 2500)*1000000)
    results=[]
    for m in models:
        stamp=datetime.now(timezone.utc); folder=a.out/m['config_id']
        identity=dict(experiment_id='research-integration-acceptance',
            question_id='iana-page-checksum' if a.narrated else 'synthetic-gdp-definition',model_config_id=m['config_id'],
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
        if a.narrated:
            result.update(probe='narrated-iana-chain-v4',document_image=document_image,provider=m['provider'],api_model_id=m['api_model_id'])
        try:
            response=run_assignment(root=folder/'run',audit=audit,model={
                'provider':m['provider'],'api_model_id':m['api_model_id']},
                question_text=NARRATED_TASK if a.narrated else question,
                forecast_format='point' if a.narrated else 'binary_probability',transport=transport,
                tool_operation=ResearchTools(audit,calculator=calculator,document_converter=converter) if a.narrated else ResearchTools(audit),
                reserve=pricing.reserve,settle=pricing.settle,
                limits=Limits(narrated=True) if a.narrated else Limits(model_calls=4,tool_calls=1,output_tokens=2048))
            reviews=list((audit.root/'events').glob('*/review.json'))
            result.update(passed=verify_narrated(audit,response) if a.narrated else bool(reviews) and response['value']==0.5,
                approved_sources=len(response['sources']),reviews=[read_json(x)['classification'] for x in reviews])
        except Exception as error:
            result.update(passed=False,error_type=type(error).__name__)
        result['budget_committed_micros']=budget.committed()
        results.append(result)
        (a.out/'summary.json').write_bytes(json_bytes(results))
        print(json.dumps(result),flush=True)
    return 0 if results and all(r['passed'] for r in results) else 1


if __name__=='__main__': raise SystemExit(main())
