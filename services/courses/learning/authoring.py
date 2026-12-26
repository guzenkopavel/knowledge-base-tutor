"""Server-side authoring. The only learner input is contracts.Preview.

Templates, licensed outlines, source briefs, editorial decisions, current
evidence and available variants are resolved by the host, never the browser.
"""

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError

from ..contracts import Failure
from ..storage import digest
from . import contracts, publication
from .catalog.profiles import Ref
from .curriculum import profile
from .profiles import Settings, suitability


@dataclass(frozen=True)
class Evidence:
    """Authorized projection in the target context, not a self-assessment."""

    target: Ref
    criterion: Ref
    work: str
    decision: str
    observed: datetime
    current: bool = True
    independent: bool = True


@dataclass(frozen=True)
class Draft(publication.Preview):
    sections: tuple
    candidates: tuple
    remaining: tuple
    notes: tuple
    author_blocks: tuple = ()

    def report(self, version):
        report = super().report(version)
        report["summary"].extend(self.notes)
        return report


def review_key(briefs):
    """Server-side approval pins the complete reviewed versions, including translations."""
    return digest(sorted(briefs, key=lambda row: row["id"]))


# Controlled extraction for the synthetic bilingual source templates. Unknown
# descriptions stay with the editor; there is no implicit market calibration.
TERMS = {
    "retention": r"сохранност\w*|retention",
    "visibility": r"видимост\w*|visibility",
    "authorship": r"авторств\w*|authorship",
}


def candidates(briefs):
    groups = {}
    for row in briefs:
        if not row.get("permitted", True):
            continue
        groups.setdefault((row["source"], row["revision"]), []).append(row)
    result = []
    for (source, revision), rows in groups.items():
        originals = [row for row in rows if not row.get("translation_of")]
        if len(originals) != 1:
            continue
        base = originals[0]
        text = base["text"].casefold()
        translations = [r["id"] for r in rows if r.get("translation_of") == base["id"]]
        skills = [
            k
            for k, pattern in TERMS.items()
            if re.search(r"\b(?:" + pattern + r")\b", text)
        ]
        result.append(
            {
                "source": Ref(source, revision).wire(),
                "original": base["id"],
                "translations": translations,
                "skills": skills,
                "grade": base.get("grade"),
                "role": "AppSec" if "appsec" in text else None,
                "specialization": "Mobile" if "mobile" in text else None,
                "context": base["text"],
                "independent": bool(
                    re.search(r"\b(сам|самостоятельно|independently)\b", text)
                ),
            }
        )
    return tuple(result)


def _professional(target, briefs, approval, notes, gaps):
    selected = candidates(briefs)
    if not selected or not approval or approval != review_key(briefs):
        gaps.append("Нужна проверка редактором текущих оснований профиля.")
    else:
        notes.append("Редактор подтвердил версию оснований профессионального профиля.")
    for _, requirement in target.goals:
        if not any(
            requirement.source == Ref(**row["source"])
            and requirement.skill in row["skills"]
            and requirement.grade == row["grade"]
            and row["independent"]
            for row in selected
        ):
            gaps.append(f"Не подтверждено требование «{requirement.title}».")
    notes.append(f"{target.role} · {target.specialization}")
    for row in selected:
        notes.append(
            f"{row['original']} · {', '.join(row['skills'])} · грейд {row['grade'] or 'не указан'}"
        )
    return selected


def _bind_copy(manifest, external, section):
    """Attach only the exact reviewed resource for this licensed source section."""
    binding = section.get("binding", {})
    pid = binding.get("id")
    placement = binding.get("placement", {})
    step = manifest["steps"].get(binding.get("step"))
    source = [external["id"], external["revision"], section["id"], section["text"]]
    if (
        not pid
        or pid in manifest["placements"]
        or not step
        or step["mode"] != "training"
        or binding.get("digest") != digest(source)
        or placement.get("purpose") != "teach"
        or not placement.get("mandatory")
    ):
        return None
    manifest["placements"][pid] = deepcopy(placement)
    step["placements"].append(pid)
    return pid


