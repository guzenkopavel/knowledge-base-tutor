"""Opt-in PostgreSQL check using transaction-local synthetic tables on the existing lab."""
import os

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from scripts.learning_lab.database import docker, settings
from scripts.learning_lab.fixtures import lab_actors
from services.common.migrate import OWNERS
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import lesson_meeting


@pytest.mark.skipif(os.getenv("TEACHER_SCOPE_EXISTING_PG") != "1", reason="Explicit existing lab check")
def test_teacher_scope_on_existing_postgres(monkeypatch):
    _, config = settings("demo", existing_only=True)
    port = int(docker("port", "learning-pg-" + config["id"][:16], "5432/tcp").removeprefix("127.0.0.1:"))
    monkeypatch.setenv("COURSES_PILOT", "1")
    monkeypatch.setenv("COURSES_SERVER_A", config["a"])
    actors = lab_actors()
    learner, old, new = (actors[k] for k in ("learner", "teacher", "alternate"))
    tables = ("accounts", "learning_enrollments", "learning_mastery_bindings", "learning_mastery_commands",
              "learning_events", "learning_mastery_transfers", "learning_lesson_presentation_consents",
              "learning_lesson_presentations", "learning_mastery_voice_grants")
    with psycopg.connect(host="127.0.0.1", port=port, dbname=OWNERS["courses"],  # noqa: SIM117
                         user=OWNERS["courses"], password=config[OWNERS["courses"]],
                         autocommit=True, connect_timeout=4) as db:
        with db.transaction(force_rollback=True):
            for table in tables:
                db.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE public.{} INCLUDING DEFAULTS INCLUDING IDENTITY) ON COMMIT DROP")
                           .format(sql.Identifier(table), sql.Identifier(table)))
            for person, grants in ((learner, ["learn"]), (old, ["review"]), (new, ["review"])):
                db.execute("INSERT INTO accounts(app_id,tenant_id,subject_id,grants) VALUES(%s,%s,%s,%s)",
                           (person["app_id"], person["tenant_id"], person["subject_id"], grants))
            actor = authorize(db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1)
            state = {"meeting": "meeting", "meetingClosed": True, "meetingPreviousStage": "mastery"}
            db.execute("""INSERT INTO learning_enrollments
                (id,app_id,tenant_id,subject_id,edition_id,teacher,stage,state,executor,version)
                VALUES('enrollment',%s,%s,%s,'edition',%s,'paused',%s,'deeptutor',1)""",
                (*actor.owner, old["subject_id"], Jsonb(state)))
            db.execute("""INSERT INTO learning_mastery_bindings
                (id,enrollment,generation,account_revision,topic,status,action_version)
                VALUES('binding','enrollment',1,1,'{}','ready',5)""")
            db.execute("""INSERT INTO learning_mastery_voice_grants
                (call_id,target_kind,target_id,session_hash,request_key,fingerprint,scope,scope_rev)
                VALUES('call','mastery','enrollment','session','key','fp','{}','rev')""")
            body = {"generation": 1, "meetingId": "meeting", "teacherId": new["subject_id"]}
            db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload,status)
                          VALUES('pending','binding','turn','{}','sent')""")
            with pytest.raises(Failure):
                lesson_meeting.change_teacher(db, actor, "enrollment", 1, body)
            db.execute("DELETE FROM learning_mastery_commands WHERE id='pending'")
            with pytest.raises(Failure):
                lesson_meeting.change_teacher(db, actor, "enrollment", 0, body)
            db.execute("UPDATE accounts SET revoked=true WHERE subject_id=%s", (new["subject_id"],))
            with pytest.raises(Failure):
                lesson_meeting.change_teacher(db, actor, "enrollment", 1, body)
            db.execute("UPDATE accounts SET revoked=false WHERE subject_id=%s", (new["subject_id"],))
            result = lesson_meeting.change_teacher(db, actor, "enrollment", 1, body)
            assert result == {"resourceId": "enrollment", "version": 2}
            e, b = lesson_meeting.mastery.binding(db, actor, "enrollment")
            assert e["teacher"] == new["subject_id"] and e["state"]["meetingClosed"]
            assert lesson_meeting.teacher_scope(db, actor, e)["id"] == new["subject_id"]
            assert b["action_version"] == 6
            assert db.execute("SELECT closed FROM learning_mastery_voice_grants WHERE call_id='call'").fetchone()[0]
            assert db.execute("SELECT count(*) FROM learning_events WHERE kind='teacher-changed'").fetchone()[0] == 1
