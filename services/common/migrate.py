"""Apply checked migrations to exactly one service-owned PostgreSQL database."""
from __future__ import annotations

import argparse
from hashlib import sha256
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
OWNERS = {
    "knowledge_library": "companion_knowledge_library",
    "courses": "companion_courses",
    "memory": "companion_memory",
    "user-profile": "companion_user_profile",
    "agent-profile": "companion_agent_profile",
}
MIGRATION_NAME = re.compile(r"^[0-9]{4}_[a-z0-9_]+\.sql$")

# Main shipped this index as 0009 before the learning migrations were added.
# Only the complete, unchanged main history may use this one-time rename.
COURSES_RECORDING_OLD = "courses/0009_recording_turns.sql"
COURSES_RECORDING_NEW = "courses/0056_recording_turns.sql"
COURSES_RECORDING_DIGEST = "ce2f5ea4d63801aa1183292a424bec3309c28caf6d6c00b71086914049dfb454"
COURSES_RECORDING_PREFIX = (
    "common/0001_registry.sql",
    "courses/0001_core.sql",
    "courses/0002_diagnostics.sql",
    "courses/0003_interaction.sql",
    "courses/0004_delivery.sql",
    "courses/0005_playback_fence.sql",
    "courses/0006_call_mode.sql",
    "courses/0007_live_dialogue.sql",
    "courses/0008_dispatch_boundary.sql",
)


def migration_files(service: str, root: Path = ROOT):
    if service not in OWNERS:
        raise ValueError("unknown service")
    # The shared registry is applied independently by each owner, never shared
    # as a table or through a cross-service database connection.
    common = root / "services/common/registry.sql"
    directory = root / "services" / service / "migrations"
    local = sorted(directory.glob("*.sql"))
    if any(not MIGRATION_NAME.fullmatch(path.name) for path in local):
        raise ValueError("invalid migration filename")
    versions = [path.name[:4] for path in local]
    if len(versions) != len(set(versions)):
        raise ValueError("duplicate migration version")
    return [("common/0001_registry.sql", common)] + [(f"{service}/{path.name}", path) for path in local]


def migrate(connection, service: str, root: Path = ROOT):
    """Serialize and apply migrations atomically; reject modified history."""
    files = migration_files(service, root)
    expected = OWNERS[service]
    with connection.transaction():
        user, database = connection.execute("SELECT current_user, current_database()").fetchone()
        if user != expected or database != expected:
            raise ValueError("migration must use the target service role and database")
        connection.execute("SELECT pg_advisory_xact_lock(hashtext('companion:schema-migrations'))")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name text PRIMARY KEY,
                digest text NOT NULL CHECK (digest ~ '^[a-f0-9]{64}$'),
                applied_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        prior = dict(connection.execute("SELECT name, digest FROM schema_migrations").fetchall())
        renamed_recording = False
        paths = dict(files)
        if service == "courses" and COURSES_RECORDING_OLD in prior and COURSES_RECORDING_OLD not in paths:
            if (COURSES_RECORDING_NEW not in paths
                    or sha256(paths[COURSES_RECORDING_NEW].read_bytes()).hexdigest() != COURSES_RECORDING_DIGEST
                    or any(name not in paths for name in COURSES_RECORDING_PREFIX)):
                raise ValueError("invalid courses recording migration rename")
            legacy = {name: sha256(paths[name].read_bytes()).hexdigest()
                      for name in COURSES_RECORDING_PREFIX}
            legacy[COURSES_RECORDING_OLD] = COURSES_RECORDING_DIGEST
            if prior != legacy:
                raise ValueError("invalid legacy courses migration history")
            # Preserve applied_at and never replay the already-created index.
            # The rename and all intervening migrations commit together.
            connection.execute("UPDATE schema_migrations SET name=%s WHERE name=%s AND digest=%s",
                               (COURSES_RECORDING_NEW, COURSES_RECORDING_OLD, COURSES_RECORDING_DIGEST))
            del prior[COURSES_RECORDING_OLD]
            prior[COURSES_RECORDING_NEW] = COURSES_RECORDING_DIGEST
            renamed_recording = True
        expected_names = {name for name, _ in files}
        if set(prior) - expected_names:
            raise ValueError("database contains migrations missing from this release")
        if "common/0001_registry.sql" not in prior:
            existing = connection.execute("""
                SELECT name FROM unnest(ARRAY['applications','application_tenants','credentials','credential_tenants']) AS name
                WHERE to_regclass('public.' || name) IS NOT NULL LIMIT 1
            """).fetchone()
            if existing:
                raise ValueError("untracked registry tables exist")
        found_gap = False
        for name, _ in files:
            # The validated main history already contains this later index.
            if renamed_recording and name == COURSES_RECORDING_NEW:
                continue
            if name not in prior:
                found_gap = True
            elif found_gap:
                raise ValueError("migration inserted before an applied migration")
        for name, path in files:
            raw = path.read_bytes()
            digest = sha256(raw).hexdigest()
            if name in prior:
                if prior[name] != digest:
                    raise ValueError(f"modified applied migration: {name}")
                continue
            connection.execute(raw.decode("utf-8"), prepare=False)
            connection.execute("INSERT INTO schema_migrations (name, digest) VALUES (%s,%s)", (name, digest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=OWNERS)
    args = parser.parse_args()
    import psycopg
    with psycopg.connect(os.environ.get("DATABASE_URL", "")) as connection:
        migrate(connection, args.service)
    print(f"{args.service}: migrations applied")


if __name__ == "__main__":
    main()


def verify_migrations(connection, service: str, root: Path = ROOT):
    """Check that the service is connected as its owner to an exact known schema."""
    expected = OWNERS[service]
    user, database = connection.execute("SELECT current_user, current_database()").fetchone()
    if user != expected or database != expected:
        raise ValueError("wrong service database or role")
    actual = dict(connection.execute("SELECT name, digest FROM schema_migrations").fetchall())
    wanted = {name: sha256(path.read_bytes()).hexdigest() for name, path in migration_files(service, root)}
    if actual != wanted:
        raise ValueError("service schema is not at the expected version")
