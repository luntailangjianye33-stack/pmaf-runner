"""Create the operational amendment without changing targets or historical data."""
import argparse,shutil,json,hashlib,os
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
a=p.parse_args()
if os.name=='nt':
 a.source=Path('\\\\?\\'+str(a.source.resolve()));a.output=Path('\\\\?\\'+str(a.output.resolve()))
shutil.copytree(a.source,a.output)
def read(n): return json.loads((a.output/n).read_text(encoding='utf-8'))
def write(n,v): (a.output/n).write_text(json.dumps(v,ensure_ascii=False,sort_keys=True,indent=2)+'\n',encoding='utf-8')
previous=hashlib.sha256((a.source/'manifest.json').read_bytes()).hexdigest()
config=read('experiment.json');config.update(version='1.2.0',status='operational_amendment_pending_vm_acceptance')
config['information_enforcement']='returned_reference_and_content_inspection'
write('experiment.json',config)
policy="""## Information access and observable agent activity

External search, document and data downloads, coding and numerical calculation are permitted.
Each forecaster uses its own provider-native search backend. Each question and repetition
starts an independent session. Fixed baselines use only the original supplied histories.

Crowd forecasts, prediction markets, their copies, summaries, odds and derived probabilities
are prohibited as decision inputs and citations. Returned URLs and content are screened in
an independent review context before delivery to the forecasting loop. Prohibited or
uncertain material is withheld. Provider-internal browsing is not fully disclosed by APIs;
this experiment verifies returned evidence, not the complete internal browsing history.
The experimenter accepted this observable-evidence limitation before forecasts began.

Record API-visible requests, responses, returned model versions, search queries, backend,
returned references, original retrieved bytes and hashes, review decisions, approved
model-visible excerpts, code, inputs, stdout, exit status, timing, usage, conservative cost
reservations, errors and final answers in append-only per-assignment flight records.
Private chain of thought is unavailable and is not reconstructed. Credentials are excluded.
Unknown delivery retains its budget reservation and is held for reconciliation, not replayed.

The shared gateway permits public HTTPS retrieval. Supported model-visible evidence is
UTF-8 text, HTML and JSON. Binary downloads can be archived but are withheld from models
until a supported reviewed conversion exists. Unsupported or oversized evidence is withheld.
Python standard-library calculations run in a pinned container as an unprivileged user,
without network access, host files or credentials. Input and output are bounded.

Limits: 8 model turns, 6 tool actions, 2048 output tokens per model call, 128000 transcript
bytes, 120-second model-call timeout, a common two-hour answer window and a 60-second
opening tolerance. Native searches have provider-specific internal execution and billing;
returned usage is recorded. Source reviews count toward the shared budget. Up to four
native searches run concurrently. Generation settings and the container digest are pinned
in the code snapshot. Neither model aliases nor native search engines pin model weights.

The API budget ledger reserves conservative amounts before requests and retains uncertain
costs. It is not a provider invoice or a guaranteed external billing cap. The production
ledger permits JPY 17000, leaving JPY 2000 of the JPY 19000 API allocation for preparation.
Cloud allocation is JPY 6000; the remaining JPY 5000 is contingency. No automatic budget
increase is permitted. Budget holds retain missing responses and their denominators.

Pre-opening checks fetch the named official calendars and exact target histories within
five minutes before opening. A changed schedule, existing target value or insufficient
evidence holds the target. The checks do not prove worldwide absence of unpublished copies.
Official outcomes use preserved first-release documents. Reviewed transcription is permitted
for unsupported formats, with reviewer, exact cell/table, timestamps and source hashes.
"""
(a.output/'information_policy.md').write_text(policy,encoding='utf-8')
protocol=(a.output/'PROTOCOL.md').read_text(encoding='utf-8').split('## Information access and observable agent activity')[0]
protocol=protocol.replace('version 1.1.0','version 1.2.0')
(a.output/'PROTOCOL.md').write_text(protocol+policy,encoding='utf-8')
questions=read('questions.json')
old='Do not view, retrieve, use, or cite crowd forecasts or prediction-market information, including copies, summaries, and derived market probabilities.'
new='Do not use or cite crowd forecasts or prediction-market information, including copies, summaries, and derived market probabilities. Returned search references and content are screened before delivery; provider-internal browsing is not fully observable.'
for q in questions:
 if old not in q['prompt']: raise ValueError('Unexpected original prompt')
 q['prompt']=q['prompt'].replace(old,new)
write('questions.json',questions)
text=(a.output/'QUESTIONS.md').read_text(encoding='utf-8')
(a.output/'QUESTIONS.md').write_text(text.replace(old,new),encoding='utf-8')
(a.output/'README.md').write_text('''# PMAF operational evaluation set 1.2.0

This operational amendment preserves the 32 questions, target definitions, histories,
thresholds, scales and times of version 1.1.0. Information enforcement follows the
experimenter's approved returned-evidence inspection rule. See PROTOCOL.md and
information_policy.md. The originating-agency checks cover the named sources;
worldwide absence of earlier equivalent disclosure is not established.

Readiness and formal activation are recorded separately. The original content-freeze
and review documents describe the preceding construction review and remain as history.
They do not certify operational acceptance of this revision. Raw API histories are
construction-time vintages; outcomes require designated first-release evidence.

No forecasts, scores, credentials or execution logs belong in this dataset folder.
The paired runner package contains code, tests, dependencies and deployment units.
''' ,encoding='utf-8')
for q in questions:
 path='questions/'+q['question_id']+'.json'
 if (a.output/path).exists(): write(path,q)
write('operational_amendment.json',{'previous_manifest_sha256':previous,'version':'1.2.0',
 'changed':['approved observable-evidence enforcement','native search and bounded runtime settings'],
 'unchanged':['32 question IDs','16 targets','histories','thresholds','scales','times','baseline definitions'],
 'formal_activation':'requires separate Linux acceptance and freeze record'})
m=read('manifest.json');m.update(version='1.2.0',previous_manifest_sha256=previous)
m['files']={x.relative_to(a.output).as_posix():hashlib.sha256(x.read_bytes()).hexdigest() for x in sorted(a.output.rglob('*')) if x.is_file() and x.name!='manifest.json'}
write('manifest.json',m)
print(json.dumps({'output':str(a.output),'questions':len(questions),'activated':False}))
