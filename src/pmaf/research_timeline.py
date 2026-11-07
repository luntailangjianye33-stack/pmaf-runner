"""Print an assignment's recorded public narrative and observed actions in order."""
import argparse
import json
import time
from pathlib import Path


def records(directory, after=0):
    for path in sorted(directory.glob('*.json')):
        if int(path.stem) <= after:
            continue
        event = json.loads(path.read_bytes())
        kind, data = event['kind'], event['data']
        if kind == 'decision_summary':
            actor, detail = 'Forecaster', data.get('text', '')
        elif kind == 'final_answer':
            actor, detail = 'Submission', data
        elif kind == 'model_exposure':
            ref = event['artifacts']['model_text']
            text = (directory.parent/'artifacts'/(ref['sha256']+'.bin')).read_text(encoding='utf-8')
            actor, detail = 'Runner', dict(data, approved_text=text)
        elif kind in ('tool_request', 'source_review', 'model_exposure', 'tool_result',
                      'code_execution', 'error', 'usage', 'run_end'):
            actor, detail = 'Runner', data
        else:
            continue
        line = f"{event['sequence']:03} {event['at_utc']} {actor} [{kind}] {json.dumps(detail, ensure_ascii=False)}"
        yield event['sequence'], kind, line


def timeline(directory):
    return (line for _, _, line in records(directory))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('events', type=Path, help='assignment audit/flight/events directory')
    parser.add_argument('--follow', action='store_true', help='stream new events until run_end')
    args = parser.parse_args()
    if not (args.events / '00000001.json').is_file():
        parser.error('No recorded events at this path')
    last = 0
    while True:
        for last, kind, line in records(args.events, after=last):
            print(line, flush=True)
            if kind == 'run_end':
                return
        if not args.follow:
            return
        time.sleep(0.5)


if __name__ == '__main__':
    main()
