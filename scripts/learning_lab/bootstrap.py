"""Seed the lab using the existing pilot auth and publication paths."""

import argparse
import json
import os
import secrets
from pathlib import Path

from services.courses import pilot
from services.courses.contracts import CONTRACTS
from services.courses.http.auth import hashed, login, resolve
from services.courses.storage import connect

from .database import start
from .fixtures import lab_actors


def grants_for(actor):
    return [{"learner": "learn", "teacher": "review", "author": "publish"}[actor["role"]],
            *actor.get("extra_grants", [])]


def provision_profile(env, key):
    """Add one synthetic login without modifying existing accounts or history."""
    actor = lab_actors()[key]
    owner = actor["app_id"], actor["tenant_id"], actor["subject_id"]
    grants = grants_for(actor)
    path = Path(env["COURSES_HOME"]) / key
    if not path.exists():
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    token = path.read_text()
    with connect() as db:
        db.execute("""INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (*owner, grants, hashed(token)))
        with db.transaction(force_rollback=True):
            principal = resolve(db, login(db, token))
            if principal.owner != owner or set(principal.grants) != set(grants):
                raise RuntimeError("Unexpected pilot authorization")


def bootstrap(instance, *, disposable_token=None):
    env = start(instance, disposable_token=disposable_token)
    os.environ.update(env)
    if os.environ.get("LEARNING_LAB_REQUIRE_EXISTING") == "1":
        return env
    actors = lab_actors()
    tenants = {"a": set(), "b": set()}
    for actor in actors.values():
        tenants[actor["app_id"]].add(actor["tenant_id"])
    pilot.seed(extra_tenants=tenants)
    pilot.install(json.loads((CONTRACTS / "manifest.a1.json").read_text()))
    home = Path(env["COURSES_HOME"])
    with connect() as db:
        for key, actor in actors.items():
            owner = actor["app_id"], actor["tenant_id"], actor["subject_id"]
            grants = grants_for(actor)
            path = home / key
            if not path.exists():
                with os.fdopen(
                    os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
                ) as f:
                    f.write(secrets.token_urlsafe(32))
            token = path.read_text()
            db.execute(
                """INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (*owner, grants, hashed(token)),
            )
            if key == "author":
                db.execute(
                    """UPDATE accounts SET login_hash=%s
                   WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND login_hash IS NULL""",
                    (hashed(token), *owner),
                )
            with db.transaction(force_rollback=True):
                principal = resolve(db, login(db, token))
                if principal.owner != owner or set(principal.grants) != set(grants):
                    raise RuntimeError("Unexpected pilot authorization")
        for tenant in tenants["a"]:
            db.execute(
                """INSERT INTO accounts(app_id,tenant_id,subject_id,grants)
                VALUES('a',%s,'author','{publish}') ON CONFLICT DO NOTHING""",
                (tenant,),
            )
        print(len(actors), "synthetic accounts verified")
    return env


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", default="demo")
    parser.add_argument("--profile", choices=sorted(lab_actors()))
    args = parser.parse_args()
    if args.profile:
        os.environ.update(start(args.instance))
        provision_profile(os.environ, args.profile)
        print("Synthetic Courses profile verified")
    else:
        bootstrap(args.instance)
