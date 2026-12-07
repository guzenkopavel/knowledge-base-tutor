"""Strict configuration for cooperative Profile ownership enforcement."""
import os


def authority_enforced():
    value = os.environ.get('PROFILE_AUTHORITY_ENFORCED', '0')
    if value not in ('0', '1'):
        raise ValueError('PROFILE_AUTHORITY_ENFORCED must be 0 or 1')
    return value == '1'
