"""Bootstrap synthetic local users. Credentials only go to an owner-only file."""

import json
import os
import secrets
from pathlib import Path

from services.common.migrate import migrate
from services.common.register import register

from .http.auth import hashed, server
from .storage import connect

GRANTS = ["learn", "publish", "review", "transfer"]


def seed(*, extra_tenants=None):
    path = Path(os.environ["COURSES_HOME"]) / "logins.json"
    if not path.exists():
        logins = {
            app + "-" + name: secrets.token_urlsafe(24)
            for app in ("a", "b")
            for name in ("student", "other", "author", "pilot")
        }
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as f:
            json.dump(logins, f)
    logins = json.loads(path.read_text())
    with connect() as db:
        migrate(db, "courses")
        for app in ("a", "b"):
            tenants = sorted({"demo", *(extra_tenants or {}).get(app, ())})
            register(
                db,
                {
                    "app_id": app,
                    "config_revision": 1,
                    "config": {"synthetic": True},
                    "tenants": tenants,
                    "credential": {
                        "sha256": hashed(server(app)),
                        "principal": "product",
                        "permissions": GRANTS,
                        "tenants": tenants,
                    },
                },
            )
            for name in ("student", "other", "author", "pilot"):
                grants = {"author": ["publish"], "pilot": GRANTS}.get(name, ["learn"])
                db.execute(
                    """INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
                  VALUES(%s,'demo',%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (app, name, grants, hashed(logins[app + "-" + name])),
                )
    return logins


def install(manifest):
    from functools import partial

    from . import publication
    from .http.auth import authorize
    from .storage import Store, digest, uid
    from .storage.commands import accept

    for app in ("a", "b"):
        with connect() as db:
            s = Store(db, authorize(db, app, "demo", "author", 1))
            old = db.execute(
                "SELECT digest FROM editions WHERE app_id=%s AND tenant_id='demo' AND course=%s AND revision=%s",
                (app, manifest["course"], manifest["edition"]),
            ).fetchone()
            if old:
                if old[0] != digest(manifest):
                    raise ValueError("Edition already published with different content")
                continue
            d = accept(
                s,
                uid(),
                "preview",
                None,
                {"manifest": manifest},
                "publish",
                publication.preview,
            )
            accept(
                s,
                uid(),
                "publish",
                d["version"],
                {"digest": d["digest"]},
                "publish",
                partial(publication.publish, expected=d["version"]),
            )


if __name__ == "__main__":
    import argparse

    from .contracts import CONTRACTS

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--publish", type=Path, nargs="?", const=CONTRACTS / "manifest.a1.json"
    )
    parser.add_argument("--new-learner", action="store_true")
    args = parser.parse_args()
    tokens = seed()
    if args.new_learner:
        from .storage import uid

        token = secrets.token_urlsafe(24)
        with connect() as db:
            db.execute(
                "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES('a','demo',%s,'{learn}',%s)",
                (uid(), hashed(token)),
            )
        target = Path(os.environ["COURSES_HOME"]) / "learner"
        with os.fdopen(
            os.open(
                target, os.O_WRONLY | os.O_TRUNC | os.O_CREAT | os.O_NOFOLLOW, 0o600
            ),
            "w",
        ) as file:
            file.write(token)
    if args.publish:
        install(json.loads(args.publish.read_text()))
