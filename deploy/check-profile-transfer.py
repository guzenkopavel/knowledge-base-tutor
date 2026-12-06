#!/usr/bin/env python3
"""Diagnose the running Compose Profile processes before an owner transition.

This point-in-time check does not authorize a transfer: it cannot inspect
processes outside the project or prevent a later configuration change.
"""
import argparse
import json
import re
import subprocess


SERVICES = frozenset({'user-profile', 'user-profile-housekeeping',
                      'profile-confirmation-recovery', 'profile-notice-worker'})
COMMANDS = {
    'user-profile': ['uvicorn', 'services.common.python_app:create_app', '--factory',
                     '--host', '0.0.0.0', '--port', '8000'],
    'user-profile-housekeeping': ['python', '-m', 'services.user_profile.housekeeping'],
    'profile-confirmation-recovery': ['python', '-m', 'services.user_profile.confirmation_recovery'],
    'profile-notice-worker': ['python', '-m', 'services.user_profile.notice_worker'],
}
SHARED_ENV = ('PROFILE_DEFAULT_OWNER_ID', 'PROFILE_DATABASE_ROUTES_FILE',
              'PGHOST', 'PGPORT', 'PGDATABASE', 'PGUSER', 'PGPASSWORD', 'DATABASE_URL')


def validate(containers, expected_image):
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', expected_image):
        raise ValueError('invalid expected image ID')
    selected = {}
    for item in containers:
        labels = item.get('Config', {}).get('Labels') or {}
        service = labels.get('com.docker.compose.service')
        if service not in SERVICES:
            continue
        if service in selected:
            raise ValueError('duplicate Profile service container')
        selected[service] = item
    if set(selected) != SERVICES:
        raise ValueError('not all Profile services have a container')
    baseline = None
    for service, item in selected.items():
        if item.get('State', {}).get('Status') != 'running' or item.get('Image') != expected_image:
            raise ValueError('Profile service is stopped or uses another image')
        config = item.get('Config', {})
        if (config.get('Entrypoint') not in (None, []) or config.get('Cmd') != COMMANDS[service]
                or config.get('WorkingDir') != '/app' or config.get('User') != '65532:65532'):
            raise ValueError('Profile service command or execution configuration differs')
        entries = item.get('Config', {}).get('Env') or []
        env = {}
        for entry in entries:
            key, separator, value = entry.partition('=')
            if not separator or key in env:
                raise ValueError('invalid Profile service environment')
            env[key] = value
        if env.get('PROFILE_AUTHORITY_ENFORCED') != '1':
            raise ValueError('authority is not enabled in every Profile service')
        if any(env.get(name) for name in ('PYTHONPATH', 'PYTHONHOME', 'LD_PRELOAD', 'LD_LIBRARY_PATH')):
            raise ValueError('Profile service overrides the Python runtime')
        route = env.get('PROFILE_DATABASE_ROUTES_FILE', '')
        if not route or not env.get('PROFILE_DEFAULT_OWNER_ID'):
            raise ValueError('Profile authority routing is not configured')
        if not env.get('DATABASE_URL') and not all(env.get(key) for key in ('PGHOST', 'PGDATABASE', 'PGUSER')):
            raise ValueError('Profile authority database is not explicitly configured')
        mounts = [mount for mount in item.get('Mounts', [])
                  if route == mount.get('Destination') or route.startswith(mount.get('Destination', '') + '/')]
        if len(mounts) != 1 or mounts[0].get('RW') is not False or not mounts[0].get('Source'):
            raise ValueError('Profile route file must have one read-only bind mount')
        if mounts[0].get('Type') != 'bind':
            raise ValueError('Profile route mount must be a bind mount')
        for mount in item.get('Mounts', []):
            destination = mount.get('Destination', '')
            if not destination.startswith('/'):
                raise ValueError('invalid container mount')
            if destination == '/' or any(
                    destination == root or destination.startswith(root + '/') or root.startswith(destination + '/')
                    for root in ('/app', '/usr', '/lib', '/lib64', '/bin', '/sbin', '/etc/ld.so.preload')):
                raise ValueError('Profile service image code is masked by a mount')
        # Do not include these potentially secret values in diagnostics.
        signature = (tuple(env.get(name) for name in SHARED_ENV),
                     mounts[0]['Source'], mounts[0]['Destination'])
        if baseline is not None and signature != baseline:
            raise ValueError('Profile services have inconsistent authority configuration')
        baseline = signature
    return len(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, help='exact Docker Compose project name')
    parser.add_argument('--image-id', required=True, help='expected immutable local image ID')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', args.project):
        parser.error('invalid Compose project name')
    try:
        listed = subprocess.run(['docker','ps','-aq','--filter',f'label=com.docker.compose.project={args.project}'],
                                check=True, text=True, capture_output=True).stdout.splitlines()
        if not listed:
            raise ValueError('Compose project has no containers')
        inspected = subprocess.run(['docker','inspect',*listed], check=True, text=True, capture_output=True)
        count = validate(json.loads(inspected.stdout), args.image_id)
    except (ValueError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as error:
        if isinstance(error, ValueError) and type(error) is ValueError:
            raise SystemExit(str(error)) from None
        raise SystemExit('Profile process inspection unavailable') from None
    print(f'{count} Profile services share the expected image and authority configuration; '
          'this check does not authorize a transfer')


if __name__ == '__main__':
    main()
