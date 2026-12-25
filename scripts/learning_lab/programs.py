"""Reviewed synthetic authoring inputs. Only variants()[selected_id] is learner-facing."""

import json
from dataclasses import dataclass

from services.courses.learning.catalog.profiles import Ref
from services.courses.learning.curriculum import bindings, profile
from services.courses.learning.methods import Support
from services.courses.storage import digest

from .fixtures import prompt, seed

COLLECTION = "learning-demo"
RIGHTS = (
    "discover",
    "store",
    "display",
    "derive",
    "review",
    "teach",
    "assess",
    "evaluate",
    "model",
)
UNITS = {
    "K1": (
        "Покой",
        "Постоянная координата на всём интервале означает покой. Совпадения двух отсчётов недостаточно.",
    ),
    "K2": (
        "Путь",
        "Путь складывается из длин участков. Разделяй их в каждой точке разворота.",
    ),
    "K3": (
        "Перемещение",
        "Проекция перемещения равна конечной координате минус начальная.",
    ),
    "K4": (
        "Скорость и наклон",
        "На прямом участке графика координаты проекция скорости равна изменению координаты, делённому на время участка.",
    ),
    "K5": (
        "Средняя путевая скорость",
        "Весь путь раздели на всё прошедшее время, включая остановки.",
    ),
    "A1": (
        "Сохранность",
        "Анна должна продолжить работу с черновиком А-17 после возвращения.",
    ),
    "A2": ("Видимость", "Борису недоступны содержимое, заголовок и превью А-17."),
    "A3": (
        "Авторство",
        "Действия Анны с А-17 нельзя приписывать Борису после восстановления связи.",
    ),
    "H1": (
        "Смена пользователя",
        "При смене пользователя независимо проверь сохранность работы, её видимость и автора отложенной операции.",
    ),
}


def ref(key, fragment=None):
    return {
        "collectionId": COLLECTION,
        "objectId": key,
        "revision": 1,
        **({"fragmentId": fragment} if fragment else {}),
    }


def cases():
    return seed()["cases"] | {
        "start-tablet": "Ирина создала документ без сети и вышла из приложения. Павел открыл свою смену на том же устройстве. Как проверить, что Ирина продолжит работу после возвращения?",
        "homework": "Нина подготовила частный документ в киоске и поставила его на отправку. Нина вышла. Олег начал смену, пока сеть была недоступна. Работа нужна Нине при возвращении. Олег не имеет доступа. Составь таблицу требований и защити правило отправки. Приложи план проверки.",
    }


def variants():
    items = {key: prompt(key) for key in seed()["variants"]}
    for key, text in cases().items():
        items.setdefault(
            key, {"id": key, "language": "ru", "view": "text", "text": text}
        )
    for view in ("ruler", "graph"):
        key = "start-" + view
        items[key] = items["F1-" + view] | {
            "id": key,
            "points": {"t": [0, 1, 2, 3], "x": [1, 3, 3, 4]},
        }
    items["bridge-graph"] = items["F1-graph"] | {
        "id": "bridge-graph",
        "points": {"t": [0, 2, 4, 5], "x": [4, 8, 8, 5]},
    }
    return items


def families():
    return {key: row["family"] for key, row in seed()["variants"].items()} | {
        "start-ruler": "start-motion",
        "start-graph": "start-motion",
        "bridge-graph": "bridge",
        "start-tablet": "start-tablet",
        "homework": "homework",
    }


@dataclass(frozen=True)
class LessonMaterial:
    title: str
    text: str
    unit: str
    role: str
    assists: tuple = ()
    language: str = "ru"
    format: str = "text"
    cases: tuple = ()
    discloses: tuple = ()
    fragment: str | None = None


