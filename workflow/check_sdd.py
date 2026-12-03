#!/usr/bin/env python3
"""Проверка SDD change и завершение последнего шага плана."""

from __future__ import annotations

import argparse
from datetime import date
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "KnowledgeBase"
SPECS = KB / "SDD/specs"
CHANGES = KB / "SDD/changes"
ARCHIVE = CHANGES / "archive"
TASK = re.compile(r"(?m)^###\s+(T-[A-Za-z0-9-]+)\s*[-:]\s*(.+)$")
REQ = re.compile(r"(?m)^#{3,4}\s+(REQ-[A-Za-z0-9-]+)\b[^\n]*$")
LINK = re.compile(r"!?\[[^\]]*\]\((<[^>]+>|[^\s)]+)(?:\s+[^)]*)?\)")
RequirementKey = tuple[Path, str]


def value(text: str, name: str) -> str | None:
    match = re.search(rf"(?m)^[ \t]*-?[ \t]*{re.escape(name)}:[ \t]*(.*?)[ \t]*$", text)
    return match.group(1).strip() if match else None


def unfilled(field: str | None) -> bool:
    return not field or field.casefold() == "pending" or "{{TODO}}" in field


def section(text: str, heading: str, level: int = 2) -> str | None:
    marker = "#" * level
    match = re.search(rf"(?m)^{marker}\s+{re.escape(heading)}\s*$", text)
    if not match:
        return None
    tail = text[match.end():]
    stop = re.search(rf"(?m)^#{{1,{level}}}\s+", tail)
    return tail[:stop.start()] if stop else tail


def path_in_repo(raw: str, errors: list[str], label: str) -> Path | None:
    if not raw or raw == "none" or "<" in raw or ">" in raw:
        errors.append(f"{label}: нужен конкретный путь от корня репозитория")
        return None
    if Path(raw).is_absolute():
        errors.append(f"{label}: нужен путь от корня репозитория, без начального /")
        return None
    path = (ROOT / raw).resolve()
    if not path.is_relative_to(ROOT):
        errors.append(f"{label}: путь выходит за корень репозитория")
        return None
    return path


def blocks(body: str) -> list[tuple[str, str]]:
    found = list(REQ.finditer(body))
    return [
        (match.group(1), body[match.start(): found[index + 1].start() if index + 1 < len(found) else len(body)].strip())
        for index, match in enumerate(found)
    ]


def spec_target(raw: str, errors: list[str], label: str) -> Path | None:
    path = path_in_repo(raw, errors, label)
    if path is None:
        return None
    if path.name != "spec.md" or not path.is_relative_to(SPECS) or path.parent == SPECS:
        errors.append(f"{label}: нужен путь в KnowledgeBase/SDD/specs/<область>/spec.md")
        return None
    return path


def canonical_block(block: str, source: Path) -> str:
    lines = [line for line in block.splitlines() if not re.match(r"^-?\s*Target spec:", line)]
    if lines:
        lines[0] = re.sub(r"^#{3,4}", "###", lines[0])
    text = "\n".join(lines).strip()
    text = re.sub(r"^(###\s+REQ-[^\n]+)\n+", r"\1\n\n", text)

    def normalize(match: re.Match[str]) -> str:
        raw = match.group(1).strip("<>")
        if raw.startswith(("https://", "http://", "mailto:", "data:", "#")):
            return match.group(0)
        filename, separator, fragment = raw.partition("#")
        resolved = (source.parent / unquote(filename)).resolve()
        start, end = match.start(1) - match.start(), match.end(1) - match.start()
        return match[0][:start] + str(resolved) + separator + fragment + match[0][end:]

    return LINK.sub(normalize, text)


def validate_links(file: Path, future: Path | None, change: Path, errors: list[str]) -> None:
    content = file.read_text(encoding="utf-8")
    base = future or file
    for match in LINK.finditer(content):
        raw = match.group(1).strip("<>")
        if raw.startswith(("https://", "http://", "mailto:", "data:", "#")):
            continue
        target = Path(unquote(raw.split("#", 1)[0]))
        candidate = (base.parent / target).resolve()
        if target.is_absolute() or not candidate.is_relative_to(ROOT):
            errors.append(f"{file.relative_to(ROOT)}: ссылка выходит за корень репозитория: {raw}")
            continue
        if candidate.exists():
            continue
        if future and candidate.is_relative_to(future.parent):
            staged = (change / candidate.relative_to(future.parent)).resolve()
            if staged.is_relative_to(ROOT) and staged.exists():
                continue
        errors.append(f"{file.relative_to(ROOT)}: ссылка не ведёт к файлу: {raw}")


