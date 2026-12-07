"""Check persisted command state from the Memory database after process restart."""
import sys
import psycopg

version, record_id = int(sys.argv[1]), sys.argv[2]
with psycopg.connect() as db:
    revisions = db.execute('''SELECT count(*) FROM memory_record_revisions
        WHERE record_id=%s AND version=%s''', (record_id, version)).fetchone()[0]
    events = db.execute('''SELECT count(*) FROM memory_outbox WHERE app_id='a' AND tenant_id='studio'
        AND user_id='u7' AND version=%s AND kind='record.created' AND payload->>'record_id'=%s''',
        (version, record_id)).fetchone()[0]
    receipts = db.execute('''SELECT count(*) FROM memory_intentions WHERE app_id='a' AND tenant_id='studio'
        AND key='restart-intention' AND response->>'record_id'=%s
        AND (response->'stamp'->>'version')::bigint=%s''', (record_id, version)).fetchone()[0]
    assert (revisions, events, receipts) == (1, 1, 1), (revisions, events, receipts)
print('Memory restart: one committed revision, outbox event and receipt: OK')
