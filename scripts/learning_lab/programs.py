"""Reviewed synthetic authoring inputs. Only variants()[selected_id] is learner-facing."""

import json
from copy import deepcopy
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
    for key, points in {
        "dt3-distance-a": {"t": [0, 1, 2, 3], "x": [0, 2, 2, 5]},
        "dt3-distance-b": {"t": [0, 2, 4, 6], "x": [0, 4, 4, 8]},
    }.items():
        items[key] = {"id": key, "language": "ru", "view": "distance-graph", "points": points,
                      "text": "Укажи интервал покоя и среднюю путевую скорость за всю поездку."}
    for key in ("dt3-notification", "dt3-notification-check"):
        items[key] = {"id": key, "language": "ru", "view": "text",
                      "text": "Анна создала уведомление о документе. Борис начал смену на общем планшете. "
                              "Проверь, видит ли Борис заголовок и текст уведомления Анны."}
    return items


def families():
    return {key: row["family"] for key, row in seed()["variants"].items()} | {
        "start-ruler": "start-motion",
        "start-graph": "start-motion",
        "bridge-graph": "bridge",
        "start-tablet": "start-tablet",
        "homework": "homework",
        **{key: key for key in ("dt3-distance-a", "dt3-distance-b", "dt3-notification", "dt3-notification-check")},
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


def _mastery_content():
    """Reviewed conceptual examples for the new authoring edition."""
    rows = {
        "physics-intro-observe": ("K1", "Покой на линейке",
            "На участке покоя отметка не меняется всё время. Сравни промежуточные положения, если начало и конец совпали."),
        "physics-intro-measure": ("K2", "Сложение участков",
            "Раздели движение в точках разворота. Для каждого участка найди модуль изменения координаты и сложи длины."),
        "physics-intro-journey": ("K2", "Покой и путь в одной поездке",
            "Сначала отметь интервалы неизменной координаты, затем сложи длины движения между остановками. Проверь единицы каждого ответа."),
        "physics-9-read": ("K1", "Чтение участка графика",
            "Горизонтальный участок графика координаты означает покой. Совпадение двух точек по высоте ещё не доказывает покой между ними."),
        "physics-9-measure": ("K2", "Длина движения по графику",
            "Раздели график в точках разворота. Сумма модулей изменений координаты даёт путь, даже если тело вернулось назад."),
        "physics-9-vector": ("K4", "Проекция скорости",
            "На прямом участке раздели изменение координаты на длительность. Знак проекции показывает направление. Перемещение за поездку равно разности конечной и начальной координат."),
        "physics-9-average": ("K5", "Средняя путевая скорость",
            "Раздели весь пройденный путь на полное время поездки. Время остановок входит в знаменатель. Проверь единицы и округли только итог."),
        "mobile-appsec-retain": ("A1", "Возвращение к черновику",
            "Сохранность проверяют от лица владельца после выхода и повторного входа. Он должен продолжить работу с той же редакцией черновика."),
        "mobile-appsec-privacy": ("A2", "Проверка видимости",
            "Для второго сотрудника отдельно проверь заголовок, превью и содержимое. Сохранённый черновик может оставаться недоступным другим пользователям."),
        "mobile-appsec-dispatch": ("A3", "Автор отложенного действия",
            "Отложенное действие сохраняет личность инициатора. При восстановлении сети проверь его действующие полномочия и не приписывай действие следующему пользователю."),
        "dt3-distance": ("K1", "График пройденного пути",
            "На графике пути горизонтальный участок означает, что путь не увеличивается. Средняя скорость равна всему пути, делённому на всё время."),
        "dt3-notification": ("A2", "Видимость уведомления",
            "На общем устройстве проверяй заголовок и текст уведомления отдельно. Следующий сотрудник не должен видеть уведомление владельца."),
    }
    return {"study-" + key: LessonMaterial(title, text, unit, "example")
            for key, (unit, title, text) in rows.items()}


def mastery_programs(seen=frozenset()):
    """New editions with model-licensed teaching support for every goal."""
    result = deepcopy(programs(seen=seen))
    for course, m in result.items():
        m["edition"] += "-dt2"
        if course == "physics-intro" and "F2" in seen:
            alternative = next((f"{family}-ruler" for family in ("F4", "F3")
                                if family not in seen), None)
            if alternative:
                m["edition"] += "-" + alternative.split("-")[0]
                m["steps"]["probe"]["variant"] = Ref(alternative).wire()
                m["placements"]["probe-prompt"]["resource"] = ref(alternative)
        for goal in m["goals"]:
            resource = "study-" + course + "-" + goal
            item = _mastery_content()[resource]
            # Independent steps cannot include teaching resources. The support
            # remains in the programme and is attached to a practice step.
            candidates = [(key, step) for key, step in m["steps"].items()
                          if step["method"]["id"] != "M6"]
            _key, step = next(((k, s) for k, s in candidates
                              if m["placements"][s["placements"][0]]["goal"] == goal),
                             candidates[-1])
            pid = "support-" + goal
            m["placements"][pid] = {
                "goal": goal, "knowledge": ref(item.unit), "resource": ref(resource),
                "language": "ru", "role": "example", "format": "text",
                "purpose": "teach", "mandatory": False, "alternatives": [], "assists": [],
            }
            step["placements"].append(pid)
    return result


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
    for key, item in (_content() | _mastery_content()).items():
        doc = _base(key, item.title, "resource", item.language)
        doc.update(
            format=item.format,
            asset=_asset(item.text),
            fragments=[],
            dependencies=[ref("source-" + item.unit[0])],
        )
        doc["rights"] = ["discover", "store", "display", "teach", "review", "derive"]
        if key in _mastery_content():
            doc["rights"].append("model")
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
        "dt3-notification": ("Анна", "Борис"),
        "dt3-notification-check": ("Анна", "Борис"),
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
    content = _content() | _mastery_content()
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

    from . import dt3_programs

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
    return [*templates.values(), returning, *mastery_programs().values(),
            mastery_programs(seen={"F1", "F2"})["physics-9"],
            mastery_programs(seen={"F1", "F2"})["physics-intro"],
            dt3_programs.school("eng-school"), *dt3_programs.programs().values(),
            *(dt3_programs.candidate(k) for k in ("physics-9-flex", "mobile-appsec-flex")),
            imported.manifest]


# Snapshot of the synthetic briefs explicitly reviewed by the lab editor.
# Edits to task descriptions require a fresh review before publication.
BRIEF_APPROVAL = "ebe016c4ce27de2caad5443eddbe1a592bf1bebfcb39f2ee48fdb26bf0c3b5bd"
