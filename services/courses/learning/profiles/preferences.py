"""Owner-scoped preferences, independent of scores, dialogue history and course language."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator

from ...contracts import Failure
from ...http.auth import authorize, require
from ...storage import J, U
from ..port import Record, Version

Language = Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]
Format = Literal[
    "text",
    "audio",
    "video",
    "animation",
    "image",
    "quiz",
    "simulation",
    "document",
    "link",
]
STYLE = {
    "start": {"watch", "question", "example", "independent"},
    "questions": {"none", "one", "open"},
    "length": {"compact", "balanced", "detailed"},
    "initiative": {"wait", "suggest"},
    "directness": {"gentle", "direct"},
    "warmth": {"warm", "reserved", "neutral"},
    "format": {"text", "audio", "video", "animation", "image"},
}


def style(data):
    return {
        k: v
        for k, v in (data or {}).items()
        if isinstance(v, str) and v in STYLE.get(k, ())
    }


class Settings(Record):
    version: Version = 1
    consent: Version = 1
    mode: Literal["learning", "passive", "proactive"] = "learning"
    personalization: bool = True
    reading: list[Language] = Field(default_factory=list)
    listening: list[Language] = Field(default_factory=list)
    answer: Language | None = None
    explanation: Language | None = None
    subtitles: bool = False
    preferences: dict[str, str] = Field(default_factory=dict)
    trials: dict[
        Format, dict[Language, Literal["comfortable", "difficult", "unknown"]]
    ] = Field(default_factory=dict)

    @field_validator("preferences")
    @classmethod
    def supported(cls, v):
        if style(v) != v:
            raise ValueError("unsupported preference")
        return v


def load(db, actor, *, write=False):
    require(authorize(db, *actor.owner, actor.revision), "learn")
    db.execute(
        """INSERT INTO learning_preferences(app_id,tenant_id,subject_id)
        VALUES(%s,%s,%s) ON CONFLICT DO NOTHING""",
        actor.owner,
    )
    version, consent, settings = db.execute(
        f"SELECT version,consent,settings FROM learning_preferences WHERE {U} FOR "
        + ("UPDATE" if write else "SHARE"),
        actor.owner,
    ).fetchone()
    return Settings(version=version, consent=consent, **settings)


def teacher_revision(db, actor, teacher_id):
    row = db.execute(
        f"""SELECT revision FROM accounts WHERE {U}
        AND NOT revoked AND 'review'=ANY(grants) FOR SHARE""",
        (*actor.scope, teacher_id),
    ).fetchone()
    if not row:
        raise Failure(403, "action_denied")
    return row[0]


def configure(db, actor, expected, **changes):
    before = load(db, actor, write=True)
    if expected != before.version:
        raise Failure(409, "version_conflict")
    if {"consent", "version"} & changes.keys():
        raise Failure(422, "invalid_input")
    try:
        settings = Settings.model_validate(before.model_dump() | changes)
    except ValidationError:
        raise Failure(422, "invalid_input") from None
    updated = (settings.mode, settings.personalization) != (
        before.mode,
        before.personalization,
    )
    if updated:
        # Do not resurrect historical jobs on a later opt-in.
        disabled = settings.mode == "learning" or not settings.personalization
        db.execute(
            f"""UPDATE learning_hypotheses SET
            offer=CASE WHEN offer='pending' THEN 'cancelled' ELSE offer END,
            state=CASE WHEN state='pending' OR %s THEN 'revoked' ELSE state END,
            revision=revision+1
            WHERE {U} AND state IN ('pending','active')""",
            (disabled, *actor.owner),
        )
    db.execute(
        f"""UPDATE learning_preferences SET settings=%s, version=version+1,
        consent=consent+%s WHERE {U}""",
        (
            J(settings.model_dump(exclude={"version", "consent"})),
            int(updated),
            *actor.owner,
        ),
    )
    return load(db, actor)


def request(db, actor, teacher_id, *, course, session, values):
    """A meeting lasts at most one day. Pass None only for an explicit pair agreement."""
    load(db, actor, write=True)
    teacher_revision(db, actor, teacher_id)
    if not course or session == "" or style(values) != values:
        raise Failure(422, "invalid_input")
    db.execute(
        f"""DELETE FROM learning_requests WHERE {U} AND teacher=%s AND course=%s
        AND meeting=%s""",
        (*actor.owner, teacher_id, course, session or ""),
    )
    if values:
        db.execute(
            """INSERT INTO learning_requests
            VALUES(%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN now()+interval '1 day' END)""",
            (
                *actor.owner,
                teacher_id,
                course,
                session or "",
                J(values),
                session is not None,
            ),
        )


def end_session(db, actor, session):
    load(db, actor, write=True)
    if session:
        db.execute(
            f"DELETE FROM learning_requests WHERE {U} AND meeting=%s",
            (*actor.owner, session),
        )


@dataclass(frozen=True)
class Delivery:
    values: dict
    reasons: dict
    unavailable: tuple[str, ...]


def choose(
    db,
    actor,
    teacher_id,
    *,
    course,
    session,
    projection=None,
    course_defaults=None,
    observations=None,
    allowed=None,
):
    """The caller first enforces age, rights, mode and pedagogical constraints."""
    settings = load(db, actor)
    teacher_revision(db, actor, teacher_id)
    if not session or not course:
        raise Failure(422, "invalid_input")
    rows = dict(
        db.execute(
            f"""SELECT meeting,settings FROM learning_requests WHERE {U}
        AND teacher=%s AND course=%s AND (meeting='' OR (meeting=%s AND expires>now()))""",
            (*actor.owner, teacher_id, course, session),
        ).fetchall()
    )
    layers = [("request", rows.get(session)), ("course", course_defaults)]
    if settings.personalization:
        remote = (
            projection
            if projection
            and projection.matches(actor, teacher_id, settings, course, session)
            else None
        )
        layers.extend(
            [
                ("agreement", rows.get("")),
                ("preference", settings.preferences),
                ("memory", remote.memory if remote else None),
                ("profile", remote.user if remote else None),
                ("observation", observations),
                ("teacher", remote.teacher if remote else None),
            ]
        )
    layers.append(
        ("neutral", {"initiative": "wait", "length": "balanced", "warmth": "neutral"})
    )
    result, reasons, unavailable = {}, {}, []
    for reason, values in layers:
        for k, v in style(values).items():
            if k in result:
                continue
            if allowed is not None and v not in allowed.get(k, ()):
                if reason == "request":
                    unavailable.append(k)
                continue
            result[k], reasons[k] = v, reason
    if result.get("questions") == "none" and result.get("start") == "question":
        del result["start"], reasons["start"]
    if result.get("start") in ("watch", "independent") and (
        allowed is None or "wait" in allowed.get("initiative", ())
    ):
        result["initiative"] = "wait"
        reasons["initiative"] = reasons["start"]
    return Delivery(result, reasons, tuple(unavailable))


def suitability(settings: Settings, kind: str, language: str, *, captions=()):
    """Language access only. No inference about subject mastery."""
    audio = kind in ("audio", "video")
    subtitled = kind == "video" and bool(set(captions) & set(settings.reading))
    if kind == "video" and settings.subtitles and not subtitled:
        return "alternative"
    trial = settings.trials.get(kind, {}).get(language, "unknown")
    if trial == "difficult" and not subtitled:
        return "alternative"
    known = settings.listening if audio else settings.reading
    if subtitled or trial == "comfortable" or language in known:
        return "available"
    return "alternative" if known else "probe"