def _content():
    movie = json.dumps(
        {
            "interpolation": "linear",
            "axes": ["ms", "t_s", "x_m"],
            "points": [[6000, 0, 0], [12000, 2, 6], [18000, 4, 6], [26000, 6, 2]],
        }
    )
    return {
        "external-observe": LessonMaterial(
            "Наблюдение · Учебная лаборатория",
            seed()["external"]["sections"][0]["text"],
            "K1",
            "demonstrate",
        ),
        "contrast": LessonMaterial(
            "Покой или возвращение?",
            "Сравни две линии на одной шкале времени. Первая проходит через отметки 6, 6, 6 м. "
            "Вторая проходит через 6, 8, 6 м. Моменты одинаковые — 0, 1, 2 с. "
            "На обеих линиях начало совпадает с концом. Как проверить, оставалось ли положение неизменным внутри интервала?",
            "K1",
            "example",
            ("stop",),
            cases=("stationary", "return"),
        ),
        "slope": LessonMaterial(
            "Что означает наклон",
            "С 1-й до 3-й секунды координата меняется с 8 до 2 м. Изменение равно −6 м, время — 2 с. "
            "Делим изменение координаты на время участка и получаем −3 м/с. Отрицательный знак указывает направление. "
            "Длина этого участка пути равна 6 м. На графике пути линия идёт вверх.",
            "K4",
            "example",
            ("velocity", "justification", "distance"),
        ),
        "interpret": LessonMaterial(
            "Проговори ход расчёта",
            "С какой оси ты считываешь координату? Сравни два соседних отсчёта. "
            "Объясни, что произойдёт со знаком, если шагнуть в обратную сторону.",
            "K4",
            "practice",
        ),
        "whole-trip": LessonMaterial(
            "Учитывай всё время",
            "Для средней путевой скорости сложи длины участков. Время остановки входит в длительность поездки. "
            "Укажи единицы и округляй только в конце расчёта.",
            "K5",
            "explain",
            ("mean-speed",),
        ),
        "vector": LessonMaterial(
            "Начало и конец",
            "Проекция перемещения показывает изменение координаты относительно начала пути. "
            "Проверь, может ли она стать нулевой после длинного путешествия.",
            "K3",
            "explain",
            ("displacement",),
        ),
        "example-list": LessonMaterial(
            "Разбор одной строки",
            "Допустим, запись сохранена, но второму сотруднику видна первая строка документа. "
            "Сохранность работы и её конфиденциальность нужно проверять отдельно. "
            "Для проверки превью открой учебный макет от лица второго сотрудника и опиши ожидаемое состояние.",
            "A2",
            "example",
            ("visibility",),
            discloses=("A-17",),
        ),
        "visibility-en": LessonMaterial(
            "What counts as disclosure?",
            "A draft can stay on the tablet without being visible to the next user. "
            "Check the title, preview and full contents separately. A list view alone cannot prove that the full document is private.",
            "A2",
            "explain",
            ("visibility",),
            language="en",
            discloses=("A-17",),
        ),
        "worksheet": LessonMaterial(
            "Таблица для тренировки",
            "Заверши по одной строке для каждого объекта. Строки — черновик, превью в списке последних, ожидающая отправка. "
            "Столбцы — владелец, состояние после выхода, что видно второму сотруднику, что меняется при появлении сети, как проверить.",
            "A2",
            "practice",
            ("visibility", "authorship", "retention"),
        ),
        "defense": LessonMaterial(
            "Защита решения",
            "Сеть появилась, но полномочия на отложенное действие изменились. "
            "Кто останется автором? Объясни, какое допущение придётся проверить до отправки и чем придётся поступиться.",
            "A3",
            "practice",
        ),
        "preserve": LessonMaterial(
            "Проверка возвращения",
            "Мысленно пройди ещё одну смену. Как при возвращении убедиться, что владелец может продолжить свою работу?",
            "A1",
            "practice",
            ("retention",),
        ),
        "V1": LessonMaterial(
            "Тележка на линейке",
            movie,
            "K1",
            "demonstrate",
            format="animation",
            fragment="rest",
        ),
        "describe": LessonMaterial(
            "Отметка и путь",
            "Опиши, что делает тележка у отметки и как меняется её положение после этого. Можно ответить устно.",
            "K1",
            "practice",
        ),
        "trip": LessonMaterial(
            "Один рейс туда и обратно",
            "Тележка проехала от 1 до 5 м и вернулась к 3 м. Туда она проехала 4 м, обратно 2 м. Всего 6 м. Почему последняя отметка не даёт ответ?",
            "K2",
            "example",
            ("distance",),
        ),
        "segments": LessonMaterial(
            "Попробуй по частям",
            "Проведи пальцем по линейке отдельно для каждого переезда. Отметь два момента, между которыми тележка не двигалась. Сложи длины переездов.",
            "K2",
            "practice",
            ("stop", "distance"),
        ),
    }


def _base(key, title, kind, language="ru"):
    return {
        **ref(key),
        "kind": kind,
        "title": title,
        "language": language,
        "rights": list(RIGHTS),
    }


def _asset(text):
    return {"kind": "inline", "representation": "original", "text": text}


