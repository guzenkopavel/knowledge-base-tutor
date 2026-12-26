"""Lesson presentation and work revisions against an isolated Courses database."""
# ruff: noqa: F811
import pytest

from services.courses.contracts import Failure
from services.courses.http.auth import resolve
from services.courses.learning import lesson_space as space
from services.courses.storage import connect
from services.courses.tests.test_mastery_binding import lab, lab_database  # noqa: F401
from services.courses.tests.test_voice_mastery import _lesson


def test_motion_selection_work_and_recovery(lab, monkeypatch):
    client, eid, _, state = _lesson(lab, monkeypatch)
    resource = {"id": "graph", "version": "v1", "kind": "graph", "points": [
        {"time": 0, "position": 0}, {"time": 2, "position": 6},
        {"time": 4, "position": 6}, {"time": 6, "position": 2}]}
    allowed = [True]

    def resolver(_db, _actor, _eid, ident):
        if not allowed[0] or ident != resource["id"]:
            raise Failure(403, "action_denied")
        return resource

    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        opened = space.open(db, actor, eid, state["version"], "open", "graph", {"motion": True}, resolve=resolver)
        ident = opened["id"]
        with pytest.raises(Failure):
            space.freeze(db, actor, eid, ident, opened["revision"], "empty", 1, resolve=resolver)
        def change(s, key, op):
            return space.change(db, actor, eid, ident, s["revision"], key, op, resolve=resolver)

        playing = change(opened, "play", {"type": "play"})
        assert playing["playing"]
        paused = change(playing, "pause", {"type": "pause"})
        at = change(paused, "seek", {"type": "seek", "time": 3})
        assert at["position"] == 3 and not at["playing"]
        selected = change(at, "select", {"type": "select",
            "selection": {"kind": "interval", "start": 4, "end": 6}})
        coordinate = space.context(db, actor, eid, ident, selected["revision"], resolve=resolver)
        assert [p["position"] for p in coordinate["points"]] == [6, 2]
        distance = change(selected, "distance", {"type": "view", "view": "distance"})
        context = space.context(db, actor, eid, ident, distance["revision"], resolve=resolver)
        assert [p["position"] for p in context["points"]] == [6, 10]
        assert distance["selection"] == selected["selection"]
        receipt = {"kind": "shown", "view": "distance", "position": 3,
                   "selection": distance["selection"], "mediaTime": 6, "speechOffset": 4}
        shown = space.observe(db, actor, eid, ident, distance["revision"], "shown", receipt, resolve=resolver)
        assert space.observe(db, actor, eid, ident, distance["revision"], "shown", receipt, resolve=resolver) == shown
        content = {"entries": {"answer": "Координата уменьшается"},
                   "selections": [{"kind": "interval", "start": 4, "end": 6}]}
        saved = space.save(db, actor, eid, ident, distance["revision"], "save", content, resolve=resolver)
        frozen = space.freeze(db, actor, eid, ident, saved["revision"], "submit", saved["workRevision"], resolve=resolver)
        assert frozen["work"] == content
        assert space.freeze(db, actor, eid, ident, saved["revision"], "submit-again", saved["workRevision"],
                            resolve=resolver) == frozen
        assert space.read(db, actor, eid, ident, resolve=resolver)["work"] == content
        replay = change(saved, "play-again", {"type": "play"})
        assert replay["playing"]
        reduced = space.open(db, actor, eid, state["version"], "other-device", "graph", {"motion": False}, resolve=resolver)
        assert reduced["id"] == ident and not reduced["playing"] and reduced["reducedMotion"]
        assert reduced["position"] >= replay["position"]
        allowed[0] = False
        with pytest.raises(Failure):
            space.read(db, actor, eid, ident, resolve=resolver)


def test_reduced_motion_and_stale_revision(lab, monkeypatch):
    client, eid, _, state = _lesson(lab, monkeypatch)
    resource = {"id": "ruler", "version": "v1", "kind": "ruler", "points": [
        {"time": 0, "position": 0}, {"time": 2, "position": 6}]}
    def resolver(*_):
        return resource
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        s = space.open(db, actor, eid, state["version"], "open", "ruler", {"motion": False}, resolve=resolver)
        with pytest.raises(Failure):
            space.change(db, actor, eid, s["id"], 1, "play", {"type": "play"}, resolve=resolver)
        step = space.change(db, actor, eid, s["id"], 1, "step", {"type": "step", "direction": 1}, resolve=resolver)
        assert step["position"] == 2 and step["workRevision"] == 1
        with pytest.raises(Failure):
            space.change(db, actor, eid, s["id"], 1, "stale", {"type": "seek", "time": 0}, resolve=resolver)


