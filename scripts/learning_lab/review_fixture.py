"""Seed one synthetic reviewed work in the isolated review-tests database."""

import json
import os
import secrets
import sys
from pathlib import Path

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.programs import families, programs
from services.courses.http.auth import authorize, hashed
from services.courses.learning import executor, publication, session
from services.courses.storage import connect, uid
from services.courses.tests.test_learning_session import Port, answer


def main():
    bootstrap("review-tests")
    port = Port()
    actors = seed()["actors"]
    with connect() as db:
        a = actors["learner"]
        editor = authorize(db, a["app_id"], a["tenant_id"], "author", 1)
        m = programs()["mobile-appsec"]
        m["edition"] = uid()
        prepared = publication.prepare(m, port, families=families(), capabilities=m["requiredCapabilities"])
        old = db.execute(
            "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
            (*editor.scope, m["course"]),
        ).fetchone()
        edition = publication.publish(db, editor, prepared, expected=old[0] if old else 0,
                                      fingerprint=prepared.fingerprint)
        if "--catalog-only" in sys.argv:
            return
        subject = "review-" + uid()
        token = secrets.token_urlsafe(32)
        db.execute(
            """INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
            VALUES(%s,%s,%s,'{learn}',%s)""",
            (a["app_id"], a["tenant_id"], subject, hashed(token)),
        )
        learner = authorize(db, a["app_id"], a["tenant_id"], subject, 1)
        eid = session.enrollment(db, learner, edition, actors["teacher"]["subject_id"],
                                 m["requiredCapabilities"])["id"]
    answer(learner, eid, {"retention": "Ирина сохранит документ и снова откроет его."})
    assert executor.tick(access=port.gateway)
    path = Path(os.environ["COURSES_HOME"]) / ("review-token-" + eid)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        f.write(token)
    print(json.dumps({"enrollmentId": eid}))


if __name__ == "__main__":
    main()
