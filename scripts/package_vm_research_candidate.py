"""Package a source snapshot and immutable dataset for non-activated VM acceptance."""
from pathlib import Path
import argparse, hashlib, json, subprocess, zipfile
from datetime import datetime, timezone

repo=Path(__file__).resolve().parents[1]
dataset=repo.parent/'designs/pmaf_multidomain_20261023/english_32_research_v1_1_20261029'
parser=argparse.ArgumentParser()
parser.add_argument('--output-dir', type=Path, default=repo.parent/'vm_candidate_research_v1_1_20261029')
parser.add_argument('--evaluation',type=Path,default=dataset)
args=parser.parse_args()
dataset=args.evaluation
out=args.output_dir.resolve()
out.mkdir(exist_ok=False)
files={}
for folder in ('src','schemas','tests','scripts','deploy','docs'):
    for p in (repo/folder).rglob('*'):
        if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc': files['runner/'+p.relative_to(repo).as_posix()]=p
for name in ('pyproject.toml','requirements.lock','build-requirements.lock','README.md'):
    files['runner/'+name]=repo/name
files['runner/config/models.template.json']=repo/'config/models.template.json'
for p in dataset.rglob('*'):
    if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':files['evaluation/'+p.relative_to(dataset).as_posix()]=p
manifest={'created_at_utc':datetime.now(timezone.utc).isoformat(),'status':'staged_for_linux_acceptance','production_ready':False,'dispatch_enabled':False,'dataset_manifest_sha256':hashlib.sha256((dataset/'dataset/manifest.json').read_bytes()).hexdigest(),'source_head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip(),'includes_working_tree_changes':True,'remaining':['OSF registration decision','Linux final acceptance','formal activation','service and monitoring verification'],'files':{name:hashlib.sha256(p.read_bytes()).hexdigest() for name,p in sorted(files.items())}}
raw=(json.dumps(manifest,indent=2)+'\n').encode()
(out/'release_manifest.json').write_bytes(raw)
archive=out/(out.name+'.zip')
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    z.writestr('release_manifest.json',raw)
    for name,p in sorted(files.items()):z.write(p,name)
digest=hashlib.sha256(archive.read_bytes()).hexdigest()
(out/'SHA256SUMS').write_text(digest+'  '+archive.name+'\n')
print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'files':len(files),'sha256':digest}))
