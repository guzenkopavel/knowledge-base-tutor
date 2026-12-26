"""Pinned teaching policies. Steps supply content and the actual transitions."""

from dataclasses import dataclass, replace

from .profiles import Ref


@dataclass(frozen=True)
class Method:
    ref: Ref
    name: str
    phase: str
    action: str
    entry: str
    resource_roles: tuple[str, ...]
    teacher: str
    learner: str
    success: str
    difficulty: str
    help_limit: str
    repeat_limit: int
    settings: tuple[str, ...]
    modes: tuple[str, ...] = ("training",)
    independent: bool = False
    min_cases: int = 1
    requires_scaffold: bool = False


OBSERVE = Method(
    Ref("M1"),
    "Наблюдение",
    "explore",
    "observe",
    "Доступны сцена или описание состояния.",
    ("demonstrate", "example"),
    "Дождаться готовности, затем спросить об изменении.",
    "Показать, что изменилось или осталось прежним.",
    "Ученик указал признак. Предложить объяснение.",
    "Сменить представление.",
    "hint",
    2,
    ("pace", "questions", "channel"),
)
COMPARE = Method(
    Ref("M2"),
    "Сравнение и контрпример",
    "explore",
    "compare",
    "Два различимых случая и проверяемое правило.",
    ("example", "demonstrate", "misconception"),
    "Сопоставить случаи.",
    "Уточнить условие применимости правила.",
    "Существенное различие названо. Проверить на другом случае.",
    "Разобрать пример.",
    "hint",
    1,
    ("pace", "questions"),
    min_cases=2,
)
EXAMPLE = Method(
    Ref("M3"),
    "Разобранный пример",
    "explain",
    "trace",
    "Разрешена демонстрация решения на учебном примере.",
    ("example", "explain"),
    "Разобрать один ход решения.",
    "Проследить ход и выделить следующий шаг.",
    "Ход понятен. Убрать часть опоры.",
    "Показать другим способом.",
    "solution",
    1,
    ("pace", "channel", "directness"),
    requires_scaffold=True,
)
DIALOGUE = Method(
    Ref("M4"),
    "Объяснение своими словами",
    "explain",
    "justify",
    "Ученик согласен обсудить обоснование.",
    ("practice", "example", "explain", "feedback"),
    "Задать один вопрос и ждать ответа.",
    "Защитить допущение или объяснить вывод.",
    "Условие обосновано. Перейти к пробе.",
    "Показать пример или сделать паузу.",
    "hint",
    1,
    ("questions", "directness", "channel"),
)
FADE = Method(
    Ref("M5"),
    "Постепенное снятие помощи",
    "practice",
    "complete",
    "Есть размеченная опора и затруднение. Ученик согласен тренироваться.",
    ("practice", "example"),
    "Показать часть действия, указать вклад и убрать опору.",
    "Довести начатое действие до конца.",
    "Перейти к свежей пробе без шаблона.",
    "Сменить представление или сделать паузу.",
    "hint",
    1,
    ("channel", "pace", "directness"),
    requires_scaffold=True,
)
INDEPENDENT = Method(
    Ref("M6"),
    "Самостоятельное применение",
    "verify",
    "apply",
    "Условия допуска соблюдены. Задание ещё не раскрыто.",
    ("assess",),
    "Зафиксировать ответ до разбора.",
    "Выполнить действие самостоятельно.",
    "Сохранить наблюдение для проверки.",
    "Предложить тренировку и дождаться согласия.",
    "clarify",
    0,
    ("channel", "pace"),
    modes=("diagnostic", "assessment", "transfer", "review"),
    independent=True,
)
FADE_SHORT = replace(
    FADE,
    ref=Ref("M5", 2),
    repeat_limit=0,
    difficulty="Сразу перейти к другой опоре или сделать паузу.",
)
METHODS = (OBSERVE, COMPARE, EXAMPLE, DIALOGUE, FADE, INDEPENDENT, FADE_SHORT)
