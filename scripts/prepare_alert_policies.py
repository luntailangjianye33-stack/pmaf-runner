"""Generate reviewable Monitoring policies; this script makes no cloud calls."""
import argparse
import json
from pathlib import Path
import re


def policies(project, monitor, channel):
    if not re.fullmatch(r'[a-z0-9_-]+', monitor):
        raise ValueError('Invalid monitor id')
    if not re.fullmatch(r'projects/' + re.escape(project) + r'/notificationChannels/[0-9]+', channel):
        raise ValueError('Expected notification channel in the same project')
    result = {}
    for key in ('unhealthy','heartbeat'):
        f = f'resource.type="global" AND metric.type="custom.googleapis.com/pmaf/{key}" AND metric.labels.monitor_id="{monitor}"'
        condition = {'displayName':key}
        if key == 'heartbeat':
            condition['conditionAbsent'] = {'filter':f,'duration':'300s','trigger':{'count':1}}
        else:
            condition['conditionThreshold'] = {'filter':f,'comparison':'COMPARISON_GT','thresholdValue':0,
                                               'duration':'60s','trigger':{'count':1},
                                               'aggregations':[{'alignmentPeriod':'60s','perSeriesAligner':'ALIGN_MAX'}]}
        result[key] = {'displayName':f'PMAF {monitor} {key}', 'enabled':False,
                       'combiner':'OR','conditions':[condition], 'notificationChannels':[channel],
                       'alertStrategy':{'notificationPrompts':['OPENED']},
                       'documentation':{'mimeType':'text/markdown','content':
                        'PMAF experiment needs attention. Check VM, pmaf service, and last-health.json. '
                        'Do not replay uncertain model requests. Planned maintenance: disable policies first.'}}
    return result


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project',required=True)
    p.add_argument('--monitor-id',required=True)
    p.add_argument('--channel',required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    a.out.mkdir(parents=True,exist_ok=False)
    for name, value in policies(a.project,a.monitor_id,a.channel).items():
        (a.out/(name+'.json')).write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8')
