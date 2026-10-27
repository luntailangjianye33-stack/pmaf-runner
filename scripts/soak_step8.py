"""Continuous offline endurance probe. Never substitutes for a live cloud trial."""
import argparse
import math
from pathlib import Path
import subprocess
import sys
import time

from pmaf.configuration import read_json
from pmaf.operations import atomic_json, now
from pmaf.release import code_inventory


def run(out, hours=72, interval=300):
    if not math.isfinite(hours) or hours<=0 or not math.isfinite(interval) or interval<1:
        raise ValueError('Positive duration and interval >= 1 second required')
    out=Path(out).resolve()
    out.mkdir(parents=True,exist_ok=False)
    repo=Path(__file__).resolve().parents[1]
    pinned=code_inventory(repo)
    started=time.monotonic()
    wall_start=time.time()
    report={'status':'RUNNING','scope':'offline_endurance','started_at_utc':now().isoformat(),
            'requested_hours':hours,'cycles':0,'elapsed_seconds':0,
            'production_72h_verified':False,'code':pinned}
    atomic_json(out/'soak.json',report)
    try:
        while True:
            if pinned!=code_inventory(repo):
                raise ValueError('Code changed during endurance probe')
            cycle=out/f"cycle-{report['cycles']+1:05d}"
            with (out/'process.log').open('a',encoding='utf-8') as log:
                completed=subprocess.run([sys.executable,str(repo/'scripts/check_step8.py'),
                                          '--out',str(cycle)],stdout=log,stderr=log,timeout=900)
            if completed.returncode or read_json(cycle/'result.json')['status']!='PASS':
                raise RuntimeError('Acceptance cycle failed')
            elapsed=time.monotonic()-started
            if abs((time.time()-wall_start)-elapsed)>30:
                raise RuntimeError('Wall clock discontinuity or machine suspension')
            if pinned!=code_inventory(repo):
                raise ValueError('Code changed during endurance probe')
            report.update(cycles=report['cycles']+1,elapsed_seconds=elapsed,
                          last_cycle_at_utc=now().isoformat())
            atomic_json(out/'soak.json',report)
            if elapsed>=hours*3600: break
            time.sleep(min(interval,hours*3600-elapsed))
        report['status']='PASS'
        report['offline_72h_completed']=report['elapsed_seconds']>=72*3600
    except BaseException as error:
        report.update(status='FAILED',error_type=type(error).__name__,elapsed_seconds=time.monotonic()-started)
        raise
    finally:
        report['finished_at_utc']=now().isoformat()
        atomic_json(out/'soak.json',report)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--hours',type=float,default=72)
    p.add_argument('--interval',type=float,default=300)
    a=p.parse_args()
    run(a.out,a.hours,a.interval)
