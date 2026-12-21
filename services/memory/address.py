"""One-turn, private projection. It must never depend on uncommitted conversation history."""
from services.memory.context import ContextUnavailable, _boundaries, _preference_active, _record_use
from services.memory.events import MemoryDisabled, StaleContext
from services.memory.policies import lock_authorized_session
from services.memory.read_records import MinimumVersionUnavailable, list_records
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.temporal import time_reading


def read_address(connection, identity, session_id, body):
    return _read_address(connection, identity, session_id, body, personal=False)


def read_personal_address(connection, identity, session_id, body):
    """Explicit pair-only projection for a separately enabled delegated profile."""
    return _read_address(connection, identity, session_id, body, personal=True)


def _read_address(connection, identity, session_id, body, *, personal):
    with connection.transaction():
        lock_current_identity(connection, identity)
        allowed = ({'memory.context', 'context.read'} <= identity.permissions and
                   (('memory.pair_address' in identity.permissions
                     and identity.config.get('personal_pair_address_v1') is True
                     and identity.config.get('profile_integration') is True) if personal
                    else identity.config.get('profile_integration', False) is False))
        if not allowed:
            raise ContactNotAuthorized()
        session = lock_authorized_session(connection, identity, session_id)
        if session[5] or session[8] != 'private':
            raise ContactNotAuthorized()
        scope = (identity.app_id, *session[:3])
        enabled, epoch = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        if not enabled:
            raise MemoryDisabled()
        if epoch != body['policy_epoch'] or session[3] != body['branch_rev']:
            raise StaleContext()
        version, now = connection.execute('''SELECT version,clock_timestamp() FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()
        if version < body['min_version']:
            raise MinimumVersionUnavailable()

        # Revoking an event preserves its dependent records for audit. Discard dead sources
        # before the cap so old revocations cannot crowd out a current preference.
        # Keep future rules for expiry. Candidate IDs still confer no authority.
        candidates = connection.execute('''SELECT m.record_id,r.fact FROM memory_records m
          JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
          WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
            AND m.area='relation' AND m.revoked_at IS NULL
            AND r.fact->>'field'='address' AND r.fact->>'kind'='stated_preference'
            AND (NOT (r.fact ? 'effective_until') OR (r.fact->>'effective_until')::timestamptz>%s)
            AND NOT EXISTS (
              SELECT 1 FROM memory_record_basis b
              JOIN memory_event_sources s ON s.service_id=b.source_id
              WHERE b.record_id=m.record_id AND b.record_rev=m.current_rev
                AND (s.revoked_at IS NOT NULL OR s.current_rev<>b.source_rev))
            AND NOT EXISTS (
              SELECT 1 FROM memory_record_conditions c
              JOIN memory_event_sources s ON s.service_id=c.source_id
              WHERE c.record_id=m.record_id AND c.record_rev=m.current_rev
                AND (s.revoked_at IS NOT NULL OR s.current_rev<>c.source_rev))
          ORDER BY r.version DESC, m.record_id
          LIMIT 129''', scope + (now,)).fetchall()
        if len(candidates) > 128:
            raise ContextUnavailable()
        expires = _boundaries(now, identity.config.get('timezone'), [], [fact for _, fact in candidates])
        values = set()
        if candidates:
            # Reuse the full source revision, redaction, grant and effective-time checks.
            page = list_records(connection, identity, session_id, version, None, 128,
                                only_ids=[key for key, _ in candidates])
            if page['next_cursor']:
                raise StaleContext()
            by_id = {item['record_id']: item for item in page['items']}
            for record_id, _ in candidates:
                item = by_id.get(record_id)
                if item is None:
                    continue
                fact = item['fact']
                if fact.get('until_event') or (fact.get('when') or {}).get('precision') == 'after_event':
                    raise ContextUnavailable()
                if (_preference_active(fact, now)
                        and _record_use(item, time_reading(fact, now), 'direct_answer') == 'apply_silently'):
                    values.add({'formal': 'formal', 'вы': 'formal', 'familiar': 'familiar', 'ты': 'familiar'}[fact['value']])
                    if personal:
                        break
        if connection.execute('SELECT clock_timestamp()').fetchone()[0] >= expires:
            raise StaleContext()
        return {'session_id': session_id, 'turn_id': body['turn_id'], 'expires_at': expires.isoformat(),
                'stamp': {'version': version, 'branch_rev': session[3], 'policy_epoch': epoch},
                'address': 'conflict' if len(values) > 1 else next(iter(values), None)}
