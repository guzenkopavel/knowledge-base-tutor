"""Authenticated transport for Memory's private confirmation participant."""
import re

import requests

from services.user_profile.memory_evidence_client import EvidenceUnavailable

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')


def _call(root, token, app, tenant, path, body, allowed, *, post=requests.post):
    try:
        if (not isinstance(app, str) or not _ID.fullmatch(app)
                or not isinstance(tenant, str) or not _ID.fullmatch(tenant)
                or not isinstance(token, str) or not token or len(token) > 4096
                or any(char in token for char in '\r\n')):
            raise ValueError('invalid route')
        response = post(root.rstrip('/') + path, json=body,
                        headers={'Authorization':'Bearer '+token, 'X-Expected-App':app,
                                 'X-Expected-Tenant':tenant}, timeout=(5,20), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('participant unavailable')
        result = response.json()
        if not isinstance(result, dict) or set(result) != {'state'} or result['state'] not in allowed:
            raise ValueError('invalid participant response')
        return result['state']
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError):
        raise EvidenceUnavailable('Memory confirmation participant unavailable') from None


def prepare(root, token, app, tenant, body, *, post=requests.post):
    return _call(root, token, app, tenant, '/v1/internal/evidence/prepare-confirmation', body,
                 {'prepared','committed','aborted','ineligible'}, post=post)


def resolve(root, token, app, tenant, user, intent, digest, decision, *, post=requests.post):
    if not isinstance(digest, bytes) or len(digest) != 32 or decision not in ('commit','abort'):
        raise ValueError('invalid resolution')
    body = {'user':user, 'intent_id':intent, 'request_hash':digest.hex(), 'decision':decision}
    return _call(root, token, app, tenant, '/v1/internal/evidence/resolve-confirmation', body,
                 {'committed','aborted','missing'}, post=post)
