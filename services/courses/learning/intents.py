"""Private intent versions, one selection claim, and verified enrollment activation."""

import json
import logging
import os
from collections import defaultdict
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import pairwise

from psycopg.types.json import Jsonb

from services.knowledge_library.auth import Failure as LibraryFailure

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import (
    authoring_jobs,
    curriculum,
    mastery,
    pilot_access,
    previews,
    publication,
    release,
    session,
    work,
)
from .catalog.profiles import Ref

log = logging.getLogger(__name__)


def school_options(db, actor, territory, year, subject):
    result = curriculum.school_options(territory, year, subject)
    editions = db.execute("""SELECT d.id,d.manifest FROM learning_editions d
        WHERE d.app_id=%s AND d.tenant_id=%s ORDER BY d.created DESC,d.id""", actor.scope).fetchall()
    for option in result["options"]:
        option["sourceEditionId"] = next((ident for ident, manifest in editions
            if manifest.get("curriculum") == option["curriculum"]
            and manifest["profile"] == option["profile"]
            and pilot_access.school_source_allowed(actor, manifest["course"])
            and mastery.selected(ident, db, actor)), None)
    return result


def _outline(db, actor, edition, manifest):
    outline = mastery.outline(db, actor, edition)
    if outline is not None or not mastery.selected(edition, db, actor):
        return outline
    from .authoring_jobs import visuals

    return {"static_outline": True, "objectives": [
        {"id": key, "title": goal["title"], "prerequisite_ids": goal["prerequisites"],
         "required_visual_tasks": visuals(manifest, key)} for key, goal in manifest["goals"].items()]}


def _owner(db, actor, ident, *, lock=False):
    require(authorize(db, *actor.owner, actor.revision), "learn")
    return work.one(db, """SELECT * FROM learning_intents WHERE id=%s
        AND app_id=%s AND tenant_id=%s AND subject_id=%s""" + (" FOR UPDATE" if lock else ""),
        (ident, *actor.owner))


def _version(db, ident, version):
    return work.one(db, "SELECT * FROM learning_intent_versions WHERE intent=%s AND version=%s",
                    (ident, version))


def validate_input(db, actor, data, programs):
    course = data["course"]
    manifests = programs.programs()
    if course not in manifests:
        raise Failure(422, "invalid_input")
    manifest = manifests[course]
    origin = data["origin"]
    source = data.get("sourceEditionId") or (origin.get("editionId") if origin["kind"] == "template" else None)
    if data.get("sourceEditionId") and origin["kind"] == "template":
        work.check(data["sourceEditionId"] == origin["editionId"])
    if source:
        manifest = publication.edition(db, actor, source)["manifest"]
        work.check(manifest["course"] == course)
    windows = data.get("windows") or origin.get("windows", [])
    if data.get("windows") and origin.get("windows") and data["windows"] != origin["windows"]:
        raise Failure(422, "invalid_input", fields=["windows"])
    if windows and (data.get("weeklyMinutes") not in (None, sum(w["minutes"] for w in windows))
                    or data.get("sessionsPerWeek") not in (None, len(windows))):
        raise Failure(422, "invalid_input", fields=["windows", "weeklyMinutes", "sessionsPerWeek"])
    if data.get("profile") and data["profile"] != manifest["profile"]:
        raise Failure(409, "incomplete_mapping")
    if data.get("languages") is not None:
        reading = set(data["languages"]["reading"])
        supported = {p["goal"] for p in manifest["placements"].values()
                     if p["purpose"] == "teach" and p["format"] == "text" and not p["assists"]
                     and p["role"] in {"demonstrate", "example", "practice"} and p["language"] in reading}
        if not {k for k, g in manifest["goals"].items() if g["mandatory"]} <= supported:
            raise Failure(422, "invalid_input", fields=["languages"])
    school = data.get("school")
    if school:
        options = curriculum.school_options(school["territory"], school["year"], school["subject"],
            programme=Ref(**school["curriculum"]) if school.get("curriculum") else None)["options"]
        if (not source or not school.get("curriculum") or school["curriculum"] != manifest.get("curriculum")
            or not any(o["profile"] == manifest["profile"] and o["curriculum"] == school["curriculum"]
                       for o in options)):
            raise Failure(409, "incomplete_mapping")
    elif "curriculum" in manifest:
        raise Failure(409, "incomplete_mapping")
    if len(json.dumps(context(data), ensure_ascii=False, separators=(",", ":"))) > 1200:
        raise Failure(422, "invalid_input", fields=["context"])
    return data


def context(data):
    origin = data["origin"]
    windows = data.get("windows") or origin.get("windows", [])
    value = {k: data.get(k) for k in ("profile", "school", "languages", "preparation", "context", "presentation")}
    value.update(goal=origin.get("goal"), platform=origin.get("platform"),
                 deadline=data.get("deadline") or origin.get("deadline"), windows=windows,
                 weeklyMinutes=sum(w["minutes"] for w in windows) if windows else data.get("weeklyMinutes"),
                 sessionsPerWeek=len(windows) if windows else data.get("sessionsPerWeek"))
    return value


def preview_request(data):
    origin = dict(data["origin"])
    if origin["kind"] == "request":
        if data.get("windows"):
            origin["windows"] = data["windows"]
        if data.get("deadline"):
            origin["deadline"] = data["deadline"]
        if data.get("languages"):
            languages = data["languages"]
            origin.update(reading=languages["reading"], listening=languages["audio"], answer=languages["answer"])
    return {"course": data["course"], "origin": origin}


def _queue(db, actor, ident, version, data, text, programs, *, confirm=False, explicit=False, source="text"):
    db.execute("""INSERT INTO learning_intent_versions(intent,version,input,fingerprint,status)
                  VALUES(%s,%s,%s,%s,'pending')""",
               (ident, version, Jsonb(data), digest(data)))
    edition = data.get("sourceEditionId") or data["origin"].get("editionId")
    manifest = publication.edition(db, actor, edition)["manifest"] if edition else programs.programs()[data["course"]]
    context = {"title": manifest["title"], "goals": [g["title"] for g in manifest["goals"].values()]}
    content = json.dumps({"request": data, "courseContext": context, "message": text,
                          "confirm": confirm, "explicit": explicit, "source": source},
                         ensure_ascii=False, sort_keys=True)
    db.execute("INSERT INTO learning_intent_jobs(id,intent,version,content) VALUES(%s,%s,%s,%s)",
               (uid(), ident, version, content))


def create(db, actor, data, programs):
    validate_input(db, actor, data, programs)
    ident = uid()
    db.execute("INSERT INTO learning_intents(id,app_id,tenant_id,subject_id,version) VALUES(%s,%s,%s,%s,1)",
               (ident, *actor.owner))
    _queue(db, actor, ident, 1, data, "", programs, confirm=True)
    return {"resourceId": ident, "version": 1, "state": "confirmed"}


def create_voice_draft(db, actor, data, programs):
    """Create a private voice scope without requesting a model or a preview."""
    validate_input(db, actor, data, programs)
    ident = uid()
    db.execute("INSERT INTO learning_intents(id,app_id,tenant_id,subject_id,version) VALUES(%s,%s,%s,%s,1)",
               (ident, *actor.owner))
    db.execute("""INSERT INTO learning_intent_versions(intent,version,input,fingerprint,status)
                  VALUES(%s,1,%s,%s,'draft')""", (ident, Jsonb(data), digest(data)))
    return {"resourceId": ident, "version": 1, "state": "confirmed"}


