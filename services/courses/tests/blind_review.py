"""Opt-in external review of a pinned, synthetic fixture. Excluded from pytest."""

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values

FIXTURE_HASH = "51786d27bfd6e698dd1aeff0bcbc3352a9c3c3e4da96b1ec710b9b15ad9e2210"
INSTRUCTION = """Независимо оцени задания для начинающих изучать английский. Учитывай смысловые эквиваленты.
Для polite-request оцени наличие вежливой просьбы о требуемом предмете.
Для quantity отдельно оцени явное количество нужного предмета. Одна цель не зависит от успеха другой.
Для каждого указанного критерия укажи met (выполнен), retry (следует повторить), insufficient (недостаточно данных).
В credit запиши коды самостоятельно выполненных целей. После показа образца самостоятельного зачёта нет.
При пропуске criteria и credit пусты. Для каждого решения дай короткое обоснование по-русски.
Ответ строго JSON объект с ключом rows, массивом объектов с ключами id, criteria (объект код цели -> вердикт), credit (массив строк), reason (строка)."""


def blinded(fixture):
    acts = {a["id"]: a for lesson in fixture["lessons"] for a in lesson["activities"]}
    return [
        {
            "id": c["id"],
            "instruction": acts[c["activity"]]["prompt"],
            "goals": acts[c["activity"]]["goals"],
            "shownExample": c.get("shownExample", False),
            "action": c.get("action", "answer"),
            "text": c.get("answer"),
        }
        for c in fixture["cases"]
    ]


def review(rows, env):
    config = dotenv_values(env)
    model = config["OPENROUTER_LLM_MODEL"]
    if not re.fullmatch(r"deepseek/[a-z0-9.-]+", model):
        raise ValueError("Expected DeepSeek model")
    response = httpx.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": "Bearer " + config["OPENROUTER_API_KEY"]},
        json={
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": INSTRUCTION},
                {"role": "user", "content": json.dumps(rows, ensure_ascii=False)},
            ],
        },
        timeout=180,
    )
    response.raise_for_status()
    body = response.json()
    if body.get("model") != model:
        raise ValueError("Unexpected model")
    return model, json.loads(body["choices"][0]["message"]["content"])["rows"]


def report(fixture, model, rows):
    if sorted(r["id"] for r in rows) != sorted(c["id"] for c in fixture["cases"]):
        raise ValueError("Incomplete review")
    by_id = {r["id"]: r for r in rows}
    lines = [
        f"# Слепая проверка A1 v1 · {datetime.now(UTC):%Y-%m-%d %H:%M UTC}",
        "",
        f"Модель `{model}` через OpenRouter, температура 0. [Набор](a1-v1.json) SHA-256 `{FIXTURE_HASH}`.",
        "",
        "Модель получила только условия, коды целей, факт показа примера, действие и финальный ответ. Черновики, эталонные решения и результаты адаптеров исключены. Сравнение проведено после получения всех 11 решений.",
        "",
        "В каждой ячейке указаны эталон / независимая оценка. Прочерк означает отсутствие оценки или зачёта.",
        "",
        "| Код | Просьба | Число | Самостоятельно | Совпадение | Обоснование модели |",
        "|---|---|---|---|---|---|",
    ]
    failures = []
    for case in fixture["cases"]:
        key = case["id"]
        actual = by_id[key]
        matches = case["criteria"] == actual["criteria"] and sorted(
            case["credit"]
        ) == sorted(actual["credit"])
        if not matches:
            failures.append(key)
        cells = [
            " / ".join(r["criteria"].get(goal, "—") for r in (case, actual))
            for goal in ("polite-request", "quantity")
        ]
        credit = " / ".join(
            ", ".join(sorted(r["credit"])) or "—" for r in (case, actual)
        )
        reason = " ".join(actual["reason"].split()).replace("|", " ")
        lines.append(
            f"| {key} | {cells[0]} | {cells[1]} | {credit} | {'да' if matches else 'нет'} | {reason} |"
        )
    lines.extend(
        [
            "",
            f"Совпадений {len(rows) - len(failures)} из {len(rows)}. Расхождения — {', '.join(failures) or 'отсутствуют'}.",
            "",
            "Проверка фиксирует результат одного запуска на синтетических данных. Модель может разделять ошибки учебной системы. Выводы не распространяются на весь уровень A1.",
            "",
            "Повтор из корня репозитория с локальным файлом переменных и путём к набору.",
            "",
            "```sh",
            "python services/courses/tests/blind_review.py --env .env --fixture \"$(find KnowledgeBase/SDD -path '*persea-courses-core/inputs/a1-v1.json' -print -quit)\"",
            "```",
            "",
        ]
    )
    return "\n".join(lines), bool(failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", required=True, type=Path)
    parser.add_argument("--fixture", required=True, type=Path)
    args = parser.parse_args()
    data = args.fixture.read_bytes()
    if hashlib.sha256(data).hexdigest() != FIXTURE_HASH:
        raise ValueError("Review restricted to pinned synthetic A1 fixture")
    fixture = json.loads(data)
    model, rows = review(blinded(fixture), args.env)
    text, failed = report(fixture, model, rows)
    print(text, end="")
    raise SystemExit(int(failed))
