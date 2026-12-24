"""Closed vocabulary for a verified verdict. No student or model text is emitted."""

from .request import WRONG_ITEM

RENDER_REV = "2"


def render_feedback(manifest, attempt, history, next_action, locale):
    from . import POLICIES

    task = next(
        t
        for lesson in manifest["lessons"]
        for t in lesson["activities"]
        if t["id"] == attempt["activity"]
    )
    return POLICIES[task["type"]].feedback(
        manifest, task, attempt, history, next_action, locale
    )


def request_feedback(manifest, task, attempt, history, next_action, locale):
    def kind(goal):
        return manifest["criteria"][goal]["kind"]

    if locale not in ("ru", "en") or attempt["state"] not in ("confirmed", "skipped"):
        raise ValueError("Unconfirmed feedback or unsupported language")
    scene = next(l["scene"] for l in manifest["lessons"] if task in l["activities"])
    drink = scene == "cafe" and set(task["rule"]["items"]) <= {"tea", "coffee", "water"}
    result = attempt["result"]
    criteria = result["criteria"]
    credit = set(result["credit"])
    parts = []

    def add(kind, ru, en, *, language=None):
        lang = language or locale
        text = ru if lang == "ru" else en
        start = parts[-1]["end"] + 1 if parts else 0
        parts.append(
            {
                "kind": kind,
                "lang": lang,
                "text": text,
                "start": start,
                "end": start + len(text),
            }
        )

    if attempt["state"] == "skipped":
        add("completion", "Задание пропущено без оценки.", "Skipped without a grade.")
        return parts
    goals = {kind(g) for g in task["goals"]}
    criteria = {kind(g): state for g, state in criteria.items()}
    credit = {kind(g) for g in credit}
    if goals != criteria.keys() or not goals or "insufficient" in criteria.values():
        add(
            "correction",
            "Пока не удалось проверить просьбу.",
            "I couldn't verify the request.",
        )
        if next_action == "next":
            add(
                "next",
                "Попробуй сформулировать её иначе.",
                "Try saying it another way.",
            )
        return parts
    met = {g for g, v in criteria.items() if v == "met"}
    assisted = result["assistance"] != "none"
    if met == goals:
        if assisted:
            add(
                "achievement",
                "С образцом просьба получилась.",
                "You made the request with an example.",
            )
            if next_action == "next":
                add(
                    "next",
                    "Для самостоятельного зачёта нужна просьба без образца.",
                    "Independent credit requires a request without an example.",
                )
        elif credit == goals:
            if "quantity" in goals:
                add(
                    "achievement",
                    "Вежливая просьба и количество верны.",
                    "Your polite request and quantity are correct.",
                )
            elif drink:
                add(
                    "achievement",
                    "Получилась вежливая просьба о нужном напитке.",
                    "You asked politely for the right drink.",
                )
            else:
                add(
                    "achievement",
                    "Ты вежливо попросил нужный предмет.",
                    "You asked politely for the right item.",
                )
            add(
                "completion",
                "Задание выполнено самостоятельно.",
                "You did this task on your own.",
            )
        else:
            add(
                "completion",
                "Самостоятельного зачёта пока нет.",
                "No independent credit yet.",
            )
        return parts

    def repeated(goal):
        return next(
            (
                state == "retry"
                for a in reversed(history)
                if a["state"] == "confirmed"
                for key, state in a["result"]["criteria"].items()
                if kind(key) == goal
            ),
            False,
        )

    # The published checker distinguishes wrong item from missing politeness
    # with the same retry code. Match its fixed reason without repeating it.
    if result["reason"].startswith(WRONG_ITEM):
        if repeated("polite-request"):
            add(
                "correction",
                "Сначала найди в задании название предмета.",
                "First find the item name in the task.",
            )
        elif drink:
            add(
                "correction",
                "Сверь напиток с заказом.",
                "Check the drink against the order.",
            )
        else:
            add("correction", "Сверь предмет с заданием.", "Check which item you need.")
        return parts

    if "polite-request" in met:
        if assisted:
            add(
                "achievement",
                "С образцом получилась вежливая просьба.",
                "You asked politely with help.",
            )
        else:
            add("achievement", "Просьба вежливая.", "You asked politely.")
        if repeated("quantity"):
            if locale == "ru":
                add("correction", "Перед названием предмета ответь на вопрос", "")
            add("correction", "", "How many?", language="en")
        else:
            add(
                "correction", "Сверь количество с заданием.", "Check how many you need."
            )
    else:
        if "quantity" in met:
            if assisted:
                add(
                    "achievement",
                    "С образцом количество верное.",
                    "You got the quantity right with help.",
                )
            else:
                add("achievement", "Количество верное.", "The quantity is right.")
        elif drink:
            add("achievement", "Напиток назван.", "You named the drink.")
        elif "quantity" not in goals:
            add("achievement", "Предмет назван.", "You named the item.")
        if repeated("polite-request"):
            add(
                "correction",
                "Начни с вопроса к собеседнику.",
                "Start with a question for the other person.",
            )
        else:
            add(
                "correction",
                "Как превратить это в вежливую просьбу?",
                "How could you ask politely?",
            )
    return parts


def scene_instruction(manifest, role, label):
    scene = next((l["scene"] for l in manifest["lessons"] if l["id"] == role), None)
    return {
        "cafe": "barista at a cafe, simple A1 English",
        "hotel": "hotel receptionist, simple A1 English",
    }.get(scene, label)
