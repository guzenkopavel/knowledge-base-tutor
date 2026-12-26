"""Reviewed synthetic examples only. Published revisions are append-only."""

from dataclasses import dataclass, replace
from typing import Literal


@dataclass(frozen=True)
class Ref:
    id: str
    revision: int = 1

    def __post_init__(self):
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("invalid revision")

    def wire(self):
        return {"id": self.id, "revision": self.revision}


@dataclass(frozen=True)
class System:
    id: str
    stages: tuple[tuple[str, tuple[str, ...]], ...]

    def stage(self, year: str) -> str:
        for stage, years in self.stages:
            if year in years:
                return stage
        raise ValueError("unknown local year")


RU = System(
    "RU",
    (
        ("primary", ("1", "2", "3", "4")),
        ("basic", ("5", "6", "7", "8", "9")),
        ("secondary", ("10", "11")),
    ),
)
ENGLAND = System(
    "England",
    (
        ("EYFS", ("Reception",)),
        ("KS1", ("Year 1", "Year 2")),
        ("KS2", ("Year 3", "Year 4", "Year 5", "Year 6")),
        ("KS3", ("Year 7", "Year 8", "Year 9")),
        ("KS4", ("Year 10", "Year 11")),
        ("Sixth Form", ("Year 12", "Year 13")),
    ),
)


@dataclass(frozen=True)
class Placement:
    profile: Ref
    coverage: str
    due: str
    stage: str | None = None
    years: tuple[str, ...] = ()
    recommended: str | None = None


@dataclass(frozen=True)
class Programme:
    ref: Ref
    system: System
    territories: tuple[str, ...]
    subject: str
    domains: tuple[str, ...]
    source: str
    placements: tuple[Placement, ...]
    applicable_years: tuple[str, ...] = ()


# A placement is the scope of a local example, not a statement of official equivalence.
RU_BASIC = Programme(
    Ref("ru-basic"),
    RU,
    ("RU",),
    "Физика",
    ("physics",),
    "Демонстрационная программа Persea. Базовая физика, 7–9-е классы",
    (
        Placement(
            Ref("physics-9"), "Движение по прямой. График координаты", "9", years=("9",)
        ),
    ),
    applicable_years=("7", "8", "9"),
)
LIGHT = Placement(
    Ref("science-light"), "Light. Shape of a shadow", "Year 6", years=("Year 6",)
)
MOTION = Placement(
    Ref("science-ks3"), "Motion. Distance–time graph", "KS3", stage="KS3"
)
SCIENCE = Programme(
    Ref("eng-science"),
    ENGLAND,
    ("England",),
    "Science",
    ("physics", "chemistry", "biology"),
    "Persea Science sample, light and motion",
    (LIGHT, MOTION),
)
SCHOOL = Programme(
    Ref("eng-school"),
    ENGLAND,
    ("England",),
    "Science",
    ("physics", "chemistry", "biology"),
    "Persea school sample, sequence of topics",
    (
        LIGHT,
        Placement(
            Ref("science-ks3"),
            MOTION.coverage,
            "KS3",
            years=("Year 7", "Year 8", "Year 9"),
            recommended="Year 8",
        ),
    ),
)
PROGRAMMES = (RU_BASIC, SCIENCE, SCHOOL)


@dataclass(frozen=True)
class Criterion:
    ref: Ref
    action: str
    valid_days: int | None = 90
    mandatory: bool = True
    independence: Literal["unassisted", "guided"] = "unassisted"


@dataclass(frozen=True)
class Requirement:
    ref: Ref
    title: str
    skill: str
    depth: str
    criteria: tuple[Criterion, ...]
    evidence: Literal["combined", "single-work"] = "combined"
    mandatory: bool = True
    prerequisites: tuple[str, ...] = ()
    recommended: tuple[str, ...] = ()
    source: Ref | None = None
    grade: str | None = None


@dataclass(frozen=True)
class Profile:
    ref: Ref
    title: str
    kind: Literal["introductory", "school", "professional"]
    competency: str
    context: str
    goals: tuple[tuple[str, Requirement], ...]
    role: str | None = None
    specialization: str | None = None
    assignment: str | None = None


