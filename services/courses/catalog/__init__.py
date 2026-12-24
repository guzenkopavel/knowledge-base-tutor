"""Edition input contract. No user state and no engine dependency."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator

CONTRACTS = Path(__file__).resolve().parents[3] / "packages/courses-contracts"
SCHEMA = json.loads((CONTRACTS / "manifest.schema.json").read_text())
_validator = Draft202012Validator(SCHEMA)


def validate_schema(manifest: object) -> list[dict[str, str]]:
    """Never echo rejected values (including accidental credentials)."""
    return [
        {"field": e.json_path, "message": f"Нарушение схемы редакции ({e.validator})"}
        for e in _validator.iter_errors(manifest)
    ]


def validate(manifest: dict, capabilities=None, revoked=()) -> list[dict[str, str]]:
    """Compile the ordered graph only when every node is usable."""
    from ..rules import evaluate, reveals_request

    errors = validate_schema(manifest)
    if errors:
        return errors

    def reject(field, message):
        errors.append({"field": field, "message": message})

    required = set(manifest["requiredCapabilities"])
    available = {"text", "request.v1"} if capabilities is None else set(capabilities)
    if required - available or {"text", "request.v1"} - required:
        reject("$.requiredCapabilities", "Проверьте обязательные возможности движка.")
    criteria = manifest["criteria"]
    if criteria.keys() != manifest["goals"].keys():
        reject("$.criteria", "Для каждой цели нужен единственный критерий.")
    seen = {"lesson": set(), "source": set(), "activity": set()}

    def unique(kind, value, field):
        if value in seen[kind]:
            reject(field, "Код уже использован.")
        seen[kind].add(value)

    lessons = manifest["lessons"]
    for i, lesson in enumerate(lessons):
        path = f"$.lessons[{i}]"
        unique("lesson", lesson["id"], path + ".id")
        source = lesson["source"]
        unique("source", source["id"], path + ".source.id")
        if source["id"] in revoked:
            reject(path + ".source.id", "Материал недоступен.")
        if lesson["next"] != (lessons[i + 1]["id"] if i + 1 < len(lessons) else None):
            reject(
                path + ".next", "Переход нарушает порядок уроков или выход к финалу."
            )
        activities = lesson["activities"]
        if len(activities) < 2:
            reject(path + ".activities", "После примера нужен другой вариант.")
        used_items, used_counts = set(), set()
        for j, activity in enumerate(activities):
            p = f"{path}.activities[{j}]"
            unique("activity", activity["id"], p + ".id")
            goals = set(activity["goals"])
            if goals - criteria.keys() or goals != set(activities[0]["goals"]):
                reject(p + ".goals", "Неизвестная цель или неравноценное задание.")
                continue
            items, count = activity["rule"]["items"], activity["rule"]["quantity"]
            kinds = {criteria[g]["kind"] for g in goals}
            expected = {"polite-request", "quantity"} if count else {"polite-request"}
            if kinds != expected or len(kinds) != len(goals):
                reject(p + ".goals", "Цели не соответствуют проверке просьбы.")
            if used_items.intersection(items) or (count and count in used_counts):
                reject(
                    p + ".rule",
                    "Измените предмет и количество в альтернативном задании.",
                )
            used_items.update(items)
            used_counts.add(count)
            if (
                set(evaluate(activity, activity["example"], False, criteria)["credit"])
                != goals
            ):
                reject(p + ".example", "Образец не выполняет условия задания.")
            for field, text in (
                ("cue", activity["cue"]),
                ("prompt", activity["prompt"]),
                ("explanation", activity["explanation"]),
                ("source", source["text"]),
            ):
                if (
                    reveals_request(text)
                    or activity["example"].lower().rstrip("?.!") in text.lower()
                ):
                    reject(
                        p + "." + field if field != "source" else path + ".source.text",
                        "Образец разрешён только в подсказке.",
                    )
    return errors