def turn(db, actor, ident, version, data, programs):
    row = _owner(db, actor, ident, lock=True)
    work.check(row["version"] == version)
    old = _version(db, ident, version)
    work.check(old["status"] in {"draft", "ready", "waiting_input", "rejected"})
    if old["status"] == "draft":
        work.check(data["text"].strip() and (data.get("confirmUnchanged") or data.get("request")))
    work.check(not db.execute("""SELECT 1 FROM learning_intent_selections WHERE intent=%s
                                AND status IN ('queued','preparing','unknown','active')""", (ident,)).fetchone())
    request = validate_input(db, actor, data.get("request") or old["input"], programs)
    new_version = version + 1
    _queue(db, actor, ident, new_version, request, data["text"], programs,
           confirm=bool(data.get("request") or data.get("confirmUnchanged")),
           explicit=bool(data.get("confirmUnchanged")), source=data.get("source", "text"))
    db.execute("UPDATE learning_intents SET version=%s WHERE id=%s", (new_version, ident))
    return {"resourceId": ident, "version": new_version, "state": "confirmed"}


def _preview(db, actor, ident, preview):
    owner = _owner(db, actor, ident)
    link = work.one(db, """SELECT * FROM learning_intent_previews WHERE intent=%s AND preview=%s""",
                    (ident, preview))
    p = previews._get(db, actor, preview)
    v = _version(db, ident, link["version"])
    report = p["report"]
    status = "ready" if report["publishable"] else (
        "pending" if any(b["status"] == "pending" for b in report.get("readiness", {}).get("blocks", []))
        else "incomplete")
    fingerprint = digest([ident, link["version"], v["fingerprint"], preview, report["digest"]])
    return owner, link, p, v, status, fingerprint


def _input_label(key, value):
    if value is None or value == "" or value == []:
        return "не задано"
    if key == "windows":
        return ", ".join(f"{w['start']} · {w['minutes']} мин" for w in value)
    if key == "languages":
        names = {"ru": "русский", "en": "английский", "de": "немецкий", "fr": "французский"}
        def name(lang):
            return names.get(lang, lang)
        return (f"объяснения — {name(value['explanation'])}, чтение — "
                f"{', '.join(map(name, value['reading']))}, аудио — "
                f"{', '.join(map(name, value['audio']))}, ответ — {name(value['answer'])}")
    if key == "school":
        return " · ".join(value[k] for k in ("territory", "year", "subject"))
    if key in {"course", "sourceEditionId", "profile"}:
        return "выбрано" if key != "course" else "выбранный курс"
    if key == "origin":
        return {"template": "шаблон", "import": "импорт", "request": "личный запрос"}[value["kind"]]
    return str(value)


