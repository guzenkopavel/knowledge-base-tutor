"""Authorized, version-pinned profile projections; snapshots never store values."""
from datetime import datetime, timedelta, timezone, time, date
from hashlib import sha256
import json
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from services.user_profile.access import lock_state
from services.user_profile.claims import matches_definition
from services.user_profile.imports import import_is_valid
from services.memory.temporal import temporal_match


class ProjectionDenied(Exception):
    pass


class StaleProjection(Exception):
    pass


class InvalidProjectionTime(Exception):
    pass


# These are the only values that the v1 runtime understands as instructions.
# A dictionary extension can describe new data but cannot grant it authority.
AUTO_PREFERENCES = {
    'human.language': ('language', None),
    'human.choice_format': ('choice_format', {'risks_first'}),
    'human.length': ('length', {'compact', 'detailed'}),
    'human.explanation': ('explanation', {'example'}),
}


def _automatic_preference(fact, definition, qualifier, basis):
    rule = AUTO_PREFERENCES.get(fact['field'])
    value = fact['value']
    # A language setting is a structured language tag, not arbitrary prompt text.
    valid_value = (isinstance(value, str) and bool(re.fullmatch(r'[a-z]{2,3}(?:-[A-Z]{2})?', value))
                   if rule and rule[1] is None else isinstance(value, str) and rule is not None and value in rule[1])
    return (basis['type'] == 'setting' and not qualifier and fact['kind'] == 'stated_preference'
            and rule is not None and definition.get('purpose') == 'preference' and definition.get('action_axis') == rule[0]
            and valid_value)


