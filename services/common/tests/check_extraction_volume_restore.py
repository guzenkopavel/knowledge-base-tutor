"""Verify a queued extraction resumes after restoring the cold cluster."""
import json
import os
import time

import psycopg
import requests

state = json.loads(os.environ['RESTORE_EXTRACTION_STATE'])
window, app = state['window'], state['app']
forgotten = os.environ.get('RESTORE_EXTRACTION_FORGET') == '1'
with psycopg.connect('', autocommit=True) as db:
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        row = db.execute('SELECT status,attempts FROM memory_profile_extraction_jobs WHERE window_id=%s',
                         (window,)).fetchone()
        if row and row[0] in (('retired', 'done') if forgotten else ('done',)):
            break
        if row and row[0] in (('conflict',) if forgotten else ('retired', 'conflict')):
            raise AssertionError(('restored extraction stopped', row))
        time.sleep(.5)
    else:
        raise AssertionError(('restored extraction timed out', row))
    assert row[1] >= (1 if forgotten else 2 if os.environ.get('RESTORE_EXTRACTION_INFLIGHT') == '1' else 1), row
response = requests.get('http://user-profile:8000/v1/users/u/claims',
                        headers={'Authorization': 'Bearer ' + app}, timeout=10)
response.raise_for_status()
items = response.json()['items']
if forgotten:
    assert not items, items
    print('Cold restore: revoked in-flight source did not repopulate User Profile: OK', flush=True)
else:
    assert len(items) == 1 and items[0]['fact']['value'] == 'альте', items
    print('Cold restore: queued extraction completed by worker and reached User Profile: OK', flush=True)
