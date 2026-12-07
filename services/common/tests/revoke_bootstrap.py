import hashlib
import psycopg
from services.common.register import revoke
with psycopg.connect() as db:
    revoke(db, hashlib.sha256(b'bootstrap-a').hexdigest())
