"""Provision test-only credentials, then use Library v1 for all content operations."""

import argparse
import os
import secrets
from hashlib import sha256
from pathlib import Path

import psycopg

from services.common.register import register
from services.courses.storage import digest
from services.knowledge_library.client import Client
from services.knowledge_library.wire import API, ROUTES

from . import programs as inputs
from .bootstrap import bootstrap
from .fixtures import lab_actors, seed

PRINCIPALS = {
    "editor": sorted({spec["x-permission"] for _, _, spec in ROUTES.values()}),
    "courses": ["knowledge.read", "knowledge.subscribe"],
    "evaluator": ["knowledge.read", "knowledge.evaluate"],
}


def provision(env, *, profiles=None):
    actors = lab_actors()
    if profiles is not None and not set(profiles) <= actors.keys():
        raise ValueError("Unknown synthetic profile")
    home = Path(env["COURSES_HOME"])
    with psycopg.connect(env["KNOWLEDGE_LIBRARY_DSN"]) as db:
        existing_apps = {row[0] for row in db.execute("SELECT app_id FROM applications")}
        for app in ("a", "b"):
            tenants = sorted(
                {
                    actor["tenant_id"]
                    for actor in actors.values()
                    if actor["app_id"] == app
                }
            )
            for principal, permissions in PRINCIPALS.items():
                if app == "b" and principal != "courses":
                    continue
                path = home / f"library-{app}-{principal}"
                if not path.exists():
                    with os.fdopen(
                        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
                    ) as f:
                        f.write(secrets.token_urlsafe(32))
                register(
                    db,
                    {
                        "app_id": app,
                        "config_revision": 1,
                        "config": {"synthetic": True},
                        "tenants": tenants,
                        "credential": {
                            "sha256": sha256(path.read_bytes()).hexdigest(),
                            "principal": principal,
                            "permissions": permissions,
                            "tenants": tenants,
                        },
                    },
                )
                for key, a in actors.items():
                    if profiles is not None and key not in profiles:
                        continue
                    if profiles is None and app in existing_apps:
                        continue
                    if a["app_id"] != app or (
                        a["role"] == "author" and principal != "courses"
                    ):
                        continue
                    scope = (app, a["tenant_id"], principal, a["subject_id"])
                    db.execute(
                        "INSERT INTO service_subject_grants VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        scope,
                    )
                    if principal == "courses":
                        db.execute(
                            """INSERT INTO subscriptions(id,app,tenant,principal,subject)
                            VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            (digest(scope), *scope),
                        )


def client(env, principal, who=None, *, timeout=180):
    actor = lab_actors()[who or "learner"]
    app = actor["app_id"]
    token = (Path(env["COURSES_HOME"]) / f"library-{app}-{principal}").read_text()
    return Client(
        env.get("LIBRARY_URL", os.environ.get("LIBRARY_URL", "http://127.0.0.1:19551")),
        token,
        actor["tenant_id"],
        actor["subject_id"] if who else "",
        timeout=timeout,
    )


def install(editor, manifests, docs):
    cid = inputs.COLLECTION

    def write(op, data):
        return editor.call(op, data, key=digest([op, data]))

    write(
        "createCollection",
        {
            "collectionId": cid,
            "visibility": "shared",
            "title": "Общие учебные материалы",
        },
    )
    for index, name in enumerate(("learner", "foreign")):
        actor = seed()["actors"][name]
        rights = (
            API["components"]["schemas"]["Right"]["enum"]
            if index == 0
            else ["discover", "display", "teach", "assess", "link"]
        )
        write(
            "setGrant",
            {
                "collectionId": cid,
                "recipient": {
                    "application": actor["app_id"],
                    "tenant": actor["tenant_id"],
                },
                "expectedPolicyRevision": index,
                "rights": rights,
            },
        )
    assets = {}
    for doc in docs:
        write("importRevision", doc)
        assets[doc["objectId"]] = doc
    seen = set()
    for manifest in manifests:
        for p in manifest["placements"].values():
            purpose = p["purpose"]
            ref = p["resource"]
            target = p["knowledge"]
            reason = "Проверено на синтетических данных редакции 1"
            for pointer in [target, ref]:
                marker = digest([pointer, purpose])
                if marker not in seen:
                    write(
                        "review",
                        {
                            "action": "approve",
                            "ref": pointer,
                            "purpose": purpose,
                            "reason": reason,
                        },
                    )
                    seen.add(marker)
            link = {
                "from": ref,
                "to": target,
                "scope": "В пределах учебного примера",
                "role": p["role"],
                "basis": reason,
                "provenance": ref,
            }
            if p["role"] in {"practice", "assess"}:
                link["observedAction"] = assets[ref["objectId"]]["observedAction"]
            marker = digest([link, purpose])
            if marker in seen:
                continue
            seen.add(marker)
            proposal = write(
                "review",
                {
                    "action": "propose",
                    "link": link,
                    "purpose": purpose,
                    "reason": reason,
                },
            )
            write(
                "review",
                {
                    "action": "approve",
                    "ref": ref,
                    "linkId": proposal["linkId"],
                    "purpose": purpose,
                    "reason": reason,
                },
            )
    print(
        len(docs),
        "revision inputs checked,",
        len(seen),
        "reviewed references and links",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", default="demo")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--provision-profile", action="append", choices=sorted(lab_actors()))
    parser.add_argument("--port", type=int, default=19551)
    args = parser.parse_args()
    env = bootstrap(args.instance)
    if args.serve and args.provision_profile:
        parser.error("Choose service startup or targeted profile provisioning")
    if args.provision_profile or os.environ.get("LEARNING_LAB_REQUIRE_EXISTING") != "1":
        provision(env, profiles=args.provision_profile)
    if args.provision_profile:
        print(len(args.provision_profile), "synthetic Library profiles provisioned")
        raise SystemExit(0)
    if args.serve:
        import uvicorn
        os.environ["LEARNING_LAB_POOL"]="1"

        uvicorn.run(
            "services.knowledge_library.http:create_app",
            factory=True,
            host="127.0.0.1",
            port=args.port,
            access_log=False,
        )
    else:
        with client(env, "editor") as editor:
            install(editor, inputs.publication_inputs(), inputs.materials())
