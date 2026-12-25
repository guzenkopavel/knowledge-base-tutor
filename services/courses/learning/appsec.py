"""Closed educational rubric for a fictional document hand-off.

Only explicit assertions in the supplied text count. Unrecognized phrasing is
a request for clarification, never a judgement about the learner's profession.
The executor does not load prompts, resolve grants or decide independence.
"""

import re
from dataclasses import dataclass
from unicodedata import normalize

from .port import Binding, Command, Observation, Result

REVISIONS = {"retention": 1, "visibility": 1, "authorship": 1, "justification": 2}
SURFACES = {
    "title": r"заголов\w*|названи\w*|title|filename",
    "preview": r"превью|предпросмотр\w*|миниатюр\w*|preview|thumbnail",
    "body": r"содерж\w*|текст\w*|тело|contents?|body|text",
}
HIDDEN = (
    r"недоступ\w*|невидим\w*|скры\w*|закры\w*|запрещ\w*|отсутств\w*|нет доступа"
    r"|не (?:долж\w* |мож\w* |будет |сможет |разрешено )?(?:вид\w*|увид\w*|показ\w*|откры\w*|доступ\w*|показыв\w*|имеет доступа)"
    r"|нельзя (?:показ\w*|видеть|откры\w*)|hidden|hide|inaccessible|no access"
    r"|(?:cannot|can't|must not|does not|not) (?:see|access|view|visible|shown)"
)
VISIBLE = r"вид\w*|увид\w*|доступ(?:ен|на|но|ны)|показыв\w*|показать|покаж\w*|sees?|visible|shown|can (?:see|open|view)"
DOUBT = (
    r"возможно|наверно\w*|не уверен\w*|не знаю|может быть|maybe|unsure|perhaps|not sure"
)
DOCUMENT = r"документ\w*|черновик\w*|запис\w*|отчет\w*|draft|report|document"
SEND = r"отправ\w*|синхрониз\w*|посла\w*|send\w*|sent|sync\w*|upload\w*"


def _normal(text):
    return " ".join(normalize("NFKC", text).casefold().replace("ё", "е").split())


def _has(text, pattern):
    return re.search(r"\b(?:" + pattern + r")\b", text) is not None


def _names(values):
    tokens = set()
    for value in values:
        word = _normal(value)
        if not re.fullmatch(r"[a-zа-я]{2,40}", word):
            raise ValueError("invalid actor")
        tokens.add(word)
        if word.endswith("а"):
            tokens.update(word[:-1] + suffix for suffix in ("ы", "и", "е", "у", "ой"))
        elif re.fullmatch(r"[а-я]+", word):
            tokens.update(word + suffix for suffix in ("а", "у", "ом", "е"))
    return "|".join(sorted(tokens))


@dataclass(frozen=True)
class Pair:
    owner: str
    other: str


def _pair(command, case):
    """Accept a pinned case record or the local authored prompt collection."""
    attempt = command.attempt
    if not case or case.get("available", True) is not True:
        return None
    if "owner" in case:
        if (
            case["variantId"] != attempt.variantId
            or case["revision"] != attempt.variantRevision
            or case.get("evaluationRef", command.evaluationRef) != command.evaluationRef
        ):
            return None
        owners = [case["owner"], *case.get("ownerAliases", [])]
        others = [case["other"], *case.get("otherAliases", [])]
    else:
        if attempt.variantRevision != 1 or not case.get(attempt.variantId):
            return None
        owners, others = [], []
        family = attempt.variantId.removesuffix("-en")
        for key in (family, family + "-en"):
            if key not in case:
                continue
            text = _normal(case[key])
            first = re.search(
                r"\b([а-яa-z]+) (?:создал[а]?|подготовил[а]?|created)\b", text
            )
            second = re.search(r"\b([а-яa-z]+) (?:открыл[а]?|начал[а]?|opened)\b", text)
            if first and second:
                owners.append(first[1])
                others.append(second[1])
    pair = Pair(_names(owners), _names(others))
    if (
        not pair.owner
        or not pair.other
        or set(pair.owner.split("|")) & set(pair.other.split("|"))
    ):
        return None
    return pair


