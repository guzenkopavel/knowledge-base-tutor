"""Operator-only provisioning of a verified Memory contact binding."""
import argparse
import json
import os
from pathlib import Path

from services.common.register import _id

FIELDS = {"app_id", "tenant", "principal", "user", "persona", "relation", "channel", "audience"}


def register_contact(connection, manifest):
    if not isinstance(manifest, dict) or not FIELDS.issubset(manifest) or set(manifest) - FIELDS - {"scene", "branch", "speakers"}:
        raise ValueError("invalid contact fields")
    for field in FIELDS - {"audience"}:
        _id(manifest[field], field)
    scene = manifest.get("scene")
    branch = manifest.get("branch", "main")
    if scene is not None:
        _id(scene, "scene")
    _id(branch, "branch")
    if manifest["audience"] not in ("private", "group"):
        raise ValueError("invalid audience")
    speakers = manifest.get("speakers", [])
    if not isinstance(speakers, list):
        raise ValueError("speakers must be a list")
    for speaker in speakers:
        if not isinstance(speaker, dict) or set(speaker) != {"role", "id"}:
            raise ValueError("invalid speaker grant")
        if speaker["role"] not in ("user", "persona", "agent", "tool", "importer"):
            raise ValueError("invalid speaker role")
        _id(speaker["id"], "speaker")
        if speaker["role"] == "user" and speaker["id"] != manifest["user"]:
            raise ValueError("user speaker does not match the contact")
        if speaker["role"] == "persona" and speaker["id"] != manifest["persona"]:
            raise ValueError("persona speaker does not match the contact")
    app, tenant, principal = (manifest[k] for k in ("app_id", "tenant", "principal"))
    user, persona, relation, channel, audience = (manifest[k] for k in ("user", "persona", "relation", "channel", "audience"))
    with connection.transaction():
        # Binding an unknown principal is an operator error; no client API can
        # create the binding. Revoked keys never qualify as active grants.
        allowed = connection.execute("""
          SELECT 1 FROM credentials c JOIN credential_tenants t
            ON (c.credential_digest,c.app_id) = (t.credential_digest,t.app_id)
          WHERE c.app_id=%s AND c.principal=%s AND t.tenant_id=%s AND c.revoked_at IS NULL
          LIMIT 1
        """, (app, principal, tenant)).fetchone()
        if not allowed:
            raise ValueError("unknown application, principal, or tenant binding")
        connection.execute("""
          INSERT INTO memory_relationships (app_id,tenant_id,user_id,persona_id,relation_id)
          VALUES (%s,%s,%s,%s,%s) ON CONFLICT (app_id,tenant_id,user_id,persona_id) DO NOTHING
        """, (app, tenant, user, persona, relation))
        row = connection.execute("""
          SELECT relation_id FROM memory_relationships
          WHERE app_id=%s AND tenant_id=%s AND user_id=%s AND persona_id=%s FOR UPDATE
        """, (app, tenant, user, persona)).fetchone()
        if row is None or row[0] != relation:
            raise ValueError("contact conflicts with existing relationship")
        connection.execute("""
          INSERT INTO memory_contact_grants (app_id,tenant_id,principal,user_id,persona_id,channel,audience)
          VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
        """, (app, tenant, principal, user, persona, channel, audience))
        connection.execute("""
          INSERT INTO memory_scope_grants
            (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
        """, (app, tenant, principal, user, persona, channel, audience, scene or "", branch))
        for speaker in speakers:
            connection.execute("""
              INSERT INTO memory_speaker_grants
                (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch,role,speaker)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
            """, (app, tenant, principal, user, persona, channel, audience, scene or "", branch,
                  speaker["role"], speaker["id"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    import psycopg
    with psycopg.connect(os.environ.get("DATABASE_URL", "")) as connection:
        register_contact(connection, json.loads(args.file.read_text(encoding="utf-8")))
    print("contact binding registered")


if __name__ == "__main__":
    main()
