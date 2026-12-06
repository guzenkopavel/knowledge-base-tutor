"""Internal transactional delivery ledger; callers must enforce authority.

Every call must be made in the same open transaction as the caller's current
scope, record, policy, channel, consent and clock checks. This module never
contacts a channel and does not make an occurrence eligible for delivery.
"""
from psycopg.pq import TransactionStatus


class AttemptConflict(Exception):
    pass


def _transaction_required(connection):
    if connection.info.transaction_status == TransactionStatus.IDLE:
        raise ValueError('occurrence ledger requires an outer transaction')


def claim(connection, scope, occurrence_id, record_id, due_at, attempt_id,
          principal, session_id, channel, record_rev, policy_epoch, now, send_before, deliver_before):
    """Reserve one attempt after the caller has revalidated all permissions."""
    _transaction_required(connection)
    if not now < send_before <= deliver_before or not due_at <= now < deliver_before:
        raise AttemptConflict()
    app,tenant,user,persona=scope
    # Lock the authoritative record in the same ordering used by its writer.
    record=connection.execute('''SELECT current_rev,revoked_at FROM memory_records
      WHERE (app_id,tenant_id,user_id,persona_id,record_id)=(%s,%s,%s,%s,%s) FOR UPDATE''',
      scope+(record_id,)).fetchone()
    if not record or record[0]!=record_rev or record[1] is not None:
        raise AttemptConflict()
    connection.execute('''INSERT INTO memory_occurrences
      (app_id,tenant_id,occurrence_id,user_id,persona_id,record_id,due_at)
      VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
      (app,tenant,occurrence_id,user,persona,record_id,due_at))
    occurrence=connection.execute('''SELECT user_id,persona_id,record_id,due_at FROM memory_occurrences
      WHERE (app_id,tenant_id,occurrence_id)=(%s,%s,%s) FOR UPDATE''',
      (app,tenant,occurrence_id)).fetchone()
    if occurrence != (user,persona,record_id,due_at):
        raise AttemptConflict()
    existing=connection.execute('''SELECT occurrence_id,principal,session_id,channel,record_rev,policy_epoch,
      send_before,state FROM memory_occurrence_attempts
      WHERE (app_id,tenant_id,attempt_id)=(%s,%s,%s) FOR UPDATE''',(app,tenant,attempt_id)).fetchone()
    if existing:
        if (existing[:6] != (occurrence_id,principal,session_id,channel,record_rev,policy_epoch)
                or existing[7]!='handed_off' or now>=existing[6] or send_before<existing[6]):
            raise AttemptConflict()
        return existing[6]
    if connection.execute('''SELECT 1 FROM memory_occurrence_attempts
      WHERE (app_id,tenant_id,occurrence_id)=(%s,%s,%s) AND state<>'not_sent' LIMIT 1''',
      (app,tenant,occurrence_id)).fetchone():
        raise AttemptConflict()
    inserted=connection.execute('''INSERT INTO memory_occurrence_attempts
      (app_id,tenant_id,occurrence_id,attempt_id,principal,session_id,channel,record_rev,policy_epoch,send_before,state)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'handed_off')
      ON CONFLICT DO NOTHING RETURNING attempt_id''',
      (app,tenant,occurrence_id,attempt_id,principal,session_id,channel,record_rev,policy_epoch,send_before)).fetchone()
    if not inserted:
        raise AttemptConflict()
    return send_before


def acknowledge(connection, app, tenant, occurrence_id, attempt_id, principal, outcome, receipt=None):
    """Persist an outcome; a caller must authorize the receipt and binding."""
    _transaction_required(connection)
    if outcome not in ('unknown','delivered','not_sent') or outcome=='delivered' and not receipt:
        raise AttemptConflict()
    row=connection.execute('''SELECT principal,state,channel_receipt FROM memory_occurrence_attempts
      WHERE (app_id,tenant_id,occurrence_id,attempt_id)=(%s,%s,%s,%s) FOR UPDATE''',
      (app,tenant,occurrence_id,attempt_id)).fetchone()
    if not row or row[0]!=principal:
        raise AttemptConflict()
    _,previous,old_receipt=row
    if previous==outcome:
        if old_receipt!=receipt:
            raise AttemptConflict()
        return outcome
    if previous in ('delivered','not_sent') or previous=='unknown' and (outcome=='unknown' or not receipt):
        raise AttemptConflict()
    connection.execute('''UPDATE memory_occurrence_attempts SET state=%s,channel_receipt=%s
      WHERE (app_id,tenant_id,occurrence_id,attempt_id)=(%s,%s,%s,%s)''',
      (outcome,receipt,app,tenant,occurrence_id,attempt_id))
    return outcome