@dataclass(frozen=True)
class Finding:
    level: str
    reason: str
    uncertain: bool = False


def _ask(reason):
    return Finding("unobserved", reason, True)


def _retention(text, pair):
    kept = lost = verified = False
    for sentence in re.split(r"[.;!]", text):
        if not _has(sentence, DOCUMENT):
            continue
        clean = re.sub(
            r"\b(?:не удал\w*|не потер\w*|do not delete|never delete)\b", "", sentence
        )
        lost |= _has(
            clean,
            r"удал\w*|потеря\w*|стереть|уничтож\w*|не сохран\w*|delete\w*|lost|discard\w*",
        )
        if _has(
            sentence,
            r"не (?:сможет |будет )?(?:откры\w*|продолж\w*|сохран\w*)|cannot (?:resume|reopen)|не доступ\w*",
        ):
            return _ask("Уточни, сможет ли владелец продолжить работу.")
        if _has(sentence, pair.owner):
            kept |= _has(
                sentence,
                r"сохран\w*|остается|остался|продолж\w*|останется|сбереч\w*|save\w*|preserv\w*|keep\w*|retain\w*|resume\w*",
            )
            verified |= _has(
                sentence,
                r"откры\w*|продолж\w*|доступ\w*|возвра\w*|снова|вернет\w*|повторн\w*|reopen\w*|access|resume\w*|return\w*",
            )
    if lost and kept:
        return _ask("Уточни, останется ли запись у владельца после выхода.")
    if lost:
        return Finding("incorrect", "Предложенное удаление лишает владельца работы.")
    if kept and verified:
        return Finding(
            "complete", "Описано сохранение и восстановление работы владельца."
        )
    if kept:
        return Finding(
            "partial", "Опиши, как владелец проверит сохранность после возвращения."
        )
    return _ask("Как первый сотрудник продолжит работу после возвращения?")


def _visibility(text, pair):
    hidden, visible = set(), set()
    other_subject = False
    for sentence in re.split(r"[.;!]", text):
        if _has(sentence, pair.other):
            other_subject = True
        elif _has(sentence, pair.owner):
            other_subject = False
        if not other_subject:
            continue
        if _has(sentence, r"кроме|за исключением|except|не скры\w*|не запрещ\w*"):
            return _ask(
                "Уточни, какие исключения предусмотрены для второго сотрудника."
            )
        # Split new assertions but retain the scope of a comma-separated list.
        for clause in re.split(
            r"\b(?:но|зато|однако|but|however|а)\b|,(?=[^,]*(?:виден|видна|видно|видит|скрыт|доступен))",
            sentence,
        ):
            if _has(clause, pair.owner) and not _has(clause, pair.other):
                continue
            surfaces = {k for k, p in SURFACES.items() if _has(clause, p)}
            if not surfaces:
                continue
            stripped = re.sub(r"\b(?:" + HIDDEN + r")\b", "", clause)
            if stripped != clause or _has(
                clause, r"не (?:превью|содерж\w*|текст\w*|заголов\w*)"
            ):
                hidden.update(surfaces)
            if _has(stripped, VISIBLE):
                visible.update(surfaces)
    if hidden & visible:
        return _ask("Один фрагмент одновременно виден и скрыт. Уточни своё правило.")
    if visible:
        return Finding(
            "incorrect", "Второму сотруднику остаётся видна часть чужой записи."
        )
    if hidden == SURFACES.keys():
        return Finding("complete", "Проверены все три места возможного раскрытия.")
    if hidden:
        return Finding(
            "partial", "Проверены лишь некоторые части записи. Перечисли оставшиеся."
        )
    return _ask("Что именно увидит второй сотрудник?")


