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
from .runtime_plan import MINIMAL_NOTE_EXPERIMENTS, NOVEMBER_6_EXPERIMENT, prompt_for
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
    probe = 'forecast-json-markdown-v1' if plan.get('experiment_id') in MINIMAL_NOTE_EXPERIMENTS else 'narrated-iana-chain-v4'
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
        if self.plan['experiment_id'] in MINIMAL_NOTE_EXPERIMENTS and not self.limits.narrated:
            raise ValueError('The selected experiment requires narrated mode')
        if self.limits.narrated and self.plan['repetitions'] != 1:
            raise ValueError('The narrated experiment requires one assignment per model and question')
        from .review_policy import verify_binding
        verify_binding(config,self.activation,
            read_json(config['narrated_acceptance']) if config.get('narrated_acceptance') else None)
        self.document_image=None
        if self.limits.narrated:
            self.document_image=verify_narrated_acceptance(self.plan, self.activation, config.get('narrated_acceptance'))
        from .runtime_plan import EU27_EXPERIMENT
        if self.plan['experiment_id']==EU27_EXPERIMENT:
            from .live_readiness import require_acceptance
            require_acceptance(self.root,self.plan)
        self.pending={}
        self.executor=ThreadPoolExecutor(max_workers=config['workers'])
        self.keys=from_config(config['credentials'])
        self.budget=ResearchBudget(self.root/'budget',config['budget_limit_micros'])
        immutable(self.root/'runtime-binding.json',json_bytes({
            'configuration':config,'activation_sha256':digest(Path(config['activation']).read_bytes())}))

    def execute(self,assignment, *, retry_folder=None):
        opening_decision(self.root,assignment,now())
        folder=retry_folder or self.root/'dispatch/assignments'/assignment['run_id']
        identity={k:assignment[k] for k in ('experiment_id','question_id','model_config_id',
                                          'repetition','dataset_manifest_sha256')}
        audit=ResearchAudit(folder/'audit',identity=identity,
            opening=assignment['time']['presentation_utc'],closing=assignment['time']['submission_deadline_utc'],
            retry_of=assignment['run_id'] if retry_folder else None)
        transport=HttpTransport(enable_paid_calls=True,key_source=self.keys,recorder=audit.recorder)
        pricing=PricedBudget(self.budget)
        result=run_assignment(root=folder/'run',audit=audit,model=assignment['model'],
            question_text=prompt_for(self.dataset,assignment),forecast_format=assignment['forecast_format'],
            transport=transport,tool_operation=ResearchTools(audit,calculator=socket_calculator,document_image=self.document_image),reserve=pricing.reserve,
            settle=pricing.settle,limits=self.limits,
            minimal_submission=self.plan['experiment_id'] in MINIMAL_NOTE_EXPERIMENTS)
        field='probability' if assignment['forecast_format']=='binary_probability' else 'prediction'
        return dict(result,identity=identity,answer={field:result['value']})

    def retry_held(self):
        """Run one separately recorded retry per held assignment in the first session."""
        from .scheduler import RunnerLock
        if self.plan['experiment_id'] != NOVEMBER_6_EXPERIMENT:
            raise ValueError('The first-session amendment applies only to the November 6 experiment')
        first_opening = self.plan['first_opening_utc']
        retry_root = self.root/'amendments/nov06-held-retry-v1'
        with RunnerLock(retry_root):
            selected = []
            for assignment in self.plan['assignments']:
                if (utc_time(assignment['time']['presentation_utc']) != utc_time(first_opening)
                        or assignment['model_config_id'] not in ('anthropic-sonnet','deepseek-flash')):
                    continue
                run_id = assignment['run_id']
                original = self.root/'dispatch/assignments'/run_id/'dispatch_receipt.json'
                if original.is_file() and read_json(original)['status']=='held':
                    selected.append(assignment)
            if len(selected) != 8 or sum(a['model_config_id'] == 'anthropic-sonnet' for a in selected) != 4:
                raise ValueError('Expected four held assignments each for Claude and DeepSeek')
            if (retry_root/'selection.json').exists():
                raise ValueError('The first-session amendment has already been claimed')
            stamp = now()
            if any(utc_time(stamp)>=utc_time(a['time']['submission_deadline_utc']) for a in selected):
                raise ValueError('Original submission deadline elapsed')
            immutable(retry_root/'selection.json',json_bytes({
                'at_utc':stamp,'run_ids':[a['run_id'] for a in selected]}))

            def retry(assignment):
                run_id = assignment['run_id']
                folder = retry_root/run_id
                if (folder/'claim.json').exists():
                    return
                immutable(folder/'claim.json',json_bytes({'retry_of':run_id,'at_utc':now()}))
                try:
                    result = self.execute(assignment,retry_folder=folder)
                    if utc_time(result['received_at_utc'])>=utc_time(assignment['time']['submission_deadline_utc']):
                        raise ValueError('Response outside dispatch window')
                    raw = json_bytes(result)
                    immutable(folder/'submission.json',raw)
                    receipt = {'status':'received','submission_sha256':digest(raw)}
                except Exception as error:
                    receipt = {'status':'held','error_type':type(error).__name__}
                immutable(folder/'receipt.json',json_bytes(dict(receipt,retry_of=run_id,at_utc=now())))
                print(json_bytes(dict(receipt,retry_of=run_id)).decode(),flush=True)

            list(self.executor.map(retry,selected))
            self.executor.shutdown()

    def tick(self):
        from .scheduler import RunnerLockBusy
        try:
            return self._tick()
        except RunnerLockBusy:
            # Operations may briefly hold the dispatch/baseline lock for backup.
            # Keep this process and its in-flight futures alive; retry next tick.
            status = {'at_utc': now(), 'experiment_id': self.plan['experiment_id'],
                      'status': 'waiting_for_shared_lock', 'running': len(self.pending)}
            atomic_json(self.root/'heartbeat.json', status)
            return status

    def _tick(self):
        if utc_time(now())>utc_time(read_json(self.dataset/'experiment.json')['end_utc']):
            from .live_outcomes import export_scores
            export_scores(self.dataset,self.root,self.plan)
            return {'at_utc':now(),'status':'evaluation_period_ended','dispatch_enabled':False}
        from .live_preflight import collect_due
        collect_due(self.dataset,self.root,self.plan['dataset_manifest_sha256'])
        # Baseline construction is deterministic; submission uses the actual wall clock.
        baseline=submit_due(self.dataset,self.root/'baselines',self.plan['dataset_manifest_sha256'],
            activation=self.activation, preflight=lambda assignment,stamp:opening_decision(self.root,assignment,stamp))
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
    p.add_argument('--retry-first-held',action='store_true')
    args=p.parse_args();runtime=Runtime(read_json(args.config))
    if args.check:
        print(json_bytes({'status':'activation_inputs_valid','questions':runtime.plan['question_count'],
                          'first_opening_utc':runtime.plan['first_opening_utc'],'api_called':False}).decode())
        return
    if args.retry_first_held:
        runtime.retry_held()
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
