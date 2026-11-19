"""Build a verified, non-dispatching assignment plan from the English dataset."""
import argparse
from datetime import timedelta
from pathlib import Path
from .accounts import digest, json_bytes
from .baselines import prepare
from .configuration import read_json, utc_time
from .providers.protocol import endpoint
from .store import immutable


# This registered experiment requires the narrated interface even if a legacy
# runtime configuration is supplied. Older releases keep their original contract.
NOVEMBER_6_EXPERIMENT = 'pmaf_multidomain_32_20261106'
EU_MAIN_EXPERIMENT = 'pmaf_eu_multidomain_32_20261120'
EU27_EXPERIMENT = 'pmaf_eu27_only_20261120'
REGISTERED_EU_EXPERIMENTS = {EU_MAIN_EXPERIMENT, EU27_EXPERIMENT}
MINIMAL_NOTE_EXPERIMENTS = {NOVEMBER_6_EXPERIMENT, *REGISTERED_EU_EXPERIMENTS}
FINAL_VALUE_WORDING = {
    'binary_probability': (
        'Return one JSON object with a probability field between 0 and 1.',
        'Submit a finite probability between 0 and 1 in the final action value.'),
    'point_conditional_mean': (
        'Return one JSON object with a prediction field containing a finite number in the stated unit.',
        'Submit a finite number in the stated unit in the final action value.'),
}


def build_plan(dataset):
    root=Path(dataset).resolve()
    baseline=prepare(root)  # Verify every manifest file and material before planning.
    manifest=read_json(root/'manifest.json')
    required={'questions.json','experiment.json','models.selected.json','readiness.json'}
    if not required <= set(manifest['files']):
        raise ValueError('Operational inputs must be covered by the manifest')
    config=read_json(root/'experiment.json')
    questions=read_json(root/'questions.json')
    models=read_json(root/'models.selected.json')['models']
    if len(questions)!=config['selected_questions'] or len(models)!=config['models_planned']:
        raise ValueError('Planned counts disagree')
    ids=[m['config_id'] for m in models]
    if len(set(ids))!=len(ids): raise ValueError('Duplicate model ID')
    for m in models: endpoint(m['provider'],m['api_model_id'])
    repetitions=config['repetitions_planned']
    if type(repetitions) is not int or repetitions < 1: raise ValueError('Invalid repetitions')
    start,end=map(utc_time,(config['start_utc'],config['end_utc']))
    frozen=utc_time(manifest['content_frozen_at_utc'])
    assignments=[]
    for q in questions:
        if q['eligibility_status']!='PASS' or q['blockers']:
            raise ValueError('Question requires eligibility review')
        t=q['time']
        opening,closing,release,scoring=map(utc_time,(t['presentation_utc'],
            t['submission_deadline_utc'],t['release_utc'],t['scoring_deadline_utc']))
        if not (frozen<opening and start<=opening<closing<release<=scoring<=end):
            raise ValueError('Invalid question timeline')
        if (release-opening,closing-opening,scoring-release)!=tuple(timedelta(hours=config[k])
                for k in ('lead_hours','response_hours','scoring_allowance_hours')):
            raise ValueError('Question timing disagrees with protocol')
        for m in models:
            for repetition in range(1,repetitions+1):
                identity={'experiment_id':config['experiment_id'],'question_id':q['question_id'],
                    'model_config_id':m['config_id'],'repetition':repetition,
                    'dataset_manifest_sha256':baseline['dataset_manifest_sha256']}
                assignments.append(dict(identity,run_id=digest(json_bytes(identity)),
                    model={'provider':m['provider'],'api_model_id':m['api_model_id']},
                    time=t,forecast_format=q['forecast_format'],
                    material_path=q['materials'],material_sha256=manifest['files'][q['materials']],
                    native_search=True))
    assignments.sort(key=lambda a:(utc_time(a['time']['presentation_utc']),a['run_id']))
    if len(assignments)!=config['total_answers_planned']:
        raise ValueError('Total answer count disagrees with protocol')
    return {'experiment_id':config['experiment_id'],
        'dataset_manifest_sha256':baseline['dataset_manifest_sha256'],
        'dispatch_enabled':False,'status':'verified_plan_only',
        'first_opening_utc':assignments[0]['time']['presentation_utc'],
        'last_scoring_deadline_utc':max(q['time']['scoring_deadline_utc'] for q in questions),
        'question_count':len(questions),'model_count':len(models),'repetitions':repetitions,
        'answer_count':len(assignments),'assignments':assignments,
        'baseline_records':baseline['records']}


def prompt_for(dataset, assignment):
    """Read pinned material immediately before use; no tool work or API calls."""
    root=Path(dataset).resolve()
    if digest((root/'manifest.json').read_bytes())!=assignment['dataset_manifest_sha256']:
        raise ValueError('Dataset manifest changed')
    manifest=read_json(root/'manifest.json')
    raw=(root/'questions.json').read_bytes()
    if digest(raw)!=manifest['files']['questions.json']: raise ValueError('Questions changed')
    questions=read_json(root/'questions.json')
    matches=[q for q in questions if q['question_id']==assignment['question_id']]
    if len(matches)!=1: raise ValueError('Question ID is not unique')
    q=matches[0]
    if q['materials']!=assignment['material_path']: raise ValueError('Material binding changed')
    path=(root/q['materials']).resolve()
    if not path.is_relative_to(root): raise ValueError('Unsafe material path')
    material=path.read_bytes()
    if digest(material)!=assignment['material_sha256']: raise ValueError('Material changed')
    if assignment['experiment_id'] in MINIMAL_NOTE_EXPERIMENTS:
        original, rendered = FINAL_VALUE_WORDING[q['forecast_format']]
        if q['prompt'].count(original) != 1:
            raise ValueError('Unexpected frozen submission wording')
        q = dict(q, prompt=q['prompt'].replace(original, rendered))
        return json_bytes({'question':q, 'provided_material':read_json(path),
            'response_protocol':'Submit a result JSON with action="final" and numeric value, plus '
                'a Markdown analyst note in English with one sentence stating the main reason for the forecast. '
                'The note may be sent directly as markdown. Sources are optional.'}).decode()
    return json_bytes({'question':q,'provided_material':read_json(path),
        'response_protocol':'Use the agent action/final value protocol; the runner maps the final value to probability or prediction.'}).decode()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    if a.out.resolve().is_relative_to(a.dataset.resolve()): raise ValueError('Output must be outside dataset')
    plan=build_plan(a.dataset)
    for item in plan['assignments']: prompt_for(a.dataset,item)
    immutable(a.out,json_bytes(plan))
    print(json_bytes({k:v for k,v in plan.items() if k not in ('assignments','baseline_records')}).decode())


if __name__=='__main__': main()
