"""Deterministic local inputs. seed() is private to the stand, prompt() is one task.

Use prompt only after authorizing the selected variant. Answers live separately
in oracles.py and are never loaded when creating the initial dataset.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid5


def _id(label):
    return str(uuid5(NAMESPACE_URL, f"https://learning.invalid/lab/v1/{label}"))


@dataclass
class ManualClock:
    instant: datetime = datetime(2027, 1, 11, 8, tzinfo=UTC)

    def now(self):
        return self.instant

    def advance(self, **delta):
        elapsed = timedelta(**delta)
        if elapsed < timedelta():
            raise ValueError("Create a fresh clock to reset a scenario")
        self.instant += elapsed
        return self.instant


def _actors():
    def actor(key, name, role="learner", app="a", organization="north"):
        return {
            "app_id": app,
            "tenant_id": _id(organization),
            "subject_id": _id(key),
            "name": name,
            "role": role,
        }

    return {
        "learner": actor("learner", "Мира"),
        "peer": actor("peer", "Саша"),
        "teacher": actor("teacher", "Вера", "teacher"),
        "alternate": actor("alternate", "Илья", "teacher"),
        "foreign": actor("learner", "Тест Q", app="b"),
        "other_tenant": actor("learner", "Тест Юг", organization="south"),
    }


def lab_actors():
    """Additional local login accounts. The reproducible six-actor fixture stays fixed."""
    actors = _actors()
    for key in ("qa-mobile", "qa-motion", "qa-new"):
        actors[key] = actors["learner"] | {"subject_id": _id(key), "name": key}
    actors["author"] = actors["learner"] | {
        "subject_id": "author",
        "name": "Редактор",
        "role": "author",
    }
    return actors


def _cohort():
    # One attempt is visible in two courses. Missing observations remain absent.
    members = []
    for i in range(20):
        observations = []
        for stage, count, successes in (("initial", 16, 12), ("review", 8, 6)):
            if i < count:
                courses = (
                    ["intro", "motion"] if i == 0 and stage == "initial" else ["intro"]
                )
                observations.append(
                    {
                        "attempt_id": _id(f"{stage}/{i}"),
                        "stage": stage,
                        "courses": courses,
                        "passed": i < successes,
                    }
                )
        members.append(
            {
                "subject_id": _id(f"sample/{i}"),
                "gap": True,
                "observations": observations,
            }
        )
    return {
        "app_id": "lab-analytics",
        "tenant_id": _id("cohort"),
        "aggregate_allowed": True,
        "material": "motion-v1",
        "members": members,
    }


def _motion():
    # Piecewise linear x(t), seconds and metres. Return is an explanation, not F3.
    return {
        "F1": {"t": [0, 2, 4, 6], "x": [0, 6, 6, 2]},
        "F2": {"t": [0, 1, 3, 5], "x": [5, 2, 2, 6]},
        "F3": {"t": [0, 1, 3, 5], "x": [1, 4, 4, 1]},
        "F4": {"t": [0, 2, 3, 5], "x": [6, 2, 2, 9]},
        "return": {"t": [0, 1, 2], "x": [6, 8, 6]},
    }


def _cases():
    return {
        "A-17": (
            "В 09:00 Анна создала черновик А-17 на общем планшете без сети. "
            "На сервере копии нет. В 09:05 Анна вышла. В 09:10 Борис открыл свою "
            "офлайн-сессию. В 09:20 сеть вернулась, Борис продолжал работу. "
            "В 10:00 после выхода Бориса вернулась Анна. Анна должна продолжить работу. "
            "Документ конфиденциален, действия должны сохранять авторство. "
            "Опиши, что увидит каждый сотрудник. Когда допустима отправка и почему? "
            "Укажи допущения и предложи способ проверки."
        ),
        "A-17-en": (
            "At 09:00 Anna created draft A-17 offline on a shared tablet. There is no server copy. "
            "She signed out at 09:05. Boris opened his offline session at 09:10 and was still "
            "working when the network returned at 09:20. At 10:00 Anna returned after Boris "
            "signed out. Anna must be able to resume work. The document is confidential and "
            "actions must retain their authorship. What will each person see? When is sending "
            "permitted and why? State your assumptions and propose a way to verify your design."
        ),
        "report": (
            "Ольга подготовила личный отчёт об осмотре на терминале и нажала «Отправить». "
            "Связи не было. Ольга завершила сеанс. Максим начал свою смену, затем "
            "появилась связь. Отчёт нужен Ольге после возвращения, Максим не имеет доступа. "
            "Опиши все места, где могут проявиться данные отчёта, и требования к каждому. "
            "Обоснуй судьбу отложенного действия и объясни, как проверить решение."
        ),
    }


def _variants():
    return {
        **{
            f"{key}-{view}": {"family": key, "view": view, "language": "ru"}
            for key in _motion()
            for view in ("ruler", "graph")
        },
        "A-17": {"family": "A-17", "view": "text", "language": "ru"},
        "A-17-en": {"family": "A-17", "view": "text", "language": "en"},
        "report": {"family": "report", "view": "text", "language": "ru"},
    }


def prompt(variant_id):
    """Allowlist learner fields. No actor, schedule, related variants or training hints."""
    variant = _variants()[variant_id]
    result = {
        "id": variant_id,
        "language": variant["language"],
        "view": variant["view"],
    }
    if variant["view"] == "text":
        return dict(result, text=_cases()[variant_id])
    question = (
        "Покажи остановки на линейке и назови весь пройденный путь."
        if variant["view"] == "ruler"
        else "Найди остановки и проекции скорости на каждом участке. Определи путь, проекцию "
        "перемещения и среднюю путевую скорость за всё время. Объясни расчёт, укажи единицы. "
        "При округлении дай ответ до сотых."
    )
    return dict(
        result,
        points=_motion()[variant["family"]],
        text="Движение по прямой. Время t в секундах, координата x в метрах. "
        "Между точками координата меняется линейно. " + question,
    )


def _external():
    return {
        "id": "field-science",
        "revision": 1,
        "author": "Учебная лаборатория",
        "url": "https://example.invalid/science",
        "rights": ["link", "outline"],
        "sections": [
            {
                "id": "observe",
                "title": "Наблюдение",
                "rights": ["copy", "link"],
                "text": "Выбери начало отсчёта. Отмечай положение тележки каждую секунду.",
            },
            {
                "id": "graph",
                "title": "График",
                "rights": ["link"],
                "topic": "motion-graph",
            },
            {"id": "check", "title": "Проверка", "rights": []},
        ],
    }


def _tasks():
    return [
        {
            "id": "brief-ru",
            "source": "brief",
            "revision": 1,
            "language": "ru",
            "grade": None,
            "text": "Специалист Mobile AppSec сам определяет требования к сохранности и "
            "видимости черновика на общем планшете при смене пользователя.",
        },
        {
            "id": "brief-en",
            "source": "brief",
            "revision": 1,
            "language": "en",
            "grade": None,
            "translation_of": "brief-ru",
            "text": "A Mobile AppSec specialist independently defines draft retention and "
            "visibility requirements when users switch on a shared tablet.",
        },
        {
            "id": "review-en",
            "source": "review",
            "revision": 1,
            "language": "en",
            "grade": "Middle",
            "text": "Independently justify authorship of queued actions in an offline mobile app.",
        },
    ]


def _schedule():
    return {
        "timezone": "Europe/Moscow",
        "windows": [
            {
                "id": "short",
                "start": "2027-01-11T14:00:00+03:00",
                "minutes": 20,
                "modes": ["voice"],
            },
            {
                "id": "long",
                "start": "2027-01-12T18:00:00+03:00",
                "minutes": 40,
                "modes": ["screen"],
            },
        ],
        "items": [
            {
                "id": "review",
                "courses": ["intro", "motion"],
                "minutes": 15,
                "mode": "voice",
            },
            {
                "id": "worksheet",
                "courses": ["appsec"],
                "minutes": 40,
                "mode": "screen",
                "divisible": False,
                "external_due": "2027-01-12T20:00:00+03:00",
            },
        ],
        "rest": ["21:00", "08:00"],
    }


def seed():
    """Create a fresh, JSON-serializable server dataset. No writes, provider or wall clock."""
    return {
        "revision": 1,
        "now": ManualClock().now().isoformat(),
        "actors": _actors(),
        "cohort": _cohort(),
        "motion": _motion(),
        "cases": _cases(),
        "variants": _variants(),
        "external": _external(),
        "tasks": _tasks(),
        "schedule": _schedule(),
        "preferences": {"read": ["ru", "en"], "listen": ["ru"], "answer": ["ru"]},
        "teachers": {
            "teacher": {"start": "question"},
            "alternate": {"start": "example"},
        },
        "branches": {
            "intro": {"seen": ["F1"], "probe": "F2-ruler"},
            "transfer": {"seen": ["F1"], "probe": "F2-graph"},
            "after_disclosure": {"seen": ["F1", "F2"], "probe": "F4-graph"},
            "after_return": {"seen": ["return"], "probe": "F3-graph"},
            "fresh": {"seen": [], "probe": "F1-graph"},
            "decline": {"seen": [], "probe": "A-17", "accept_training": False},
            "accept": {"seen": ["A-17"], "probe": "report", "accept_training": True},
        },
        "attachment": {
            "name": "timeline.txt",
            "type": "text/plain",
            "revision": 1,
            "text": "09:00 — создание\n09:05 — выход\n09:10 — вход\n09:20 — сеть\n",
        },
    }
