import hashlib, json, os, pathlib, subprocess, sys
root=pathlib.Path.cwd()
lock_path=pathlib.Path(os.environ.get('RELEASE_IMAGE_LOCK',root/'KnowledgeBase/SDD/changes/memory-api-v1/evidence/v1-independent-outage/images.lock.json'))
lock=json.loads(lock_path.read_text())
dirs=['services/common','services/memory','services/user-profile','services/user_profile','services/agent-profile/migrations']
paths=[]
for d in dirs:
 for p in (root/d).rglob('*'):
  if p.is_file() and not any(part in ('tests','__pycache__','.venv','node_modules') for part in p.relative_to(root).parts): paths.append(p)
paths.append(root/'deploy/hindsight/fence.sql')
host={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
program='''import hashlib,json,pathlib\ndirs=%r\nfiles={}\nfor d in dirs:\n for p in pathlib.Path(d).rglob('*'):\n  if p.is_file() and '__pycache__' not in p.parts: files[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()\np=pathlib.Path('deploy/hindsight/fence.sql'); files[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()\nprint(json.dumps(files,sort_keys=True))''' % dirs
for service in ('memory','memory-profile-extraction-worker'):
 image=lock['services'][service]['image']
 content=subprocess.check_output(['docker','run','--rm','--entrypoint','python',image,'-c',program],text=True)
 container=json.loads(content)
 missing=sorted(host.keys()-container.keys()); extra=sorted(container.keys()-host.keys())
 mismatch=sorted(k for k in host.keys() & container.keys() if host[k]!=container[k])
 print(f'{service} {image}: host={len(host)}, image={len(container)}, missing={len(missing)}, extra={len(extra)}, mismatch={len(mismatch)}')
 for name,items in [('missing',missing),('extra',extra),('mismatch',mismatch)]:
  if items: print(name,items)
 if missing or extra or mismatch: sys.exit(1)
print('Bidirectional file byte comparison passed; dependency packages and image metadata not compared.')
