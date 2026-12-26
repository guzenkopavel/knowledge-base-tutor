"""Read a scoped profile projection without retaining profile values in Memory."""
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import math
import json
import os
import re
import threading
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import requests
from urllib3.util import Timeout

from services.memory.events import MemoryDisabled, StaleContext
from services.memory.policies import lock_authorized_session
from services.memory.scope import lock_current_identity
from services.memory.packets import course_grant_fingerprint, grant_fingerprint
from services.memory.read_records import MinimumVersionUnavailable
from services.user_profile.notice_worker import read_routes

ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')


class ProfileUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Projection:
    scope: tuple
    stamp: tuple
    request: dict
    snapshot: str
    version: int
    dictionary: int
    expires: datetime
    features: tuple
    value_hash: bytes


def _id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _time(value):
    if not isinstance(value, str):
        raise ValueError('invalid time')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('invalid time')
    return result


def _digest(features):
    return sha256(json.dumps(features, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode()).digest()


_local = threading.local()


def _post(url, **kwargs):
    # Only the standalone, loopback pilot reuses a transport. Never forward
    # ambient proxy credentials or another tenant's cookies between reads.
    if (os.environ.get('COURSE_PROFILE_KEEPALIVE') != '1'
            or urlsplit(url).hostname != '127.0.0.1'):
        return requests.post(url, **kwargs)
    if not hasattr(_local, 'profile'):
        _local.profile = requests.Session()
        _local.profile.trust_env = False
    session = _local.profile
    try:
        return session.post(url, **kwargs)
    finally:
        session.cookies.clear()


def remaining(deadline):
    if deadline is None:
        return None
    value = deadline - monotonic()
    if value <= 0:
        raise ProfileUnavailable()
    return value


def _request(scope, body, *, post=_post, deadline=None):
    app, tenant, user = scope[:3]
    try:
        token = read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app, tenant))
        root = os.environ['USER_PROFILE_API_URL'].rstrip('/')
        if not token or not _id(user):
            raise ValueError('missing route')
        left = remaining(deadline)
        if left is not None and left <= .002:
            raise ProfileUnavailable()
        timeout = Timeout(total=left, connect=min(5, left), read=min(20, left)) if left is not None else (5, 20)
        result = post(root + '/v1/users/' + user + '/views', json=body,
                      headers={'Authorization': 'Bearer ' + token, 'X-Expected-App':app,
                               'X-Expected-Tenant':tenant}, timeout=timeout, allow_redirects=False)
        remaining(deadline)
        if result.status_code == 409:
            raise StaleContext()
        if result.status_code != 200:
            raise ValueError('authority unavailable')
        value = result.json()
        if not isinstance(value, dict) or set(value) != {
                'profile_version', 'profile_snapshot', 'dictionary_revision', 'expires_at', 'features', 'next_cursor'}:
            raise ValueError('invalid projection')
        if (type(value['profile_version']) is not int or value['profile_version'] < 0
                or type(value['dictionary_revision']) is not int or value['dictionary_revision'] < 1
                or not _id(value['profile_snapshot']) or value['next_cursor'] is not None and not _id(value['next_cursor'])
                or not isinstance(value['features'], list) or len(value['features']) > 100):
            raise ValueError('invalid projection')
        expiry = _time(value['expires_at'])
        for feature in value['features']:
            if (not isinstance(feature, dict) or not {'view_id','revision','field','value','qualifier','use','revised_at'} <= set(feature)
                    or set(feature) - {'view_id','revision','field','value','qualifier','use','revised_at','kind','changed_version'}
                    or not _id(feature['view_id']) or type(feature['revision']) is not int
                    or feature['revision'] < 1 or not _id(feature['field'])
                    or type(feature['value']) not in (str, int, float, bool)
                    or isinstance(feature['value'], str) and len(feature['value']) > 16000
                    or type(feature['value']) is float and not math.isfinite(feature['value'])
                    or not isinstance(feature['qualifier'], dict) or set(feature['qualifier']) - {'domain','situation'}
                    or any(not _id(v) for v in feature['qualifier'].values())
                    or feature['use'] not in ('apply_silently','on_request','may_ask')
                    or 'kind' in feature and feature['kind'] not in
                    ('stated_fact','stated_preference','reported_plan','reported_event','hypothesis')
                    or 'changed_version' in feature and (type(feature['changed_version']) is not int
                      or not 0 < feature['changed_version'] <= value['profile_version'])):
                raise ValueError('invalid feature')
            revised = _time(feature['revised_at'])
            if revised > _time(body['known_at']) or revised > _time(body['as_of']):
                raise ValueError('profile revision is newer than the requested view')
            if (body.get('mode') == 'changes' and 'changed_version' in feature
                    and feature['changed_version'] <= body['since_profile_version']):
                raise ValueError('profile change predates the requested version')
        return value, expiry
    except StaleContext:
        raise
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        raise ProfileUnavailable() from None


