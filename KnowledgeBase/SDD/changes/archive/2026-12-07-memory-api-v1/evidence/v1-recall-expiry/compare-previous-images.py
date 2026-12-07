"""Compare scoped application files and Python distribution versions in two locks.

Run from the repository root. This does not compare dependency bytes or image
metadata, and running containers from these images is local and read-only.
"""
import json
from pathlib import Path
import subprocess

base = Path('KnowledgeBase/SDD/changes/memory-api-v1/evidence')
locks = [json.loads((base / name / 'images.lock.json').read_text())['services']
         for name in ('v1-memory-profile-errors', 'v1-recall-expiry')]
program = '''import hashlib,json,pathlib
dirs=['services/common','services/memory','services/user-profile',
      'services/user_profile','services/agent-profile/migrations','deploy/hindsight']
print(json.dumps({str(p):hashlib.sha256(p.read_bytes()).hexdigest()
 for directory in dirs for p in pathlib.Path(directory).rglob('*')
 if p.is_file() and '__pycache__' not in p.parts},sort_keys=True))'''


def run(image, *args):
    return subprocess.check_output(['docker', 'run', '--rm', '--entrypoint', 'python', image, *args], text=True)


for service in ('memory', 'memory-profile-extraction-worker'):
    old, new = [entry[service]['image'] for entry in locks]
    before, after = [json.loads(run(image, '-c', program)) for image in (old, new)]
    print(service, 'files old/new', len(before), len(after))
    print('removed', sorted(before.keys() - after.keys()))
    print('added', sorted(after.keys() - before.keys()))
    print('changed', sorted(k for k in before.keys() & after.keys() if before[k] != after[k]))
    before, after = [set(run(image, '-m', 'pip', 'freeze', '--all').splitlines()) for image in (old, new)]
    print('distributions old/new', len(before), len(after), 'equal', before == after)
    print('removed distributions', sorted(before - after))
    print('added distributions', sorted(after - before))
