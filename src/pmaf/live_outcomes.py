"""Evidence-bound outcome acceptance and scoring for the English dataset.

Reviewed official outcomes are imported separately from predictions. Pending and
late results remain visible in exports; neither receives a fabricated zero loss.
"""
from pathlib import Path
import csv
import io
from .accounts import digest,json_bytes
from .configuration import read_json,utc_time
from .baselines import baseline_losses
from .score import number
from .aggregate import summarize
from .store import immutable
from .operations import atomic_json
from .live_dispatch import now


def validate_outcome(dataset,question,folder,manifest_sha,stamp):
    folder=Path(folder).resolve();record=read_json(folder/'outcome.json')
    for key,expected in [('dataset_manifest_sha256',manifest_sha),('target_id',question['target_id']),
                         ('unit',question['unit']),('vintage',question['vintage'])]:
        if record[key]!=expected: raise ValueError('Outcome binding mismatch: '+key)
    target=next(t for t in read_json(Path(dataset)/'targets.json') if t['target_id']==question['target_id'])
    if record['reference_period']!=target['reference_period']: raise ValueError('Outcome period mismatch')
    number(record['value'])
    if record['status']!='resolved' or not record['reviewer'] or not record['locator'] or not record['sources']:
        raise ValueError('Outcome requires a reviewed exact source location')
    if not utc_time(record['initial_publication_utc'])<=utc_time(record['resolved_at_utc'])<=utc_time(stamp):
        raise ValueError('Invalid outcome chronology')
    from .national_releases import NATIONAL_KINDS
    from urllib.parse import urlsplit
    kind=target.get('resolution',{}).get('kind')
    allowed=NATIONAL_KINDS.get(kind,{'ec.europa.eu','economy-finance.ec.europa.eu',
                                    'www.gov.uk','assets.publishing.service.gov.uk'})
    for source in record['sources']:
        urls=(source['url'],source.get('final_url',source['url']))
        if any(urlsplit(url).scheme!='https' or urlsplit(url).hostname not in allowed for url in urls):
            raise ValueError('Outcome source must be an approved official source')
        path=(folder/source['path']).resolve()
        if not path.is_relative_to(folder) or digest(path.read_bytes())!=source['sha256']:
            raise ValueError('Outcome evidence changed')
        if not utc_time(record['initial_publication_utc'])<=utc_time(source['acquired_at_utc'])<=utc_time(record['resolved_at_utc']):
            raise ValueError('Evidence acquisition chronology invalid')
    return record


def score_submission(question,submission,outcome,stamp,experiment_end):
    result=dict(score_status='not_scored',score_scope=None,scored_at_utc=None,
                brier_score=None,squared_error=None,normalized_squared_error=None)
    if submission is None: return dict(result,score_reason='unsubmitted')
    if outcome is None: return dict(result,score_reason='unresolved')
    received=utc_time(submission['received_at_utc']);opened=utc_time(submission['started_at_utc'])
    scheduled=utc_time(question['time']['presentation_utc']);closing=utc_time(question['time']['submission_deadline_utc'])
    if not scheduled<=opened<=received<=closing: return dict(result,score_reason='response_window_violation')
    if received>=utc_time(outcome['initial_publication_utc']): return dict(result,score_reason='not_before_publication')
    if not utc_time(stamp)>=max(received,utc_time(outcome['resolved_at_utc'])):
        raise ValueError('Scoring precedes evidence')
    reasons=[]
    if (opened-scheduled).total_seconds()>60: reasons.append('late_opening')
    if abs((utc_time(outcome['initial_publication_utc'])-utc_time(question['time']['release_utc'])).total_seconds())>60:
        reasons.append('publication_time_changed')
    if utc_time(stamp)>min(utc_time(experiment_end),utc_time(question['time']['scoring_deadline_utc'])):
        reasons.append('late_scoring')
    metrics=baseline_losses(question,dict(question_id=question['question_id'],value=submission['value']),outcome['value'])
    return dict(result,**metrics,score_status='scored',score_scope='supplement' if reasons else 'primary',
                score_reason=';'.join(reasons) or None,scored_at_utc=stamp)