def knowledge_paths(field: str | None, label: str, errors: list[str]) -> set[Path]:
    if unfilled(field):
        errors.append(f"{label}: нужны документы базы знаний или none с причиной")
        return set()
    parts = re.split(r"\s+[—–-]\s+", field, maxsplit=1)
    if len(parts) != 2 or not parts[1].strip():
        errors.append(f"{label}: добавьте описание правки или причину после тире")
        return set()
    if parts[0] == "none":
        return set()
    names = re.findall(r"\x60([^\x60]+)\x60", parts[0])
    if not names:
        errors.append(f"{label}: укажите пути Markdown в обратных кавычках либо none — причина")
    paths = set()
    for name in names:
        path = path_in_repo(name, errors, label)
        if path is None:
            continue
        if (path.suffix != ".md" or not path.is_relative_to(KB)
                or path.is_relative_to(KB / "SDD") or path.is_relative_to(KB / "discovery")):
            errors.append(f"{label}: {name} должен указывать на долговременные знания в KnowledgeBase/")
        else:
            paths.add(path)
    return paths


def check_knowledge_index(paths: set[Path], errors: list[str]) -> None:
    remaining = set(paths)
    queue = [KB / "index.md"]
    seen: set[Path] = set()
    while queue and remaining:
        article = queue.pop()
        if article in seen or not article.is_file():
            continue
        seen.add(article)
        remaining.discard(article)
        for link in LINK.finditer(article.read_text(encoding="utf-8")):
            raw = link[1].strip("<>").partition("#")[0]
            if not raw or "://" in raw:
                continue
            target = (article.parent / unquote(raw)).resolve()
            if (target.suffix == ".md" and target.is_relative_to(KB)
                    and not target.is_relative_to(KB / "SDD") and not target.is_relative_to(KB / "discovery")):
                queue.append(target)
    for path in sorted(remaining):
        errors.append(f"Knowledge result: проверьте наличие статьи и путь от KnowledgeBase/index.md к {path.relative_to(ROOT)}")


