#!/usr/bin/env python3
"""Write a local Compose override pinned to the image IDs currently installed.

Run from the deployment directory with the same Compose files, environment and
profiles used to build the stack. The output contains no resolved environment.
The caller must use --no-build --pull never when starting the locked stack.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def docker(*args):
    return subprocess.run(['docker', *args], check=True, text=True, stdout=subprocess.PIPE).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new Compose override file; must not exist')
    parser.add_argument('--compose-file', action='append', default=[], help='Compose file, in order')
    parser.add_argument('--verify', action='store_true', help='check an existing lock against the current Compose services')
    args = parser.parse_args()
    if not args.verify and args.output.exists():
        parser.error('output already exists')
    command = ['compose']
    for path in args.compose_file or ['compose.yaml']:
        command.extend(['-f', path])
    command.extend(['--profile', '*', 'config', '--format', 'json'])
    config = json.loads(docker(*command))
    services = config.get('services')
    if not isinstance(services, dict) or not services:
        raise ValueError('Compose did not return any services')
    if args.verify:
        lock = json.loads(args.output.read_text(encoding='utf-8'))
        if not isinstance(lock, dict) or set(lock) != {'services'} or not isinstance(lock['services'], dict):
            raise ValueError('invalid image lock')
        if set(lock['services']) != set(services):
            raise ValueError('image lock does not cover exactly the current Compose services')
        ids = set()
        for name, item in lock['services'].items():
            if (not isinstance(item, dict) or set(item) != {'image'} or not isinstance(item['image'], str)
                    or not re.fullmatch(r'sha256:[0-9a-f]{64}', item['image'])):
                raise ValueError(f'{name}: invalid locked image ID')
            ids.add(item['image'])
        for image_id in ids:
            info = json.loads(docker('image', 'inspect', image_id))
            if len(info) != 1 or info[0].get('Id') != image_id:
                raise ValueError('locked image is missing or has a different ID')
        print(f'Verified {len(services)} services and {len(ids)} local image IDs')
        return
    cache = {}
    locked = {}
    for name, service in sorted(services.items()):
        image = service.get('image')
        if not isinstance(image, str) or not image:
            raise ValueError(f'{name}: Compose service has no image')
        if image not in cache:
            info = json.loads(docker('image', 'inspect', image))
            if len(info) != 1 or not info[0].get('Id', '').startswith('sha256:'):
                raise ValueError(f'{name}: invalid local image ID')
            cache[image] = info[0]['Id']
        locked[name] = {'image': cache[image]}
    payload = json.dumps({'services': locked}, indent=2, sort_keys=True) + '\n'
    output = args.output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.image-lock-', dir=output.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, output)  # Atomic create, never replace an existing lock.
    finally:
        os.unlink(temporary)
    print(f'Locked {len(locked)} services to {len(cache)} local image IDs: {output}')


if __name__ == '__main__':
    main()