def schedule(data, manifest):
    """Calculate available time before the deadline, counting overlapping windows once."""
    origin = data["origin"]
    windows = data.get("windows") or origin.get("windows", [])
    deadline = data.get("deadline") or origin.get("deadline")
    if not windows or not deadline:
        return None
    try:
        end = datetime.fromisoformat(deadline)
        if end.tzinfo is None:
            return None
        intervals = []
        for window in windows:
            start = datetime.fromisoformat(window["start"])
            if start.tzinfo is None:
                return None
            stop = min(start + timedelta(minutes=window["minutes"]), end)
            if start < stop:
                intervals.append((start, stop))
        merged = []
        for start, stop in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(stop, merged[-1][1]))
            else:
                merged.append((start, stop))
        available = int(sum((stop - start).total_seconds() for start, stop in merged) // 60)
    except (ValueError, TypeError, OverflowError):
        return None
    required = sum(step["minutes"] for step in manifest["steps"].values())
    missing = max(0, required - available)
    return {"requiredMinutes": required, "availableMinutes": available, "missingMinutes": missing,
            "options": ["Изменить окна занятий", "Перенести срок", "Начать с переносом остатка"] if missing else []}


def _first_probe(manifest, goal):
    """Follow the successful path from the entry, then prefer the closest matching probe."""
    steps = manifest["steps"]
    order = []
    key = manifest["entry"]
    while key in steps and key not in order:
        order.append(key)
        key = steps[key]["transitions"]["success"]
    order.extend(sorted(set(steps) - set(order)))
    criteria = goal["criteria"]
    candidates = [(len(set(criteria) - set(steps[key]["criteria"])), index, key)
                  for index, key in enumerate(order)
                  if steps[key]["mode"] != "training" and set(criteria) & set(steps[key]["criteria"])]
    if not candidates:
        return "Проба ещё не выбрана."
    step = steps[min(candidates)[2]]
    actions = [manifest["criteria"][c]["action"].rstrip(" .;") for c in criteria if c in step["criteria"]]
    return "Проверить — " + "; ".join(actions)


def _preview_access_status(actor, preview, status):
    from services.knowledge_library.auth import Failure as LibraryFailure

    from ..engine.deeptutor.guard import GuardDenied

    try:
        if status == "ready":
            check_preview_access(actor, preview)
    except (Failure, LibraryFailure, GuardDenied, OSError):
        return "incomplete"
    return status


def preview_ref(db, actor, ident, preview):
    """Read the status of a preview without resolving titles for its full view."""
    _owner_row, link, _p, _version_row, status, fingerprint = _preview(db, actor, ident, preview)
    return {"id": preview, "version": link["version"], "digest": fingerprint,
            "status": _preview_access_status(actor, preview, status)}


def preview_view(db, actor, ident, preview):
    _owner_row, link, p, version, status, fingerprint = _preview(db, actor, ident, preview)
    m, data = p["manifest"], version["input"]
    from services.knowledge_library.auth import Failure as LibraryFailure

    gaps = list(p["report"]["gaps"])
    checked_status = _preview_access_status(actor, preview, status)
    if status == "ready" and checked_status != "ready":
        gaps.append("Обязательная опора или методика недоступна.")
    status = checked_status
    try:
        sources = _source_titles(actor, m)
    except (Failure, LibraryFailure, OSError):
        sources = {}
        status = "incomplete"
    goals = []
    blocks = {b["id"]: b for b in p["report"].get("readiness", {}).get("blocks", [])}
    for key, goal in m["goals"].items():
        def action(c):
            return m["criteria"][c]["action"].rstrip(" .;")

        goals.append({"id": key, "title": goal["title"],
            "reason": ". ".join(action(c) for c in goal["criteria"]),
            "firstProbe": _first_probe(m, goal),
            "availability": ("Доступно" if blocks[key]["status"] == "ready" else
                             blocks[key].get("reason") or "Требуется сверка") if key in blocks else
                            ("Доступно" if status == "ready" else "Требуется сверка"),
            "prerequisites": goal["prerequisites"], "criteria": goal["criteria"], "required": goal["mandatory"],
            "sources": sources.get(key, [])})
    origin = data["origin"]
    previous = db.execute("""SELECT input FROM learning_intent_versions WHERE intent=%s AND version=%s""",
                          (ident, link["version"] - 1)).fetchone()
    comparison = ["Первый вариант."]
    if previous:
        before = previous[0]
        labels = {"course": "Курс", "origin": "Источник и запрос", "profile": "Профиль",
                  "school": "Школьная программа", "languages": "Языки", "preparation": "Подготовка",
                  "context": "Контекст", "presentation": "Подача", "windows": "Окна занятий",
                  "deadline": "Срок", "weeklyMinutes": "Минут в неделю", "sessionsPerWeek": "Занятий в неделю",
                  "sourceEditionId": "Исходная редакция"}
        comparison = [f"{labels.get(key, key)} — {_input_label(key, before.get(key))} → {_input_label(key, data.get(key))}"
                      for key in data if data[key] != before.get(key)]
        prior = db.execute("""SELECT p.manifest FROM learning_intent_previews l
            JOIN learning_previews p ON p.id=l.preview WHERE l.intent=%s AND l.version=%s""",
            (ident, link["version"] - 1)).fetchone()
        if prior:
            old = prior[0]
            comparison.extend("Добавлена цель — " + g["title"] for k, g in m["goals"].items() if k not in old["goals"])
            comparison.extend("Удалена цель — " + g["title"] for k, g in old["goals"].items() if k not in m["goals"])
            comparison.extend("Изменена цель — " + g["title"] for k, g in m["goals"].items()
                              if k in old["goals"] and (g != old["goals"][k] or any(
                                  m["criteria"][c] != old["criteria"].get(c) for c in g["criteria"])))
            comparison.append(f"Нагрузка — {sum(s['minutes'] for s in old['steps'].values())} → "
                              f"{sum(s['minutes'] for s in m['steps'].values())} мин.")
        if not comparison:
            comparison = ["Параметры сохранены."]
    return {"id": preview, "version": link["version"], "digest": fingerprint, "status": status,
        "readiness": p["report"].get("readiness"), "draftVersion": p["report"]["version"],
        "title": m["title"], "minutes": sum(s["minutes"] for s in m["steps"].values()),
        "windows": data.get("windows") or origin.get("windows", []), "reading": (data.get("languages") or {}).get("reading", origin.get("reading", [])),
        "listening": (data.get("languages") or {}).get("audio", origin.get("listening", [])),
        "goals": goals, "gaps": gaps, "comparison": comparison, "schedule": schedule(data, m)}


def _source_titles(actor, manifest):
    from .executor import gateway
    from .library import matches

    groups = defaultdict(list)
    for p in manifest["placements"].values():
        if p["purpose"] == "teach":
            groups[(p["role"], p["format"])].append(p)
    result = defaultdict(list)
    with gateway(actor) as lib:
        for (role, fmt), placements in groups.items():
            for start in range(0, len(placements), 100):
                page = placements[start:start + 100]
                reply = lib.client.call("resolve", {"refs": [p["resource"] for p in page],
                    "role": role, "format": fmt, "purpose": "teach"})
                for p, entry in zip(page, reply["items"], strict=True):
                    if matches(entry, p):
                        title = entry["item"]["title"]
                        if title.startswith("Условие · "):
                            title = "Условие упражнения — " + manifest["goals"][p["goal"]]["title"]
                        if title not in result[p["goal"]]:
                            result[p["goal"]].append(title)
    return result


def view(db, actor, ident):
    from .presentation import safe_intent_text

    owner = _owner(db, actor, ident)
    version = _version(db, ident, owner["version"])
    refs = []
    for (pid,) in db.execute("SELECT preview FROM learning_intent_previews WHERE intent=%s ORDER BY version", (ident,)):
        refs.append(preview_ref(db, actor, ident, pid))
    data = version["input"]
    windows = data.get("windows") or data["origin"].get("windows", [])
    messages = [{**m, "text": safe_intent_text(m["text"])} if m["role"] == "teacher" else m
                for m in version["messages"]]
    return {"id": ident, "version": owner["version"], "status": version["status"],
            "messages": [m for m in messages if m["text"]], "request": data, "previews": refs, "windows": windows,
            "weeklyMinutes": sum(w["minutes"] for w in windows) if windows else data.get("weeklyMinutes"),
            "sessionsPerWeek": len(windows) if windows else data.get("sessionsPerWeek")}


def save_preview(db, actor, ident, version, draft, data):
    row = _owner(db, actor, ident, lock=True)
    work.check(row["version"] == version)
    v = _version(db, ident, version)
    work.check(v["status"] in {"ready", "waiting_input"})
    existing = db.execute("SELECT preview FROM learning_intent_previews WHERE intent=%s AND version=%s",
                          (ident, version)).fetchone()
    if existing:
        return {"resourceId": existing[0], "version": version}
    result = previews.save(db, actor, draft, data)
    db.execute("INSERT INTO learning_intent_previews VALUES(%s,%s,%s)", (result["resourceId"], ident, version))
    return {**result, "version": version}


def select(db, actor, ident, version, data):
    owner, link, p, v, status, fp = _preview(db, actor, ident, data["previewId"])
    owner = _owner(db, actor, ident, lock=True)
    work.check(owner["version"] == version == link["version"] == data["previewVersion"] and fp == data["digest"]
               and status == "ready" and p["report"]["publishable"])
    timing = schedule(v["input"], p["manifest"])
    if timing and timing["missingMinutes"] and data.get("acceptCarryover") is False:
        raise Failure(409, "carryover_choice_required")
    carryover = ({**timing, "preview": data["previewId"], "digest": fp}
                 if timing and timing["missingMinutes"] and data.get("acceptCarryover") else None)
    old = db.execute("""SELECT id,status FROM learning_intent_selections WHERE intent=%s
                        AND status IN ('queued','preparing','unknown','active')""", (ident,)).fetchone()
    if old:
        work.check(db.execute("SELECT preview,digest,teacher,capabilities,carryover FROM learning_intent_selections WHERE id=%s",
                              (old[0],)).fetchone() == (data["previewId"], fp, data["teacherId"], data["capabilities"], carryover))
        return {"resourceId": old[0], "version": version, "state": "confirmed" if old[1] == "active" else "queued"}
    claim = uid()
    db.execute("""INSERT INTO learning_intent_selections(id,intent,version,preview,digest,teacher,capabilities,status,carryover)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,'queued',%s)""",
               (claim, ident, version, data["previewId"], fp, data["teacherId"], Jsonb(data["capabilities"]),
                Jsonb(carryover) if carryover else None))
    return {"resourceId": claim, "version": version, "state": "queued"}


def selection(db, actor, ident):
    _owner(db, actor, ident)
    row = db.execute("""SELECT id,status,enrollment FROM learning_intent_selections WHERE intent=%s
                        ORDER BY created DESC LIMIT 1""", (ident,)).fetchone()
    return {"status": row[1], "selectionId": row[0], "enrollmentId": row[2] if row[1] == "active" else None} if row else {"status": "none"}


def check_preview_access(actor, preview):
    from .executor import gateway

    with connect() as db:
        p = previews._get(db, actor, preview)
        work.check(p["compiled"] and p["report"]["publishable"])
        for step in p["manifest"]["steps"].values():
            session.policy(db, actor, step)
        placements = {k: v for k, v in p["manifest"]["placements"].items() if v["mandatory"]}
    with gateway(actor) as lib:
        work.check(all(lib.inspect(placements).values()))
    report = authoring_jobs.public_report(actor, preview)
    work.check(report["publishable"])


def tick_selection():
    if not release.writable() or not release.deeptutor_live() or not os.getenv("COURSES_MASTERY_HOME"):
        return False
    with connect() as db:
        row = db.execute("""SELECT id,intent,preview,enrollment,status FROM learning_intent_selections
            WHERE (expires IS NULL OR expires<=clock_timestamp()) AND
            (status='queued' OR (status='preparing' AND enrollment IS NULL)
            OR (status IN ('preparing','unknown') AND enrollment IS NOT NULL AND EXISTS (
                SELECT 1 FROM learning_mastery_bindings b WHERE b.enrollment=learning_intent_selections.enrollment
                AND b.status IN ('ready','rejected','requires_review'))))
            ORDER BY created FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
        if not row:
            return False
        ident, intent, preview, enrollment, _status = row
        lease = uid()
        db.execute("""UPDATE learning_intent_selections SET status='preparing',lease=%s,
                      expires=now()+interval '10 minutes' WHERE id=%s""", (lease, ident))
    try:
        with connect() as db:
            actor = _job_actor(db, intent)
        if enrollment:
            with connect() as db:
                b = work.one(db, "SELECT * FROM learning_mastery_bindings WHERE enrollment=%s", (enrollment,))
                if b["status"] in {"pending", "unknown"}:
                    db.execute("UPDATE learning_intent_selections SET status='unknown' WHERE id=%s AND status='preparing'",
                               (ident,))
                    return True
        check_preview_access(actor, preview)
        if enrollment:
            with connect() as db:
                binding = work.one(db, """SELECT * FROM learning_mastery_bindings WHERE enrollment=%s""", (enrollment,))
            work.check(binding["status"] == "ready" and binding["snapshot"]
                       and mastery.valid_map(binding["topic"], binding["snapshot"]["state"]))
        with connect() as db:
            claim = work.one(db, "SELECT * FROM learning_intent_selections WHERE id=%s FOR UPDATE", (ident,))
            work.check(claim["lease"] == lease)
            owner = _owner(db, actor, intent, lock=True)
            _, link, _, _, ready, fp = _preview(db, actor, intent, preview)
            work.check(claim["status"] in {"preparing", "unknown"} and owner["version"] == link["version"]
                       and fp == claim["digest"] and ready == "ready")
            if not enrollment:
                if claim["enrollment"]:
                    return True
                e = session.enrollment(db, actor, preview, claim["teacher"], claim["capabilities"], allow_intent=True)
                db.execute("UPDATE learning_enrollments SET activated=false WHERE id=%s", (e["id"],))
                db.execute("""UPDATE learning_intent_selections SET enrollment=%s,lease=NULL,expires=NULL
                              WHERE id=%s""", (e["id"], ident))
            else:
                work.check(claim["enrollment"] == enrollment)
                b = work.one(db, "SELECT * FROM learning_mastery_bindings WHERE enrollment=%s FOR UPDATE", (enrollment,))
                work.check(b["status"] == "ready" and mastery.valid_map(b["topic"], b["snapshot"]["state"]))
                db.execute("UPDATE learning_enrollments SET activated=true WHERE id=%s", (enrollment,))
                db.execute("""UPDATE learning_intent_selections SET status='active',lease=NULL,expires=NULL
                              WHERE id=%s""", (ident,))
                _selection_receipt(db, ident, "confirmed")
                command = uid()
                root = mastery._root_turn(db, b["id"], command, "message")
                db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload,root_turn)
                    VALUES(%s,%s,'turn',%s,%s)""",
                    (command, b["id"], Jsonb({"purpose": "message", "text": "Начни занятие."}), root))
                db.execute("UPDATE learning_mastery_bindings SET status='pending' WHERE id=%s", (b["id"],))
    except (Failure, LibraryFailure, RuntimeError, OSError):
        log.exception("Intent selection %s cannot be activated", ident)
        with connect() as db:
            changed = db.execute("""UPDATE learning_intent_selections SET status='rejected',lease=NULL,expires=NULL
                WHERE id=%s AND lease=%s AND status='preparing' RETURNING id""", (ident, lease)).fetchone()
            if changed:
                _selection_receipt(db, ident, "rejected")
    return True


def _selection_receipt(db, ident, state):
    db.execute("""UPDATE learning_operations SET receipt=receipt || %s
                  WHERE receipt->>'resourceId'=%s""", (Jsonb({"state": state}), ident))


def _requirements(manifest, outline):
    visuals = {o["id"]: o.get("required_visual_tasks", []) for o in (outline or {}).get("objectives", [])}
    result = {}
    for key, goal in manifest["goals"].items():
        if not goal["mandatory"]:
            continue
        criteria = {c: manifest["criteria"][c] for c in goal["criteria"]}
        checks = [{k: s[k] for k in ("mode", "method", "view", "help", "criteria")}
                  for s in manifest["steps"].values()
                  if s["mode"] != "training" and set(s["criteria"]) & set(criteria)]
        # An optional training view can support an existing outcome without
        # making that view part of the independent assessment requirement.
        assessed_visual = any(s["view"] in {"graph", "distance-graph", "table"} for s in checks)
        assessed_visual |= any(p["goal"] == key and p["mandatory"] and p["purpose"] == "assess"
                               and p["format"] in {"graph", "table"}
                               for p in manifest["placements"].values())
        result[key] = {"goal": goal, "criteria": criteria, "checks": checks,
                       "visuals": visuals.get(key, []) if assessed_visual else []}
    return result


def _describe(requirements):
    return [r["goal"]["title"] + " — " + "; ".join(c["action"] for c in r["criteria"].values())
            + " · " + ", ".join(sorted({c["mode"] + "/" + c["view"] + "/" + c["help"] for c in r["checks"]}))
            + (" · график" if r["visuals"] else "") for r in requirements.values()]


def _goal_order(manifest, outline):
    goals = manifest["goals"]
    if outline and outline.get("personal_order"):
        return outline["personal_order"]
    entry = manifest["steps"][manifest["entry"]]["placements"]
    placements = manifest["placements"]
    priority = {placements[p]["goal"] for p in entry if p in placements}
    return [o["id"] for o in authoring_jobs.order(
        [{"id": k, "prerequisite_ids": g["prerequisites"]} for k, g in goals.items()], priority)]


def _open(db, eid):
    return [r[0] for r in db.execute("""SELECT id FROM learning_attempts
        WHERE enrollment=%s AND NOT closed ORDER BY id""", (eid,))]


def propose_change(db, actor, eid, version, data):
    e = work.owner(db, actor, eid)
    work.check(e["version"] == version and not e["frozen"])
    original = publication.edition(db, actor, e["edition_id"])
    old_outline = _outline(db, actor, e["edition_id"], original["manifest"])
    target_id = data.get("targetEditionId") or e["edition_id"]
    target = publication.edition(db, actor, target_id)
    outline = _outline(db, actor, target_id, target["manifest"])
    work.check(outline and old_outline and target["manifest"]["course"] == original["manifest"]["course"])
    before = _requirements(original["manifest"], old_outline)
    after = _requirements(target["manifest"], outline)
    removed = set(before) - set(after)
    work.check(set(data["removeGoals"]) == removed)
    for old, new in data["replacements"].items():
        work.check(old in before and new in after and old != new)
    for key in data["addVisualGoals"]:
        work.check(key in after and "table_graph" in after[key]["visuals"]
                   and "table_graph" not in before.get(key, {}).get("visuals", []))
    # Every removed required result needs an explicit decision, even if replaced.
    work.check(not removed or data.get("targetEditionId"))
    ordered = data.get("order")
    if ordered is not None:
        goals = target["manifest"]["goals"]
        work.check(len(ordered) == len(goals) and set(ordered) == set(goals))
        done = set()
        for key in ordered:
            work.check(set(goals[key]["prerequisites"]) <= done)
            done.add(key)
    preserved = [key for key in before if key in after and before[key] == after[key]]
    changed = before != after
    policy = original["manifest"].get("outcomePolicy", "fixed")
    if policy == "fixed" and target["manifest"].get("outcomePolicy", "fixed") != "fixed":
        raise Failure(403, "action_denied")
    minutes = lambda m: sum(s["minutes"] for s in m["steps"].values())
    comparison = {"policy": policy, "before": [f"{minutes(original['manifest'])} мин", *_describe(before)],
                  "after": [f"{minutes(target['manifest'])} мин", *_describe(after)],
                  "preserved": _describe({k: before[k] for k in preserved}),
                  "remaining": _describe({k: v for k, v in after.items() if k not in preserved}),
                  "reason": data["reason"]}
    if ordered is not None:
        previous_order = _goal_order(original["manifest"], old_outline)
        comparison["before"].append("Порядок — " + " → ".join(
            original["manifest"]["goals"][k]["title"] for k in previous_order))
        comparison["after"].append("Порядок — " + " → ".join(
            target["manifest"]["goals"][k]["title"] for k in ordered))
    outline = deepcopy(outline)
    old_context = old_outline.get("learner_context") or {}
    new_context = deepcopy(old_context)
    if data.get("windows") is not None:
        windows = data["windows"]
        work.check(bool(windows))
        try:
            intervals = sorted((datetime.fromisoformat(w["start"]), w["minutes"]) for w in windows)
            work.check(all(t.tzinfo is not None for t, _ in intervals))
            work.check(all(a + timedelta(minutes=m) <= b for (a, m), (b, _) in pairwise(intervals)))
        except (ValueError, TypeError):
            raise Failure(422, "invalid_input", fields=["windows"])
        new_context.update(windows=windows, sessionsPerWeek=len(windows),
                           weeklyMinutes=sum(w["minutes"] for w in windows))
    if data.get("languages") is not None:
        new_context["languages"] = data["languages"]
        reading = set(data["languages"]["reading"])
        available = {p["goal"] for p in target["manifest"]["placements"].values()
                     if p["purpose"] == "teach" and p["format"] == "text" and not p["assists"]
                     and p["role"] in {"demonstrate", "example", "practice"} and p["language"] in reading}
        work.check({k for k, g in target["manifest"]["goals"].items() if g["mandatory"]} <= available)
    if new_context != old_context:
        outline["learner_context"] = new_context
        for label, ctx in (("before", old_context), ("after", new_context)):
            if ctx.get("weeklyMinutes") is not None:
                comparison[label].append(f"В неделю — {ctx['weeklyMinutes']} мин, занятий — {ctx.get('sessionsPerWeek')}.")
            if ctx.get("languages"):
                lang = ctx["languages"]
                comparison[label].append(f"Объяснения — {lang['explanation']}; чтение — {', '.join(lang['reading'])}; "
                                         f"аудио — {', '.join(lang['audio'])}; ответ — {lang['answer']}.")
        if data.get("windows") is not None:
            from . import progress

            records = progress._read(db, actor)
            record = records[eid]
            goals = progress.score(target["manifest"], progress._sources(records, record), datetime.now(UTC))
            remaining = {key for key, result in zip(target["manifest"]["goals"], goals, strict=True)
                         if result.mandatory and not result.confirmed}
            criteria = {c for key in remaining for c in target["manifest"]["goals"][key]["criteria"]}
            needed = sum(s["minutes"] for s in target["manifest"]["steps"].values()
                         if set(s["criteria"]) & criteria or any(
                             target["manifest"]["placements"][p]["goal"] in remaining
                             for p in s["placements"] if p in target["manifest"]["placements"]))
            budget = new_context["weeklyMinutes"]
            comparison["after"].append(f"Оценка оставшейся работы — {needed} мин; "
                                       f"дефицит на неделю — {max(0, needed - budget)} мин.")
    candidate = {"edition": target_id, "manifest": target["manifest"], "compiled": target["compiled"],
                 "outline": outline, "changed": changed, "open": _open(db, eid),
                 "preserved": preserved, "order": ordered}
    ident = uid()
    fp = digest([eid, e["generation"], e["edition_id"], data, comparison, candidate])
    reorder = ordered is not None and not changed and target_id == e["edition_id"]
    db.execute("""INSERT INTO learning_outcome_changes(id,enrollment,generation,base_edition,digest,
        request,comparison,candidate,status,revision_phase) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (ident, eid, e["generation"], e["edition_id"], fp, Jsonb(data), Jsonb(comparison), Jsonb(candidate),
         "preparing" if reorder else "proposed", "prepare" if reorder else "none"))
    return {"resourceId": ident, "version": 1}


def changes(db, actor, eid):
    e = work.owner(db, actor, eid, write=False)
    current = publication.edition(db, actor, e["edition_id"])
    outline = _outline(db, actor, e["edition_id"], current["manifest"]) or {}
    goals = current["manifest"]["goals"]
    order = _goal_order(current["manifest"], outline)
    context = outline.get("learner_context") or {}
    rows = db.execute("""SELECT id,version,digest,status,comparison,candidate,generation FROM learning_outcome_changes
                         WHERE enrollment=%s ORDER BY created,id""", (eid,)).fetchall()
    candidates = [{"id": i, "title": m["title"], "digest": fp,
                   "removedGoals": [{"id": k, "title": g["title"]} for k, g in current["manifest"]["goals"].items()
                                    if g["mandatory"] and k not in m["goals"]],
                   "addedGoals": [{"id": k, "title": g["title"]} for k, g in m["goals"].items()
                                  if g["mandatory"] and k not in current["manifest"]["goals"]]}
                  for i, m, fp in db.execute(
        """SELECT d.id,d.manifest,d.digest FROM learning_editions d
           WHERE d.app_id=%s AND d.tenant_id=%s AND d.course=%s AND d.id<>%s ORDER BY d.edition,d.id""",
        (*actor.scope, current["manifest"]["course"], e["edition_id"])) if mastery.selected(i, db, actor)]
    return {"changes": [{"id": i, "version": v, "digest": fp, "status": s, **c,
                         "outcomesChanged": candidate["changed"],
                         "needsReconciliation": generation != e["generation"] and s in ("proposed", "accepted")}
                        for i, v, fp, s, c, candidate, generation in rows],
            "candidates": candidates,
            "goals": [{"id": k, "title": goals[k]["title"], "prerequisites": goals[k]["prerequisites"]}
                      for k in order],
            "context": {"windows": context.get("windows") or [], "languages": context.get("languages")}}


def decide_change(db, actor, eid, ident, version, data):
    e = work.owner(db, actor, eid)
    work.check(not e["frozen"])
    change = work.one(db, "SELECT * FROM learning_outcome_changes WHERE id=%s AND enrollment=%s FOR UPDATE",
                      (ident, eid))
    work.check(change["version"] == version and change["digest"] == data["digest"]
               and change["status"] == "proposed")
    if data["decision"] == "keep":
        status = "kept"
    elif data["decision"] == "reconcile":
        work.check(e["generation"] != change["generation"] and e["edition_id"] == change["base_edition"])
        successor = propose_change(db, actor, eid, e["version"], change["request"])
        db.execute("UPDATE learning_outcome_changes SET status='rejected',version=version+1 WHERE id=%s", (ident,))
        work.event(db, e, "outcome-reconciled", {"original": ident, "successor": successor["resourceId"]})
        return successor
    else:
        work.check(e["generation"] == change["generation"] and e["edition_id"] == change["base_edition"]
                   and set(_open(db, eid)) <= set(change["candidate"]["open"]))
        if change["revision_phase"] == "preview_ready":
            work.check(change["revision"]["receipt"]["expires_at"] > datetime.now(UTC).timestamp())
        if change["candidate"]["changed"] and change["comparison"]["policy"] != "learner_consent":
            raise Failure(403, "action_denied")
        work.check(not db.execute("""SELECT 1 FROM learning_outcome_changes WHERE enrollment=%s
            AND status IN ('accepted','pending','unknown')""", (eid,)).fetchone())
        status = "accepted"
    db.execute("UPDATE learning_outcome_changes SET status=%s,version=version+1 WHERE id=%s", (status, ident))
    return {"resourceId": ident, "version": version + 1}


def _unfinished(db, eid):
    return bool(_open(db, eid) or db.execute("""SELECT 1 FROM outbox_v2 WHERE enrollment=%s
        AND status IN ('queued','sent','unknown')""", (eid,)).fetchone()
        or db.execute("""SELECT 1 FROM learning_mastery_bindings b JOIN learning_enrollments e
            ON e.id=b.enrollment AND e.generation=b.generation WHERE b.enrollment=%s
            AND NOT coalesce((e.state->>'meetingClosed')::boolean,false)
            AND e.state->'changeBoundary' IS NULL
            AND (nullif(b.snapshot->'state'->'active_action','null'::jsonb) IS NOT NULL
              OR nullif(b.snapshot->'state'->'pending_question','null'::jsonb) IS NOT NULL
              OR nullif(b.snapshot->'state'->'text_prompt','null'::jsonb) IS NOT NULL
              OR (NOT coalesce(b.snapshot->'state' ? 'text_prompt',false)
                  AND b.public_state->>'actionId' IS NOT NULL))""", (eid,)).fetchone()
        or db.execute("""SELECT 1 FROM learning_mastery_commands c JOIN learning_mastery_bindings b ON b.id=c.binding
            WHERE b.enrollment=%s AND c.status IN ('queued','sent','unknown')""", (eid,)).fetchone())


def answer_boundary(db, enrollment, binding, transcript_ids):
    """Hold the next card after a proven submission while an accepted reorder applies."""
    row = db.execute("""SELECT id FROM learning_outcome_changes WHERE enrollment=%s
        AND generation=%s AND status IN ('accepted','pending') AND revision_phase='committed'
        AND candidate->>'changed'='false' AND nullif(candidate->'order','null'::jsonb) IS NOT NULL
        ORDER BY created LIMIT 1""", (enrollment["id"], enrollment["generation"])).fetchone()
    if not row:
        return False
    enrollment["state"]["changeBoundary"] = {"change": row[0], "binding": binding,
                                            "messages": list(transcript_ids)}
    return True


def check_edition_access(actor, edition):
    from . import mastery_guard
    from .executor import gateway

    with connect() as db:
        ed = publication.edition(db, actor, edition)
        outline = _outline(db, actor, edition, ed["manifest"])
        work.check(outline)
        for step in ed["manifest"]["steps"].values():
            session.policy(db, actor, step)
        placements = {k: v for k, v in ed["manifest"]["placements"].items() if v["mandatory"]}
    with gateway(actor) as lib:
        work.check(all(lib.inspect(placements).values()))
    mastery_guard._check_grants(actor, [{"placement": g["placement"]} for g in outline.get("source_bindings", [])])


def tick_change():
    if not release.writable() or not release.deeptutor_live() or not os.getenv("COURSES_MASTERY_HOME"):
        return False
    with connect() as db:
        row = db.execute("""SELECT c.id,c.enrollment,c.candidate_enrollment FROM learning_outcome_changes c
            JOIN learning_enrollments owner ON owner.id=c.enrollment
            WHERE NOT owner.frozen AND owner.generation=c.generation AND c.status IN ('accepted','pending','unknown')
            AND c.revision_phase IN ('none','committed')
            AND (c.expires IS NULL OR c.expires<=clock_timestamp())
            AND ((c.candidate_enrollment IS NULL AND NOT EXISTS (
                SELECT 1 FROM learning_attempts a WHERE a.enrollment=c.enrollment AND NOT a.closed)
                AND NOT EXISTS (SELECT 1 FROM outbox_v2 o WHERE o.enrollment=c.enrollment
                    AND o.status IN ('queued','sent','unknown'))
                AND NOT EXISTS (SELECT 1 FROM learning_mastery_commands m JOIN learning_mastery_bindings b
                    ON b.id=m.binding WHERE b.enrollment=c.enrollment AND m.status IN ('queued','sent','unknown'))
                AND NOT EXISTS (SELECT 1 FROM learning_mastery_bindings b JOIN learning_enrollments e
                    ON e.id=b.enrollment AND e.generation=b.generation WHERE b.enrollment=c.enrollment
                    AND NOT coalesce((e.state->>'meetingClosed')::boolean,false)
                    AND e.state->'changeBoundary' IS NULL
                    AND (nullif(b.snapshot->'state'->'active_action','null'::jsonb) IS NOT NULL
                      OR nullif(b.snapshot->'state'->'pending_question','null'::jsonb) IS NOT NULL
                      OR nullif(b.snapshot->'state'->'text_prompt','null'::jsonb) IS NOT NULL
                      OR (NOT coalesce(b.snapshot->'state' ? 'text_prompt',false)
                          AND b.public_state->>'actionId' IS NOT NULL))))
                OR EXISTS (SELECT 1 FROM learning_mastery_bindings b WHERE b.enrollment=c.candidate_enrollment
                    AND b.status IN ('ready','rejected','requires_review')))
            ORDER BY c.created FOR UPDATE OF owner,c SKIP LOCKED LIMIT 1""").fetchone()
        if not row:
            return False
        ident, eid, _candidate_id = row
        lease = uid()
        db.execute("""UPDATE learning_outcome_changes SET status='pending',lease=%s,
                      expires=now()+interval '10 minutes' WHERE id=%s""", (lease, ident))
        change = work.one(db, "SELECT * FROM learning_outcome_changes WHERE id=%s", (ident,))
    try:
        with connect() as db:
            e = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s", (eid,))
            actor_row = db.execute("""SELECT revision FROM accounts WHERE app_id=%s AND tenant_id=%s
                                      AND subject_id=%s""", (e["app_id"], e["tenant_id"], e["subject_id"])).fetchone()
            work.check(actor_row)
            actor = authorize(db, e["app_id"], e["tenant_id"], e["subject_id"], actor_row[0])
            require(actor, "learn")
        check_edition_access(actor, change["candidate"]["edition"])
        with connect() as db:
            current = work.owner(db, actor, eid)
            c = work.one(db, "SELECT * FROM learning_outcome_changes WHERE id=%s FOR UPDATE", (ident,))
            work.check(not current["frozen"] and current["generation"] == c["generation"] and current["edition_id"] == c["base_edition"]
                       and c["status"] == "pending" and c["lease"] == lease)
            if _unfinished(db, eid):
                db.execute("""UPDATE learning_outcome_changes SET status='accepted',lease=NULL,expires=NULL
                    WHERE id=%s AND lease=%s AND status='pending'""", (ident, lease))
                return False
            if not c["candidate_enrollment"]:
                personal = "personal-outcome-" + uid()
                candidate = c["candidate"]
                outline = dict(candidate["outline"])
                if candidate["order"]:
                    outline["personal_order"] = candidate["order"]
                if c["revision_phase"] == "committed":
                    outline["personal_revision"] = {
                        "change": ident, "preview": c["revision"]["receipt"]["preview_id"],
                        "changes_digest": c["revision"]["receipt"]["changes_digest"],
                        "applied_revision": c["revision"]["applied_revision"],
                    }
                outline.pop("outline_digest", None)
                outline["outline_digest"] = digest(outline)
                fp = digest([c["digest"], outline["outline_digest"]])
                db.execute("""INSERT INTO learning_personal_editions
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (personal, *actor.owner, c["base_edition"], Jsonb(candidate["manifest"]),
                     Jsonb(candidate["compiled"]), Jsonb(outline), fp))
                db.execute("""INSERT INTO learning_previews
                    (id,app_id,tenant_id,subject_id,digest,report,manifest,compiled,request)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'{}')""",
                    (personal, *actor.owner, fp, Jsonb({"publishable": True, "digest": fp, "version": 0}),
                     Jsonb(candidate["manifest"]), Jsonb(candidate["compiled"])))
                hidden = session.enrollment(db, actor, personal, current["teacher"],
                    [*candidate["manifest"]["requiredCapabilities"], "mastery.v1"], allow_intent=True)
                generation = db.execute("""SELECT greatest(%s,coalesce(max(generation),0))+1
                    FROM learning_mastery_bindings WHERE enrollment=%s""",
                    (current["generation"], eid)).fetchone()[0]
                db.execute("UPDATE learning_enrollments SET activated=false,generation=%s WHERE id=%s",
                           (generation, hidden["id"]))
                db.execute("UPDATE learning_mastery_bindings SET generation=%s WHERE enrollment=%s",
                           (generation, hidden["id"]))
                db.execute("""UPDATE learning_outcome_changes SET candidate_enrollment=%s,lease=NULL,expires=NULL
                              WHERE id=%s""",
                           (hidden["id"], ident))
            else:
                hidden_id = c["candidate_enrollment"]
                b = work.one(db, "SELECT * FROM learning_mastery_bindings WHERE enrollment=%s FOR UPDATE", (hidden_id,))
                hidden = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s", (hidden_id,))
                work.check(b["status"] == "ready" and b["snapshot"] and mastery.valid_map(b["topic"], b["snapshot"]["state"]))
                # The original work remains bound to its original requirements.
                original = publication.edition(db, actor, current["edition_id"])["manifest"]
                original_outline = _outline(db, actor, current["edition_id"], original)
                old_req = _requirements(original, original_outline)
                new_req = _requirements(hidden["manifest"] if "manifest" in hidden else c["candidate"]["manifest"],
                                        c["candidate"]["outline"])
                eligible = {criterion for key, req in old_req.items()
                            if key in new_req and req == new_req[key] for criterion in req["criteria"]}
                attempts = db.execute("SELECT id,context FROM learning_attempts WHERE enrollment=%s FOR UPDATE",
                                      (eid,)).fetchall()
                for attempt_id, ctx in attempts:
                    allowed = eligible & set(ctx.get("eligibleCriteria", eligible))
                    db.execute("UPDATE learning_attempts SET context=%s WHERE id=%s",
                               (Jsonb({**ctx, "editionId": ctx.get("editionId", current["edition_id"]),
                                       "eligibleCriteria": sorted(allowed)}), attempt_id))
                db.execute("UPDATE learning_mastery_bindings SET enrollment=%s WHERE id=%s", (eid, b["id"]))
                closed = bool(current["state"].get("meetingClosed"))
                next_state = {"mastery": b["id"], "meeting": current["state"]["meeting"] if closed else uid(),
                              "reason": "Применена личная редакция."}
                if closed:
                    next_state.update(meetingClosed=True, meetingPreviousStage="mastery", pendingMasteryStart=True)
                db.execute("""UPDATE learning_enrollments SET edition_id=%s,generation=%s,stage=%s,
                    state=%s WHERE id=%s""", (hidden["edition_id"], hidden["generation"],
                    "paused" if closed else "mastery", Jsonb(next_state), eid))
                current = work.owner(db, actor, eid)
                work.event(db, current, "outcome-changed", {"change": ident, "edition": hidden["edition_id"]})
                if not closed:
                    command = uid()
                    root = mastery._root_turn(db, b["id"], command, "message")
                    db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload,root_turn)
                        VALUES(%s,%s,'turn',%s,%s)""",
                        (command, b["id"], Jsonb({"purpose": "message", "text": "Продолжи занятие."}), root))
                    db.execute("UPDATE learning_mastery_bindings SET status='pending' WHERE id=%s", (b["id"],))
                db.execute("""UPDATE learning_outcome_changes SET status='applied',version=version+1,
                              lease=NULL,expires=NULL WHERE id=%s""", (ident,))
    except (Failure, LibraryFailure, RuntimeError, OSError):
        log.exception("Personal change %s rejected", ident)
        with connect() as db:
            rejected = db.execute("""UPDATE learning_outcome_changes SET status='rejected',version=version+1,
                          lease=NULL,expires=NULL WHERE id=%s AND lease=%s AND status='pending'
                          RETURNING enrollment""", (ident, lease)).fetchone()
            if rejected:
                e = work.one(db, "SELECT * FROM learning_enrollments WHERE id=%s FOR UPDATE", (rejected[0],))
                boundary = e["state"].get("changeBoundary")
                if boundary and boundary["change"] == ident:
                    e["state"].pop("changeBoundary")
                    db.execute("UPDATE learning_enrollments SET state=%s WHERE id=%s", (Jsonb(e["state"]), e["id"]))
                    # Restore the held card only under the current account's authority.
                    if 'actor' in locals() and e["stage"] != "paused":
                        from . import lesson_meeting

                        b = work.one(db, "SELECT * FROM learning_mastery_bindings WHERE enrollment=%s AND generation=%s",
                                     (e["id"], e["generation"]))
                        try:
                            with db.transaction():
                                lesson_meeting.ensure_attempt(db, actor, e, b)
                        except (Failure, LibraryFailure, RuntimeError, OSError):
                            db.execute("UPDATE learning_mastery_bindings SET status='requires_review' WHERE id=%s",
                                       (b["id"],))
                        db.execute("UPDATE learning_enrollments SET state=%s WHERE id=%s", (Jsonb(e["state"]), e["id"]))
                        work.event(db, e, "change-boundary-released", {"change": ident})
    return True


def _job_actor(db, ident):
    row = work.one(db, """SELECT i.*,a.revision FROM learning_intents i JOIN accounts a
        ON (a.app_id,a.tenant_id,a.subject_id)=(i.app_id,i.tenant_id,i.subject_id) WHERE i.id=%s""", (ident,))
    actor = authorize(db, row["app_id"], row["tenant_id"], row["subject_id"], row["revision"])
    require(actor, "learn")
    return actor


def _leased(db, job):
    return bool(db.execute("""SELECT 1 FROM learning_intent_jobs WHERE id=%s AND lease=%s
        AND status='sent' AND expires>clock_timestamp()""", (job["id"], job["lease"])).fetchone())


def _intent_guard(job, actor):
    from ..engine.deeptutor.guard import GuardDenied, LessonGuard

    def auth(binding, stage, guard):
        if stage in {"model", "model_delivery"} and not release.deeptutor_live():
            return False
        with connect() as db:
            return (binding == job["intent"] and _leased(db, job)
                    and _job_actor(db, job["intent"]).owner == actor.owner)

    def reserve(binding, request, amount):
        if binding != job["intent"]:
            return False
        with connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,74))", (binding,))
            _job_actor(db, binding)
            if not _leased(db, job):
                return False
            used, unknown = db.execute("""SELECT coalesce(sum(used),0),count(*) FILTER (WHERE used IS NULL)
                FROM learning_intent_spend WHERE intent=%s""", (binding,)).fetchone()
            limit = int(os.getenv("COURSES_INTENT_TOKEN_LIMIT", "250000"))
            if unknown or used + amount > limit:
                return False
            db.execute("INSERT INTO learning_intent_spend VALUES(%s,%s,%s,%s,%s,NULL)",
                       (binding, request, job["version"], job["id"], amount))
        return True

    def settle(binding, request, usage):
        total = (usage or {}).get("total_tokens")
        if binding != job["intent"] or type(total) is not int or total < 0:
            return
        with connect() as db:
            row = db.execute("""UPDATE learning_intent_spend SET used=%s WHERE intent=%s AND request=%s
                AND reserved>=%s AND (used IS NULL OR used=%s) RETURNING request""",
                (total, binding, request, total, total)).fetchone()
            if not row:
                raise GuardDenied("invalid_usage")

    return LessonGuard(scope=actor.owner, generation=job["intent"], sources=(), tools=frozenset(),
                       purpose="intent", max_output_tokens=1024, max_input_bytes=512000,
                       authorize=auth, reserve=reserve, settle=settle)


def tick_intent():
    if not release.writable() or not os.getenv("COURSES_MASTERY_HOME"):
        return False
    with connect() as db:
        row = db.execute("""WITH next AS (SELECT id,status AS previous FROM learning_intent_jobs
            WHERE (status='queued' AND %s) OR (status IN ('sent','unknown') AND expires<=clock_timestamp())
            ORDER BY created FOR UPDATE SKIP LOCKED LIMIT 1)
            UPDATE learning_intent_jobs j SET status='sent',lease=%s,expires=now()+interval '10 minutes'
            FROM next WHERE j.id=next.id
            RETURNING j.id,j.intent,j.version,j.content,j.lease,next.previous""",
            (release.deeptutor_live(), uid())).fetchone()
    if not row:
        return False
    job = dict(zip(("id", "intent", "version", "content", "lease", "previous"), row))
    from pathlib import Path

    from ..engine.deeptutor.mastery import MasteryAdapter
    try:
        with connect() as db:
            actor = _job_actor(db, job["intent"])
        adapter = MasteryAdapter(Path(os.environ["COURSES_MASTERY_HOME"]), guard=_intent_guard(job, actor))
        if job["previous"] != "queued":
            result = adapter.recover_intent(job["intent"], command_id=job["id"], session_ref=job["intent"])
        else:
            result = {"status": "absent"}
        if result["status"] == "absent":
            if not release.deeptutor_live():
                with connect() as db:
                    if _leased(db, job):
                        db.execute("""UPDATE learning_intent_jobs SET status='queued',lease=NULL,
                            expires=NULL WHERE id=%s AND lease=%s AND NOT EXISTS
                            (SELECT 1 FROM learning_intent_spend WHERE job=%s)""",
                            (job["id"], job["lease"], job["id"]))
                return False
            with connect() as db:
                # A missing journal cannot authorize a second paid request.
                if db.execute("SELECT 1 FROM learning_intent_spend WHERE job=%s", (job["id"],)).fetchone():
                    result = {"status": "unknown"}
                elif not _leased(db, job):
                    return False
            if result["status"] == "absent":
                content = json.loads(job["content"])
                language = (content["request"].get("languages") or {}).get("explanation", "ru")
                result = adapter.intent(job["intent"], command_id=job["id"], session_ref=job["intent"],
                                        content=job["content"], language=language)
    except Exception:
        log.exception("Intent job %s requires reconciliation", job["id"])
        result = {"status": "unknown"}
    with connect() as db:
        if not _leased(db, job):
            return False
        status = result.get("status", "unknown")
        content = json.loads(job["content"])
        if status == "ready":
            messages = []
            if content["message"]:
                messages.append({"role": "learner", "text": content["message"], "version": job["version"]})
            from .presentation import safe_intent_text
            teacher_text = []
            for message in result.get("events", []):
                text = safe_intent_text(message.get("text", ""))
                if text:
                    teacher_text.append(text)
                    messages.append({"role": "teacher", "text": text, "version": job["version"]})
            old = db.execute("""SELECT messages FROM learning_intent_versions WHERE intent=%s AND version=%s""",
                             (job["intent"], job["version"] - 1)).fetchone()
            if old:
                messages = old[0] + messages
            public_status = ("ready" if content.get("explicit") or
                             (content["confirm"] and teacher_text and not teacher_text[-1].rstrip().endswith("?"))
                             else "waiting_input")
            db.execute("""UPDATE learning_intent_versions SET status=%s,messages=%s
                WHERE intent=%s AND version=%s""", (public_status, Jsonb(messages), job["intent"], job["version"]))
            internal = "confirmed"
        else:
            internal = "rejected" if status == "rejected" else "unknown"
            db.execute("UPDATE learning_intent_versions SET status=%s WHERE intent=%s AND version=%s",
                       (internal, job["intent"], job["version"]))
        db.execute("""UPDATE learning_intent_jobs SET status=%s,lease=NULL,
            expires=CASE WHEN %s='unknown' THEN now()+interval '30 seconds' END WHERE id=%s""",
            (internal, internal, job["id"]))
    return True