def fetch(scope, stamp, body, snapshot=None, *, deadline=None):
    """Read all pages from one pinned snapshot; no DB locks span HTTP."""
    command = dict(body)
    if snapshot:
        command['profile_snapshot'] = snapshot
    features, cursor, pinned = [], None, None
    seen_cursors = set()
    while True:
        if cursor:
            command['cursor'] = cursor
            command['profile_snapshot'] = pinned[0]
        remaining(deadline)
        response, expiry = _request(scope, command, deadline=deadline) if deadline is not None else _request(scope, command)
        current = (response['profile_snapshot'], response['profile_version'], response['dictionary_revision'], expiry)
        if pinned is None:
            pinned = current
        elif current != pinned:
            raise StaleContext()
        features.extend(response['features'])
        if len(features) > 128:
            raise ProfileUnavailable()
        cursor = response['next_cursor']
        if not cursor:
            break
        # A page with a continuation must make progress. Looking at the
        # accumulated feature count is insufficient: an owner can return an
        # endless series of empty pages after a nonempty first page.
        if not response['features'] or cursor in seen_cursors:
            raise ProfileUnavailable()
        seen_cursors.add(cursor)
    # A view ID identifies one current owner assertion within a snapshot.
    # Different revisions of the same assertion are just as inconsistent as
    # an exact duplicate, including when they arrive on separate pages.
    if len({x['view_id'] for x in features}) != len(features):
        raise ProfileUnavailable()
    return Projection(scope, stamp, body, pinned[0], pinned[1], pinned[2], pinned[3], tuple(features), _digest(features))