def test_text_row_context_preserves_original_work(lab, monkeypatch):
    client, eid, _, state = _lesson(lab, monkeypatch)
    resource = {"id": "case", "version": "case-v1", "kind": "text", "rows": [
        {"id": "anna", "text": "Анна вышла в 09:05."},
        {"id": "boris", "text": "Борис вошёл в 09:10."}]}

    def resolver(*_):
        return resource

    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        def count():
            return db.execute("SELECT count(*) FROM learning_attempts WHERE enrollment=%s", (eid,)).fetchone()[0]
        before = count()
        s = space.open(db, actor, eid, state["version"], "open", "case", {}, resolve=resolver)
        s = space.change(db, actor, eid, s["id"], s["revision"], "select",
                         {"type": "select", "selection": {"kind": "row", "rowId": "boris"}}, resolve=resolver)
        selected = space.context(db, actor, eid, s["id"], s["revision"], resolve=resolver)
        assert selected["row"] == resource["rows"][1]
        with pytest.raises(Failure):
            space.change(db, actor, eid, s["id"], s["revision"], "forged",
                         {"type": "select", "selection": {"kind": "row", "rowId": "unknown"}}, resolve=resolver)
        first = space.save(db, actor, eid, s["id"], s["revision"], "save1",
                           {"entries": {"rule": "Разделять сессии"}, "selections": []}, resolve=resolver)
        second = space.save(db, actor, eid, s["id"], first["revision"], "save2",
                            {"entries": {"boris": "Разделять авторство"}, "selections": []}, resolve=resolver)
        assert second["workRevision"] == first["workRevision"] + 1
        selected = space.context(db, actor, eid, s["id"], second["revision"], resolve=resolver)
        assert selected["workRevision"] == second["workRevision"]
        assert selected["learnerEntry"] == "Разделять авторство"
        assert "rule" not in selected
        with pytest.raises(Failure):
            space.freeze(db, actor, eid, s["id"], second["revision"], "zero", 0, resolve=resolver)
        with pytest.raises(Failure):
            space.freeze(db, actor, eid, s["id"], second["revision"], "boolean", True, resolve=resolver)
        for key, operation in [("type", {"type": []}), ("rate", {"type": "rate", "rate": []}),
                               ("view", {"type": "view", "view": []}),
                               ("row", {"type": "select", "selection": {"kind": "row", "rowId": []}})]:
            with pytest.raises(Failure):
                space.change(db, actor, eid, s["id"], second["revision"], key, operation, resolve=resolver)
        with pytest.raises(Failure):
            space.observe(db, actor, eid, s["id"], second["revision"], "bad-rows", {
                "kind": "shown", "view": "text", "position": None,
                "selection": second["selection"], "rowIds": [[]]}, resolve=resolver)
        stored = db.execute("SELECT content FROM learning_lesson_space_work WHERE space=%s AND revision=%s",
                            (s["id"], first["workRevision"])).fetchone()[0]
        assert stored == first["work"]
        assert count() == before


def test_dictated_work_keeps_scoped_provenance_until_submission(lab, monkeypatch):
    from services.courses.http.auth import hashed
    from services.courses.learning import lesson_meeting as meeting
    from services.courses.learning import voice_mastery as voice
    from services.courses.storage import uid

    client, eid, _path, state = _lesson(lab, monkeypatch)
    with connect() as db:
        token = client.cookies.get("courses_session")
        actor = resolve(db, token)
        grant = voice.issue_mastery(db, actor, eid, state["version"], uid(), {
            "generation": state["generation"], "actionId": state["actionId"],
            "questionId": state["questionId"], "purpose": "answer", "consent": True}, hashed(token))
    lease = voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
    base = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"],
            "deliveryId": lease["deliveryId"], "turnId": uid()}
    voice.receive({**base, "type": "course.v2.start", "seq": 1, "inputRev": 0})
    voice.receive({**base, "type": "course.v2.final", "seq": 2, "inputRev": 1,
                   "text": "Один метр", "author": "verified", "end": "complete"})
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        draft = voice.read_draft(db, actor, "mastery", eid)["draft"]
        def resource(*_):
            return {"id": "case", "version": "v1", "kind": "text", "rows": [{"id": "a", "text": "Строка"}]}
        s = space.open(db, actor, eid, state["version"], "open", "case", {}, resolve=resource)
        content = {"entries": {"answer": "Один метр"}, "selections": [],
                   "provenance": {"answer": {"source": "voice_transcript", "transcriptId": draft["id"]}}}
        with pytest.raises(Failure):
            space.save(db, actor, eid, s["id"], s["revision"], "forged", {**content,
                "entries": {"answer": "Два метра"}}, resolve=resource)
        saved = space.save(db, actor, eid, s["id"], s["revision"], "save", content, resolve=resource)
        assert db.execute("SELECT count(*) FROM learning_mastery_voice_confirmations WHERE draft_id=%s",
                          (draft["id"],)).fetchone()[0] == 0
        meeting_state = meeting.view(db, actor, eid)
        meeting.close(db, actor, eid, meeting_state["revision"], uid(),
                      {"generation": meeting_state["generation"], "meetingId": meeting_state["id"]})
        paused = meeting.view(db, actor, eid)
        meeting.resume(db, actor, eid, paused["revision"], uid(),
                       {"generation": paused["generation"], "meetingId": paused["id"]})
    with pytest.raises(Failure):
        voice.receive({**base, "type": "course.v2.start", "seq": 3, "inputRev": 0})
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        resumed = space.read(db, actor, eid, s["id"], resolve=resource)
        assert resumed["work"] == content and resumed["workRevision"] == saved["workRevision"]
        assert db.execute("SELECT count(*) FROM learning_mastery_voice_confirmations WHERE draft_id=%s",
                          (draft["id"],)).fetchone()[0] == 0
        frozen = space.freeze(db, actor, eid, s["id"], resumed["revision"], "submit", saved["workRevision"], resolve=resource)
        assert frozen["work"]["provenance"] == content["provenance"]
        assert db.execute("SELECT count(*) FROM learning_mastery_voice_confirmations WHERE draft_id=%s",
                          (draft["id"],)).fetchone()[0] == 1
