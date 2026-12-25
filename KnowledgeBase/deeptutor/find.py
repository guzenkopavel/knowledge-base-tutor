"""Поиск по локальному справочнику DeepTutor без сети и внешних библиотек."""

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def clean(line):
    return (
        re.sub(r"\]\([^)]+\)", "]", line)
        .translate(str.maketrans("", "", "[]`*"))
        .strip(" |#")
    )


def fold(text):
    return text.casefold().replace("ё", "е")


def search(query, scope):
    phrases = [fold(word) for word in query]
    for path in sorted(ROOT.rglob("*.md")):
        name = path.relative_to(ROOT).as_posix()
        if scope and not name.startswith(scope):
            continue
        heading = ""
        best = {}
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if raw.startswith("#"):
                heading = clean(raw)
            if (
                not heading
                or not raw
                or raw.startswith(
                    (
                        "[Все возможности",
                        "[Справочник DeepTutor]",
                        "python3 KnowledgeBase/",
                    )
                )
            ):
                continue
            line = clean(raw)
            text = fold(line)
            context = text + " " + fold(heading)
            if not all(q in context for q in phrases):
                continue
            count = sum(q in text for q in phrases)
            if not count:
                continue
            key = line if raw.startswith("|") else heading
            first = text.split(" |")[0]
            score = 10 * count + 6 * (" ".join(phrases) in text)
            score += 20 * (first == " ".join(phrases)) + 9 * raw.startswith("#")
            score += 4 * (not name.startswith("catalog/")) + 5 * (phrases[0] in first)
            if key not in best or score > best[key][0]:
                pos = max(0, min(text.index(q) for q in phrases if q in text) - 45)
                excerpt = ("…" if pos else "") + line[pos : pos + 190]
                best[key] = (score, name, number, excerpt)
        yield from best.values()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="+", help="Слова, часть слова, ID или путь")
    parser.add_argument(
        "-n", "--limit", type=int, default=12, help="Сколько совпадений вывести"
    )
    parser.add_argument(
        "--scope", default="", help="Начало пути, например catalog/http"
    )
    args = parser.parse_args()
    rows = sorted(search(args.query, args.scope), key=lambda x: (-x[0], x[1], x[2]))
    for _, name, number, line in rows[: max(1, args.limit)]:
        print(f"{name}:{number}  {line}")
    if not rows:
        print("Совпадений нет. Попробуйте часть слова или английский ID.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
