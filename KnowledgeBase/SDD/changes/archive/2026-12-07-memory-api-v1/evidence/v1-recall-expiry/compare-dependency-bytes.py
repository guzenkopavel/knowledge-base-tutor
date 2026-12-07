"""Compare installed Python dependency files in the two locally locked images.

This is not a comparison of the complete filesystem, OS packages, runtime
configuration, network services, or a proof that tests passed on a new image.
"""
import json
from pathlib import Path
import subprocess

base = Path('KnowledgeBase/SDD/changes/memory-api-v1/evidence')
locks = [json.loads((base / name / 'images.lock.json').read_text())['services']
         for name in ('v1-memory-profile-errors', 'v1-recall-expiry')]
program = r'''import hashlib,json,os,pathlib,site,sys
roots = [pathlib.Path(x) for x in site.getsitepackages()]
result = {}
for root in roots:
 for path in root.rglob('*'):
  key=str(path)
  if path.is_symlink(): result[key] = ['symlink',os.readlink(path)]
  elif path.is_file():
   h=hashlib.sha256()
   with path.open('rb') as f:
    for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
   result[key]=['file',h.hexdigest()]
print(json.dumps({'roots':[str(r) for r in roots], 'files':result},sort_keys=True))'''

for service in ('memory', 'memory-profile-extraction-worker'):
    images = [lock[service]['image'] for lock in locks]
    results = [json.loads(subprocess.check_output(
        ['docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'python', image, '-c', program],
        text=True)) for image in images]
    old, new = [result['files'] for result in results]
    changed = sorted(key for key in old.keys() & new.keys() if old[key] != new[key])
    removed, added = sorted(old.keys() - new.keys()), sorted(new.keys() - old.keys())
    print(json.dumps({'service': service, 'roots_old':results[0]['roots'], 'roots_new':results[1]['roots'],
        'count_old':len(old), 'count_new':len(new), 'removed':removed, 'added':added, 'changed':changed},
        sort_keys=True), flush=True)