def _units():
    for prefix, title, scope in (
        (
            "K",
            "Движение по прямой",
            "Одна ось и система отсчёта. Время возрастает. Между измерениями координата линейна.",
        ),
        (
            "A",
            "Черновик А-17",
            "Вымышленный кейс А-17 об общем планшете, доступе сотрудников и работе без сети.",
        ),
        (
            "H",
            "Личные документы",
            "Учебные кейсы с общей рабочей станцией и разными владельцами.",
        ),
    ):
        units = {k: v for k, v in UNITS.items() if k.startswith(prefix)}
        source = f"source-{prefix}"
        concept = f"topic-{prefix}"
        text = "\n".join(f"{key}. {row[1]}" for key, row in units.items())
        yield _base(source, title, "source") | {
            "asset": _asset(text),
            "format": "text",
            "fragments": [],
            "dependencies": [],
            "origin": "Persea · учебная лаборатория · редакция 1",
        }
        yield _base(concept, title, "concept") | {"aliases": []}
        for key, (label, claim) in units.items():
            yield _base(key, label, "knowledge") | {
                "knowledge": {
                    "concept": ref(concept),
                    "statement": claim,
                    "conditions": scope,
                    "limits": "Только в рамках условий учебной модели.",
                    "knowledgeType": "rule" if prefix == "K" else "case-requirement",
                    "evidence": [
                        {"source": ref(source), "location": key, "basis": claim}
                    ],
                }
            }


def materials():
    docs = list(_units())
    for key, item in _content().items():
        doc = _base(key, item.title, "resource", item.language)
        doc.update(
            format=item.format,
            asset=_asset(item.text),
            fragments=[],
            dependencies=[ref("source-" + item.unit[0])],
        )
        doc["rights"] = ["discover", "store", "display", "teach", "review", "derive"]
        if key == "external-observe":
            ext = seed()["external"]
            source = "source-field-science-observe"
            doc["dependencies"] = [ref(source)]
            doc["rights"] = ["discover", "store", "display", "teach", "review"]
            docs.append(
                _base(source, item.title, "source")
                | {
                    "asset": _asset(item.text),
                    "format": "text",
                    "rights": list(doc["rights"]),
                    "fragments": [],
                    "dependencies": [],
                    "origin": f"{ext['author']} · {ext['url']} · редакция {ext['revision']} · observe",
                }
            )
        if item.role == "practice":
            doc["observedAction"] = item.text
        if key == "V1":
            doc["fragments"] = [
                {
                    "fragmentId": name,
                    "classification": "open",
                    "locator": {"unit": "ms", "start": a, "end": b},
                }
                for name, a, b in (("rest", 12000, 18000), ("return", 18000, 26000))
            ]
        docs.append(doc)
    actors = {
        "A-17": ("Анна", "Борис"),
        "A-17-en": ("Anna", "Boris"),
        "report": ("Ольга", "Максим"),
        "start-tablet": ("Ирина", "Павел"),
        "homework": ("Нина", "Олег"),
    }
    for key, item in variants().items():
        if key in actors:
            owner, other = actors[key]
            evaluation = {
                "owner": owner,
                "other": other,
                "variantId": key,
                "revision": 1,
            }
        else:
            evaluation = item["points"]
        doc = _base(key, "Условие · " + key, "resource", item["language"])
        doc.update(
            format="quiz",
            asset=_asset(item["text"]),
            fragments=[],
            dependencies=[],
            observedAction=item["text"],
            evaluation={"key": json.dumps(evaluation, ensure_ascii=False)},
        )
        docs.append(doc)
    return docs


def supports(manifest):
    prompts = variants()
    content = _content()
    approved = {}
    for pid, p in manifest["placements"].items():
        resource = p["resource"]
        key = resource["objectId"]
        if key in prompts and resource == ref(key) and p["format"] == "quiz":
            approved[pid] = Support(
                frozenset(["practice", "assess"]),
                views=frozenset([prompts[key]["view"]]),
            )
        elif (
            (item := content.get(key))
            and resource == ref(key, item.fragment)
            and item.format == p["format"]
        ):
            approved[pid] = Support(
                frozenset([item.role]),
                assists=frozenset(item.assists),
                discloses=frozenset(item.discloses),
                cases=frozenset(item.cases),
            )
    return approved


