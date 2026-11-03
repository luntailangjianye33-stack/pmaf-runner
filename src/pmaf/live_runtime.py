"""Operational binding of frozen assignments, provider calls and audit records.

Activation and current pre-opening decisions are required independently. A daemon
cannot turn an old content-only freeze or a stale review into permission to send.
"""
import argparse
import signal
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from .accounts import digest,json_bytes
from .configuration import read_json,utc_time
from .credentials import from_config
from .live_dispatch import dispatch_tick,verify_activation,now
from .runtime_plan import NOVEMBER_6_EXPERIMENT, prompt_for
from .research_audit import ResearchAudit
from .research_loop import run_assignment,Limits
from .research_budget import ResearchBudget
from .research_pricing import PricedBudget
from .research_tools import ResearchTools,socket_calculator
from .providers.http import HttpTransport
from .baseline_submission import submit_due
from .operations import atomic_json
from .store import immutable


def opening_decision(root,assignment,stamp):
    """Accept a fresh, evidence-bound pre-opening review for this exact question."""
    path=Path(root)/'preflight'/assignment['question_id']/'decision.json'
    record=read_json(path)
    if record['dataset_manifest_sha256']!=assignment['dataset_manifest_sha256']:
        raise ValueError('Pre-opening review references another dataset')
    if record['question_id']!=assignment['question_id'] or record['status']!='PASS':
        raise ValueError('Pre-opening review is pending or failed')
    checked=utc_time(record['checked_at_utc']); opening=utc_time(assignment['time']['presentation_utc'])
    if not opening-timedelta(minutes=5)<=checked<=utc_time(stamp):
        raise ValueError('Pre-opening review is stale or future-dated')
    if not record['reviewer'] or not record['reason'] or not record['evidence']:
        raise ValueError('Pre-opening review lacks evidence')
    for name,sha in record['evidence'].items():
        source=(path.parent/name).resolve()
        if not source.is_relative_to(path.parent.resolve()) or digest(source.read_bytes())!=sha:
            raise ValueError('Pre-opening evidence changed')
    return record


def verify_narrated_acceptance(plan, activation, report_path):
    if not report_path:
        raise ValueError('Missing narrated acceptance report')
    raw=Path(report_path).read_bytes()
    if digest(raw) != activation.get('narrated_acceptance_sha256'):
        raise ValueError('Acceptance report differs from activation')
    from .configuration import loads
    report=loads(raw)
    expected={(a['model']['provider'],a['model']['api_model_id'],a['model_config_id']) for a in plan['assignments']}
    if not isinstance(report,list) or len(report)!=len(expected):
        raise ValueError('Incomplete narrated model coverage')
    probe = 'forecast-json-markdown-v1' if plan.get('experiment_id') == NOVEMBER_6_EXPERIMENT else 'narrated-iana-chain-v4'
    passed={(r.get('provider'),r.get('api_model_id'),r.get('model_config_id')) for r in report
            if isinstance(r,dict) and r.get('passed') is True and r.get('probe')==probe}
    import re
    images={r.get('document_image') for r in report if isinstance(r,dict)}
    if len(images)!=1 or not re.fullmatch(r'sha256:[0-9a-f]{64}',next(iter(images)) or ''):
        raise ValueError('Missing or inconsistent document worker image')
    if passed != expected:
        raise ValueError('Narrated probe missing, failed, or used a different model')
    return images.pop()