def _outline(origin, external, manifest, replacements, notes, gaps):
    if not external or (origin.sourceId, origin.revision) != (
        external["id"],
        external["revision"],
    ):
        raise Failure(404, "unavailable")
    rights = external["rights"]
    notes.append(
        f"{external['author']} · {origin.sourceId} · редакция {origin.revision}"
    )
    if "link" in rights:
        notes.append(external["url"])
    if "outline" not in rights:
        gaps.append("Нет права на импорт оглавления.")
        return ()
    if external.get("completed"):
        notes.append(
            "Внешний просмотр отмечен. Для подтверждения нужна собственная проба."
        )
    rows = []
    for section in external["sections"]:
        sid = section["id"]
        permitted = section["rights"]
        row = {
            "id": sid,
            "title": section["title"],
            "rights": list(permitted),
            "author": external["author"],
            "source": origin.sourceId,
            "revision": origin.revision,
        }
        if "copy" in permitted and section.get("text"):
            if pid := _bind_copy(manifest, external, section):
                row.update(copy=section["text"], placement=pid)
            else:
                gaps.append(f"{sid} — требуется проверенная копия раздела.")
        if "link" in permitted and "link" in rights:
            row["link"] = external["url"]
        matches = [
            gid
            for gid, goal in manifest["goals"].items()
            if section.get("topic") == goal["requirement"]["id"]
        ]
        if matches:
            row["matches"] = matches
        pid = replacements.get(sid)
        if pid:
            placement = manifest["placements"].get(pid)
            if (
                placement
                and placement["role"] == "assess"
                and placement["purpose"] == "assess"
                and placement["mandatory"]
                and any(
                    pid in step["placements"]
                    and step["mode"] in ("assessment", "transfer")
                    for step in manifest["steps"].values()
                )
            ):
                row["replacement"] = pid
            else:
                gaps.append(f"{sid} — нет подтверждённой проверочной работы.")
        if not any(k in row for k in ("matches", "copy", "replacement")):
            gaps.append(f"{section['title']} — требуется разрешённое задание.")
        labels = []
        if "matches" in row:
            labels.append("совпадение " + ", ".join(matches))
        if "copy" in row:
            labels.append("разрешённая копия")
        if "link" in row:
            labels.append("ссылка")
        if "replacement" in row:
            labels.append("замена " + row["replacement"])
        notes.append(f"{section['title']} · {', '.join(labels) or 'пробел'}")
        rows.append(row)
    return tuple(rows)


def _route(goals):
    """Transitive mandatory closure. Recommendations break ties but never block."""
    required = set()
    queue = [k for k, goal in goals.items() if goal["mandatory"]]
    while queue:
        key = queue.pop()
        if key not in required and key in goals:
            required.add(key)
            queue.extend(goals[key]["prerequisites"])
    order = []
    while required:
        ready = [
            key
            for key in goals
            if key in required
            and not required.intersection(goals[key]["prerequisites"])
        ]
        if not ready:
            # publication.prepare will report the concrete cycle and reject release.
            return ()
        key = min(
            ready, key=lambda k: len(required.intersection(goals[k]["recommended"]))
        )
        order.append(key)
        required.remove(key)
    return tuple(order)


def _coverage(manifest, evidence, now, route):
    """Only current, already authorized decisions for the exact target binding."""
    target = Ref(**manifest["profile"])
    by_key = {k: set() for k in manifest["criteria"]}
    for item in evidence:
        k = item.criterion.id
        c = manifest["criteria"].get(k)
        if (
            not c
            or not item.current
            or not item.work
            or not item.decision
            or item.target != target
            or item.criterion.wire() != c["criterion"]
            or item.observed.tzinfo is None
            or item.observed > now
            or (c["independence"] == "unassisted" and not item.independent)
            or (
                c["validDays"] and now - item.observed >= timedelta(days=c["validDays"])
            )
        ):
            continue
        by_key[k].add(item.work)
    remaining = set()
    for gid in route:
        goal = manifest["goals"][gid]
        keys = [k for k in goal["criteria"] if manifest["criteria"][k]["mandatory"]]
        if not keys:
            continue
        missing = {k for k in keys if not by_key[k]}
        if (
            not missing
            and goal["evidence"] == "single-work"
            and not set.intersection(*(by_key[k] for k in keys))
        ):
            missing.update(keys)
        remaining.update(missing)
    return tuple(k for k in by_key if k in remaining)


def _shorten(manifest, remaining, notes):
    """Skip only a fully evidenced initial probe with a valid successor."""
    steps = manifest["steps"]
    entry = manifest["entry"]
    start = steps[entry]
    successor = start["transitions"]["success"]
    if (
        start["mode"] != "diagnostic"
        or set(start["criteria"]).intersection(remaining)
        or successor not in steps
        or entry == successor
    ):
        return
    if any(entry in s["transitions"].values() for s in steps.values()):
        return
    manifest["entry"] = successor
    del steps[entry]
    used = {pid for step in steps.values() for pid in step["placements"]}
    for p in manifest["placements"].values():
        used.update(p["alternatives"])
    for pid in start["placements"]:
        if pid not in used:
            del manifest["placements"][pid]
    notes.append(
        "Входная проба сокращена. Уже подтверждены действия — "
        + ", ".join(start["criteria"])
    )