def index_retry_receipts(root):
    receipts = {}
    for path in sorted((root/'amendments').glob('*/*/receipt.json')):
        receipts.setdefault(path.parent.name, []).append(path)
    return receipts


def read_retry_submission(assignment, paths, stamp):
    """Select the earliest valid amendment for the original held assignment."""
    run_id = assignment['run_id']
    identity = {key: assignment[key] for key in (
        'experiment_id', 'question_id', 'model_config_id', 'repetition',
        'dataset_manifest_sha256')}
    opening = utc_time(assignment['time']['presentation_utc'])
    deadline = utc_time(assignment['time']['submission_deadline_utc'])
    candidates = []
    invalid = False
    for path in paths:
        try:
            receipt = read_json(path)
            if receipt['status'] != 'received':
                continue
            raw = (path.parent/'submission.json').read_bytes()
            if receipt['retry_of'] != run_id or digest(raw) != receipt['submission_sha256']:
                raise ValueError('Retry receipt binding mismatch')
            source = read_json(path.parent/'submission.json')
            started = utc_time(source['started_at_utc'])
            received = utc_time(source['received_at_utc'])
            if source['identity'] != identity or not opening <= started <= received <= deadline:
                raise ValueError('Retry submission binding or response window mismatch')
            if not received <= utc_time(receipt['at_utc']) <= utc_time(stamp):
                raise ValueError('Retry receipt chronology mismatch')
            if 'received_at_utc' in receipt and utc_time(receipt['received_at_utc']) != received:
                raise ValueError('Retry receipt submission time mismatch')
            value = number(source['value'])
            if assignment['forecast_format'] == 'binary_probability' and not 0 <= value <= 1:
                raise ValueError('Retry probability outside unit interval')
        except (OSError, ValueError, KeyError, TypeError):
            invalid = True
            continue
        candidates.append((received, path, source))
    return (min(candidates, key=lambda item: (item[0], item[1]))[2] if candidates else None), invalid


