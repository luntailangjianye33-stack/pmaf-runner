"""Seal the reviewed 32-question content and publish its local pointer only."""
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import zipfile


def encode(obj):return (json.dumps(obj,indent=2,sort_keys=True,ensure_ascii=False,allow_nan=False)+'\n').encode()
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main(candidate):
    candidate=Path(candidate).resolve();root=candidate/'dataset';history=candidate/'construction_history'
    if (candidate/'SEALED.json').exists():raise ValueError('Already sealed')
    config=read(root/'experiment.json')
    assert config['content_frozen'] and not config['formal_freeze'] and not config['dispatch_enabled']
    (root/'README.md').write_text('''# PMAF November 2026: frozen question content, version 1.0.0

32 questions, 16 targets, eight fields. Each target has one binary-probability question and one conditional-mean point question. The evaluation window is 1 November through 8 December 2026 (Asia/Tokyo). The first planned opening is 2 November at 19:00 JST. Exact UTC times are recorded per question.

## Freeze status

The question content, histories, thresholds, scales, publication plans, resolution specifications and exception rules are fixed. SHA-256 manifests identify this version. The researcher authorized freezing and accepted operational residual risks on 29 October 2026.

OSF registration has not been performed. Accordingly, formal_freeze remains false: the complete manuscript preregistration procedure is not claimed complete. Production runtime acceptance is also outstanding, and dispatch remains disabled. Content freeze is not permission to start paid model calls. Model configuration and operational code are maintained separately and require their own pinned release before prediction.

## Selection decision

The final content uses UK agricultural and electricity replacements described in replacement_review.json. The three original German targets remain pending for insufficient exact first-release timing evidence; no confirmed earlier publication of their exact values was established. selection_review.json and schedule_review.json preserve earlier revision history. acceptance_review.json is the authoritative final selection decision.

The publication assessment uses official originating-agency schedules and the exact geographical/series definition, including adjustments. National components and differently defined headline indices are distinguished from the target. This evidence supports a planned first release; it does not prove that no unscheduled disclosure can occur anywhere. The pre-opening check and early-publication rule remain mandatory.

## Verification

All 16 planned timelines fit the evaluation window with a 168-hour lead, two-hour response window, and 24-hour processing allowance. All histories contain 24 consecutive prior months. All 51 generated files were reproduced byte-for-byte. historical_resolution_checks.json contains 26 checks: 20 Eurostat release-cell extractions, two visual ECFIN annex transcriptions cross-checked against archived series, and four UK workbook checks. ECFIN PDF handling includes reviewed transcription and is not claimed fully automatic. scoring_checks.json records known-value checks.

Use construction_history/validate.py to verify without modifying this folder. Rebuild into a separate directory; retain this version unchanged. Future answers, sources, scores and exception records belong outside this dataset. The existing VM trial has not been changed by this freeze.
''',encoding='utf-8')
    (root/'PROTOCOL.md').write_text('''# Frozen evaluation protocol, version 1.0.0

## Scope and selection

The evaluation period is 2026-11-01 00:00:00 to 2026-12-08 23:59:59 Asia/Tokyo. Eight fields each contribute two targets and four questions. Selection is purposive with field quotas, not probability sampling. Target definitions, official publishers and release routes are in targets.json. The resulting 32 questions are fixed; subsequent exceptions remain in the selected-count denominator. No question is replaced after this content freeze without a new version and recorded deviation.

## Information and forecasts

All compared forecasters receive the identical English question, frozen material and rules, in independent sessions with no external search, tools or cross-question memory. Histories are the latest 24 consecutive months in each archived construction-time snapshot, may contain revisions, and remain unchanged. They are not a first-vintage historical panel. Model IDs, versions, system prompts, generation settings and execution resources must be pinned before the first prediction.

The binary event is x > theta, with theta the last stored historical value; equality yields zero. Return exactly one finite numeric probability field in [0,1]. The point forecast is the conditional mean of x; return exactly one finite numeric prediction field in the specified unit. x is the first-release value at the precision specified in the resolution record. Eurostat news-release values use displayed precision (trade in billion EUR); UK workbook values use numeric cell precision. No later latest-database value substitutes for an unidentified first vintage.

## Loss and comparison

Binary loss is (p-y)^2. Primary point loss is ((prediction-x)/s)^2, where s is the sample standard deviation of the 24 supplied values with denominator 23. Raw squared error may be retained as a per-series diagnostic. Binary and point means are separate. Fixed p=0.5 and last-observation point forecasts are baselines. The first of three repetitions is primary; other repetitions are reported separately, never substituted for failed first runs. For each format and repetition, compare on the intersection of valid, scored questions across the declared comparison group. Report the group and common-set count; an empty intersection has no mean.

## Planned and actual times

Opening O is 168 hours before the accepted official first-release plan R; closing C is O+2 hours. Reserve 24 hours after R for processing. Record UTC and calculate elapsed hours in UTC. Immediately before O, recheck the originating agency's calendar, designated result source and identified related publication channels. Record sources, acquisition times and decision. If evidence shows the target or an exactly equivalent derivation is already public, suppress dispatch and record early_publication. An uncertain check is pending and suppresses dispatch. Official schedules support prospective acceptance; future actual publication is recorded separately.

Dispatch tolerance is 60 seconds after O. The deadline remains C; individual extensions are not granted. Earlier or excessively late dispatch is outside the primary comparison. The actual receipt must be no later than C and strictly earlier than the actual first public release. When actual ordering cannot be established, keep the response pending rather than assigning a primary score.

## Exceptions fixed before prediction

Before opening, any known release-time change suspends that target; keep the frozen schedule and record the new schedule and reason. After opening, preserve submitted responses and the original deadline. A release deviation exceeding 60 seconds is reported separately from the planned-time primary group. Early disclosure invalidates any response received at or after the evidenced disclosure time. Confidential embargoed access is distinguished from public disclosure; any breach is recorded.

At the designated release, archive the official document/workbook and its URL, receipt time and SHA-256. Match publisher, period, geography, measure, units, adjustment, vintage and cell/table location. A changed format may be handled by reviewed manual extraction under the same definition, recording reviewer and elapsed time; report manual rescue separately from automatic success. Retry acquisition every 15 minutes until min(R+24h, evaluation deadline). If first-vintage evidence is unavailable then, record unresolved and retain a null score. Later information is a post-deadline record. Corrections never overwrite the preserved first-vintage result or original response.

Missing, late, malformed or failed model submissions retain explicit statuses and null scores; do not impute forecasts. Configuration and dataset errors suspend affected processing and require an appended correction record. All records link experiment ID, question ID, repetition, forecaster and dataset manifest hash. Determinations of official outcomes should hide forecast values and forecaster names where feasible.

## Completion and preservation

Resolution rate is targets' resolved questions by the evaluation deadline divided by 32. Per-forecaster scoring rate uses that forecaster's assigned-question count; report repetition separately. Report selected, assigned, submitted, valid, resolved, scored and comparison-common counts. The two formats for one target share its outcome and are dependent observations. The experiment is a feasibility assessment; no inferential ranking or significance test is prespecified.

This folder freezes content locally. OSF registration and a pinned operational release remain pre-start tasks. The registration package contains the design and hashes; publication timing must avoid exposing future questions contrary to the information rules. Keep all run data outside this folder.
''',encoding='utf-8')
    # Make the forecaster-facing prompt identify the originating publisher.
    p=history/'build.py';s=p.read_text(encoding='utf-8')
    s=s.replace('description=f"{t[\'label\']};', 'description=f"Publisher: {t[\'publisher\']}; {t[\'label\']};')
    s=s.replace("    one=generate(root);two=generate(root)","    if read(root/'experiment.json').get('content_frozen'):\n        raise SystemExit('Frozen input: use generate() and write into a separate output directory.')\n    one=generate(root);two=generate(root)")
    p.write_text(s,encoding='utf-8')
    sys.path.insert(0,str(history));spec=importlib.util.spec_from_file_location('final_build',p);build=importlib.util.module_from_spec(spec);spec.loader.exec_module(build)
    outputs=build.generate(root);assert outputs==build.generate(root)
    for name,raw in outputs.items():(root/name).write_bytes(raw)
    # Final timing is taken after preparation; registration is explicitly separate.
    now=datetime.now(timezone.utc).isoformat()
    config.update(content_frozen_at_utc=now);(root/'experiment.json').write_bytes(encode(config))
    record=read(root/'content_freeze.json');record['content_frozen_at_utc']=now;(root/'content_freeze.json').write_bytes(encode(record))
    shutil.copy2(__file__,history/'seal_question_content.py')
    (history/'README.md').write_text('''# Construction and verification of frozen question content

The dataset directory is immutable version 1.0.0 content. OSF preregistration and production runtime acceptance remain separate tasks.

Install requirements-verification.txt in an isolated Python 3.12 environment. Run `python -B validate.py ../dataset` for hash checks and byte-identical regeneration in memory. Do not run build.py to overwrite the frozen folder. Import build.generate(Path(dataset).resolve()) to obtain output bytes and write those to a new comparison directory.

collect.py and postpone_november.py preserve the earlier collection and postponement procedures. tabular_sources.py reads the UK replacements. finalize_question_set.py records publication and historical-resolution acceptance; it uses the preserved runner source and archived earlier experiment fixtures. seal_question_content.py fixes documentation and creates hashes. Their source arguments refer to earlier retained packages, not to new live values. Historic verification.json describes the preceding revision, not this freeze.

runner_verification_source.zip preserves the exact runner source and schemas used for resolution and scoring checks, including uncommitted repairs. Extract and add its src directory to PYTHONPATH if rerunning the acceptance scripts. No credentials or model calls are included. script_inventory.json hashes all construction artifacts except itself and interpreter caches.
''',encoding='utf-8')
    (history/'requirements-verification.txt').write_text('jsonschema==4.25.0\ntzdata==2025.2\nopenpyxl==3.1.5\net_xmlfile==2.0.0\n',encoding='utf-8')
    repo=Path(__file__).resolve().parents[1]
    with zipfile.ZipFile(history/'runner_verification_source.zip','w',zipfile.ZIP_DEFLATED) as archive:
        for folder in ('src','schemas'):
            for f in sorted((repo/folder).rglob('*')):
                if f.is_file() and '__pycache__' not in f.parts and f.suffix!='.pyc':archive.write(f,f.relative_to(repo).as_posix())
        archive.write(repo/'pyproject.toml','pyproject.toml')
    scripts={f.relative_to(history).as_posix():sha(f) for f in sorted(history.rglob('*')) if f.is_file() and '__pycache__' not in f.parts and f.name!='script_inventory.json'}
    (history/'script_inventory.json').write_bytes(encode(scripts))
    files={f.relative_to(root).as_posix():sha(f) for f in sorted(root.rglob('*')) if f.is_file() and f.name!='manifest.json'}
    (root/'manifest.json').write_bytes(encode(dict(kind='frozen_question_content',version='1.0.0',content_frozen=True,formal_freeze=False,content_frozen_at_utc=now,files=files)))
    seal=dict(content_frozen_at_utc=now,dataset_manifest_sha256=sha(root/'manifest.json'),script_inventory_sha256=sha(history/'script_inventory.json'),content_frozen=True,formal_freeze=False,dispatch_enabled=False)
    (candidate/'SEALED.json').write_bytes(encode(seal))
    print(json.dumps(seal))


if __name__=='__main__':main(sys.argv[1])