def validate_tasks(text: str, closing: bool, requirements: dict[RequirementKey, tuple[str, str]], errors: list[str]) -> None:
    status = value(text, "Status")
    if status not in {"draft", "active", "paused"} or (closing and status != "active"):
        errors.append("tasks.md: допустимы draft, active, paused. Для закрытия нужен active")
    planned = knowledge_paths(value(text, "Knowledge update"), "Knowledge update", errors)
    if value(text, "Spec") != "spec.md":
        errors.append("tasks.md: Spec должен указывать spec.md")
    if value(text, "Execution profile") not in {"adaptive", "guided"}:
        errors.append("tasks.md: неверный Execution profile")
    if value(text, "Execution scope") not in {"change", "task"}:
        errors.append("tasks.md: неверный Execution scope")
    if value(text, "Evidence profile") not in {"normal", "strict"}:
        errors.append("tasks.md: неверный Evidence profile")
    strategy = section(text, "Evidence strategy")
    for name in ("Primary verifier", "Early verification", "Escalation"):
        if not strategy or unfilled(value(strategy, name)):
            errors.append(f"tasks.md: заполните Evidence strategy / {name}")
    review = section(text, "Сверка плана")
    review_text = review.strip().casefold() if review else ""
    review_text = re.sub(r"^сверка плана:\s*", "", review_text)
    if not re.match(r"^готов(?:\s|$|[—–-])", review_text):
        errors.append("tasks.md: нужна завершённая смысловая сверка плана")
    entries = list(TASK.finditer(text))
    if not entries:
        errors.append("tasks.md: нет задач T-*")
        return
    ids = [entry.group(1) for entry in entries]
    if len(ids) != len(set(ids)):
        errors.append("tasks.md: повторяются идентификаторы задач")
    if ids[-2:] != ["T-FINAL", "T-ARCHIVE"]:
        errors.append("tasks.md: последние задачи по порядку — T-FINAL и T-ARCHIVE")
    owners: dict[str, set[str]] = {}
    for path, req in requirements:
        owners.setdefault(req, set()).add(path.relative_to(ROOT).as_posix())
    done: set[str] = set()
    for index, entry in enumerate(entries):
        body = text[entry.end(): entries[index + 1].start() if index + 1 < len(entries) else len(text)]
        body = body.split("\n## ", 1)[0]
        task = entry.group(1)
        state = value(body, "Status")
        if state not in {"pending", "active", "done", "blocked"}:
            errors.append(f"{task}: неверный Status")
        deps_field = value(body, "Depends on")
        deps = set(re.findall(r"\bT-[A-Za-z0-9-]+\b", deps_field or ""))
        if unfilled(deps_field) or deps.difference(ids[:index]):
            errors.append(f"{task}: проверьте Depends on и порядок зависимостей")
        if state in {"active", "done"} and not deps.issubset(done):
            errors.append(f"{task}: сначала завершите зависимости")
        if task == "T-ARCHIVE":
            if deps != {"T-FINAL"} or state == "done":
                errors.append("T-ARCHIVE: в открытом плане этот шаг следует за T-FINAL, завершает его --finish")
            if closing and state != "active":
                errors.append("T-ARCHIVE: для закрытия начните последний шаг плана")
            continue
        if task == "T-FINAL" and deps != set(ids[:index]):
            errors.append("T-FINAL: нужна зависимость от всех предшествующих задач")
        for name in ("Covers", "Knowledge", "Boundaries", "Done when", "Verification"):
            if unfilled(value(body, name)):
                errors.append(f"{task}: заполните {name}")
        covers = value(body, "Covers") or ""
        for match in re.finditer(r"\bREQ-[A-Za-z0-9-]+\b", covers):
            candidates = owners.get(match[0], set())
            if len(candidates) > 1 and not any(
                re.search(r"(?:^|[\s,\x60])" + re.escape(p + "#") + "$", covers[:match.start()]) for p in candidates
            ):
                errors.append(f"{task}: уточните Covers для {match[0]} путём спецификации перед #")
        completion = section(body, "Completion", 4)
        if not completion:
            errors.append(f"{task}: отсутствует Completion")
        if closing and state != "done":
            errors.append(f"{task}: для закрытия нужен Status: done")
        if state != "done":
            continue
        done.add(task)
        completion = completion or ""
        for name in ("Changed", "Contract", "Boundaries", "Leading risk", "Evidence"):
            if unfilled(value(completion, name)):
                errors.append(f"{task}: Completion / {name} не заполнен")
        if task != "T-FINAL":
            if unfilled(value(completion, "verify_now")):
                errors.append(f"{task}: Completion / verify_now не заполнен")
            continue
        if value(completion, "Verdict") != "ready":
            errors.append("T-FINAL: нужны выполненные критерии и Verdict: ready")
        actual = knowledge_paths(value(completion, "Knowledge result"), "Knowledge result", errors)
        if planned != actual:
            errors.append("T-FINAL: согласуйте Knowledge update и фактический Knowledge result")
        check_knowledge_index(actual, errors)


def collect_requirements(delta: str, default: Path | None, errors: list[str]) -> dict[RequirementKey, tuple[str, str]]:
    requirements = {}
    for op in ("ADDED", "MODIFIED", "REMOVED"):
        body = section(delta, op, 3)
        if body is None:
            errors.append(f"spec.md: отсутствует раздел {op}")
            continue
        entries = blocks(body)
        if not entries and body.strip() != "none":
            errors.append(f"spec.md: в {op} нужны блоки #### REQ-* или none")
        for req, block in entries:
            override = value(block, "Target spec")
            target = default if override is None else spec_target(override, errors, req)
            if target is None:
                continue
            key = target, req
            if key in requirements:
                errors.append(f"{target.relative_to(ROOT)}#{req}: повтор требования одной области")
            requirements[key] = op, block
    if not requirements:
        errors.append("spec.md: Contract impact: changed требует дельту требований")
    return requirements


