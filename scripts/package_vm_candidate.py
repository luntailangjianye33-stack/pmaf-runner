"""Package a source snapshot and immutable dataset for non-activated VM acceptance."""
from pathlib import Path
import hashlib, json, subprocess, zipfile
from datetime import datetime, timezone

repo=Path(__file__).resolve().parents[1]
dataset=repo.parent/'designs/pmaf_multidomain_20261023/english_32_content_frozen_20261029'
out=repo.parent/'vm_candidate_20261029'
out.mkdir(exist_ok=False)
files={}
for folder in ('src','schemas','tests','scripts','deploy','docs'):
    for p in (repo/folder).rglob('*'):
        if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc': files['runner/'+p.relative_to(repo).as_posix()]=p
for name in ('pyproject.toml','requirements.lock','build-requirements.lock','README.md'):
    files['runner/'+name]=repo/name
for p in dataset.rglob('*'):
    if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':files['evaluation/'+p.relative_to(dataset).as_posix()]=p
manifest={'created_at_utc':datetime.now(timezone.utc).isoformat(),'status':'staged_for_linux_acceptance','production_ready':False,'dispatch_enabled':False,'dataset_manifest_sha256':hashlib.sha256((dataset/'dataset/manifest.json').read_bytes()).hexdigest(),'source_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip(),'includes_working_tree_changes':True,'remaining':['OSF registration','native dataset and provider scheduling integration','outcome and baseline ledger integration','production acceptance'],'files':{name:hashlib.sha256(p.read_bytes()).hexdigest() for name,p in sorted(files.items())}}
raw=(json.dumps(manifest,indent=2)+'\n').encode()
(out/'release_manifest.json').write_bytes(raw)
with zipfile.ZipFile(out/'pmaf_candidate_20261029.zip','w',zipfile.ZIP_DEFLATED) as z:
    z.writestr('release_manifest.json',raw)
    for name,p in sorted(files.items()):z.write(p,name)
archive=out/'pmaf_candidate_20261029.zip'
digest=hashlib.sha256(archive.read_bytes()).hexdigest()
(out/'SHA256SUMS').write_text(digest+'  '+archive.name+'\n')
print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'files':len(files),'sha256':digest}))
