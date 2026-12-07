"""Compare a test stack's image IDs with the pinned release installation."""
import argparse
import json
from pathlib import Path
import re


def _services(path):
    lock = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(lock, dict) or set(lock) != {'services'}:
        raise ValueError('invalid image lock')
    services = lock['services']
    if not isinstance(services, dict) or not services:
        raise ValueError('empty image lock')
    for name, item in services.items():
        if (not isinstance(name, str) or not name or not isinstance(item, dict)
                or set(item) != {'image'} or not isinstance(item['image'], str)
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', item['image'])):
            raise ValueError('invalid service image')
    return services


def compare(release_path, candidate_path, selected=None):
    """Check every selected service, or the complete candidate when unspecified."""
    release = _services(release_path)
    candidate = _services(candidate_path)
    names = set(candidate) if selected is None else set(selected)
    if not names or any(not isinstance(name, str) or not name for name in names):
        raise ValueError('no services selected')
    missing = sorted(names - (set(release) & set(candidate)))
    changed = sorted(name for name in names & candidate.keys() & release.keys()
                     if candidate[name] != release[name])
    if missing or changed:
        raise ValueError(f'image lock mismatch; missing={missing}, changed={changed}')
    return len(names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release')
    parser.add_argument('candidate')
    parser.add_argument('--service', action='append', help='running or invoked service; repeat for each')
    args = parser.parse_args()
    try:
        count = compare(args.release, args.candidate, args.service)
    except (ValueError, OSError, json.JSONDecodeError) as error:
        raise SystemExit(f'Release image comparison failed: {error}') from None
    print(f'Release image comparison: {count} service images match')


if __name__ == '__main__':
    main()
