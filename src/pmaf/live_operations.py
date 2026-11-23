"""Independent official collection, scoring, backups and health metrics.

Run once per minute under systemd. No forecasting API is invoked here.
"""
import argparse
import tempfile
import zipfile
import os
from pathlib import Path
from .accounts import json_bytes,digest
from .configuration import read_json,utc_time
from .operations import Cloud,atomic_json
from .runtime_plan import build_plan
from .scheduler import RunnerLock
from .live_dispatch import now
from .live_collection import collect_due as collect
from .live_outcomes import export_scores
from .live_readiness import inspect_progress,inspect_manual_outcomes
from .live_preflight import collect_early


def snapshot(root,destination):
    """Checkpoint between dispatch batches; caller must own the dispatch lock."""
    root=Path(root).resolve();destination=Path(destination).resolve()
    if destination.is_relative_to(root): raise ValueError('Backup must be outside state')
    destination.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(suffix='.zip',dir=destination);os.close(fd)
    files={}
    try:
        with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED) as z:
            size=0
            for path in sorted(root.rglob('*')):
                if not path.is_file() or path.name.startswith('.pending-') or path.name.endswith('.lock'): continue
                if path.is_symlink() or not path.resolve().is_relative_to(root): raise ValueError('Unsafe backup path')
                raw=path.read_bytes();size+=len(raw)
                if size>512*1024*1024: raise ValueError('Backup size exceeds limit')
                name=path.relative_to(root).as_posix();files[name]=digest(raw);z.writestr(name,raw)
            z.writestr('backup-manifest.json',json_bytes(dict(created_at_utc=now(),files=files,
                recovery='interrupted claims stay held; operator reconciles before any replay')))
        return Path(temp)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def cycle(config,cloud,*,clock=now):
    root=Path(config['state']);dataset=Path(config['dataset']);ops=config['operations']
    issues={};stamp=clock();plan=build_plan(dataset)
    with RunnerLock(root/'operations-lock'):
        progress=inspect_progress(root,plan,stamp)
        issues.update(progress['issues'])
        atomic_json(root/'operations/progress.json',progress)
        try:
            collect_early(dataset,root,plan['dataset_manifest_sha256'],clock=clock)
            for stage in ('24h','1h'):
                for path in (root/'early-checks'/stage/'preflight').glob('*/decision.json'):
                    if read_json(path)['status']!='PASS':issues['early_source_review_required']=1
        except (OSError,ValueError,KeyError,TypeError):issues['early_check_failed']=1
        issues.update(inspect_manual_outcomes(dataset,root,plan,stamp))
        # Manual acquisition leaves pre-opening source checks in live_runtime active.
        if not (root/'manual-outcomes.json').exists():
            collect(dataset,root,plan['dataset_manifest_sha256'],clock=clock)
        for path in (root/'outcomes').glob('*/last-collection.json'):
            record=read_json(path)
            if not (path.parent/'outcome.json').exists() and record['status'] in ('review_required','acquisition_failed'):
                issues['outcome_requires_review']=1
        try: issues.update(export_scores(dataset,root,plan,clock=clock))
        except Exception as exc: issues['scoring_failure']=type(exc).__name__
        try:
            heartbeat=read_json(root/'process-heartbeat.json')
            if not 0<=(utc_time(clock())-utc_time(heartbeat['at_utc'])).total_seconds()<90:
                issues['process_stopped']=1
        except (OSError,ValueError,KeyError): issues['process_stopped']=1
        marker=root/'operations/last-backup.json'
        due=not marker.exists() or (utc_time(stamp)-utc_time(read_json(marker)['at_utc'])).total_seconds()>=ops['backup_seconds']
        if due:
            try:
                with RunnerLock(root/'dispatch'):
                    if any(not (p.parent/'dispatch_receipt.json').exists() for p in (root/'dispatch/assignments').glob('*/queued.json')):
                        raise RuntimeError('Another scheduler owns this experiment')
                    with RunnerLock(root/'baselines'):
                        archive=snapshot(root,ops['backup_dir'])
                record=cloud.upload(archive,ops['bucket'],ops['prefix'].rstrip('/')+'/'+archive.name)
                atomic_json(marker,dict(record,at_utc=clock()))
                # The verified GCS object is the retained backup; this is a temporary zip.
                archive.unlink()
            except RuntimeError as exc:
                # Active batches retain their local logs and checkpoint on completion.
                if str(exc)!='Another scheduler owns this experiment': issues['backup_failed']=type(exc).__name__
            except Exception as exc: issues['backup_failed']=type(exc).__name__
        if not marker.exists() or (utc_time(stamp)-utc_time(read_json(marker)['at_utc'])).total_seconds()>ops['backup_max_age_seconds']:
            issues['backup_stale']=1
        for q in read_json(dataset/'questions.json'):
            if utc_time(q['time']['presentation_utc'])<=utc_time(stamp): continue
            decision=root/'preflight'/q['question_id']/'decision.json'
            if decision.exists() and read_json(decision)['status']!='PASS': issues['preflight_requires_review']=1
        # An intentional scoring freeze is status, not a production failure.
        cloud.publish(ops,{k:v for k,v in issues.items() if k!='scoring_frozen'})
        result=dict(at_utc=clock(),issues=issues,forecast_api_calls=0)
        atomic_json(root/'operations/health.json',result)
        return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',type=Path,required=True)
    args=p.parse_args();cloud=Cloud()
    try: print(json_bytes(cycle(read_json(args.config),cloud)).decode())
    finally: cloud.close()


if __name__=='__main__': main()
