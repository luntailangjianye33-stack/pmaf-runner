"""Read-only deadline and artifact checks; no model requests or score writes."""
from pathlib import Path
from .accounts import digest
from .configuration import read_json,utc_time


SAFETY_FILES=('live_runtime.py','live_dispatch.py','live_preflight.py','live_operations.py',
              'live_readiness.py','resolution_metadata.py','live_outcomes.py','research_loop.py')


def source_hashes():
    base=Path(__file__).parent
    return {name:digest((base/name).read_text(encoding='utf-8').encode()) for name in SAFETY_FILES}


def require_acceptance(root,plan):
    """The revised EU27 run needs a VM-verified rehearsal of this exact revision."""
    report=read_json(Path(root)/'safety-acceptance.json')
    if (report.get('status')!='PASS' or report.get('vm_verified') is not True
            or report.get('source_manifest_sha256')!=plan['dataset_manifest_sha256']
            or report.get('runner_source_sha256')!=source_hashes()):
        raise ValueError('Safety rehearsal is missing, stale or not VM-verified')


def inspect_manual_outcomes(dataset,root,plan,stamp):
    """Flag missing manual results one hour after release and after the deadline."""
    if not (Path(root)/'manual-outcomes.json').exists():return {}
    at=utc_time(stamp);issues={}
    from .live_outcomes import validate_outcome
    questions=read_json(Path(dataset)/'questions.json')
    for target in read_json(Path(dataset)/'targets.json'):
        release=utc_time(target['time']['release_utc'])
        if (at-release).total_seconds()<3600:continue
        folder=Path(root)/'outcomes'/target['target_id']
        code=None
        if not (folder/'outcome.json').exists():
            code='manual_outcome_overdue' if at>=utc_time(target['time']['scoring_deadline_utc']) else 'manual_outcome_pending'
        else:
            try:
                question=next(q for q in questions if q['target_id']==target['target_id'])
                validate_outcome(dataset,question,folder,plan['dataset_manifest_sha256'],stamp)
            except (OSError,ValueError,KeyError,TypeError,StopIteration):code='manual_outcome_invalid'
        if code:issues[code]=issues.get(code,0)+1
    return issues


def inspect_progress(root,plan,stamp):
    root=Path(root);at=utc_time(stamp);issues={};details=[]
    for a in plan['assignments']:
        opening=utc_time(a['time']['presentation_utc'])
        if at<opening:continue
        folder=root/'dispatch/assignments'/a['run_id']
        receipt=folder/'dispatch_receipt.json';codes=[];status='waiting'
        try:
            record=read_json(receipt) if receipt.exists() else {}
            status=record.get('status','running' if (folder/'claim.json').exists() else 'waiting')
            if status in ('held','missed'):codes.append('assignment_'+status)
            if status=='waiting' and (at-opening).total_seconds()>60:codes.append('dispatch_not_started')
            if status=='received':
                raw=(folder/'submission.json').read_bytes()
                if digest(raw)!=record['submission_sha256']:raise ValueError('Submission hash mismatch')
                read_json(folder/'submission.json')
                if not any(p.stat().st_size and p.read_text(encoding='utf-8').strip()
                           for p in (folder/'run/notes').rglob('*.md')):
                    raise ValueError('Missing Markdown note')
            if at>=utc_time(a['time']['submission_deadline_utc']) and status!='received':
                codes.append('submission_shortfall')
        except (OSError,ValueError,KeyError,TypeError):codes.append('answer_artifacts_missing')
        if codes:
            for code in codes:issues[code]=issues.get(code,0)+1
            details.append(dict(run_id=a['run_id'],status=status,issues=codes))
    return dict(at_utc=stamp,issues=issues,assignments=details)