class Runtime:
    def __init__(self,config):
        self.config=config
        self.dataset=Path(config['dataset']).resolve(); self.root=Path(config['state']).resolve()
        self.activation=read_json(config['activation'])
        self.plan=verify_activation(self.dataset,self.activation)
        if digest(json_bytes(config['limits']))!=self.activation['limits_sha256']:
            raise ValueError('Runtime limits changed after activation')
        self.limits=Limits(**config['limits']);self.limits.validate()
        if self.plan['experiment_id'] == NOVEMBER_6_EXPERIMENT and not self.limits.narrated:
            raise ValueError('November 6 registration requires narrated mode')
        if self.limits.narrated and self.plan['repetitions'] != 1:
            raise ValueError('The narrated experiment requires one assignment per model and question')
        self.document_image=None
        if self.limits.narrated:
            self.document_image=verify_narrated_acceptance(self.plan, self.activation, config.get('narrated_acceptance'))
        self.pending={}
        self.executor=ThreadPoolExecutor(max_workers=config['workers'])
        self.keys=from_config(config['credentials'])
        self.budget=ResearchBudget(self.root/'budget',config['budget_limit_micros'])
        immutable(self.root/'runtime-binding.json',json_bytes({
            'configuration':config,'activation_sha256':digest(Path(config['activation']).read_bytes())}))

    def execute(self,assignment):
        opening_decision(self.root,assignment,now())
        folder=self.root/'dispatch/assignments'/assignment['run_id']
        identity={k:assignment[k] for k in ('experiment_id','question_id','model_config_id',
                                          'repetition','dataset_manifest_sha256')}
        audit=ResearchAudit(folder/'audit',identity=identity,
            opening=assignment['time']['presentation_utc'],closing=assignment['time']['submission_deadline_utc'])
        transport=HttpTransport(enable_paid_calls=True,key_source=self.keys,recorder=audit.recorder)
        pricing=PricedBudget(self.budget)
        result=run_assignment(root=folder/'run',audit=audit,model=assignment['model'],
            question_text=prompt_for(self.dataset,assignment),forecast_format=assignment['forecast_format'],
            transport=transport,tool_operation=ResearchTools(audit,calculator=socket_calculator,document_image=self.document_image),reserve=pricing.reserve,
            settle=pricing.settle,limits=self.limits,
            minimal_submission=self.plan['experiment_id']==NOVEMBER_6_EXPERIMENT)
        field='probability' if assignment['forecast_format']=='binary_probability' else 'prediction'
        return dict(result,identity=identity,answer={field:result['value']})

    def tick(self):
        if utc_time(now())>utc_time(read_json(self.dataset/'experiment.json')['end_utc']):
            from .live_outcomes import export_scores
            export_scores(self.dataset,self.root,self.plan)
            return {'at_utc':now(),'status':'evaluation_period_ended','dispatch_enabled':False}
        from .live_preflight import collect_due
        collect_due(self.dataset,self.root,self.plan['dataset_manifest_sha256'])
        # Baseline construction is deterministic; submission uses the actual wall clock.
        baseline=submit_due(self.dataset,self.root/'baselines',self.plan['dataset_manifest_sha256'],
            preflight=lambda assignment,stamp:opening_decision(self.root,assignment,stamp))
        counts=dispatch_tick(self.plan,self.root/'dispatch',self.execute,workers=self.config['workers'],executor=self.executor,pending=self.pending)
        status={'at_utc':now(),'experiment_id':self.plan['experiment_id'],
                'dispatch':counts,'baselines':baseline,'budget_committed_micros':self.budget.committed()}
        atomic_json(self.root/'heartbeat.json',status)
        return status


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,required=True)
    p.add_argument('--check',action='store_true')
    p.add_argument('--once',action='store_true')
    args=p.parse_args();runtime=Runtime(read_json(args.config))
    if args.check:
        print(json_bytes({'status':'activation_inputs_valid','questions':runtime.plan['question_count'],
                          'first_opening_utc':runtime.plan['first_opening_utc'],'api_called':False}).decode())
        return
    stopped=False
    def stop(*args):
        nonlocal stopped
        stopped=True
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    heartbeat_stop=threading.Event()
    def pulse():
        while not heartbeat_stop.is_set():
            atomic_json(runtime.root/'process-heartbeat.json',{'at_utc':now(),'status':'running'})
            heartbeat_stop.wait(10)
    heartbeat=threading.Thread(target=pulse,daemon=True)
    try:
        from .scheduler import RunnerLock
        with RunnerLock(runtime.root/'service-lock'):
            heartbeat.start()
            while not stopped:
                print(json_bytes(runtime.tick()).decode(),flush=True)
                if args.once: break
                for _ in range(10):
                    if stopped: break
                    time.sleep(1)
    finally:
        runtime.executor.shutdown(wait=False,cancel_futures=True)
        heartbeat_stop.set()
        if heartbeat.ident is not None: heartbeat.join(timeout=12)


if __name__=='__main__': main()