def validate_merge(requirements: dict[RequirementKey, tuple[str, str]], archive_path: Path, errors: list[str]) -> None:
    for (target, req), (op, block) in requirements.items():
        label = f"{target.relative_to(ROOT)}#{req}"
        if not target.is_file():
            errors.append(f"{label}: целевая спецификация отсутствует после переноса")
            continue
        current = target.read_text(encoding="utf-8")
        matches = [m for m in REQ.finditer(current) if m.group(1) == req]
        if op == "REMOVED":
            if matches:
                errors.append(f"{label}: удалённое требование осталось в основной спецификации")
            continue
        if len(matches) != 1:
            errors.append(f"{label}: нужен один перенесённый блок")
            continue
        match = matches[0]
        following = re.search(r"(?m)^#{1,3}\s+", current[match.end():])
        end = match.end() + following.start() if following else len(current)
        actual = canonical_block(current[match.start():end].strip(), target)
        if actual != canonical_block(block, archive_path / "spec.md"):
            errors.append(f"{label}: целевой блок отличается от принятой дельты")


def validate_active_count(errors: list[str]) -> None:
    pattern = "KnowledgeBase/SDD/changes/*/tasks.md"
    if (ROOT / ".git").exists():
        result = subprocess.run(
            ["git", "ls-files", "-coz", "--exclude-standard", "--", ":(top,glob)" + pattern],
            cwd=ROOT, capture_output=True,
        )
        if result.returncode:
            errors.append("Не удалось получить список планов рабочего дерева Git")
            return
        plans = {ROOT / os.fsdecode(name) for name in result.stdout.split(b"\0") if name}
    else:
        plans = set(ROOT.glob(pattern))
    active = sorted(p.relative_to(ROOT) for p in plans if p.parent != ARCHIVE and p.is_file()
                    and value(p.read_text(encoding="utf-8"), "Status") == "active")
    if len(active) > 1:
        errors.append("В рабочем дереве несколько активных планов: " + ", ".join(map(str, active)))


def archive_destination(change: Path, tasks: str, errors: list[str]) -> Path | None:
    last = next((entry for entry in TASK.finditer(tasks) if entry[1] == "T-ARCHIVE"), None)
    body = tasks[last.end():].split("\n## ", 1)[0] if last else ""
    raw = value(body, "Archive path") or ""
    path = path_in_repo(raw, errors, "Archive path")
    if path is None:
        return None
    try:
        date.fromisoformat(path.name[:10])
    except ValueError:
        errors.append("Archive path: имя начинается с даты YYYY-MM-DD")
    if path.parent != ARCHIVE or path.name[10:11] != "-" or not path.name[11:]:
        errors.append("Archive path должен быть в KnowledgeBase/SDD/changes/archive/<дата>-<имя>/")
    if change.parent == ARCHIVE:
        if path != change:
            errors.append("Archive path не совпадает с текущим архивом")
    elif path.name[11:] != change.name or path.exists():
        errors.append("Archive path занят или не соответствует имени change")
    return path