class _Course:
    def __init__(self, course, edition, view, revision=1):
        self.view = view
        self.content = _content()
        self.manifest = bindings(course, revision) | {
            "schemaVersion": "2",
            "course": course,
            "edition": course + "-" + edition,
            "title": profile(course, revision).title,
            "requiredCapabilities": [
                "appsec.v1" if view == "text" else "motion.v1",
                view,
            ],
            "origin": {"kind": "template", "source": Ref(course + "-template").wire()},
            "entry": "diagnostic",
            "steps": {},
            "placements": {},
        }

    def step(
        self,
        key,
        method,
        variant,
        goal,
        unit,
        minutes,
        success,
        *,
        mode="training",
        materials=(),
        difficulty="@pause",
        decline="@pause",
        criteria=None,
        repeats=0,
    ):
        independent = method == "M6"
        placements = self.manifest["placements"]
        question = key + "-prompt"
        placements[question] = {
            "goal": goal,
            "knowledge": ref(unit),
            "resource": ref(variant),
            "language": "ru",
            "role": "assess" if independent else "practice",
            "format": "quiz",
            "purpose": "assess" if independent else "teach",
            "mandatory": True,
            "alternatives": [],
            "assists": [],
        }
        ids = [question]
        for resource in materials:
            item = self.content[resource]
            pid = key + "-" + resource
            placements[pid] = {
                "goal": goal,
                "knowledge": ref(item.unit),
                "resource": ref(resource, item.fragment),
                "language": item.language,
                "role": item.role,
                "format": item.format,
                "purpose": "teach",
                "mandatory": item.language == "ru",
                "alternatives": [],
                "assists": list(item.assists),
            }
            ids.append(pid)
        self.manifest["steps"][key] = {
            "module": self.manifest["course"],
            "lesson": key,
            "type": self.manifest["requiredCapabilities"][0],
            "view": self.view,
            "mode": mode,
            "method": Ref(method).wire(),
            "variant": Ref(variant).wire(),
            "criteria": criteria or list(self.manifest["criteria"]),
            "placements": ids,
            "help": "clarify"
            if independent
            else "solution"
            if method == "M3"
            else "hint",
            "maxRepeats": repeats,
            "minutes": minutes,
            "transitions": {
                "success": success,
                "difficulty": difficulty,
                "decline": decline,
                "pause": "@pause",
                "exhausted": "@pause",
            },
        }


def _intro():
    course = _Course("physics-intro", "intro-2", "ruler", revision=2)
    course.step(
        "diagnostic",
        "M6",
        "start-ruler",
        "observe",
        "K1",
        3,
        "watch",
        mode="diagnostic",
        difficulty="watch",
    )
    course.step(
        "watch",
        "M1",
        "F1-ruler",
        "observe",
        "K1",
        4,
        "explain",
        materials=["V1"],
        difficulty="example",
        decline="example",
    )
    course.step(
        "explain",
        "M4",
        "F1-ruler",
        "observe",
        "K1",
        3,
        "probe",
        materials=["describe"],
        difficulty="example",
        decline="example",
    )
    course.step(
        "example", "M3", "F1-ruler", "measure", "K2", 3, "practice", materials=["trip"]
    )
    course.step(
        "practice",
        "M5",
        "F1-ruler",
        "measure",
        "K2",
        4,
        "probe",
        materials=["segments"],
        difficulty="practice",
        repeats=1,
    )
    course.step(
        "probe", "M6", "F2-ruler", "journey", "K2", 5, "@finish", mode="assessment"
    )
    return course.manifest


def _ninth(seen):
    returning = "F1" in seen
    transfer = "F4" if "F2" in seen else "F2"
    edition = ("returning" if returning else "new") + "-" + transfer + "-1"
    course = _Course("physics-9", edition, "graph")
    if returning:
        course.step(
            "diagnostic",
            "M6",
            "bridge-graph",
            "read",
            "K1",
            4,
            "watch",
            mode="diagnostic",
            difficulty="watch",
        )
    else:
        course.step(
            "diagnostic",
            "M6",
            "F1-graph",
            "read",
            "K1",
            8,
            "watch",
            mode="diagnostic",
            difficulty="watch",
        )
    course.step(
        "watch",
        "M1",
        "F1-graph",
        "read",
        "K1",
        4,
        "compare",
        materials=["V1"],
        difficulty="compare",
        decline="compare",
    )
    course.step(
        "compare",
        "M2",
        "return-graph",
        "read",
        "K1",
        4,
        "explain",
        materials=["contrast"],
        difficulty="example",
        decline="example",
    )
    course.step(
        "explain",
        "M4",
        "return-graph",
        "vector",
        "K4",
        3,
        "probe",
        materials=["interpret"],
        difficulty="example",
        decline="example",
    )
    course.step(
        "example",
        "M3",
        "return-graph",
        "vector",
        "K4",
        5,
        "probe",
        materials=["slope", "vector", "whole-trip"],
    )
    course.step(
        "probe",
        "M6",
        "F3-graph",
        "vector",
        "K4",
        7,
        "transfer",
        mode="assessment",
        difficulty="transfer",
    )
    course.step(
        "transfer",
        "M6",
        transfer + "-graph",
        "average",
        "K5",
        8,
        "@finish",
        mode="transfer",
    )
    return course.manifest


