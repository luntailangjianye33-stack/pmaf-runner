"""Offline rehearsal of the supplied 32-question set, with synthetic responses.

No credentials, HTTP requests, production state or activation changes are used.
The staging copy alone gets a synthetic identity/freeze to exercise baseline gates.
"""
import argparse,copy,json,shutil,os
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
from pmaf.accounts import digest,json_bytes
from pmaf.configuration import read_json,utc_time
from pmaf.runtime_plan import build_plan,prompt_for
from pmaf.live_dispatch import dispatch_tick
from pmaf.live_runtime import opening_decision
from pmaf.live_outcomes import main as import_outcome,export_scores
from pmaf.live_readiness import inspect_progress,source_hashes
from pmaf.baseline_submission import submit_due
from pmaf.research_audit import ResearchAudit
from pmaf.research_loop import run_assignment,Limits
from pmaf.providers.http import HttpResult
from pmaf.store import immutable


def write(path,value):immutable(path,json_bytes(value))


class SyntheticTransport:
    """Return provider-specific wire fixtures, never open a socket."""
    def __init__(self,value,calls,fault=None):self.value=value;self.calls=calls;self.fault=fault
    def send(self,wire,**kwargs):
        self.calls.append(wire.provider)
        if self.fault=='timeout':raise TimeoutError('synthetic timeout after request')
        text=json.dumps(dict(action='final',value=self.value,sources=[],markdown='Synthetic rehearsal: supplied history was used.'))
        if wire.provider=='OpenAI':
            body=dict(status='completed',error=None,model=wire.model,output=[dict(type='message',content=[dict(type='output_text',text=text)])],usage=dict(input_tokens=5,output_tokens=5))
        elif wire.provider=='Anthropic':
            body=dict(stop_reason='end_turn',model=wire.model,content=[dict(type='text',text=text)],usage=dict(input_tokens=5,output_tokens=5))
        elif wire.provider=='Google':
            body=dict(modelVersion=wire.model,candidates=[dict(finishReason='STOP',content=dict(parts=[dict(text=text)]))],usageMetadata=dict(promptTokenCount=5,candidatesTokenCount=5))
        else:
            body=dict(model=wire.model,choices=[dict(finish_reason='stop',message=dict(content=text))],usage=dict(prompt_tokens=5,completion_tokens=5))
        return HttpResult(200,json_bytes(body),'SYNTHETIC')


def execute(dataset,state,assignment,stamp,calls,*,fault=None):
    opening_decision(state,assignment,stamp)
    folder=state/'dispatch/assignments'/assignment['run_id']
    identity={k:assignment[k] for k in ('experiment_id','question_id','model_config_id','repetition','dataset_manifest_sha256')}
    audit=ResearchAudit(folder/'audit',identity=identity,opening=assignment['time']['presentation_utc'],
        closing=assignment['time']['submission_deadline_utc'],clock=lambda:stamp)
    q=next(q for q in read_json(dataset/'questions.json') if q['question_id']==assignment['question_id'])
    material=read_json(dataset/q['materials']);last=material['target']['history'][-1]['value']
    value=0.5 if q['forecast_format']=='binary_probability' else last
    transport=SyntheticTransport(value,calls,fault=fault)
    transport.recorder=audit.recorder
    def forbidden(*a,**kw):raise AssertionError('Unexpected external tool call')
    result=run_assignment(root=folder/'run',audit=audit,model=assignment['model'],question_text=prompt_for(dataset,assignment),
        forecast_format=assignment['forecast_format'],transport=transport,tool_operation=forbidden,
        reserve=lambda *a:None,settle=lambda *a:None,limits=Limits(narrated=True),native_search=False,minimal_submission=True)
    return dict(result,identity=identity)


def preflight(state,assignment,stamp,status='PASS'):
    folder=state/'preflight'/assignment['question_id']
    raw=b'OFFLINE SYNTHETIC source check';write_path=folder/'synthetic.txt';immutable(write_path,raw)
    write(folder/'decision.json',dict(question_id=assignment['question_id'],dataset_manifest_sha256=assignment['dataset_manifest_sha256'],
        checked_at_utc=stamp,status=status,reviewer='OFFLINE_SYNTHETIC',reason='Synthetic check only',evidence={'synthetic.txt':digest(raw)}))


