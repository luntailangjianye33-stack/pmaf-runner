"""Join target-level source metadata to its frozen question records."""
from pathlib import Path
from .configuration import read_json


def with_resolution(dataset, target, questions=None):
    if questions is None:
        path = Path(dataset)/'questions.json'
        questions = read_json(path) if path.exists() else []
    routes = [q['resolution'] for q in questions
              if q.get('target_id') == target['target_id'] and 'resolution' in q]
    if 'resolution' in target:
        routes.append(target['resolution'])
    if not routes or any(route != routes[0] for route in routes[1:]):
        raise ValueError('Missing or inconsistent frozen resolution metadata')
    return dict(target, resolution=routes[0])