def finish(change: Path, destination: Path, tasks: str) -> None:
    archive_task = next(entry for entry in TASK.finditer(tasks) if entry[1] == "T-ARCHIVE")
    header = re.sub(r"(?m)^([ \t]*-?[ \t]*Status:[ \t]*)active[ \t]*$", r"\g<1>complete", tasks[:archive_task.end()], count=1)
    tail = re.sub(r"(?m)^([ \t]*-?[ \t]*Status:[ \t]*)active[ \t]*$", r"\g<1>done", tasks[archive_task.end():], count=1)
    if header == tasks[:archive_task.end()] or tail == tasks[archive_task.end():]:
        raise ValueError("Проверьте строки Status плана и T-ARCHIVE по шаблону")
    if (change / "tasks.md").read_text(encoding="utf-8") != tasks:
        raise ValueError("tasks.md изменился во время завершения, перечитайте план")
    # A retry at the saved destination completes an interrupted status write.
    if change != destination:
        destination.parent.mkdir(exist_ok=True)
        if destination.exists():
            raise FileExistsError(destination)
        change.rename(destination)
    path = destination / "tasks.md"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(header + tail)
            handle.close()
            temporary.chmod(path.stat().st_mode & 0o777)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--archive-check", action="store_true", help="Проверить последний шаг без записи")
    mode.add_argument("--finish", action="store_true", help="Проверить и завершить T-ARCHIVE")
    parser.add_argument("change", type=Path, help="Каталог изменения")
    args = parser.parse_args()
    errors: list[str] = []
    change = (ROOT / args.change).resolve()
    in_archive = change.parent == ARCHIVE
    if not ((change.parent == CHANGES and change != ARCHIVE) or (args.finish and in_archive)):
        parser.error("change должен находиться в KnowledgeBase/SDD/changes/<имя>/")
    if not change.is_dir():
        parser.error("каталог change отсутствует. Для продолжения после перемещения используйте записанный Archive path")
    closing = args.archive_check or args.finish
    spec_file, tasks_file, design_file = (change / name for name in ("spec.md", "tasks.md", "design.md"))
    for file in (spec_file, tasks_file):
        if not file.is_file():
            errors.append(f"{file.relative_to(ROOT)}: отсутствует")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    spec = spec_file.read_text(encoding="utf-8")
    tasks = tasks_file.read_text(encoding="utf-8")
    if in_archive and value(tasks, "Status") == "complete":
        # Historical contracts can legitimately differ from the current ones.
        last = list(TASK.finditer(tasks))
        if (last and last[-1][1] == "T-ARCHIVE" and value(tasks[last[-1].end():], "Status") == "done"
                and value(tasks[last[-1].end():], "Archive path") == change.relative_to(ROOT).as_posix()):
            print(f"SDD complete — {change.relative_to(ROOT)}")
            return 0
        parser.error("состояние архивного плана не соответствует завершению")
    if value(spec, "Status") != "accepted":
        errors.append("spec.md: нужен Status: accepted")
    impact = value(spec, "Contract impact")
    if impact not in {"changed", "none"}:
        errors.append("spec.md: Contract impact должен быть changed или none")
    canonical = value(spec, "Canonical spec") or ""
    if impact == "changed" and canonical == "none":
        errors.append("spec.md: для Contract impact: changed нужен Canonical spec")
    if impact == "none" and canonical != "none":
        errors.append("spec.md: для Contract impact: none нужен Canonical spec: none")
    default_target = spec_target(canonical, errors, "Canonical spec") if canonical != "none" else None
    for heading in ("Исходные материалы", "Согласованные требования пользователя", "Согласованные изменения исходных материалов", "Намерение и границы", "Приёмка"):
        if not section(spec, heading):
            errors.append(f"spec.md: отсутствует раздел {heading}")
    user_requirements = section(spec, "Согласованные требования пользователя") or ""
    if not re.search(r"\bUSR-[A-Za-z0-9-]+\b", user_requirements):
        errors.append("spec.md: нужны согласованные USR-условия")
    delta = section(spec, "Contract delta")
    if impact == "none" and REQ.search(delta or ""):
        errors.append("spec.md: Contract impact: none несовместим с дельтой требований")
    requirements = collect_requirements(delta or "", default_target, errors) if impact == "changed" else {}
    design = value(tasks, "Design")
    if design_file.exists():
        if design != "design.md" or value(design_file.read_text(encoding="utf-8"), "Status") != "accepted":
            errors.append("design.md: файл должен быть accepted и указан в tasks.md")
    elif design != "none":
        errors.append("tasks.md: без design.md требуется Design: none")
    validate_tasks(tasks, closing, requirements, errors)
    validate_active_count(errors)
    destination = archive_destination(change, tasks, errors) if closing else None
    if destination:
        validate_merge(requirements, destination, errors)
    for file in (spec_file, tasks_file, design_file):
        if file.is_file():
            validate_links(file, destination / file.name if destination else None, change, errors)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    if args.finish:
        try:
            finish(change, destination, tasks)
        except (OSError, ValueError) as error:
            print(f"T-ARCHIVE: {error}. Проверьте открытый и записанный архивный путь.", file=sys.stderr)
            return 1
        print(f"SDD complete — {destination.relative_to(ROOT)}")
    else:
        print(f"SDD structure: ok — {change.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
