"""Exercise Courses migration histories on an explicitly disposable database.

Set COURSES_MIGRATION_TEST_DSN to an empty companion_courses database.
Each scenario rolls back its complete schema and data.
"""
import os
import shutil

import psycopg
import pytest

from services.common.migrate import (
    COURSES_RECORDING_DIGEST,
    COURSES_RECORDING_NEW,
    COURSES_RECORDING_OLD,
    ROOT,
    migrate,
    migration_files,
    verify_migrations,
)


def history_root(root, history):
    common = root / "services/common"
    common.mkdir(parents=True)
    shutil.copy(ROOT / "services/common/registry.sql", common)
    target = root / "services/courses/migrations"
    target.mkdir(parents=True)
    for path in (ROOT / "services/courses/migrations").glob("*.sql"):
        if history == "main":
            if path.name == "0056_recording_turns.sql":
                shutil.copy(path, target / "0009_recording_turns.sql")
            elif path.name[:4] <= "0008":
                shutil.copy(path, target)
        elif path.name != "0056_recording_turns.sql":
            shutil.copy(path, target)
    return root


def shape(db):
    return (
        db.execute("""SELECT table_name,column_name,data_type,is_nullable,column_default
            FROM information_schema.columns WHERE table_schema='public' ORDER BY 1,2""").fetchall(),
        db.execute("""SELECT conrelid::regclass::text,pg_get_constraintdef(oid)
            FROM pg_constraint WHERE connamespace='public'::regnamespace ORDER BY 1,2""").fetchall(),
        db.execute("""SELECT tablename,indexname,indexdef FROM pg_indexes
            WHERE schemaname='public' ORDER BY 1,2""").fetchall(),
    )


def test_duplicate_versions_are_rejected(tmp_path):
    root = history_root(tmp_path, "branch")
    folder = root / "services/courses/migrations"
    (folder / "0009_other.sql").write_text("SELECT 1;")
    with pytest.raises(ValueError, match="duplicate migration version"):
        migration_files("courses", root)


@pytest.mark.skipif(not os.getenv("COURSES_MIGRATION_TEST_DSN"), reason="disposable PostgreSQL only")
def test_courses_migration_histories(tmp_path):
    main = history_root(tmp_path / "main", "main")
    branch = history_root(tmp_path / "branch", "branch")
    with psycopg.connect(os.environ["COURSES_MIGRATION_TEST_DSN"], autocommit=True) as db:
        assert db.execute("SELECT to_regclass('public.schema_migrations')").fetchone()[0] is None
        shapes = []
        for history in (None, branch, main):
            with db.transaction(force_rollback=True):
                if history:
                    migrate(db, "courses", history)
                    migrate(db, "courses", history)
                if history == main:
                    before = db.execute("""SELECT applied_at FROM schema_migrations
                        WHERE name=%s""", (COURSES_RECORDING_OLD,)).fetchone()
                    index_oid = db.execute("SELECT 'recording_turns_by_call'::regclass::oid").fetchone()
                migrate(db, "courses")
                verify_migrations(db, "courses")
                migrate(db, "courses")
                verify_migrations(db, "courses")
                if history == main:
                    assert db.execute("""SELECT applied_at FROM schema_migrations
                        WHERE name=%s AND digest=%s""",
                        (COURSES_RECORDING_NEW, COURSES_RECORDING_DIGEST)).fetchone() == before
                    assert db.execute("SELECT 'recording_turns_by_call'::regclass::oid").fetchone() == index_oid
                    assert not db.execute("SELECT 1 FROM schema_migrations WHERE name=%s",
                                          (COURSES_RECORDING_OLD,)).fetchone()
                shapes.append(shape(db))
        assert shapes[0] == shapes[1] == shapes[2]

        # Reject malformed legacy histories without changing the ledger.
        with db.transaction(force_rollback=True):
            migrate(db, "courses", main)
            for sql, args in (
                ("UPDATE schema_migrations SET digest=%s WHERE name=%s", ("0" * 64, COURSES_RECORDING_OLD)),
                ("DELETE FROM schema_migrations WHERE name=%s", ("courses/0003_interaction.sql",)),
                ("INSERT INTO schema_migrations(name,digest) VALUES (%s,%s)",
                 (COURSES_RECORDING_NEW, COURSES_RECORDING_DIGEST)),
                ("INSERT INTO schema_migrations(name,digest) VALUES (%s,%s)",
                 ("courses/9999_unknown.sql", "0" * 64)),
            ):
                with db.transaction(force_rollback=True):
                    db.execute(sql, args)
                    before = db.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
                    with pytest.raises(ValueError, match="legacy"):
                        migrate(db, "courses")
                    assert db.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall() == before

            # An error in an intervening migration also rolls back the rename.
            broken = history_root(tmp_path / "broken", "branch")
            shutil.copy(ROOT / "services/courses/migrations/0056_recording_turns.sql",
                        broken / "services/courses/migrations")
            (broken / "services/courses/migrations/0010_learning_profiles.sql").write_text(
                "SELECT missing_test_column;"
            )
            with pytest.raises(psycopg.errors.UndefinedColumn):
                migrate(db, "courses", broken)
            assert db.execute("SELECT 1 FROM schema_migrations WHERE name=%s",
                              (COURSES_RECORDING_OLD,)).fetchone()

        # A normal database containing 0056 must still reject a missing earlier migration.
        with db.transaction(force_rollback=True):
            migrate(db, "courses")
            db.execute("DELETE FROM schema_migrations WHERE name='courses/0010_learning_profiles.sql'")
            with pytest.raises(ValueError, match="inserted before"):
                migrate(db, "courses")
        with db.transaction(force_rollback=True):
            db.execute("CREATE TABLE applications (unexpected int)")
            with pytest.raises(ValueError, match="untracked registry"):
                migrate(db, "courses")