def _dt(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def _in_interval(fact, created, instant):
    if fact.get('until_event'):
        return False
    start = _dt(fact['effective_at']) if fact.get('effective_at') else created
    end = _dt(fact['effective_until']) if fact.get('effective_until') else None
    return start <= instant and (end is None or instant < end)


def _between(fact, created, start, end):
    if fact.get('until_event'):
        return False
    timed = dict(fact)
    timed.setdefault('effective_at', created.isoformat())
    return temporal_match(timed, {'mode':'between','from':start,'before':end})


def _when_boundary(fact, now):
    """Next time a timed preference can enter or leave its local window."""
    when = fact.get('when') or {}
    precision = when.get('precision')
    candidates = []
    if precision == 'instant':
        instant = _dt(when['at'])
        candidates.append(instant)
        # An instant matches at this microsecond only.  A snapshot created at
        # that instant must expire before the next representable timestamp.
        try:
            candidates.append(instant + timedelta(microseconds=1))
        except OverflowError:
            pass
    elif precision in ('range', 'approximate'):
        candidates.extend((_dt(when['from']), _dt(when['before'])))
    elif precision in ('day', 'weekly') and when.get('zone'):
        zone = ZoneInfo(when['zone'])
        day = date.fromisoformat(when['date']) if precision == 'day' else now.astimezone(zone).date()
        candidates.extend((datetime.combine(day, time.min, zone),
                           datetime.combine(day + timedelta(days=1), time.min, zone)))
    return min((value for value in candidates if value > now), default=None)


def project(connection, identity, user_id, request, admission=None):
    from services.user_profile.memory_admission import memory_visible, read_hash
    command = request.model_dump(mode='json', by_alias=True, exclude_unset=True)
    command['purpose'] = request.purpose
    command.pop('profile_snapshot', None)
    command.pop('cursor', None)
    digest = sha256(json.dumps(command, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).digest()
    with connection.transaction():
        scope, (version, access) = lock_state(connection, identity, user_id, 'profile.project')
        recipient = request.scope
        if recipient.user != user_id or recipient.tenant != scope[1]:
            raise ProjectionDenied()
        grant = connection.execute('''SELECT allow_initiative,grant_version,allowed_fields FROM user_profile_projection_grants
          WHERE (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch)
          =(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) FOR SHARE''',
          (scope[0], scope[1], identity.principal, user_id, recipient.persona, recipient.relation,
           recipient.channel, recipient.audience, recipient.scene or '', recipient.branch)).fetchone()
        if not grant or request.purpose == 'initiative' and not grant[0]:
            if request.profile_snapshot or request.cursor:
                raise StaleProjection()
            raise ProjectionDenied()
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        if request.known_at > request.as_of or request.as_of > now or (request.mode == 'between' and request.from_ >= request.before):
            raise InvalidProjectionTime()
        key = scope + (identity.principal, request.read_id)
        snapshot = connection.execute('''SELECT snapshot_id,request_hash,profile_version,dictionary_revision,
          config_revision,grant_version,expires_at,evidence_hash FROM user_profile_projection_snapshots
          WHERE (app_id,tenant_id,user_id,principal,read_id)=(%s,%s,%s,%s,%s) FOR UPDATE''', key).fetchone()
        if snapshot:
            snap_id, saved_hash, saved_version, dictionary_rev, config_rev, grant_version, expires, evidence_hash = snapshot
            if (bytes(saved_hash) != digest or saved_version != version or config_rev != identity.config_revision
                    or grant_version != grant[1] or expires <= now or evidence_hash is None
                    or bytes(evidence_hash) != read_hash(admission)
                    or request.profile_snapshot is not None and request.profile_snapshot != snap_id):
                raise StaleProjection()
        else:
            if request.profile_snapshot or request.cursor:
                raise StaleProjection()
            dictionary = connection.execute('''SELECT revision FROM profile_dictionary_revisions
              WHERE app_id=%s AND is_current FOR SHARE''', (scope[0],)).fetchone()
            if not dictionary:
                raise StaleProjection()
            dictionary_rev = dictionary[0]
            snap_id = 'ps' + uuid4().hex
            expires = now + timedelta(seconds=60)
        definitions = connection.execute('''SELECT fields FROM profile_dictionary_revisions
          WHERE app_id=%s AND revision=%s FOR SHARE''', (scope[0], dictionary_rev)).fetchone()
        if not definitions:
            raise StaleProjection()
        definitions = {entry['field']: entry for entry in definitions[0]}
        rows = connection.execute('''SELECT c.claim_id,c.created_at,r.revision,r.state,r.fact,r.qualifier,r.basis,
          r.initiative,r.profile_version,current.initiative FROM user_profile_claims c
          JOIN user_profile_claim_revisions current ON current.claim_id=c.claim_id AND current.revision=c.current_revision
          JOIN LATERAL (SELECT * FROM user_profile_claim_revisions h WHERE h.claim_id=c.claim_id
            AND user_profile_known_by_app(h.commit_transaction,%s,c.app_id) ORDER BY h.revision DESC LIMIT 1) r ON true
          WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s)
            AND current.state IN ('active','disputed') AND current.fact=r.fact
            AND current.qualifier=r.qualifier AND current.basis=r.basis
          ORDER BY c.created_at,c.claim_id''',
          (request.known_at,) + scope).fetchall()
        reader_allowed = (access['readers']['mode'] == 'product_policy'
                          or recipient.persona in access['readers'].get('personas', []))
        reader_allowed = reader_allowed and (recipient.audience != 'group' or access['allow_group'])
        eligible_rows = []
        for claim_id, created, revision, status, fact, qualifier, basis, initiative, changed_version, current_initiative in rows:
            for bound in ('effective_at', 'effective_until'):
                if fact.get(bound):
                    boundary = _dt(fact[bound])
                    if now < boundary < expires:
                        expires = boundary
            if fact['kind'] == 'stated_preference':
                boundary = _when_boundary(fact, now)
                if boundary and boundary < expires:
                    expires = boundary
            definition = definitions.get(fact['field'])
            valid_basis = (basis.get('type') == 'setting' or basis.get('type') == 'import'
                           and import_is_valid(connection, scope, basis, fact, qualifier, audience=recipient.audience)
                           or basis.get('type') == 'memory' and memory_visible(
                               connection, scope, version, admission, claim_id, revision))
            if (not reader_allowed or status not in ('active','disputed') or not valid_basis or not definition
                or not matches_definition(fact, definition)
                or fact['field'] in access['excluded_fields'] or grant[2] is not None and fact['field'] not in grant[2]
                or request.fields is not None and fact['field'] not in request.fields):
                continue
            if request.mode == 'between':
                eligible = _between(fact, created, request.from_, request.before)
            else:
                instant = request.valid_at if request.mode == 'at' else request.as_of
                eligible = _in_interval(fact, created, instant)
                if eligible and fact.get('when') and (request.mode == 'at' or fact['kind'] == 'stated_preference'):
                    eligible = temporal_match(fact, {'mode':'at','valid_at':instant})
            if not eligible:
                continue
            eligible_rows.append((claim_id,revision,fact,qualifier,basis,definition,initiative,
                                  current_initiative,changed_version,created))
        # Stored disagreement records that values have conflicted.  Resolve
        # applicability for this read, as a timed value may have expired
        # without changing the profile version.  Check conflicts before the
        # initiative filter so a denied mention cannot authorize its rival.
        values_by_group = {}
        for _,_,fact,qualifier,_,_,_,_,_,_ in eligible_rows:
            group = (fact['field'],json.dumps(qualifier,sort_keys=True,separators=(',',':')))
            values_by_group.setdefault(group,set()).add(json.dumps(fact['value'],sort_keys=True,ensure_ascii=False))
        # A historical known_at must not hide a newer competing claim when
        # deciding whether an old preference can control today's response.
        current_values = {}
        for claim_id,revision,created,fact,qualifier,basis in connection.execute('''SELECT c.claim_id,r.revision,c.created_at,r.fact,r.qualifier,r.basis
          FROM user_profile_claims c JOIN user_profile_claim_revisions r
            ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
          WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s) AND r.state IN ('active','disputed')''', scope):
            for bound in ('effective_at','effective_until'):
                if fact.get(bound):
                    boundary = _dt(fact[bound])
                    if now < boundary < expires:
                        expires = boundary
            if fact['kind'] == 'stated_preference':
                boundary = _when_boundary(fact,now)
                if boundary and boundary < expires:
                    expires = boundary
            definition = definitions.get(fact['field'])
            valid_basis = (basis.get('type') == 'setting' or basis.get('type') == 'import'
                           and import_is_valid(connection,scope,basis,fact,qualifier,audience=recipient.audience)
                           or basis.get('type') == 'memory' and memory_visible(
                               connection, scope, version, admission, claim_id, revision))
            if (not reader_allowed or not valid_basis or not definition or not matches_definition(fact,definition)
                    or fact['field'] in access['excluded_fields'] or grant[2] is not None and fact['field'] not in grant[2]
                    or not _in_interval(fact,created,now)
                    or fact['kind'] == 'stated_preference' and fact.get('when')
                       and not temporal_match(fact,{'mode':'at','valid_at':now})):
                continue
            group = (fact['field'],json.dumps(qualifier,sort_keys=True,separators=(',',':')))
            current_values.setdefault(group,set()).add(json.dumps(fact['value'],sort_keys=True,ensure_ascii=False))
        features = []
        from services.user_profile.commit_clock import CommitTimeUnavailable, persist_revision
        for claim_id,revision,fact,qualifier,basis,definition,initiative,current_initiative,changed_version,created in eligible_rows:
            group = (fact['field'],json.dumps(qualifier,sort_keys=True,separators=(',',':')))
            if (len(values_by_group[group]) > 1
                    or request.mode == 'changes' and changed_version <= request.since_profile_version
                    or request.purpose == 'initiative' and (initiative != 'allow' or current_initiative != 'allow')):
                continue
            use = 'on_request'
            if request.purpose == 'initiative':
                use = 'may_ask'
            elif (request.mode in ('live', 'changes') and _in_interval(fact, created, now)
                  and (not fact.get('when') or temporal_match(fact, {'mode':'at','valid_at':now}))
                  and current_values.get(group) == {json.dumps(fact['value'],sort_keys=True,ensure_ascii=False)}
                  and _automatic_preference(fact, definition, qualifier, basis)):
                use = 'apply_silently'
            feature = {'view_id': claim_id, 'revision': revision, 'field': fact['field'],
                       'value': fact['value'], 'qualifier': qualifier, 'use': use, 'kind': fact['kind'],
                       'changed_version': changed_version}
            try:
                feature['revised_at'] = persist_revision(connection, claim_id, revision).isoformat()
            except CommitTimeUnavailable:
                # Old revisions may predate the commit ledger. Do not invent a
                # timestamp; consumers requiring one must fail closed.
                pass
            features.append(feature)
        if snapshot:
            # An expiration bound can only shrink, never prolong a snapshot.
            expires = min(expires, snapshot[6])
        else:
            connection.execute('''INSERT INTO user_profile_projection_snapshots
              (snapshot_id,app_id,tenant_id,user_id,principal,read_id,request_hash,profile_version,
               dictionary_revision,config_revision,grant_version,expires_at,evidence_hash)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (snap_id,) + key + (digest, version, dictionary_rev, identity.config_revision, grant[1], expires,
                                  read_hash(admission)))
        offset = 0
        if request.cursor:
            cursor = connection.execute('''SELECT row_offset FROM user_profile_projection_cursors
              WHERE cursor_id=%s AND snapshot_id=%s''', (request.cursor, snap_id)).fetchone()
            if not cursor:
                raise StaleProjection()
            offset = cursor[0]
        next_cursor = None
        if offset + 100 < len(features):
            next_cursor = 'pc' + uuid4().hex
            connection.execute('INSERT INTO user_profile_projection_cursors(cursor_id,snapshot_id,row_offset) VALUES (%s,%s,%s)',
                               (next_cursor, snap_id, offset + 100))
        if connection.execute('SELECT clock_timestamp()').fetchone()[0] >= expires:
            raise StaleProjection()
        return {'profile_version': version, 'profile_snapshot': snap_id, 'dictionary_revision': dictionary_rev,
                'expires_at': expires.isoformat(), 'features': features[offset:offset+100], 'next_cursor': next_cursor}
