"""Publish an isolated AppSec edition with an unavailable optional audio block."""

from services.courses.http.auth import authorize
from services.courses.learning.library import Library
from services.courses.learning.publication import prepare, publish
from services.courses.storage import connect

from .ac57_config import instance
from .bootstrap import bootstrap
from .fixtures import seed
from .library import client
from .programs import families, mastery_programs, ref, supports


def main():
    env = bootstrap(instance())
    scope = seed()["actors"]["learner"]
    manifest = mastery_programs()["mobile-appsec"]
    manifest["edition"] += "-ac57"
    optional = dict(manifest["placements"]["support-privacy"])
    optional.update(resource=ref("ac57-audio-unavailable"), format="audio", mandatory=False)
    manifest["placements"]["optional-audio"] = optional
    manifest["steps"]["example"]["placements"].append("optional-audio")
    with client(env, "courses", "learner") as reader:
        draft = prepare(
            manifest, Library(reader, supports), families=families(),
            capabilities={"appsec.v1", "text"},
        )
    if not draft.ready:
        raise RuntimeError(draft.gaps)
    with connect() as db:
        actor = authorize(db, scope["app_id"], scope["tenant_id"], "author", 1)
        row = db.execute(
            "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
            (*actor.scope, manifest["course"]),
        ).fetchone()
        edition = publish(db, actor, draft, expected=row[0] if row else 0,
                          fingerprint=draft.fingerprint)
    print("Изолированная редакция AppSec", edition)


if __name__ == "__main__":
    main()
