"""Stable identity for one scheduled instant of a relation reminder."""
import hashlib
import json
import re
from datetime import datetime, timezone


_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')


def occurrence_id(scope, record_id, due_at):
    """Do not include channel, session, attempt or mutable record revision.

    The same instant represented in another timezone has the same identifier;
    rescheduling to another instant yields a distinct occurrence.
    """
    if (not isinstance(scope, (tuple, list)) or len(scope) != 4
            or any(not isinstance(value,str) or not _ID.fullmatch(value) for value in (*scope,record_id))
            or not isinstance(due_at,datetime) or due_at.tzinfo is None or due_at.utcoffset() is None):
        raise ValueError('invalid occurrence identity')
    instant=due_at.astimezone(timezone.utc).isoformat(timespec='microseconds')
    payload=json.dumps(['occurrence-v1',*scope,record_id,instant],ensure_ascii=True,separators=(',',':'))
    return 'occ-'+hashlib.sha256(payload.encode('ascii')).hexdigest()
