"""Scoped, idempotent transport to the owner of profile claims.

The caller must persist its intention before invoking this transport and finish
its local barrier afterwards. An unavailable response has an unknown outcome;
retry only the same body and key. This module does not implement that protocol.
"""
import os

import requests

from services.memory.profile_projection_client import _id, _time
from services.user_profile.notice_worker import read_routes


class MutationUnavailable(Exception):
    pass


class MutationConflict(Exception):
    pass


class MutationRejected(Exception):
    pass


def version(app, tenant, user, *, get=requests.get, timeout=(5, 20)):
    """Pin a version using the same scoped durable delegation credential."""
    try:
        if not all(_id(item) for item in (app, tenant, user)):
            raise ValueError('invalid scope')
        token = read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app, tenant))
        if not token:
            raise ValueError('missing route')
        url = os.environ['USER_PROFILE_API_URL'].rstrip('/') + '/v1/internal/users/' + user + '/delegation-version'
        response = get(url, headers={'Authorization': 'Bearer ' + token, 'X-Expected-App': app,
            'X-Expected-Tenant': tenant, 'X-Profile-Delegation': 'durable-v1'},
            timeout=timeout, allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('owner unavailable')
        value = response.json()
        if (not isinstance(value, dict) or set(value) != {'app_id', 'tenant_id', 'user_id', 'profile_version'}
                or (value['app_id'], value['tenant_id'], value['user_id']) != (app, tenant, user)
                or type(value['profile_version']) is not int or value['profile_version'] < 0):
            raise ValueError('invalid owner version')
        return value['profile_version']
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError):
        raise MutationUnavailable() from None


def recovery_version(app, tenant, user, since, *, get=requests.get):
    """Ask the owner to certify every intervening version as an invalidation."""
    return _certified_version(app, tenant, user, since, 'recovery-version', get=get)


def source_admission_version(app, tenant, user, since, *, get=requests.get):
    """Certify a source across invalidations and autonomous extraction writes."""
    return _certified_version(app, tenant, user, since, 'source-admission-version', get=get)


def extraction_proof_present(app, tenant, user, proof, baseline, *, get=requests.get):
    """Check membership at a pinned owner version; failures never imply absence."""
    try:
        if not all(_id(item) for item in (app,tenant,user,proof)) or type(baseline) is not int or baseline < 0:
            raise ValueError('invalid scope or proof')
        token=read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app,tenant))
        if not token:
            raise ValueError('missing route')
        url=os.environ['USER_PROFILE_API_URL'].rstrip('/')+'/v1/internal/users/'+user+'/extraction-proof-presence'
        response=get(url,params={'proof':proof},headers={'Authorization':'Bearer '+token,
            'X-Expected-App':app,'X-Expected-Tenant':tenant,'X-Profile-Delegation':'durable-v1'},
            timeout=(5,20),allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('owner unavailable')
        value=response.json()
        if (not isinstance(value,dict) or set(value)!={'app_id','tenant_id','user_id','profile_version','present'}
                or (value['app_id'],value['tenant_id'],value['user_id'])!=(app,tenant,user)
                or type(value['profile_version']) is not int or type(value['present']) is not bool):
            raise ValueError('invalid owner response')
        if value['profile_version'] != baseline:
            raise MutationConflict()
        return value['present']
    except MutationConflict:
        raise
    except (requests.RequestException,OSError,ValueError,TypeError,AttributeError,KeyError):
        raise MutationUnavailable() from None


def _certified_version(app, tenant, user, since, endpoint, *, get):
    try:
        if not all(_id(item) for item in (app,tenant,user)) or type(since) is not int or since < 0:
            raise ValueError('invalid scope or baseline')
        token = read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app,tenant))
        if not token:
            raise ValueError('missing route')
        url = os.environ['USER_PROFILE_API_URL'].rstrip('/') + '/v1/internal/users/' + user + '/' + endpoint
        response = get(url, params={'since':since}, headers={'Authorization':'Bearer '+token,
            'X-Expected-App':app, 'X-Expected-Tenant':tenant, 'X-Profile-Delegation':'durable-v1'},
            timeout=(5,20), allow_redirects=False)
        if response.status_code == 409:
            raise MutationConflict()
        if response.status_code != 200:
            raise ValueError('owner unavailable')
        value=response.json()
        if (not isinstance(value,dict) or set(value)!={'app_id','tenant_id','user_id','since','profile_version'}
                or type(value['since']) is not int
                or (value['app_id'],value['tenant_id'],value['user_id'],value['since']) != (app,tenant,user,since)
                or type(value['profile_version']) is not int or value['profile_version']<since):
            raise ValueError('invalid recovery version')
        return value['profile_version']
    except MutationConflict:
        raise
    except (requests.RequestException,OSError,ValueError,TypeError,AttributeError,KeyError):
        raise MutationUnavailable() from None


