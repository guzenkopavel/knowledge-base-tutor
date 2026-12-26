"""HTTP binding for versioned lesson spaces."""

import json

from . import lesson_space, mastery, session, work


def resolver(programs):
    def resolve(db, actor, eid, resource_id):
        work.check(programs is not None)
        return mastery.resolve_lesson_resource(
            db, actor, eid, resource_id, programs.variants()
        )

    return resolve


def read(db, actor, eid, space, programs):
    return lesson_space.read(db, actor, eid, space, resolve=resolver(programs))


def write(db, actor, name, params, data, version, key, fingerprint, programs):
    eid, space = params["id"], params.get("spaceId")
    resolve = resolver(programs)
    if name == "lessonSpaceSubmit":

        def submit():
            frozen = lesson_space.freeze(
                db,
                actor,
                eid,
                space,
                version,
                key,
                data["workRevision"],
                resolve=resolve,
            )
            _e, b = mastery.binding(db, actor, eid, lock=True)
            p = b["public_state"]
            work.check(
                data["generation"] == b["generation"]
                and data["actionId"] == p.get("actionId")
                and data["questionId"] == p.get("questionId")
            )
            entries = frozen["work"]["entries"]
            if frozen["work"].get("provenance"):
                work.check(
                    data.get("source", "text") == "text"
                    and not data.get("transcriptId")
                )
            answers = {k: v for k, v in entries.items() if k != "answer" and not k.startswith("criterion:")}
            criterion_answers = {k.removeprefix("criterion:"): v for k, v in entries.items()
                                 if k.startswith("criterion:")}
            work.check(set(answers) <= {part["id"] for part in p.get("parts", [])})
            text = entries.get("answer", "")
            if frozen["work"]["selections"]:
                text += "\nВыбранные участки: " + json.dumps(
                    frozen["work"]["selections"], ensure_ascii=False
                )
            turn = {
                "generation": data["generation"],
                "actionId": data["actionId"],
                "questionId": data["questionId"],
                "purpose": "answer",
                "text": text,
                "answers": answers,
                "baseRevision": data["baseRevision"],
                "source": data.get("source", "text"),
                "transcriptId": data.get("transcriptId"),
                "toolCapabilities": data.get("toolCapabilities"),
                "criterionParts": data.get("criterionParts"),
                "criterionAnswers": criterion_answers,
            }
            return mastery.turn(
                db,
                actor,
                eid,
                b["action_version"],
                key,
                turn,
                fingerprint=fingerprint,
                lesson_submission=frozen,
            )

        return submit()

    def apply():
        if name == "lessonSpaceOpen":
            result = lesson_space.open(
                db,
                actor,
                eid,
                version,
                key,
                data["resourceId"],
                data["capabilities"],
                resolve=resolve,
                resource_version=data["resourceVersion"],
            )
        elif name == "lessonSpaceChange":
            result = lesson_space.change(
                db, actor, eid, space, version, key, data["operation"], resolve=resolve
            )
        elif name == "lessonSpaceObserve":
            result = lesson_space.observe(
                db, actor, eid, space, version, key, data["receipt"], resolve=resolve
            )
        else:
            result = lesson_space.save(
                db, actor, eid, space, version, key, data["work"], resolve=resolve
            )
        return {
            "resourceId": result.get("id") if name == "lessonSpaceOpen" else space,
            "version": result.get("revision", version),
        }

    return session.receipt(db, actor, key, fingerprint, apply)
