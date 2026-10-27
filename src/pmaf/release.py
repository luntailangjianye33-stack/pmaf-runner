"""Prepare clean, non-dispatchable release candidates and detect input drift.

This version cannot certify a production release: the paid execution path is not
implemented. A candidate manifest is a content inventory, not an approval.
"""
import argparse
import json
from pathlib import Path
import shutil
import tempfile

from .accounts import digest, json_bytes
from .configuration import load_experiment, read_json
from .operations import sha256, now

CODE_DIRS = ('src', 'schemas', 'scripts', 'deploy', 'tests')
CODE_FILES = ('pyproject.toml', 'requirements.lock', 'build-requirements.lock')


def inventory(root, groups, files=()):
    root = Path(root).resolve()
    result = {}
    for group in groups:
        base = root / group
        if not base.is_dir() or base.is_symlink():
            raise ValueError('Missing or linked input directory: ' + group)
        for p in sorted(base.rglob('*')):
            if p.is_symlink():
                raise ValueError('Linked input is not supported')
            if '__pycache__' in p.parts or p.suffix == '.pyc':
                continue
            if p.is_file():
                result[p.relative_to(root).as_posix()] = sha256(p)
    for name in files:
        p = root / name
        if not p.is_file() or p.is_symlink():
            raise ValueError('Missing or linked input file: ' + name)
        result[name] = sha256(p)
    return result


def code_inventory(repo):
    return inventory(repo, CODE_DIRS, CODE_FILES)


def prepare(source, destination, models):
    source, destination = Path(source).resolve(), Path(destination).absolute()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError('Use a new destination outside the source experiment')
    inventory(source, ('qb',))  # Reject links before copying.
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.candidate-') as name:
        temp = Path(name)
        shutil.copytree(source / 'qb', temp / 'qb')
        (temp / 'protocol').mkdir()
        config = load_experiment(source / 'protocol/experiment_config.yaml')
        config['experiment_id'] = destination.name
        (temp / 'protocol/experiment_config.yaml').write_bytes(json_bytes(config))
        model_data = read_json(models)
        # Keep research-plan identities, but never copy connection approval flags.
        model_data['status'] = 'unverified_template'
        for model in model_data['models']:
            model.update(enabled=False, connection_verified=False, api_model_id=None)
        (temp / 'protocol/models.lock.json').write_bytes(json_bytes(model_data))
        runtime = {'schema_version':'0.2.0','experiment_id':destination.name,
                   'mode':'preview','paid_execution_enabled':False,'qb_path':'qb',
                   'qb_manifest_sha256':digest((temp/'qb/manifest.json').read_bytes()),
                   'models_path':'protocol/models.lock.json',
                   'models_sha256':digest((temp/'protocol/models.lock.json').read_bytes()),
                   'clock_mode':'account_schedule'}
        (temp/'protocol/runtime.json').write_bytes(json_bytes(runtime))
        (temp/'README.md').write_text(
            '# 本番用保存先の準備\n\n候補版・実行不可。QBは未確定の試作版を引き継いでいる。'
            '開発試験の回答・得点・台帳はコピーしていない。'
            '正式な接続確認、公表時刻確認、クラウド72時間試運転、通知試験後に正式版を作る。\n',encoding='utf-8')
        temp.rename(destination)
    return destination


def blockers(experiment):
    root = Path(experiment)
    models = read_json(root/'protocol/models.lock.json')['models']
    accounts = [read_json(p) for p in sorted((root/'qb/accounts').glob('*/account.json'))]
    return {
        'production_ready':False,
        'reasons':['paid_scheduler_store_and_analysis_not_implemented',
                   'official_schedule_recheck_required', 'cloud_72h_trial_required',
                   'failure_email_delivery_required'],
        'unverified_models':[m['config_id'] for m in models
                             if not m.get('api_model_id') or not m.get('connection_verified')],
        'question_count':len(accounts),
        'held_questions':[a['question_id'] for a in accounts
                          if a.get('eligibility_status') != 'PASS'],
        'disabled_questions':[a['question_id'] for a in accounts
                              if a.get('execution_gate',{}).get('enabled') is not True],
    }


def freeze(repo, experiment, *, production=False):
    if production:
        raise ValueError('Production freeze unavailable: live execution and acceptance evidence missing')
    root = Path(experiment)
    target = root/'release_manifest.json'
    if target.exists():
        raise ValueError('Manifest exists; verify it or prepare a new candidate')
    if any((root/n).exists() for n in ('submissions','analysis','outcomes','runtime')):
        raise ValueError('Release candidate contains execution data')
    inputs = inventory(root, ('qb','protocol'))
    record = {'schema_version':'0.1.0','kind':'candidate','formal_freeze':False,
              'created_at_utc':now().isoformat(),'code':code_inventory(repo),
              'inputs':inputs,'readiness':blockers(root)}
    # Exclusive creation; never replace an existing release identity.
    with target.open('xb') as f:
        f.write(json_bytes(record))
    return record


def verify(repo, experiment):
    root = Path(experiment)
    record = read_json(root/'release_manifest.json')
    if record['code'] != code_inventory(repo) or record['inputs'] != inventory(root, ('qb','protocol')):
        raise ValueError('Release content changed; prior validation is no longer applicable')
    return {'content_matches':True,'formal_freeze':record['formal_freeze'],
            'production_ready':False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=('prepare','freeze','verify','readiness'))
    p.add_argument('--experiment',type=Path,required=True)
    p.add_argument('--repo',type=Path)
    p.add_argument('--source',type=Path)
    p.add_argument('--models',type=Path)
    p.add_argument('--production',action='store_true')
    a=p.parse_args()
    if a.command=='prepare':
        result={'prepared':str(prepare(a.source,a.experiment,a.models))}
    elif a.command=='freeze': result=freeze(a.repo,a.experiment,production=a.production)
    elif a.command=='verify': result=verify(a.repo,a.experiment)
    else: result=blockers(a.experiment)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