def rehearse(source,out):
    source,out=Path(source).resolve(),Path(out).resolve()
    if out.exists() or out.is_relative_to(source) or '/var/lib/pmaf/' in out.as_posix():
        raise ValueError('Use a fresh, separate rehearsal output directory')
    if os.name=='nt' and len(str(out))>60:
        raise ValueError('Use an output path under 60 characters for Windows hard-link artifacts')
    out.mkdir(parents=True);dataset=out/'dataset-SYNTHETIC';shutil.copytree(source,dataset)
    source_hash=digest((source/'manifest.json').read_bytes())
    config=read_json(dataset/'experiment.json');config.update(experiment_id='OFFLINE_REHEARSAL_ONLY',formal_freeze=True,dispatch_enabled=False)
    (dataset/'experiment.json').write_bytes(json_bytes(config))
    frozen=datetime.now(timezone.utc).isoformat()
    manifest=read_json(dataset/'manifest.json');manifest.update(formal_freeze=True,frozen_at_utc=frozen,content_frozen_at_utc=frozen,
        status='SYNTHETIC_TEST_ONLY_NOT_A_RESEARCH_FREEZE')
    manifest['files']['experiment.json']=digest((dataset/'experiment.json').read_bytes())
    (dataset/'manifest.json').write_bytes(json_bytes(manifest))
    plan=build_plan(dataset);state=out/'state-SYNTHETIC';calls=[]
    openings=sorted({a['time']['presentation_utc'] for a in plan['assignments']},key=utc_time)
    for opening in openings:
        selected=[a for a in plan['assignments'] if a['time']['presentation_utc']==opening]
        for a in selected:preflight(state,a,(utc_time(opening)-timedelta(minutes=4)).isoformat())
        stamp=(utc_time(opening)+timedelta(seconds=1)).isoformat()
        dispatch_tick(plan,state/'dispatch',lambda a:execute(dataset,state,a,stamp,calls),clock=lambda:stamp,workers=1)
        with patch('pmaf.baseline_submission.now',return_value=stamp):
            submit_due(dataset,state/'baselines',plan['dataset_manifest_sha256'],preflight=lambda a,s:opening_decision(state,a,s))
    receipts=list((state/'dispatch/assignments').glob('*/dispatch_receipt.json'))
    assert len(receipts)==192 and all(read_json(p)['status']=='received' for p in receipts)
    assert len(list((state/'dispatch/assignments').glob('*/submission.json')))==192
    assert len(list((state/'dispatch/assignments').glob('*/run/notes/*.md')))==192
    before=len(calls)
    dispatch_tick(plan,state/'dispatch',lambda a:(_ for _ in ()).throw(AssertionError('Replay')),clock=lambda:config['end_utc'],workers=1)
    assert len(calls)==before
    for t in sorted(read_json(dataset/'targets.json'),key=lambda t:utc_time(t['time']['release_utc'])):
        folder=state/'outcomes'/t['target_id'];raw=b'SYNTHETIC official table for offline rehearsal'
        immutable(folder/'synthetic.txt',raw)
        release=utc_time(t['time']['release_utc']);acquired=(release+timedelta(minutes=1)).isoformat();resolved=(release+timedelta(minutes=2)).isoformat()
        record=dict(status='resolved',dataset_manifest_sha256=plan['dataset_manifest_sha256'],target_id=t['target_id'],
            unit=t['unit'],vintage=t['vintage'],reference_period=t['reference_period'],value=t['history'][-1]['value']+0.1,
            initial_publication_utc=release.isoformat(),reviewer='OFFLINE_SYNTHETIC',locator='Synthetic fixture, not actual publication',
            sources=[dict(url='https://ec.europa.eu/synthetic-fixture',path='synthetic.txt',sha256=digest(raw),acquired_at_utc=acquired)])
        review=out/'manual-inputs'/f"{t['target_id']}.json";write(review,record)
        with patch('sys.argv',['manual-outcome','--dataset',str(dataset),'--state',str(state),'--review',str(review)]),patch('pmaf.live_outcomes.now',return_value=resolved):import_outcome()
        export_scores(dataset,state,plan,clock=lambda:resolved)
    rows=read_json(state/'analysis/rows.json');assert len(rows)==224 and all(r['score_status']=='scored' for r in rows)
    assert all(r['brier_score']==0.25 for r in rows if r['format']=='binary_probability')
    (state/'scoring-frozen.json').write_bytes(json_bytes({'reason':'test freeze'}))
    old=digest((state/'analysis/rows.json').read_bytes())
    assert export_scores(dataset,state,plan)=={'scoring_frozen':1}
    assert digest((state/'analysis/rows.json').read_bytes())==old
    a=plan['assignments'][0];stamp=(utc_time(a['time']['presentation_utc'])+timedelta(seconds=1)).isoformat();faults={}
    for mode in ('source_hold','timeout','json_write_failure','interrupted_claim'):
        dest=out/'faults'/mode;preflight(dest,a,(utc_time(a['time']['presentation_utc'])-timedelta(minutes=4)).isoformat(),status='HOLD' if mode=='source_hold' else 'PASS')
        if mode=='interrupted_claim':write(dest/'dispatch/assignments'/a['run_id']/'claim.json',{'synthetic_crash':True})
        fault_calls=[]
        def run(a):return execute(dataset,dest,a,stamp,fault_calls,fault='timeout' if mode=='timeout' else None)
        original=immutable
        def fail_final(path,data):
            if path.name=='final.json':raise OSError('Synthetic full disk during final write')
            return original(path,data)
        with patch('pmaf.research_loop.immutable',side_effect=fail_final if mode=='json_write_failure' else original):
            dispatch_tick({'assignments':[a]},dest/'dispatch',run,clock=lambda:stamp,workers=1)
        receipt=read_json(dest/'dispatch/assignments'/a['run_id']/'dispatch_receipt.json');assert receipt['status']=='held'
        count=len(fault_calls);dispatch_tick({'assignments':[a]},dest/'dispatch',run,clock=lambda:stamp,workers=1);assert len(fault_calls)==count
        assert inspect_progress(dest,{'assignments':[a]},stamp)['issues']['assignment_held']==1
        faults[mode]=dict(status='PASS',synthetic_transport_calls=count,automatic_replay_calls=0)
    assert digest((source/'manifest.json').read_bytes())==source_hash
    report=dict(status='PASS',scope='offline_synthetic_rehearsal',source_manifest_sha256=source_hash,
        runner_source_sha256=source_hashes(),vm_verified=False,questions=32,
        assignments=192,baseline_submissions=32,submission_json=192,markdown_notes=192,scored_rows=224,
        synthetic_transport_calls=len(calls),paid_calls=0,faults=faults,source_unchanged=True,
        production_ready=False,limits=['Provider responses, source decisions, clock and outcome values are synthetic.',
        'Production activation, real APIs, notification delivery and VM acceptance are separate checks.'])
    write(out/'report.json',report);print(json.dumps(report))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--dataset',required=True);parser.add_argument('--out',required=True)
    args=parser.parse_args();rehearse(args.dataset,args.out)
