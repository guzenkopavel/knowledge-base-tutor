"""Resolve or permanently fence one potentially delayed extraction intent."""
from services.common.subject_scope import SubjectNotAuthorized
from services.user_profile.access import lock_state


class InconsistentReceipt(Exception):
    pass


def fence(connection, identity, user, key, expected_scope, protocol='extract-v1'):
    # add_claim acquires the same subject lock before looking for a prior
    # receipt and before committing. Thus a missing receipt and insertion of
    # the fence are one ordered decision relative to every delayed request.
    with connection.transaction():
        scope, _ = lock_state(connection,identity,user,'profile.write')
        if scope[:2] != expected_scope:
            raise SubjectNotAuthorized()
        if protocol not in ('extract-v1','durable-v1'):
            raise InconsistentReceipt()
        intention=scope+(('addExtractedClaim' if protocol=='extract-v1' else 'addUserClaim'),key)
        receipts=connection.execute('''SELECT principal,response,erased FROM user_profile_delegated_receipts
          WHERE (app_id,tenant_id,user_id,operation,intention_key)=(%s,%s,%s,%s,%s) LIMIT 2''',
          intention).fetchall()
        if receipts:
            if len(receipts)!=1 or receipts[0][0]!=identity.principal:
                # A changed principal cannot claim another actor's result.
                raise InconsistentReceipt()
            _,receipt,erased=receipts[0]
            return {'state':'erased' if erased else 'committed', 'receipt':receipt}
        # A lone older intention cannot establish absence of a committed
        # durable receipt; do not guess when upgrading old data.
        old=connection.execute('''SELECT 1 FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,operation,intention_key)=(%s,%s,%s,%s,%s)''',
          intention).fetchone()
        if old:
            raise InconsistentReceipt()
        if protocol == 'extract-v1':
            connection.execute('''INSERT INTO user_profile_extraction_fences
              (app_id,tenant_id,user_id,principal,intention_key) VALUES (%s,%s,%s,%s,%s)
              ON CONFLICT DO NOTHING''',scope+(identity.principal,key))
        else:
            connection.execute('''INSERT INTO user_profile_legacy_extraction_fences
              (app_id,tenant_id,user_id,principal,intention_key) VALUES (%s,%s,%s,%s,%s)
              ON CONFLICT DO NOTHING''',scope+(identity.principal,key))
        return {'state':'fenced','receipt':None}
