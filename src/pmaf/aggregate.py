"""Deadline snapshots and common-question means from explicit assignment rows.

Each row represents one assigned (forecaster, question, repetition). Unsubmitted
assignments must be present. Compare repetitions separately; never pool them.
"""
import math
from .configuration import utc_time


METRICS = {'binary_probability': 'brier_score',
           'point_conditional_mean': 'normalized_squared_error'}


def summarize(rows, *, deadline_utc):
    deadline = utc_time(deadline_utc)
    identities = [(r['model_config_id'], r['question_id'], r['repetition']) for r in rows]
    if len(identities) != len(set(identities)):
        raise ValueError('Duplicate assigned model/question/repetition')
    question_formats = {}
    for r in rows:
        fmt = r['format']
        if fmt not in METRICS:
            raise ValueError('Unsupported forecast format')
        q = r['question_id']
        if q in question_formats and question_formats[q] != fmt:
            raise ValueError('Question format mismatch')
        question_formats[q] = fmt

    def timely(row, key):
        value = row.get(key)
        return value is not None and utc_time(value) <= deadline

    def resolved(row):
        return row.get('resolution_status') == 'resolved' and timely(row, 'resolved_at_utc')

    def scored(row):
        if not (resolved(row) and row.get('submission_status') == 'accepted'
                and timely(row, 'received_at_utc')
                and row.get('score_status') == 'scored'
                and row.get('score_scope') == 'primary' and timely(row, 'scored_at_utc')):
            return False
        v = row.get(METRICS[row['format']])
        if type(v) not in (int, float) or not math.isfinite(v) or v < 0:
            raise ValueError('Invalid loss in scored row')
        return True

    groups = []
    for fmt, rep in sorted({(r['format'], r['repetition']) for r in rows}):
        selected = [r for r in rows if (r['format'], r['repetition']) == (fmt, rep)]
        models = sorted({r['model_config_id'] for r in selected})
        by_model = {m: [r for r in selected if r['model_config_id'] == m] for m in models}
        valid = {m: {r['question_id']: r for r in records if scored(r)}
                 for m, records in by_model.items()}
        common = set.intersection(*(set(v) for v in valid.values()))
        assignments = {r['question_id'] for r in selected}
        resolved_questions = {r['question_id'] for r in selected if resolved(r)}
        groups.append({'format': fmt, 'repetition': rep, 'metric': METRICS[fmt],
            'comparison_forecasters': models, 'selected_questions': len(assignments),
            'resolved_questions_by_deadline': len(resolved_questions),
            'resolution_rate': len(resolved_questions) / len(assignments),
            'common_question_ids': sorted(common), 'common_question_count': len(common),
            'forecasters': {m: {
                'assigned': len(records), 'scored_by_deadline': len(valid[m]),
                'scoring_rate': len(valid[m]) / len(records),
                'mean_loss': (math.fsum(valid[m][q][METRICS[fmt]] for q in sorted(common))
                              / len(common)) if common else None,
            } for m, records in by_model.items()}})
    return {'deadline_utc': deadline_utc,
            'comparison_policy': 'all_assigned_forecasters_per_format_and_repetition',
            'assignment_rows': len(rows), 'groups': groups}