OBSERVE = Requirement(
    Ref("motion-observation"),
    "Определить время остановки на линейке",
    "rest",
    "распознать",
    (Criterion(Ref("stop"), "Показать начало и конец остановки."),),
)
MEASURE = Requirement(
    Ref("motion-path"),
    "Определить полный путь",
    "path-length",
    "вычислить",
    (Criterion(Ref("distance"), "Назвать путь и единицы измерения."),),
)
READ = Requirement(
    Ref("motion-graph"),
    "Прочитать график координаты",
    "rest",
    "интерпретировать",
    (Criterion(Ref("stop", 2), "Указать время покоя по графику координаты."),),
)
VECTOR = Requirement(
    Ref("motion-vector"),
    "Различить направление и величину движения",
    "signed-motion",
    "обосновать",
    (
        Criterion(
            Ref("velocity"), "Указать проекции скорости на каждом участке с единицами."
        ),
        Criterion(Ref("displacement"), "Найти проекцию перемещения с единицами."),
        Criterion(
            Ref("justification"), "Обосновать расчёт по осям и наклонам графика."
        ),
    ),
    prerequisites=("read",),
    recommended=("measure",),
)
AVERAGE = Requirement(
    Ref("motion-mean"),
    "Вычислить среднюю путевую скорость",
    "mean-speed",
    "вычислить",
    (
        Criterion(
            Ref("mean-speed"),
            "Использовать весь интервал, указать единицы и соблюсти точность.",
        ),
    ),
)

INTRO = Profile(
    Ref("physics-intro"),
    "Вводная физика для 6-го класса",
    "introductory",
    "motion",
    "ruler",
    (("observe", OBSERVE), ("measure", MEASURE)),
)
NINTH = Profile(
    Ref("physics-9"),
    "Физика для 9-го класса. Демонстрационный модуль",
    "school",
    "motion",
    "graph",
    (("read", READ), ("measure", MEASURE), ("vector", VECTOR), ("average", AVERAGE)),
)
KS3 = Profile(
    Ref("science-ks3"),
    "Science · KS3 · Motion",
    "school",
    "motion",
    "distance-graph",
    (
        (
            "read",
            Requirement(
                Ref("distance-graph"),
                "Прочитать график пройденного пути",
                "rest",
                "интерпретировать",
                (Criterion(Ref("stop", 3), "Указать интервал покоя по графику пути."),),
            ),
        ),
        ("average", AVERAGE),
    ),
)
YEAR6 = Profile(
    Ref("science-light"),
    "Science · Year 6 · Light",
    "school",
    "light",
    "shadow",
    (
        (
            "shadow",
            Requirement(
                Ref("light-shadow"),
                "Объяснить форму тени",
                "light-propagation",
                "объяснить",
                (
                    Criterion(
                        Ref("shape"),
                        "Связать форму тени с предметом между экраном и лампой.",
                    ),
                ),
            ),
        ),
    ),
    assignment="Между лампой и экраном поставили непрозрачный круг. Какую тень ты увидишь и почему?",
)
APPSEC = Profile(
    Ref("mobile-appsec"),
    "Mobile AppSec. Общий планшет",
    "professional",
    "offline-privacy",
    "shared-tablet",
    (
        (
            "retain",
            Requirement(
                Ref("draft-retention"),
                "Сохранить работу владельца",
                "retention",
                "спроектировать",
                (
                    Criterion(
                        Ref("retention"),
                        "Назвать владельца и способ проверки сохранности.",
                    ),
                ),
                source=Ref("brief"),
            ),
        ),
        (
            "privacy",
            Requirement(
                Ref("private-document"),
                "Обосновать условия доступа к черновику",
                "visibility",
                "проверить",
                (
                    Criterion(
                        Ref("visibility"),
                        "Перечислить места возможного раскрытия данных и описать проверку.",
                        None,
                    ),
                ),
                evidence="single-work",
                source=Ref("brief"),
            ),
        ),
        (
            "dispatch",
            Requirement(
                Ref("queued-action"),
                "Защитить правило отправки",
                "authorship",
                "обосновать",
                (
                    Criterion(
                        Ref("authorship"),
                        "Указать, кому приписывается отложенное действие.",
                    ),
                    Criterion(
                        Ref("justification", 2),
                        "Обосновать условия отправки и допущения.",
                    ),
                ),
                evidence="single-work",
                prerequisites=("retain",),
                recommended=("privacy",),
                source=Ref("review"),
                grade="Middle",
            ),
        ),
    ),
    role="Специалист по безопасности приложений",
    specialization="Mobile AppSec",
)
# A separate acceptance case allows a defence and authorship evidence from
# different submissions. It must not change the published single-work rule.
APPSEC_COMBINED = replace(
    APPSEC,
    ref=Ref("mobile-appsec", 2),
    goals=tuple(
        (
            key,
            replace(req, ref=Ref("queued-action", 2), evidence="combined")
            if key == "dispatch"
            else req,
        )
        for key, req in APPSEC.goals
    ),
)
JOURNEY = Requirement(
    Ref("motion-journey"),
    "Объяснить поездку целиком",
    "motion-observation",
    "применить",
    OBSERVE.criteria + MEASURE.criteria,
    evidence="single-work",
    prerequisites=("observe",),
    recommended=("measure",),
)
INTRO_JOURNEY = replace(
    INTRO, ref=Ref("physics-intro", 2), goals=(*INTRO.goals, ("journey", JOURNEY))
)
# Separate synthetic programmes for consent-based changes. Existing revisions
# keep their original obligations and criteria.
FLEX_NINTH = replace(
    NINTH, ref=Ref("physics-9-flex"),
    kind="introductory",
    title="Физика · гибкий маршрут",
    goals=tuple((k, r) for k, r in NINTH.goals if k in {"measure", "average"}),
)
FLEX_NINTH_GRAPH = replace(
    FLEX_NINTH, ref=Ref("physics-9-flex", 2),
    goals=(("read", READ), *FLEX_NINTH.goals),
)
FLEX_APPSEC = replace(APPSEC, ref=Ref("mobile-appsec-flex"), title="Mobile AppSec · гибкий маршрут")
NOTIFICATION = Requirement(
    Ref("notification-privacy"), "Проверить видимость уведомления",
    "visibility", "проверить",
    (Criterion(Ref("notification-visibility"), "Проверить заголовок и текст уведомления при смене сотрудника."),),
    evidence="single-work", source=Ref("brief"),
)
FLEX_APPSEC_NOTIFICATION = replace(
    FLEX_APPSEC, ref=Ref("mobile-appsec-flex", 2),
    goals=tuple((k, NOTIFICATION if k == "privacy" else r) for k, r in FLEX_APPSEC.goals),
)
FLEX_INTRO = replace(INTRO_JOURNEY, ref=Ref("physics-intro-flex"),
                     title="Вводная физика для 6-го класса · гибкий маршрут")
