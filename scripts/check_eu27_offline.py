"""Synthetic lifecycle of the sealed EU27 set; no API calls or live activation."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from pmaf.configuration import read_json
from pmaf.accounts import json_bytes
from pmaf.runtime_plan import build_plan,prompt_for
from pmaf.baseline_submission import submit_due
from pmaf.live_dispatch import dispatch_tick,verify_activation
from pmaf.review_policy import fingerprint
from pmaf.live_outcomes import score_submission


def check(data):
    data=Path(data); plan=build_plan(data); qs=read_json(data/'questions.json')
    assert len(qs)==32 and len(plan['assignments'])==192
    assert all(prompt_for(data,a) for a in plan['assignments'])
    seal=read_json(data/'manifest.json')['content_frozen_at_utc']
    # Test-only placeholder in memory, never written as a real registration receipt.
    activation={'dataset_manifest_sha256':plan['dataset_manifest_sha256'],'acceptance_passed':True,
        'frozen_at_utc':seal,'osf_registration':{'id':'test0',
        'dataset_manifest_sha256':plan['dataset_manifest_sha256'],'submitted_at_utc':seal}}
    verify_activation(data,activation)
    try: verify_activation(data,{})
    except ValueError: pass
    else: raise AssertionError('Missing registration accepted')
    with TemporaryDirectory() as tmp:
        received=0
        for stamp in sorted({a['time']['presentation_utc'] for a in plan['assignments']}):
            subset=dict(plan,assignments=[a for a in plan['assignments'] if a['time']['presentation_utc']==stamp])
            def execute(a): return {'received_at_utc':stamp,'value':0.5}
            counts=dispatch_tick(subset,Path(tmp)/stamp[:10],execute,clock=lambda:stamp,workers=6)
            received+=counts['received']
            def no_replay(a): raise AssertionError('replayed')
            again=dispatch_tick(subset,Path(tmp)/stamp[:10],no_replay,clock=lambda:stamp,workers=6)
            assert again['existing']==len(subset['assignments'])
            with patch('pmaf.baseline_submission.now',return_value=stamp):
                submit_due(data,Path(tmp)/'baselines',plan['dataset_manifest_sha256'],
                    activation=activation,preflight=lambda a,s:None)
        assert received==192
        assert len(list((Path(tmp)/'baselines/baseline_submissions').glob('*/receipt.json')))==32
        for q in qs:
            stamp=q['time']['presentation_utc']; x=q['threshold'] if q['threshold'] is not None else 1.0
            submission={'started_at_utc':stamp,'received_at_utc':stamp,
                'value':0.5 if q['forecast_format']=='binary_probability' else x}
            outcome={'value':x,'initial_publication_utc':q['time']['release_utc'],
                'resolved_at_utc':q['time']['release_utc']}
            result=score_submission(q,submission,outcome,q['time']['release_utc'],
                read_json(data/'experiment.json')['end_utc'])
            assert result['score_status']=='scored'
    return {'status':'PASS','scope':'offline synthetic lifecycle; not live acceptance','paid_calls':0,
        'questions':32,'model_assignments':192,'baseline_submissions':32,'restart_no_replay':True,
        'missing_registration_rejected':True,'synthetic_scoring_questions':32,
        'source_review_policy_sha256':fingerprint(),'dataset_manifest_sha256':plan['dataset_manifest_sha256'],
        'production_ready':False}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',type=Path,required=True);p.add_argument('--report',type=Path,required=True)
    a=p.parse_args(); result=check(a.dataset); a.report.write_bytes(json_bytes(result))
    print(json_bytes(result).decode())
