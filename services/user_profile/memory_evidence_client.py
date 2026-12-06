"""Strict, scoped transport for the Memory evidence authority.

This transport does not create evidence or establish permission by itself.
Its caller must build the complete request from an authenticated scope and
revalidate after the network call before committing or disclosing data.
"""
from dataclasses import dataclass
import re

import requests

from services.user_profile.notice_worker import read_routes

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')


class EvidenceUnavailable(Exception):
    """The authority could not be checked; never interpret this as eligibility."""


@dataclass(frozen=True)
class Evidence:
    dependency_id: str
    source_epoch: int


def check_evidence(root, routes_file, app, tenant, body, *, post=requests.post):
    """Return Evidence, or None for an explicit ineligible response.

    Missing credentials, errors, redirects and malformed responses all fail
    closed. The caller supplies the tenant resolved from its trusted grant.
    """
    if (not isinstance(body, dict) or not isinstance(body.get('scope'), dict)
            or body['scope'].get('tenant') != tenant or body.get('user') != body['scope'].get('user')):
        raise EvidenceUnavailable('Memory evidence authority unavailable') from None
    return _check(root, routes_file, app, tenant, body, '/v1/internal/evidence/check', post)


def check_ingest(root, routes_file, app, tenant, body, *, post=requests.post):
    """Memory derives the origin scope; caller cannot supply or widen it."""
    if not isinstance(body, dict) or set(body) != {'user', 'proof', 'fact', 'qualifier', 'as_of', 'known_at'}:
        raise EvidenceUnavailable('Memory evidence authority unavailable') from None
    return _check(root, routes_file, app, tenant, body, '/v1/internal/evidence/check-ingest', post)


def check_origin(root, routes_file, app, tenant, body, *, post=requests.post):
    if not isinstance(body, dict) or set(body) != {'user', 'proof', 'fact', 'qualifier', 'as_of', 'known_at'}:
        raise EvidenceUnavailable('Memory evidence authority unavailable') from None
    return _check(root, routes_file, app, tenant, body, '/v1/internal/evidence/check-origin', post)


def _check(root, routes_file, app, tenant, body, path, post):
    try:
        if (not isinstance(app, str) or not _ID.fullmatch(app)
                or not isinstance(tenant, str) or not _ID.fullmatch(tenant)):
            raise ValueError('invalid scope')
        token = read_routes(routes_file).get((app, tenant))
        if not token:
            raise ValueError('missing route')
        response = post(root.rstrip('/') + path, json=body,
                        headers={'Authorization': 'Bearer ' + token, 'X-Expected-App': app,
                                 'X-Expected-Tenant': tenant},
                        timeout=(5, 20), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('authority unavailable')
        result = response.json()
        if result == {'eligible': False} and type(result.get('eligible')) is bool:
            return None
        if (not isinstance(result, dict) or set(result) != {'eligible', 'dependency_id', 'source_epoch'}
                or result['eligible'] is not True or not isinstance(result['dependency_id'], str)
                or not _ID.fullmatch(result['dependency_id']) or type(result['source_epoch']) is not int
                or not 0 <= result['source_epoch'] <= 9223372036854775807):
            raise ValueError('invalid authority response')
        return Evidence(result['dependency_id'], result['source_epoch'])
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError):
        # No response body, request body, URL, credential or upstream error in logs.
        raise EvidenceUnavailable('Memory evidence authority unavailable') from None


def confirm_candidate(root, routes_file, app, tenant, body, *, post=requests.post):
    """Record an explicit confirmation at Memory's source-revocation boundary."""
    try:
        if (not isinstance(app, str) or not _ID.fullmatch(app)
                or not isinstance(tenant, str) or not _ID.fullmatch(tenant)):
            raise ValueError('invalid scope')
        token = read_routes(routes_file).get((app, tenant))
        if not token:
            raise ValueError('missing route')
        response = post(root.rstrip('/') + '/v1/internal/evidence/confirm', json=body,
                        headers={'Authorization': 'Bearer ' + token, 'X-Expected-App': app,
                                 'X-Expected-Tenant': tenant}, timeout=(5, 20), allow_redirects=False)
        if response.status_code == 409:
            from services.user_profile.access import IdempotencyConflict
            raise IdempotencyConflict()
        if response.status_code != 200:
            raise ValueError('authority unavailable')
        result = response.json()
        if not isinstance(result, dict) or set(result) != {'confirmed'} or type(result['confirmed']) is not bool:
            raise ValueError('invalid confirmation response')
        return result['confirmed']
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError):
        raise EvidenceUnavailable('Memory confirmation authority unavailable') from None
