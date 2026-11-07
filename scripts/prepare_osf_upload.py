"""Prepare faithful OSF uploads without changing or registering frozen content."""
import hashlib
import json
import zipfile
from pathlib import Path
from datetime import datetime, timezone

base=Path(__file__).resolve().parents[2]
source=base/'designs/pmaf_multidomain_20261023/english_32_content_frozen_20261029'
out=base/'osf_upload_20261029'
out.mkdir(exist_ok=False)
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
read=lambda p:json.loads(p.read_text(encoding='utf-8'))
seal=read(source/'SEALED.json')
assert sha(source/'dataset/manifest.json')==seal['dataset_manifest_sha256']
assert sha(source/'construction_history/script_inventory.json')==seal['script_inventory_sha256']
for folder,inventory in [(source/'dataset',read(source/'dataset/manifest.json')['files']),(source/'construction_history',read(source/'construction_history/script_inventory.json'))]:
    for name,digest in inventory.items():assert sha(folder/name)==digest,name
archive=out/'PMAF_32_questions_content_v1_20261029.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    for p in sorted(source.rglob('*')):
        if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':z.write(p,p.relative_to(source).as_posix())
for original,name in [('dataset/PROTOCOL.md','PROTOCOL.md'),('dataset/experiment.json','experiment.json'),('dataset/manifest.json','dataset_manifest.json'),('SEALED.json','SEALED.json')]:
    (out/name).write_bytes((source/original).read_bytes())
(out/'README_OSF.md').write_text('''# PMAF: prospective economic forecast evaluation, November 2026

## Deposited materials and status

This package preserves version 1.0.0 of the locally fixed question content: 32 questions from 16 statistical targets across eight fields. Each target yields a binary-probability question and a point-forecast question. The archive contains the dataset, supplied materials, official-source evidence, construction scripts and verification records. The separate protocol and manifests are byte-identical copies for convenient inspection.

The evaluation window is 1 November 2026 00:00:00 to 8 December 2026 23:59:59 Asia/Tokyo. The first planned question opening is 2 November 2026 19:00 Asia/Tokyo. Questions use a 168-hour lead, a two-hour response window and a 24-hour post-release processing allowance. The primary purpose is feasibility of construction, collection, official resolution and scoring within that window.

Question content was locally fixed on 29 October 2026. Local timestamps and hashes document the preserved files; an OSF project upload does not by itself constitute a submitted OSF registration. At preparation, no OSF registration identifier or registration timestamp is available. The archived formal_freeze=false and dispatch_enabled=false fields faithfully preserve that state.

## Before submitting the final registration

The protocol specifies six LLMs and two deterministic baseline methods, with three repetitions and the first repetition designated primary. Exact model identifiers and versions, system prompts, generation settings, resource limits, and the production runtime acceptance record remain to be attached before prediction begins. No paid forecast calls or prospective answers are included in this package. Prior synthetic trial outputs are not empirical results.

Official first-release schedules support target acceptance. Actual timing and any equivalent earlier public disclosure require the prespecified pre-opening check. Twenty-six retrospective resolution checks and byte-identical regeneration of 51 files support the documented construction workflow; they are not evidence that future disclosures cannot change.

## Access and preservation

Upload to a private project during preparation. Publication or embargo timing must be decided before submitting an immutable registration. Preserve the original archive and manifest. Subsequent registration and operational records should refer to their hashes rather than editing this content. No API credentials are included. Official-source materials retain their respective source terms; this upload adds no blanket license to third-party material.
''',encoding='utf-8')
inventory={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file()}
(out/'UPLOAD_SHA256SUMS.txt').write_text(''.join(f'{digest}  {name}\n' for name,digest in inventory.items()),encoding='utf-8')
with zipfile.ZipFile(archive) as z:
    for item in z.infolist():
        assert hashlib.sha256(z.read(item.filename)).hexdigest()==sha(source/item.filename)
print(json.dumps({'output':str(out),'files':len(inventory)+1,'archive_bytes':archive.stat().st_size,'archive_sha256':sha(archive),'dataset_manifest_sha256':seal['dataset_manifest_sha256'],'prepared_at_utc':datetime.now(timezone.utc).isoformat(),'uploaded':False,'osf_registered':False}))