def _time(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("time zone required")
    return parsed.astimezone(UTC)


def _minutes(origin):
    """Measure the union of offered intervals, clipped to the learner's deadline."""
    deadline = _time(origin.deadline)
    windows = sorted((_time(w.start), w.minutes) for w in origin.windows)
    previous = None
    duration = timedelta()
    for start, minutes in windows:
        end = min(start + timedelta(minutes=minutes), deadline)
        if previous:
            start = max(previous, start)
        if end > start:
            duration += end - start
            previous = end
    return int(duration.total_seconds() // 60)


class _Accessible:
    def __init__(self, port, settings, captions, notes):
        self.port, self.settings, self.captions, self.notes = (
            port,
            settings,
            captions,
            notes,
        )

    def review(self, manifest):
        resources = self.port.review(manifest).copy()
        if self.settings is None:
            return resources
        for pid, p in manifest["placements"].items():
            if pid not in resources:
                continue
            verdict = suitability(
                self.settings,
                p["format"],
                p["language"],
                captions=self.captions.get(pid, ()),
            )
            if verdict == "probe":
                self.notes.append(f"{pid} — предложить пробу формата {p['format']}.")
            elif verdict == "alternative":
                resources.pop(pid)
                self.notes.append(f"{pid} — нужен другой язык или формат.")
        return resources


def prepare(
    request,
    port,
    *,
    templates,
    families,
    capabilities,
    external=None,
    briefs=(),
    approval=None,
    evidence=(),
    settings=None,
    seen=frozenset(),
    replacements=None,
    captions=None,
    now=None,
    revoked=frozenset(),
):
    try:
        data = contracts.Preview.model_validate(request)
    except ValidationError:
        raise Failure(422, "invalid_input", fields=["origin"]) from None
    if data.course not in templates:
        raise Failure(404, "unavailable")
    m = deepcopy(templates[data.course])
    if m["course"] != data.course:
        raise Failure(409, "version_conflict")
    origin = data.origin
    target = profile(profile_id=m["profile"]["id"], revision=m["profile"]["revision"])
    notes, gaps = [], []
    sections, extracted = (), ()
    route = _route(m["goals"])
    remaining = _coverage(m, evidence, now or datetime.now(UTC), route)
    notes.append(f"{target.title} · редакция {target.ref.revision} · {target.context}")
    for key in route:
        goal = m["goals"][key]
        for field, label in (
            ("prerequisites", "обязательно"),
            ("recommended", "рекомендуется"),
        ):
            dependencies = [
                m["goals"][k]["title"] for k in goal[field] if k in m["goals"]
            ]
            if dependencies:
                notes.append(f"{goal['title']} · {label} — {', '.join(dependencies)}")
    if origin.kind == "request" and route:
        order = [
            m["goals"][k]["title"]
            for k in route
            if set(m["goals"][k]["criteria"]).intersection(remaining)
        ]
        if order:
            notes.append("Порядок работы — " + " → ".join(order))
    capacity = None
    if origin.kind == "template":
        if origin.editionId != m["edition"]:
            raise Failure(409, "version_conflict")
        source = Ref(origin.editionId)
    elif origin.kind == "import":
        source = Ref(origin.sourceId, origin.revision)
        sections = _outline(origin, external, m, replacements or {}, notes, gaps)
    else:
        try:
            capacity = _minutes(origin)
            settings = Settings.model_validate(
                (settings or Settings()).model_dump()
                | {
                    "reading": origin.reading,
                    "listening": origin.listening,
                    "answer": origin.answer,
                }
            )
        except (ValidationError, ValueError, OverflowError):
            raise Failure(422, "invalid_input", fields=["origin"]) from None
        notes.append(f"{origin.goal} · {origin.platform} · срок {origin.deadline}")
        if target.kind == "professional":
            extracted = _professional(target, briefs, approval, notes, gaps)
        source = Ref("request-" + digest([origin.model_dump(), m["profile"], approval]))
        if route:
            _shorten(m, remaining, notes)
    m["origin"] = {"kind": origin.kind, "source": source.wire()}
    m["edition"] = "draft-" + digest([m, sections])
    preview = publication.prepare(
        m,
        _Accessible(port, settings, captions or {}, notes),
        families=families,
        capabilities=capabilities,
        seen=seen,
        revoked=revoked,
    )
    if remaining:
        notes.append("Нужна проверка — " + ", ".join(remaining))
    if capacity is not None:
        notes.append(
            f"До срока доступно {capacity} мин. План включает до {preview.minutes} мин занятий без учёта повторов."
        )
        if capacity < preview.minutes:
            notes.append(
                f"Согласуй ещё {preview.minutes - capacity} мин или другой срок."
            )
    final = [
        key for key, s in m["steps"].items() if s["transitions"]["success"] == "@finish"
    ]
    notes.append("Итоговая работа — " + ", ".join(final))
    for step in final:
        notes.extend(
            m["criteria"][cid]["action"]
            for cid in m["steps"][step]["criteria"]
            if cid in m["criteria"]
        )
    return Draft(
        preview.fingerprint,
        m,
        preview.plan,
        preview.gaps + tuple(gaps),
        preview.optional,
        preview.minutes,
        sections,
        extracted,
        remaining,
        tuple(notes),
    )
