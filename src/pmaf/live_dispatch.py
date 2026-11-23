"""Deadline-aware dispatch with durable claims and no uncertain-request replay."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import re
from .accounts import digest,json_bytes
from .configuration import read_json,utc_time
from .runtime_plan import EU_MAIN_EXPERIMENT,REGISTERED_EU_EXPERIMENTS,build_plan,prompt_for
from .scheduler import RunnerLock
from .store import immutable


def now(): return datetime.now(timezone.utc).isoformat()


def dispatch_tick(plan, root, execute, *, clock=now, workers=72, executor=None, pending=None):
    """execute(assignment) returns only after storing its own audited response.

    A pre-existing claim with no receipt is an interrupted assignment. It is held
    for operator reconciliation, including the crash-before-send case.
    """
    if type(workers) is not int or not 1<=workers<=192:
        raise ValueError('Invalid concurrency limit')
    root=Path(root)
    if executor is not None and pending is None: raise ValueError('Pending map required')
    if pending is not None:
        for key,future in list(pending.items()):
            if future.done(): future.result();del pending[key]
    counts={'waiting':0,'received':0,'held':0,'missed':0,'existing':0,'running':0}
    with RunnerLock(root):
        immutable(root/'plan.json',json_bytes(plan))
        jobs=[]
        for assignment in plan['assignments']:
            run_id=assignment['run_id']
            if len(run_id)!=64 or any(c not in '0123456789abcdef' for c in run_id):
                raise ValueError('Invalid assignment ID')
            folder=root/'assignments'/run_id
            receipt=folder/'dispatch_receipt.json'
            if pending is not None and run_id in pending:
                counts['running']+=1;continue
            if receipt.exists():
                status=read_json(receipt).get('status')
                counts[status if status in ('held','missed') else 'existing']+=1
                continue
            stamp=clock(); current=utc_time(stamp)
            t=assignment['time']
            if current<utc_time(t['presentation_utc']): counts['waiting']+=1; continue
            if (folder/'claim.json').exists() or (folder/'queued.json').exists():
                run = folder/'run'
                if (run/'started.json').is_file() and read_json(run/'started.json').get('limits',{}).get('narrated'):
                    from .session_workspace import SessionWorkspace
                    SessionWorkspace(run).collect()
                immutable(receipt,json_bytes({'status':'held','reason':'interrupted_claim',
                                             'at_utc':stamp,'run_id':run_id}))
                counts['held']+=1; continue
            if current>=utc_time(t['submission_deadline_utc']) or (current-utc_time(t['presentation_utc'])).total_seconds()>60:
                immutable(receipt,json_bytes({'status':'missed','reason':'dispatch_window_elapsed',
                                             'at_utc':stamp,'run_id':run_id}))
                counts['missed']+=1; continue
            jobs.append(assignment)
        # Each worker claims immediately before execution, not while queued.
        def run(assignment):
            run_id=assignment['run_id']; folder=root/'assignments'/run_id
            stamp=clock()
            if utc_time(stamp)>=utc_time(assignment['time']['submission_deadline_utc']) or (utc_time(stamp)-utc_time(assignment['time']['presentation_utc'])).total_seconds()>60:
                record={'status':'missed','reason':'dispatch_window_elapsed_in_queue'}
            else:
                immutable(folder/'claim.json',json_bytes({'assignment':assignment,'at_utc':stamp}))
                try:
                    result=execute(assignment)
                    received=utc_time(result['received_at_utc'])
                    if not utc_time(assignment['time']['presentation_utc'])<=received<utc_time(assignment['time']['submission_deadline_utc']):
                        raise ValueError('Response outside dispatch window')
                    immutable(folder/'submission.json',json_bytes(result))
                    record={'status':'received','submission_sha256':digest(json_bytes(result))}
                except Exception as error:
                    record={'status':'held','error_type':type(error).__name__}
            record.update(run_id=run_id,at_utc=clock())
            immutable(folder/'dispatch_receipt.json',json_bytes(record))
            return record['status']
        # Sort already pinned by opening and identity; no outcome-based ordering.
        if executor is not None:
            for a in jobs:
                immutable(root/'assignments'/a['run_id']/'queued.json',json_bytes({'at_utc':clock()}))
                pending[a['run_id']]=executor.submit(run,a)
            counts['running']+=len(jobs)
            return counts
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures=[pool.submit(run,a) for a in jobs]
            for future in as_completed(futures): counts[future.result()]+=1
    return counts


def verify_eu_registration(manifest,config,activation,first_opening):
    """Bind the operator's verified OSF receipt without rewriting frozen files."""
    if not all(item.get('content_frozen') is True for item in (manifest,config)):
        raise ValueError('EU study question content is not frozen')
    registration=activation.get('osf_registration',{})
    if not isinstance(registration,dict) or not re.fullmatch(r'[a-z0-9]{5}',registration.get('id','')):
        raise ValueError('A verified OSF registration ID is required')
    if registration.get('dataset_manifest_sha256') != activation.get('dataset_manifest_sha256'):
        raise ValueError('OSF registration references another dataset')
    sealed=utc_time(manifest['content_frozen_at_utc'])
    registered=utc_time(registration['submitted_at_utc'])
    activated=utc_time(activation['frozen_at_utc'])
    if not sealed <= registered <= activated < utc_time(first_opening):
        raise ValueError('OSF registration chronology is invalid')


def verify_activation(dataset, activation):
    """Validate the explicit frozen release, rather than bypassing HOLD flags."""
    root=Path(dataset)
    manifest=read_json(root/'manifest.json')
    config=read_json(root/'experiment.json')
    if config.get('experiment_id') not in REGISTERED_EU_EXPERIMENTS and any(
        item.get('formal_freeze') is not True or item.get('dispatch_enabled') is not True
        for item in (manifest,config)
    ):
        raise ValueError('Dataset is not formally activated')
    plan=build_plan(root)
    if config.get('experiment_id') in REGISTERED_EU_EXPERIMENTS:
        verify_eu_registration(manifest,config,activation,plan['first_opening_utc'])
    if activation.get('dataset_manifest_sha256')!=plan['dataset_manifest_sha256']:
        raise ValueError('Activation references another dataset')
    if activation.get('acceptance_passed') is not True:
        raise ValueError('Deployment acceptance is incomplete')
    if utc_time(activation['frozen_at_utc'])>=utc_time(plan['first_opening_utc']):
        raise ValueError('Activation is too late')
    for assignment in plan['assignments']: prompt_for(root,assignment)
    return plan
