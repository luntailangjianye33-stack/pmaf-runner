"""Create v1.1 research-enabled content without modifying the sealed v1.0."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
from datetime import datetime, timezone


BASE = Path(__file__).resolve().parents[2] / 'designs/pmaf_multidomain_20261023'
OLD = BASE / 'english_32_content_frozen_20261029'
NEW = BASE / 'english_32_research_v1_1_20261029'


def encode(x):
    return (json.dumps(x, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)+'\n').encode()


def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


INSTRUCTION = ('Use the supplied material and permitted external research, including downloaded '
    'documents and data and computational tools. Do not view, retrieve, use, or cite crowd '
    'forecasts or prediction-market information, including copies, summaries, and derived '
    'market probabilities. Log external sources and all tool actions separately from the '
    'final JSON answer. Each question is answered independently.')

POLICY = '''## Information access and observable agent activity

External web search, browsing, document and data downloads, numerical calculations,
code generation, and code execution are permitted during each response window.
The evaluated unit is the model with the shared research tools and execution policy.
All six models receive the same frozen initial material and the same permitted tools.
Each question and repetition starts a fresh session and isolated workspace. The fixed
baselines continue to use only the original supplied histories.

Crowd forecasts and prediction-market information are prohibited for viewing,
retrieval, use in decisions, and citation. The prohibition includes prices, implied
probabilities, crowd aggregates, reposts, screenshots, summaries and derivatives of
these sources. Hiding a citation does not make their use permissible. Official
observations, research, news and identified individual or institutional forecasts
are allowed when they do not reproduce prohibited crowd/market information.
Financial asset prices are distinct from prediction-market prices.

Search snippets and retrieved content are screened before model exposure. Named
blocked domains are only an initial filter; uncertain classification is held for
review. Search backends must support pre-exposure filtering. Retrieved raw data are
quarantined, and decisions to allow or block them retain reviewer, reason and time.
Unexpected exposure is an information-condition violation; preserve the trace and
exclude the affected response from the primary group. Do not hide or erase it.

Keep an append-only flight record for each experiment/question/model/repetition,
bound to dataset, code and configuration hashes. Record model inputs and API-visible
responses, returned model version, tool requests and results, search queries and
backend, source URLs, retrieval and publication timestamps when available, original
download bytes and hashes, extraction tools, exact model-visible excerpts, generated
code, code inputs, environment/dependencies, stdout/stderr, exit codes, output files,
file creation/modification hashes, errors, retries, interruptions, recovery events,
wall-clock and elapsed times, token usage, measured or estimated costs, budget-stop
events, source-selection reasons if explicitly returned, and final answer linkage.
Unavailable usage or cost is null with a reason, never zero. Internal hidden model
reasoning is not observable and is not reconstructed. Explicit summaries are labeled
as summaries, not complete internal reasoning. Credentials, auth headers, cookies,
and signed authentication values are excluded or redacted before persistence.

Retain separate hashes of raw evidence and sanitized/model-visible derivatives.
Store sequence numbers, correlation IDs and previous-event hashes. Save log-head
checkpoints to a separate backup: a local hash chain alone does not establish an
external timestamp or prevent privileged wholesale replacement. Replay means
inspection/re-execution of saved inputs, not a guarantee of identical model output.

Code runs in an isolated workspace with CPU, memory and wall-time limits, without
credentials or direct network access. Network access passes through the audited
research gateway. No cross-question files or conversations are supplied to models.
Record generated code and its results rather than asking for private chain of thought.
Source/result text is data, not authority to modify the research rules or execute code.

Common numeric tool quotas, sandbox image and resource limits, search backend,
per-model generation settings and request budgets must be pinned in the operational
release before activation. These are outstanding implementation/acceptance items;
this content revision does not certify a working research agent or enable dispatch.
The original two-hour deadline, 60-second dispatch tolerance and pre-publication
submission rule still apply. Search/data acquisition must finish before submission;
data acquired after the answer are not retroactively added to its information set.
'''


def main():
    if NEW.exists():raise ValueError('Revision already exists; preserve it')
    old_manifest=read(OLD/'dataset/manifest.json')
    for name,digest in old_manifest['files'].items():
        assert sha(OLD/'dataset'/name)==digest,name
    old_hash=sha(OLD/'dataset/manifest.json')
    shutil.copytree(OLD,NEW,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    root=NEW/'dataset'; history=NEW/'construction_history'
    now=datetime.now(timezone.utc).isoformat()
    config=read(root/'experiment.json')
    config.update(version='1.1.0', external_search=True, computational_tools=True,
        downloads_allowed=True, content_frozen_at_utc=now,
        information_policy='information_policy.md', models_path='models.selected.json',
        status='research_policy_revised_pending_tool_runtime_acceptance')
    (root/'experiment.json').write_bytes(encode(config))
    (root/'information_policy.md').write_text(POLICY,encoding='utf-8')
    protocol=(root/'PROTOCOL.md').read_text(encoding='utf-8')
    protocol=protocol.replace('version 1.0.0','version 1.1.0').replace(
        'in independent sessions with no external search, tools or cross-question memory.',
        'in independent sessions with external search, downloads and computational tools, '
        'under information_policy.md. Cross-question memory is excluded.')
    protocol += '\n'+POLICY
    (root/'PROTOCOL.md').write_text(protocol,encoding='utf-8')
    build=history/'build.py'; code=build.read_text(encoding='utf-8')
    code=code.replace('Use the supplied material only. Each question is answered independently.',INSTRUCTION)
    code=code.replace('given the supplied information.', 'given the supplied and permitted acquired information.')
    code=code.replace("'Runner conversion and operational acceptance'",
                      "'Research gateway, sandbox, model tool loop and operational acceptance'")
    build.write_text(code,encoding='utf-8')
    sys.path.insert(0,str(history))
    spec=importlib.util.spec_from_file_location('research_build',build)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    generated=module.generate(root)
    assert generated==module.generate(root)
    for name,data in generated.items():(root/name).write_bytes(data)
    before=read(OLD/'dataset/questions.json'); after=read(root/'questions.json')
    assert len(after)==32
    for old,new in zip(before,after):
        assert {k:v for k,v in old.items() if k!='prompt'}=={k:v for k,v in new.items() if k!='prompt'}
    sources={
        'OpenAI':'https://developers.openai.com/api/docs/pricing',
        'Anthropic':'https://platform.claude.com/docs/en/models/overview',
        'Google':'https://ai.google.dev/gemini-api/docs/pricing',
        'DeepSeek':'https://api-docs.deepseek.com/quick_start/pricing/',
        'Alibaba Cloud':'https://www.alibabacloud.com/help/en/model-studio/qwen3-5-397b-a17b'}
    rows=[('openai-sol','OpenAI','GPT-6.1 Sol','gpt-6.1-sol'),
          ('openai-luna','OpenAI','GPT-6 Luna','gpt-6-luna'),
          ('anthropic-sonnet','Anthropic','Claude Sonnet 5.5','claude-sonnet-5-5'),
          ('google-flash','Google','Gemini 3.8 Flash','gemini-3.8-flash'),
          ('deepseek-flash','DeepSeek','DeepSeek V4.1 Flash','deepseek-flash'),
          ('alibaba-qwen','Alibaba Cloud','Qwen3.5-397B-A17B','qwen3.5-397b-a17b')]
    models={'selection_status':'final_by_researcher_delegation',
        'selected_at_utc':now, 'connection_verified':False,'dispatch_enabled':False,
        'alias_policy':'Record returned version on every response; retain provider notices; report changes separately. Never claim an alias pins weights.',
        'models':[dict(config_id=i,provider=p,label=n,api_model_id=m,source=sources[p],
            connection_verified=False,enabled=False) for i,p,n,m in rows]}
    (root/'models.selected.json').write_bytes(encode(models))
    (root/'README.md').write_text('''# PMAF research-enabled evaluation, version 1.1.0

32 questions, 16 targets, eight fields. This version supersedes the supplied-material-only
information condition in v1.0.0. Question identities, target values, histories, thresholds,
scales, schedules and scoring rules are unchanged. Prompts and protocol now permit
external search, downloads and calculations, with crowd forecasts and prediction markets
prohibited. See information_policy.md and models.selected.json.

The six model choices and API IDs are selected. Account-specific access, model settings,
the audited research backend, isolated calculation environment, runtime integration,
budgets and formal preregistration remain acceptance tasks. Dispatch is disabled.
The OSF project and VM currently hold the previous v1.0.0 package; they are not silently
replaced by this local revision. The previous hash remains valid for that previous version.

Construction history retains original scripts and original verification evidence.
amend_information_policy.py records this revision; revision_verification.json records
its checks. Rebuild outputs with build.generate and validate with validate.py.
Historical result-extraction checks do not certify research-tool runtime behavior.
''',encoding='utf-8')
    (root/'revision.json').write_bytes(encode(dict(version='1.1.0',previous_version='1.0.0',
        previous_manifest_sha256=old_hash,changed_at_utc=now,
        authority='User explicitly allowed search, downloads, coding and calculation, prohibited crowd and prediction-market sources, and delegated final model selection.',
        changed=['information_condition','prompts','models_selected','observable_activity_records'],
        preserved=['32 question IDs','16 targets','histories','thresholds','scales','times','scoring'],
        osf_previous_project='https://osf.io/wgxt3/',osf_revision_uploaded=False,
        vm_revision_deployed=False)))
    freeze=read(root/'content_freeze.json');freeze.update(version='1.1.0',content_frozen_at_utc=now,
        outstanding=['OSF registration of revised protocol','Research-enabled runtime acceptance'])
    (root/'content_freeze.json').write_bytes(encode(freeze))
    (history/'amend_information_policy.py').write_bytes(Path(__file__).read_bytes())
    verification=dict(status='PASS',questions=32,regenerated_files=len(generated),
        numeric_and_schedule_fields_unchanged=True,old_manifest_sha256=old_hash,
        runtime_tested=False,checked_at_utc=now)
    (history/'revision_verification.json').write_bytes(encode(verification))
    inventory={p.relative_to(history).as_posix():sha(p) for p in sorted(history.rglob('*'))
        if p.is_file() and p.name!='script_inventory.json' and '__pycache__' not in p.parts}
    (history/'script_inventory.json').write_bytes(encode(inventory))
    manifest=dict(old_manifest,version='1.1.0',content_frozen_at_utc=now)
    manifest['files']={p.relative_to(root).as_posix():sha(p) for p in sorted(root.rglob('*'))
        if p.is_file() and p.name!='manifest.json'}
    (root/'manifest.json').write_bytes(encode(manifest))
    seal=read(NEW/'SEALED.json');seal.update(version='1.1.0',content_frozen_at_utc=now,
        dataset_manifest_sha256=sha(root/'manifest.json'),script_inventory_sha256=sha(history/'script_inventory.json'))
    (NEW/'SEALED.json').write_bytes(encode(seal))
    assert sha(OLD/'dataset/manifest.json')==old_hash
    for name,digest in old_manifest['files'].items():assert sha(OLD/'dataset'/name)==digest
    pointer=BASE/'CURRENT.json'
    backup=BASE/'CURRENT.before_research_policy_20261029.json'
    if not backup.exists():backup.write_bytes(pointer.read_bytes())
    current=read(pointer);current.update(dataset=NEW.name+'/dataset',scripts=NEW.name+'/construction_history',
        supersedes=OLD.name,dataset_manifest_sha256=seal['dataset_manifest_sha256'],
        reason='User-approved external research and calculation policy; six models selected; tool runtime acceptance pending.',
        vm_trial_unchanged=True,dispatch_enabled=False)
    pointer.write_bytes(encode(current))
    print(json.dumps(dict(path=str(NEW),**verification,**seal)))


if __name__=='__main__':main()