FLEX_INTRO_GRAPH = replace(
    FLEX_INTRO, ref=Ref("physics-intro-flex", 2),
    goals=(*FLEX_INTRO.goals, ("read", Requirement(
        Ref("intro-graph-reading"), "Прочитать остановку по графику координаты",
        "rest", "интерпретировать",
        (Criterion(Ref("graph-stop"), "Указать начало и конец остановки по графику координаты."),),
        prerequisites=("observe",),
    ))),
)
PROFILES = (INTRO, INTRO_JOURNEY, FLEX_INTRO, FLEX_INTRO_GRAPH, NINTH, KS3, YEAR6, APPSEC, APPSEC_COMBINED,
            FLEX_NINTH, FLEX_NINTH_GRAPH, FLEX_APPSEC, FLEX_APPSEC_NOTIFICATION)


@dataclass(frozen=True)
class Mapping:
    source_profile: Ref
    source_requirement: Ref
    source_criterion: Ref
    target_profile: Ref
    target_requirement: Ref
    target_criterion: Ref
    basis: str
    reviewed: bool


# Each reviewed equivalence covers ONLY the stated action under the source and target
# context. It never grants credit on its own or implies the reverse direction.
MAPPINGS = (
    Mapping(
        INTRO.ref,
        MEASURE.ref,
        Ref("distance"),
        NINTH.ref,
        MEASURE.ref,
        Ref("distance"),
        "Сопоставимы действия по определению длины пути. Чтение графика проверяется отдельно.",
        True,
    ),
    Mapping(
        KS3.ref,
        AVERAGE.ref,
        Ref("mean-speed"),
        NINTH.ref,
        AVERAGE.ref,
        Ref("mean-speed"),
        "Одинаковое действие по полному пути и всему времени. Направление не подтверждено.",
        True,
    ),
    Mapping(
        INTRO.ref,
        OBSERVE.ref,
        Ref("stop"),
        NINTH.ref,
        READ.ref,
        Ref("stop", 2),
        "Для графика требуется чтение осей. Подтверждения по линейке недостаточно.",
        False,
    ),
)

# The actions in the first two requirements are unchanged in revision 2.
MAPPINGS += tuple(
    replace(m, source_profile=INTRO_JOURNEY.ref)
    for m in MAPPINGS
    if m.source_profile == INTRO.ref
)
