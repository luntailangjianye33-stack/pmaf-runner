"""Offline acceptance matrix; model calls and publication clocks are simulated."""
import argparse
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from pmaf.operations import atomic_json, backup, restore, sha256
from pmaf.release import code_inventory


CASES = {
    'missing_submission':'test_scheduler.Scheduling.test_missed_presentation_is_not_sent_late',
    'invalid_format':'test_scheduler.Scheduling.test_invalid_normal_response_is_not_retried',
    'publication_postponed':'test_preflight.Preflight.test_schedule_change_and_day_only_hold',
    'source_failure':'test_outcomes.Outcomes.test_acquisition_failure_null_and_reported',
    'budget_exhausted':'test_scheduler.Scheduling.test_budget_is_atomic_across_workers',
    'restart_no_duplicates':'test_scheduler.Scheduling.test_before_on_and_after_window_and_no_duplicate',
    'ambiguous_response':'test_scheduler.Scheduling.test_lost_reply_is_not_retried_and_reservation_retained',
    'provider_contracts':'test_providers.Providers',
}


def run(out):
    out=Path(out).resolve()
    out.mkdir(parents=True,exist_ok=False)
    repo=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(repo/'tests'))
    from test_scheduler import Scheduling

    class EndToEnd(Scheduling):
        def test_export_retained(self):
            self.test_cli_to_outcomes_scores_and_export()
            archive=backup(self.exp,out/'backups')
            restore(archive,out/'end-to-end',sha256(archive))

    log=io.StringIO()
    results={}
    suite=unittest.TestSuite([EndToEnd('test_export_retained')])
    with patch('socket.socket',side_effect=AssertionError('Offline test: network forbidden')):
        r=unittest.TextTestRunner(stream=log,verbosity=2).run(suite)
        results['presentation_to_export']={'passed':r.wasSuccessful(),'tests':r.testsRun}
        for name, test in CASES.items():
            r=unittest.TextTestRunner(stream=log,verbosity=2).run(
                unittest.defaultTestLoader.loadTestsFromName(test))
            results[name]={'passed':r.wasSuccessful(),'tests':r.testsRun}
    record={'status':'PASS' if all(x['passed'] for x in results.values()) else 'FAIL',
            'scope':'offline_synthetic_acceptance','paid_model_calls':0,
            'live_connections_verified':False,'cases':results,'code':code_inventory(repo)}
    (out/'tests.txt').write_text(log.getvalue(),encoding='utf-8')
    atomic_json(out/'result.json',record)
    return record


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    r=run(a.out)
    print(json.dumps({k:v for k,v in r.items() if k!='code'},indent=2))
    raise SystemExit(r['status']!='PASS')