def fence_extraction(app, tenant, user, key, *, protocol='extract-v1', post=requests.post):
    """Resolve an extraction key or permanently fence its late arrival."""
    try:
        if not all(_id(item) for item in (app,tenant,user,key)) or protocol not in ('extract-v1','durable-v1'):
            raise ValueError('invalid scope or key')
        token = read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app,tenant))
        if not token:
            raise ValueError('missing route')
        url=os.environ['USER_PROFILE_API_URL'].rstrip('/')+'/v1/internal/users/'+user+'/extraction-fence'
        response=post(url,json={'intention_key':key},headers={'Authorization':'Bearer '+token,
            'X-Expected-App':app,'X-Expected-Tenant':tenant,'X-Profile-Delegation':protocol},
            timeout=(5,20),allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('owner unavailable')
        value=response.json()
        if (not isinstance(value,dict) or set(value)!={'state','receipt'}
                or value['state'] not in ('committed','fenced','erased')):
            raise ValueError('invalid resolution')
        receipt=value['receipt']
        if value['state']=='committed':
            if (not isinstance(receipt,dict) or set(receipt)!={'profile_version','claim_id','revision','state'}
                    or type(receipt['profile_version']) is not int or receipt['profile_version']<1
                    or not _id(receipt['claim_id']) or type(receipt['revision']) is not int or receipt['revision']<1
                    or receipt['state'] not in ('active','candidate','disputed')):
                raise ValueError('invalid receipt')
        elif receipt is not None:
            raise ValueError('unexpected receipt')
        return value
    except (requests.RequestException,OSError,ValueError,TypeError,AttributeError,KeyError):
        raise MutationUnavailable() from None


def owner_pages(app, tenant, user, *, known_at=None, get=requests.get):
    """Yield scoped owner pages at one version; caller must authorize disclosure.

    The transport itself does not establish that the caller is the profile
    owner, and a consumer must revalidate after the last page before use.
    """
    try:
        if not all(_id(item) for item in (app, tenant, user)):
            raise ValueError('invalid scope')
        token = read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app, tenant))
        if not token:
            raise ValueError('missing route')
        url = os.environ['USER_PROFILE_API_URL'].rstrip('/') + '/v1/users/' + user + '/claims'
        cursor, version, seen, claim_ids = None, None, set(), set()
        while True:
            params = {'limit': 100}
            if known_at is not None:
                params['known_at'] = known_at
            if cursor:
                params['cursor'] = cursor
            response = get(url, params=params, headers={'Authorization':'Bearer '+token,
                'X-Expected-App':app,'X-Expected-Tenant':tenant}, timeout=(5,20), allow_redirects=False)
            if response.status_code == 409:
                raise MutationConflict()
            if response.status_code != 200:
                raise ValueError('owner unavailable')
            value = response.json()
            if (not isinstance(value, dict) or set(value) != {'profile_version','items','next_cursor'}
                    or type(value['profile_version']) is not int or value['profile_version'] < 0
                    or not isinstance(value['items'], list) or len(value['items']) > 100):
                raise ValueError('invalid page')
            if version is not None and version != value['profile_version']:
                raise MutationConflict()
            version = value['profile_version']
            for item in value['items']:
                if (not isinstance(item, dict) or not _id(item.get('claim_id'))
                        or type(item.get('revision')) is not int or item['revision'] < 1):
                    raise ValueError('invalid claim')
            ids = [item['claim_id'] for item in value['items']]
            if len(set(ids)) != len(ids) or claim_ids.intersection(ids):
                raise ValueError('duplicate claim')
            claim_ids.update(ids)
            next_cursor = value['next_cursor']
            if next_cursor is not None and (not value['items'] or not _id(next_cursor)
                                            or next_cursor in seen or len(seen) >= 1000):
                raise ValueError('invalid cursor')
            yield version, value['items']
            if next_cursor is None:
                return
            seen.add(next_cursor)
            cursor = next_cursor
    except MutationConflict:
        raise
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError):
        raise MutationUnavailable() from None


def lookup(app, tenant, user, claim_id, *, get=requests.get):
    """Resolve an owner-manageable claim without exposing its value to Memory's caller."""
    if not _id(claim_id):
        raise MutationUnavailable()
    for version, items in owner_pages(app, tenant, user, get=get):
        for item in items:
            if item['claim_id'] == claim_id:
                return version, item['revision']
    return None


def submit(app, tenant, user, command, key, claim_id=None, *, post=requests.post, protocol='durable-v1'):
    try:
        if (not all(_id(item) for item in (app, tenant, user, key))
                or claim_id is not None and not _id(claim_id) or not isinstance(command, dict)
                or protocol not in ('durable-v1','extract-v1') or protocol == 'extract-v1' and claim_id is not None):
            raise ValueError('invalid request')
        token = read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app, tenant))
        if not token:
            raise ValueError('missing route')
        endpoint = 'extracted-claims' if protocol == 'extract-v1' else 'delegated-claims'
        url = os.environ['USER_PROFILE_API_URL'].rstrip('/') + '/v1/internal/users/' + user + '/' + endpoint
        if claim_id is not None:
            url += '/' + claim_id + '/changes'
        response = post(url, json=command, headers={'Authorization':'Bearer '+token,
            'Idempotency-Key':key,'X-Expected-App':app,'X-Expected-Tenant':tenant,
            'X-Profile-Delegation':protocol},
            timeout=(5,20), allow_redirects=False)
        if response.status_code == 409:
            raise MutationConflict()
        if response.status_code in (400, 403, 422):
            raise MutationRejected(response.status_code)
        # A 404 can mean the owner is an older release without this protocol;
        # do not retry against the ordinary endpoint or assume a rejection.
        if response.status_code != (201 if claim_id is None else 200):
            raise ValueError('owner unavailable')
        value = response.json()
        if (not isinstance(value, dict) or set(value) not in (
                {'profile_version','claim_id','revision','state'},
                {'profile_version','claim_id','revision','state','revised_at'})
                or type(value['profile_version']) is not int or value['profile_version'] < 1
                or not _id(value['claim_id']) or claim_id is not None and value['claim_id'] != claim_id
                or type(value['revision']) is not int or value['revision'] < 1
                or value['state'] not in ('active','candidate','disputed','forgotten','rejected')):
            raise ValueError('invalid receipt')
        if 'revised_at' in value:
            _time(value['revised_at'])
        return value
    except (MutationConflict, MutationRejected):
        raise
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError):
        raise MutationUnavailable() from None