def _appsec():
    course = _Course("mobile-appsec", "tablet-1", "text")
    course.step(
        "diagnostic",
        "M6",
        "start-tablet",
        "retain",
        "H1",
        4,
        "proposal",
        mode="diagnostic",
        difficulty="proposal",
        criteria=["retention"],
    )
    course.step(
        "proposal",
        "M6",
        "A-17",
        "privacy",
        "A2",
        10,
        "defense",
        mode="assessment",
        difficulty="example",
    )
    course.step(
        "example",
        "M3",
        "A-17",
        "privacy",
        "A2",
        4,
        "practice",
        materials=["example-list", "visibility-en"],
        criteria=["visibility"],
    )
    course.step(
        "practice",
        "M5",
        "A-17",
        "privacy",
        "A2",
        8,
        "defense",
        materials=["worksheet", "preserve"],
        difficulty="practice",
        repeats=1,
    )
    course.step(
        "defense",
        "M4",
        "A-17",
        "dispatch",
        "A3",
        5,
        "homework",
        materials=["defense"],
        criteria=["authorship", "justification"],
    )
    course.step(
        "homework",
        "M6",
        "homework",
        "dispatch",
        "H1",
        40,
        "transfer",
        mode="assessment",
        difficulty="transfer",
    )
    course.step(
        "transfer", "M6", "report", "privacy", "H1", 10, "@finish", mode="transfer"
    )
    return course.manifest


def programs(*, seen=()):
    return {
        "physics-intro": _intro(),
        "physics-9": _ninth(seen),
        "mobile-appsec": _appsec(),
    }


def authoring_inputs():
    """Product-side inputs for T-014A. Original briefs and outline are server data."""
    lab = seed()
    return {
        "template": {
            "course": "physics-intro",
            "origin": {"kind": "template", "editionId": _intro()["edition"]},
        },
        "import": {
            "course": "physics-9",
            "origin": {
                "kind": "import",
                "sourceId": lab["external"]["id"],
                "revision": lab["external"]["revision"],
            },
        },
        "request": {
            "course": "mobile-appsec",
            "origin": {
                "kind": "request",
                "goal": "Подготовить требования для общего планшета при смене сотрудников",
                "platform": "mobile",
                "deadline": lab["schedule"]["items"][1]["external_due"],
                "windows": [
                    {"start": w["start"], "minutes": w["minutes"]}
                    for w in lab["schedule"]["windows"]
                ],
                "reading": lab["preferences"]["read"],
                "listening": lab["preferences"]["listen"],
                "answer": lab["preferences"]["answer"][0],
            },
        },
    }


def import_options(*, corrected=True):
    """Trusted editor inputs, distinct from the learner's Preview."""
    external = seed()["external"]
    section = external["sections"][0]
    section["binding"] = {
        "id": "watch-external-observe",
        "step": "watch",
        "digest": digest(
            [external["id"], external["revision"], section["id"], section["text"]]
        ),
        "placement": {
            "goal": "read",
            "knowledge": ref("K1"),
            "resource": ref("external-observe"),
            "language": "ru",
            "role": "demonstrate",
            "format": "text",
            "purpose": "teach",
            "mandatory": True,
            "alternatives": [],
            "assists": [],
        },
    }
    return {
        "external": external,
        "replacements": {"check": "transfer-prompt"} if corrected else {},
    }


def publication_inputs():
    """Manifests to review via library.install(editor, publication_inputs(), materials())."""
    from services.courses.learning import authoring

    class Catalog:
        review = staticmethod(supports)

    templates = programs()
    imported = authoring.prepare(
        authoring_inputs()["import"],
        Catalog(),
        templates=templates,
        families=families(),
        capabilities=templates["physics-9"]["requiredCapabilities"],
        **import_options(),
    )
    if not imported.ready:
        raise ValueError(imported.gaps)
    returning = programs(seen={"F1", "F2"})["physics-9"]
    return [*templates.values(), returning, imported.manifest]


# Snapshot of the synthetic briefs explicitly reviewed by the lab editor.
# Edits to task descriptions require a fresh review before publication.
BRIEF_APPROVAL = "ebe016c4ce27de2caad5443eddbe1a592bf1bebfcb39f2ee48fdb26bf0c3b5bd"
