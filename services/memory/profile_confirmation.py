"""Serialize an explicit profile confirmation against Memory revocation.

Only a trusted Profile owner may call this protocol. A successful receipt is
an ordering point, not a statement that the profile transaction has committed.
"""
from hashlib import sha256
import json

from services.memory.profile_evidence import check_ingest
from services.memory.scope import ContactNotAuthorized, lock_current_identity


class ConfirmationConflict(Exception):
    """A previously recorded intent ID was reused for a different command."""


def confirm(connection, identity, app, tenant, body):
    if 'profile.confirm_evidence' not in identity.permissions:
        raise ContactNotAuthorized()
    user, intent = body['user'], body['intent_id']
    # Profile creates intent_id from its own scoped idempotency key. The digest
    # binds the entire candidate, its revision and all proofs without storing it.
    canonical = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    digest = sha256(canonical).digest()
    key = (app, tenant, user, identity.principal, intent)
    lock_key = json.dumps(key, separators=(',', ':'), ensure_ascii=False)
    with connection.transaction():
        lock_current_identity(connection, identity)
        if app != identity.app_id or tenant not in identity.tenants:
            raise ContactNotAuthorized()
        connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', (lock_key,))
        existing = connection.execute('''SELECT request_hash FROM memory_profile_confirmation_receipts
          WHERE (app_id,tenant_id,user_id,principal,intent_id)=(%s,%s,%s,%s,%s)''', key).fetchone()
        if existing:
            if bytes(existing[0]) != digest:
                raise ConfirmationConflict()
            return {'confirmed': True}
        # An absent subject or missing proof cannot create a receipt. Locking
        # source, policy and grants within check_ingest serializes its commit
        # with any concurrent revocation of those authorizations.
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        for proof in body['proofs']:
            check = {'user': user, 'proof': proof, 'fact': body['fact'], 'qualifier': body['qualifier'],
                     'as_of': now, 'known_at': now}
            if check_ingest(connection, identity, check, app, tenant, 'read')['eligible']:
                connection.execute('''INSERT INTO memory_profile_confirmation_receipts
                  (app_id,tenant_id,user_id,principal,intent_id,request_hash) VALUES (%s,%s,%s,%s,%s,%s)''',
                  key + (digest,))
                return {'confirmed': True}
        return {'confirmed': False}
