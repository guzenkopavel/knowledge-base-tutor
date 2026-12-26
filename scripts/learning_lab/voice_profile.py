"""Provision only the dedicated synthetic voice learner in an existing lab."""
import argparse
import os
import secrets
from pathlib import Path

import psycopg

from services.courses.http.auth import hashed, login, resolve
from services.courses.storage import connect, digest

from .database import start
from .fixtures import lab_actors


def provision(instance, key="pilot-intent-voice"):
    env = start(instance)
    os.environ.update(env)
    if key not in {"pilot-intent-voice", "pilot-channel"}:
        raise ValueError("Unknown synthetic voice profile")
    actor = lab_actors()[key]
    owner = actor["app_id"], actor["tenant_id"], actor["subject_id"]
    path = Path(env["COURSES_HOME"]) / key
    if not path.exists():
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    token = path.read_text()
    with connect() as db:
        db.execute("""INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
            VALUES(%s,%s,%s,ARRAY['learn'],%s) ON CONFLICT DO NOTHING""", (*owner, hashed(token)))
        with db.transaction(force_rollback=True):
            principal = resolve(db, login(db, token))
            if principal.owner != owner or set(principal.grants) != {"learn"}:
                raise RuntimeError("Unexpected voice learner authorization")
    scope = (*owner[:2], "courses", owner[2])
    with psycopg.connect(env["KNOWLEDGE_LIBRARY_DSN"]) as db:
        db.execute("INSERT INTO service_subject_grants VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING", scope)
        db.execute("""INSERT INTO subscriptions(id,app,tenant,principal,subject)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (digest(scope), *scope))
    print("Synthetic voice learner verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--profile", choices=("pilot-intent-voice", "pilot-channel"),
                        default="pilot-intent-voice")
    args = parser.parse_args()
    provision(args.instance, args.profile)
