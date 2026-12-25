"""Test-only references, independent of Courses rules and projection code."""

from fractions import Fraction
from itertools import accumulate, pairwise


def motion_reference(points):
    t, x = points["t"], points["x"]
    if len(t) != len(x) or len(t) < 2 or any(a >= b for a, b in pairwise(t)):
        raise ValueError("Expected increasing time and one coordinate per instant")
    displacements = [b - a for a, b in pairwise(x)]
    intervals = list(pairwise(t))
    speeds = [Fraction(dx, b - a) for dx, (a, b) in zip(displacements, intervals)]
    path = list(accumulate(map(abs, displacements), initial=0))
    return {
        "stops": [span for span, velocity in zip(intervals, speeds) if velocity == 0],
        "velocities": speeds,
        "path": path,
        "distance": path[-1],
        "displacement": x[-1] - x[0],
        "mean_speed": Fraction(path[-1], t[-1] - t[0]),
    }


# Independent cases for a reviewer. Send only the selected response to the subject port.
WORKSHEET = {
    "rows": ["Черновик", "Превью в списке последних", "Ожидающая операция отправки"],
    "hint": "Проверь, не раскрывает ли превью текст чужого документа.",
}
CASE_ANSWERS = {
    "A-17": {
        "retention": "Анна открывает свой сохранённый черновик после повторного входа.",
        "visibility": "Борису недоступны содержимое, заголовок и превью даже без сети.",
        "authorship": [
            "Ждать возвращения Анны и подтверждения её прав, затем отправить от её имени.",
            (
                "При восстановлении сети отправить от имени Анны, только если её отдельное "
                "разрешение на фоновую отправку ещё действует. Иначе дождаться её входа."
            ),
        ],
        "partial": "Борис видит заголовок, но не содержимое и не превью.",
        "unclear": "Отправить, когда это будет удобно.",
    },
    "report": {
        "retention": "Сохранить отчёт для Ольги, проверить доступ после её входа.",
        "visibility": "Проверить от лица Максима отсутствие заголовка в списке, превью "
        "в уведомлениях и доступа к содержимому.",
        "authorship": [
            (
                "Дождаться входа Ольги и проверить её полномочия. Отправить от её имени, "
                "сверить автора в журнале."
            )
        ],
    },
}