def export_scores(dataset,root,plan,*,clock=now):
    if (Path(root)/'scoring-frozen.json').exists():
        return {'scoring_frozen': 1}
    dataset,root=Path(dataset),Path(root);stamp=clock();manifest_sha=plan['dataset_manifest_sha256']
    questions={q['question_id']:q for q in read_json(dataset/'questions.json')}
    config=read_json(dataset/'experiment.json');outcomes={};problems={};rows=[]
    for q in questions.values():
        target=q['target_id']
        if target in outcomes: continue
        folder=root/'outcomes'/target
        try:
            outcomes[target]=validate_outcome(dataset,q,folder,manifest_sha,stamp) if (folder/'outcome.json').exists() else None
        except (OSError,ValueError,KeyError,TypeError):
            outcomes[target]=None;problems[target]='invalid_outcome_evidence'
    assignments=list(plan['assignments'])
    retry_receipts = index_retry_receipts(root)
    bases={b['question_id']:b for b in plan['baseline_records']}
    baseline_receipts={}
    for path in (root/'baselines/baseline_submissions').glob('*/receipt.json'):
        r=read_json(path);i=r['identity'];baseline_receipts[(i['question_id'],i['repetition'])]=(path,r)
    for q in questions.values():
        for rep in range(1,config['repetitions_planned']+1):
            assignments.append(dict(question_id=q['question_id'],repetition=rep,
                model_config_id=bases[q['question_id']]['method'],baseline=True))
    for assignment in assignments:
        q=questions[assignment['question_id']];outcome=outcomes[q['target_id']];submission=None;source=None
        if assignment.get('baseline'):
            pair=baseline_receipts.get((q['question_id'],assignment['repetition']))
            if pair:
                path,r=pair;source=r
                if r['status']=='received_pending_publication_validation':
                    if digest((path.parent/'answer.json').read_bytes())!=r['answer_sha256']: raise ValueError('Baseline changed')
                    submission=dict(value=r['value'],started_at_utc=r['started_at_utc'],received_at_utc=r['received_at_utc'])
            run_id=digest(json_bytes(assignment))
        else:
            run_id=assignment['run_id'];folder=root/'dispatch/assignments'/run_id
            if (folder/'dispatch_receipt.json').exists():
                receipt=read_json(folder/'dispatch_receipt.json')
                if receipt['status']=='received':
                    raw=(folder/'submission.json').read_bytes()
                    if digest(raw)!=receipt['submission_sha256']: raise ValueError('Submission changed')
                    source=read_json(folder/'submission.json')
                elif receipt['status']=='held' and run_id in retry_receipts:
                    source, invalid = read_retry_submission(assignment, retry_receipts[run_id], stamp)
                    if invalid: problems['invalid_retry_submission'] = 1
                if receipt['status'] in ('held', 'missed') and source is None:
                    problems['assignment_requires_review'] = 1
                if source is not None:
                    submission=dict(value=source['value'],received_at_utc=source['received_at_utc'],
                        started_at_utc=source['started_at_utc'])
        row=dict(question_id=q['question_id'],model_config_id=assignment['model_config_id'],
            repetition=assignment['repetition'],format=q['forecast_format'],
            resolution_status='resolved' if outcome else 'unresolved',
            resolved_at_utc=outcome['resolved_at_utc'] if outcome else None,
            submission_status='accepted' if submission else 'unsubmitted',
            received_at_utc=submission['received_at_utc'] if submission else None)
        score=score_submission(q,submission,outcome,stamp,config['end_utc'])
        if score['score_status']=='scored':
            evidence=dict(submission_sha256=digest(json_bytes(source)),outcome_sha256=digest(json_bytes(outcome)),
                dataset_manifest_sha256=manifest_sha)
            path=root/'scores'/f'{run_id}.json'
            if path.exists():
                saved=read_json(path)
                if saved['evidence']!=evidence: raise ValueError('Scored evidence changed; explicit amendment required')
                score=saved['score']
            else: immutable(path,json_bytes(dict(evidence=evidence,score=score)))
        row.update(score);rows.append(row)
    report=summarize(rows,deadline_utc=config['end_utc'])
    report.update(at_utc=stamp,issues=problems)
    atomic_json(root/'analysis/summary.json',report)
    atomic_json(root/'analysis/rows.json',rows)
    fields=list(dict.fromkeys(key for row in rows for key in row))
    buffer=io.StringIO(newline='');writer=csv.DictWriter(buffer,fieldnames=fields)
    writer.writeheader();writer.writerows(rows)
    from os import replace
    temporary=root/'analysis/rows.csv.pending'
    temporary.write_text(buffer.getvalue(),encoding='utf-8',newline='')
    replace(temporary,root/'analysis/rows.csv')
    if utc_time(stamp)>=utc_time(config['end_utc']):
        path=root/'analysis/deadline-snapshot.json'
        if not path.exists(): immutable(path,json_bytes(dict(observed_at_utc=stamp,rows=rows,summary=report)))
    return problems


def main():
    """Accept reviewed transcription of already archived official evidence."""
    import argparse,tempfile,shutil
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',type=Path,required=True);p.add_argument('--state',type=Path,required=True)
    p.add_argument('--review',type=Path,required=True)
    args=p.parse_args();record=read_json(args.review)
    questions=read_json(args.dataset/'questions.json')
    matches=[q for q in questions if q['target_id']==record['target_id']]
    if not matches: raise ValueError('Unknown target')
    destination=args.state/'outcomes'/record['target_id']
    if (destination/'outcome.json').exists(): raise ValueError('Outcome already fixed; amendment required')
    record['resolved_at_utc']=now()
    manifest=digest((args.dataset/'manifest.json').read_bytes())
    with tempfile.TemporaryDirectory() as temp:
        check=Path(temp)
        for source in record['sources']:
            origin=(destination/source['path']).resolve()
            if not origin.is_relative_to(destination.resolve()): raise ValueError('Unsafe evidence path')
            target=check/source['path'];target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(origin,target)
        immutable(check/'outcome.json',json_bytes(record))
        validate_outcome(args.dataset,matches[0],check,manifest,now())
    immutable(destination/'outcome.json',json_bytes(record))
    print(json_bytes({'status':'accepted','target_id':record['target_id'],
                      'resolved_at_utc':record['resolved_at_utc']}).decode())


if __name__=='__main__': main()
