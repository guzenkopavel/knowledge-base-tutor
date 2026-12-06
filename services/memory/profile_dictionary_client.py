"""Fetch an application-scoped, versioned dictionary from its profile owner."""
import math
import os

import requests

from services.memory.profile_projection_client import _id
from services.user_profile.notice_worker import read_routes


class DictionaryUnavailable(Exception):
    pass


def fetch(app, tenant, *, get=requests.get):
    """Require an explicit scope acknowledgement; never fall back to the public API."""
    try:
        if not _id(app) or not _id(tenant):
            raise ValueError('invalid scope')
        token = read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app, tenant))
        if not token:
            raise ValueError('missing route')
        root = os.environ['USER_PROFILE_API_URL'].rstrip('/')
        response = get(root + '/v1/internal/dictionary', headers={'Authorization': 'Bearer ' + token,
            'X-Expected-App': app, 'X-Expected-Tenant': tenant}, timeout=(5, 20), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('dictionary unavailable')
        result = response.json()
        if (not isinstance(result, dict) or set(result) != {'app_id', 'tenant_id', 'dictionary_revision', 'fields'}
                or (result['app_id'], result['tenant_id']) != (app, tenant)
                or type(result['dictionary_revision']) is not int or result['dictionary_revision'] < 1
                or not isinstance(result['fields'], list) or len(result['fields']) > 200):
            raise ValueError('invalid dictionary')
        seen = set()
        for field in result['fields']:
            if (not isinstance(field, dict) or set(field) != {'field', 'value_type', 'allowed_values',
                    'purpose', 'action_axis', 'accept_hypothesis'} or not _id(field['field'])
                    or field['field'] in seen or field['value_type'] not in ('string', 'number', 'boolean')
                    or field['purpose'] not in ('fact', 'preference', 'observation')
                    or field['action_axis'] is not None and not _id(field['action_axis'])
                    or type(field['accept_hypothesis']) is not bool
                    or not isinstance(field['allowed_values'], list) or len(field['allowed_values']) > 100):
                raise ValueError('invalid dictionary field')
            seen.add(field['field'])
            for value in field['allowed_values']:
                valid = ((type(value) is str and len(value) <= 4096) if field['value_type'] == 'string' else
                         (type(value) in (int, float) and math.isfinite(value) if field['value_type'] == 'number'
                          else type(value) is bool))
                if not valid:
                    raise ValueError('invalid dictionary value')
        return result['dictionary_revision'], result['fields']
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        raise DictionaryUnavailable() from None