def _dispatch(text, pair, criterion):
    # A test performed as a reader does not make the reader the sender.
    text = re.sub(
        r"\b(?:провер\w*|свер\w*|check) (?:от лица|as) (?:" + pair.other + r")\b",
        "",
        text,
    )
    if _has(
        text,
        r"не отправ\w* от имени (?:"
        + pair.owner
        + r")|не от имени (?:"
        + pair.owner
        + r")",
    ):
        return _ask("Уточни, кто выполнил действие.")
    prefix = r"(?:от имени|под именем|от лица|автор\w*|припис\w*|as|on behalf of|under)\s*(?:[-–—:]\s*)?"
    denied = re.sub(r"\b(?:не |not )" + prefix + r"(?:" + pair.other + r")\b", "", text)
    wrong = _has(
        denied,
        prefix
        + r"(?:"
        + pair.other
        + r")|от имени текущего пользователя|as the current user",
    )
    owner = _has(text, pair.owner)
    bound = owner and _has(
        text,
        prefix
        + r"(?:"
        + pair.owner
        + r")|от (?:ее|его|своего) имени|in (?:her|his) name",
    )
    if wrong and bound:
        return _ask("Уточни, кому будет приписано одно и то же действие.")
    if wrong:
        return Finding("incorrect", "Действие приписано другому сотруднику.")
    if criterion == "authorship":
        if bound and _has(text, SEND):
            return Finding("complete", "Указано, от чьего имени выполняется отправка.")
        return _ask("Чьё действие будет записано при отправке?")
    authority = _has(
        text,
        r"прав(?:а|о|ами)?|полномочи\w*|разрешени\w*|согласи\w*|authori[sz]\w*|permission\w*|rights",
    )
    login = _has(
        text,
        r"вход\w*|возвращ\w*|вернет\w*|войдет|log(?:s)? (?:back )?in|sign(?:s)? (?:back )?in|return\w*",
    )
    background = _has(text, r"фонов\w*|background")
    condition = _has(
        text,
        r"провер\w*|подтвер\w*|подтверж\w*|действу\w*|если|пока|valid|confirm\w*|verif\w*|check\w*|only if",
    )
    if _has(
        text,
        r"без проверки|без разрешения|не провер\w*|не действу\w*|without permission|without checking",
    ):
        return _ask("Уточни, при каком условии отправка допустима.")
    if owner and _has(text, SEND) and authority and condition and (login or background):
        return Finding("complete", "Момент отправки обоснован условием о полномочиях.")
    return _ask("Каким предположением о полномочиях обоснован момент отправки?")


def evaluate(command: Command, case: dict, *, confirmed=True) -> Result:
    if command.subjectType != "appsec.v1":
        raise ValueError("not an AppSec command")
    try:
        pair = _pair(command, case)
    except (ValueError, KeyError, TypeError, AttributeError):
        pair = None
    observations = []
    for criterion in command.attempt.criteria:
        cid = criterion.criterionId
        parts = [cid, "answer"]
        if cid == "justification":
            parts.append("authorship")
        part = next((p for p in parts if command.work.get(p, "").strip()), cid)
        text = _normal(command.work.get(part, ""))
        if pair is None or REVISIONS.get(cid) != criterion.revision:
            finding = _ask("Проверка ожидает доступного основания.")
        elif not confirmed or not text or _has(text, DOUBT) or "?" in text:
            finding = _ask("Уточни ответ перед оценкой.")
        elif cid == "retention":
            finding = _retention(text, pair)
        elif cid == "visibility":
            finding = _visibility(text, pair)
        else:
            if cid == "justification" and part == "justification":
                text = _normal(command.work.get("authorship", "")) + ". " + text
            finding = _dispatch(text, pair, cid)
        observations.append(
            Observation(
                **criterion.model_dump(),
                part=part,
                level=finding.level,
                reason=finding.reason,
                uncertain=finding.uncertain,
            )
        )
    review = any(o.uncertain for o in observations)
    result = Result(
        **{field: getattr(command, field) for field in Binding.model_fields},
        schemaVersion="2",
        operationId=command.operationId,
        submissionId=command.submissionId,
        state="requires_review" if review else "confirmed",
        observations=observations,
        reason="Уточнить отмеченные части."
        if review
        else "Работа проверена по отдельным критериям.",
    )
    result.verify(command)
    return result
