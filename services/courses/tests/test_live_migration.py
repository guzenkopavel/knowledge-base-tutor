"""Run only on an empty, disposable Courses database. Both paths roll back."""

import os
import shutil
from contextlib import nullcontext

import psycopg
import pytest

from services.common.migrate import ROOT, migrate
from services.courses.contracts import Failure
from services.courses.interaction import voice
from services.courses.storage import connect


def shape(db):
    return db.execute("""
        SELECT table_name, column_name, data_type, is_nullable, column_default
        FROM information_schema.columns WHERE table_schema='public' ORDER BY 1,2
    """).fetchall(), db.execute("""
        SELECT conrelid::regclass::text, pg_get_constraintdef(oid) FROM pg_constraint
        WHERE connamespace='public'::regnamespace ORDER BY 1,2
    """).fetchall()


@pytest.mark.skipif(
    os.getenv("COURSES_EMPTY_MIGRATION_TEST") != "1", reason="empty DB only"
)
def test_live_upgrade(tmp_path, monkeypatch):
    prior = tmp_path / "services"
    (prior / "common").mkdir(parents=True)
    shutil.copy(ROOT / "services/common/registry.sql", prior / "common")
    folder = prior / "courses/migrations"
    folder.mkdir(parents=True)
    for path in (ROOT / "services/courses/migrations").glob("000[1-6]_*.sql"):
        shutil.copy(path, folder)
    with connect() as db:
        assert (
            db.execute("SELECT to_regclass('public.schema_migrations')").fetchone()[0]
            is None
        )
        migrate(db, "courses")
        clean = shape(db)
        db.rollback()
        db.execute("SELECT 1")  # Keep the prior migration inside the rollback boundary.
        migrate(db, "courses", tmp_path)
        db.execute("""
            INSERT INTO applications VALUES ('a',1,'{}');
            INSERT INTO application_tenants VALUES ('a','t');
            INSERT INTO accounts VALUES ('a','t','s','{}');
            INSERT INTO sessions VALUES ('x','a','t','s',1,now()+interval '1 hour');
            INSERT INTO editions VALUES ('a','t','ed','course','1','h','{}');
            INSERT INTO enrollments VALUES ('a','t','s','e','ed',1,1,'{}');
            INSERT INTO attempts VALUES ('a','t','s','e','att','activity','confirmed','{}');
            INSERT INTO operations VALUES ('op','a','t','s','key','fp','learn',1,'e',1,1,'confirmed','{}');
            INSERT INTO operations VALUES ('before','a','t','s','k1','fp','learn',1,'e',1,1,'accepted','{}');
            INSERT INTO operations VALUES ('after','a','t','s','k2','fp','learn',1,'e',1,1,'reconciling','{}');
            INSERT INTO outbox(op,action,tries) VALUES ('before','evaluate',1),('after','evaluate',1);
            INSERT INTO verdicts VALUES ('a','t','s','e','att',1,'op','{}');
            INSERT INTO lesson_sessions(app_id,tenant_id,subject_id,eid,lesson_id,role_ref,scope_rev,scene_id)
            VALUES ('a','t','s','e','lesson','role','r','scene');
            INSERT INTO call_grants VALUES ('a','t','s','e','c','x',1,'r','ticket',now()+interval '1 hour');
        """)
        migrate(db, "courses")
        migrate(db, "courses")
        assert clean == shape(db)
        assert dict(db.execute("SELECT op,dispatch_started FROM outbox")) == {
            "before": False,
            "after": True,
        }
        assert db.execute("SELECT protocol FROM call_grants").fetchone() == (
            "course.v1",
        )
        monkeypatch.setattr(voice, "connect", lambda: nullcontext(db))
        with pytest.raises(Failure) as error:
            voice.receive({"type": "course.v2.open", "callId": "c", "ticket": "ticket"})
        assert error.value.status == 403
        assert not db.execute("SELECT opened FROM call_grants").fetchone()[0]
        insert = """INSERT INTO course_feedback_deliveries VALUES
          ('a','t',%s,'e',%s,'att',1,%s,'ru','1','h','[{}]')"""
        db.execute(insert, ("s", "d", "op"))
        for values in [("other", "x", "op"), ("s", "x", "other")]:
            # Use a distinct locale to exercise the FK rather than the unique key.
            with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
                db.execute(insert.replace("'ru'", "'en'"), values)
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute(insert, ("s", "d2", "op"))
        issue = "INSERT INTO course_playback_requests VALUES ('c','r',%s,'d','h')"
        db.execute(issue, ("p",))
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute(issue, ("p2",))
        db.rollback()