def capture(connection, identity, session_id, body, *, deadline=None, expected_stamp=None):
    """Authorize the recipient before using its application-specific credential."""
    enabled = identity.config.get('profile_integration', False)
    if enabled is False:
        return None
    if enabled is not True:
        raise ProfileUnavailable()
    remaining(deadline)
    view = body.get('view') or {'mode':'live'}
    if body.get('anchor_packet_id'):
        profile, _ = revalidate_packet(connection, identity, session_id, body['anchor_packet_id'])
        if profile is None:
            raise StaleContext()
        return profile
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, _, scene, branch, channel, audience = session
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        if not policy or not policy[0]:
            raise MemoryDisabled()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
        observed = None
        if view['mode'] == 'changes':
            if view['since_version'] > version:
                raise MinimumVersionUnavailable()
            observed = connection.execute('''SELECT profile_version FROM memory_profile_observations
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND memory_version<=%s
              ORDER BY memory_version DESC LIMIT 1''', scope[:3] + (view['since_version'],)).fetchone()
        relation = connection.execute('''SELECT relation_id FROM memory_relationships
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()[0]
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        stamp = (version, policy[1], branch_rev)
        if expected_stamp is not None and stamp != expected_stamp:
            raise StaleContext()
    known_at = view.get('known_at', now)
    if known_at > now:
        from services.memory.recall import InvalidRecallTime
        raise InvalidRecallTime()
    mode = view['mode'] if view['mode'] in ('at', 'between', 'changes') else 'live'
    request = {'read_id':'mr'+uuid4().hex, 'purpose':body['purpose'],
        'scope':{'tenant':tenant,'user':user,'persona':persona,'relation':relation,'channel':channel,
                 'audience':audience,'scene':scene or None,'branch':branch},
        'as_of':now.isoformat(),'known_at':known_at.isoformat(),'mode':mode}
    if mode == 'at':
        request['valid_at'] = view['valid_at'].isoformat()
    elif mode == 'between':
        request['from'] = view['from'].isoformat()
        request['before'] = view['before'].isoformat()
    elif mode == 'changes':
        request['since_profile_version'] = observed[0] if observed else 0
    projection = (fetch(scope, stamp, request, deadline=deadline) if deadline is not None
                  else fetch(scope, stamp, request))
    remaining(deadline)
    # A historical selection does not observe every value in the current
    # Profile version. Treating it as a live baseline could hide subsequent
    # changes when the caller resumes from this Memory stamp.
    if view['mode'] in ('known', 'at', 'between'):
        return projection
    # A newly observed Profile version must advance Memory's own barrier even
    # when the asynchronous notification has not arrived yet. Otherwise two
    # different Profile versions would share the same externally visible stamp.
    with connection.transaction():
        lock_current_identity(connection, identity)
        current_session = lock_authorized_session(connection, identity, session_id)
        current_policy = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        current_version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        if (tuple(current_session[:3]) != scope[1:] or not current_policy or not current_policy[0]
                or (current_version,current_policy[1],current_session[3]) != stamp):
            raise StaleContext()
        previous = connection.execute('''SELECT profile_version FROM memory_profile_observations
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) ORDER BY memory_version DESC LIMIT 1''', scope[:3]).fetchone()
        latest = previous[0] if previous else 0
        if projection.version < latest:
            raise StaleContext()
        if projection.version > latest:
            current_version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
        connection.execute('''INSERT INTO memory_profile_observations
          (app_id,tenant_id,user_id,memory_version,profile_version) VALUES (%s,%s,%s,%s,%s)
          ON CONFLICT (app_id,tenant_id,user_id,memory_version) DO NOTHING''',
          scope[:3]+(current_version,projection.version))
        return replace(projection, stamp=(current_version,stamp[1],stamp[2]))


def _packet(connection, identity, session_id, packet_id):
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        scope = (identity.app_id,) + tuple(session[:3])
        policy = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        if not policy or not policy[0]:
            raise MemoryDisabled()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
        fingerprint = grant_fingerprint(connection, identity, scope)
        row = connection.execute('''SELECT app_id,tenant_id,user_id,persona_id,principal,credential_digest,
          session_id,config_revision,branch_rev,policy_epoch,version,grant_fingerprint,expires_at,
          profile_request,profile_snapshot,profile_version,profile_dictionary,profile_value_hash,course_evidence
          FROM memory_context_packets WHERE packet_id=%s FOR SHARE''', (packet_id,)).fetchone()
        if row and row[18]:
            fingerprint = course_grant_fingerprint(connection, identity, scope, session_id, fingerprint)
        expected = scope + (identity.principal,identity.credential_digest,session_id,identity.config_revision,
                            session[3],policy[1],version,fingerprint)
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        if not row or tuple(row[:12]) != expected or row[12] <= now:
            raise StaleContext()
        if row[13] is None:
            return None
        refs = connection.execute('''SELECT block_index,view_id,revision,use_kind
          FROM memory_context_profile_blocks WHERE packet_id=%s ORDER BY block_index''', (packet_id,)).fetchall()
        return scope,(version,policy[1],session[3]),row[13],row[14],row[15],row[16],bytes(row[17]),refs


def revalidate_packet(connection, identity, session_id, packet_id):
    """Reopen the same snapshot and then recheck Memory's current authority."""
    saved = _packet(connection, identity, session_id, packet_id)
    if saved is None:
        return None, []
    scope, stamp, request, snapshot, version, dictionary, value_hash, refs = saved
    projected = fetch(scope, stamp, request, snapshot)
    if (projected.version != version or projected.dictionary != dictionary
            or projected.value_hash != value_hash):
        raise StaleContext()
    if _packet(connection, identity, session_id, packet_id) != saved:
        raise StaleContext()
    by_ref = {(item['view_id'],item['revision']):item for item in projected.features}
    inputs = []
    for index, view_id, revision, use in refs:
        item = by_ref.get((view_id,revision))
        if not item or item['use'] != use:
            raise StaleContext()
        inputs.append({'block_index':index,'area':'profile','field':item['field'],
                       'value':item['value'],'qualifier':item['qualifier'],'use':use})
    return projected, inputs
