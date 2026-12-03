#!/usr/bin/env python3
"""Учёт завершённых вызовов Grok Build TUI и Antigravity по метаданным события."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from ledger_core import Category, Effect, Interaction
from ledger_runtime import ExecutionOwner, StateStore, git_directory, ledger_is_disabled
from ledger_runtime import process_interactions, repository_root_from
from ledger_shell import classify_shell


def interaction(name: str, args: object, cwd: Path, root: Path, uncertain: bool) -> Interaction:
    fingerprint = json.dumps([str(cwd), name, args], sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(fingerprint.encode()).hexdigest()[:24]
    category, effect = Category.UNKNOWN, Effect.UNKNOWN
    paths = ()
    if not uncertain and isinstance(args, dict):
        if name in {"run_command", "run_terminal_command", "run_terminal_cmd", "Bash"}:
            command = args.get("CommandLine") if name == "run_command" else args.get("command")
            if isinstance(command, str):
                category, effect = classify_shell(command)
        elif name in {"read_file", "Read"}:
            category, effect = Category.INSPECTION, Effect.READ_ONLY
        elif name in {"grep", "list_dir", "web_search", "search_web"}:
            category, effect = Category.SEARCH, Effect.READ_ONLY
        elif name in {"write_file", "edit_file"} and isinstance(args.get("Path"), str) and args["Path"]:
            path = (cwd / args["Path"]).resolve()
            if path.is_relative_to(root):
                category, effect = Category.MODIFICATION, Effect.REPOSITORY_WRITE
                paths = (path.relative_to(root).as_posix(),)
    # Neither a requested range nor a successful call proves what the model saw.
    return Interaction(digest, category, effect, modified_paths=paths)


def record(host: str, event: object, root: Path) -> None:
    if not isinstance(event, dict) or not isinstance(event.get("cwd"), str):
        return
    cwd = Path(event["cwd"])
    if not cwd.is_absolute() or repository_root_from(cwd) != root:
        return
    event_name = event.get("hookEventName")
    if host == "antigravity":
        call = event.get("toolCall")
        if event_name != "PostToolUse" or not isinstance(call, dict):
            return
        session = event.get("conversationId")
        name, args = call.get("name"), call.get("args")
        uncertain = bool(event.get("error"))
    elif host == "grok":
        if event_name not in {"post_tool_use", "PostToolUse", "post_tool_use_failure", "PostToolUseFailure"}:
            return
        session = event.get("sessionId")
        name, args = event.get("toolName"), event.get("toolInput")
        uncertain = event_name in {"post_tool_use_failure", "PostToolUseFailure"} or bool(event.get("toolInputTruncated"))
    else:
        return
    if not isinstance(session, str) or not session or not isinstance(name, str) or not name:
        return
    git_dir = git_directory(root)
    if git_dir is None or ledger_is_disabled(git_dir):
        return
    store = StateStore(git_dir / "execution-ledger")
    process_interactions(ExecutionOwner(host, session), [interaction(name, args, cwd, root, uncertain)], store)


if __name__ == "__main__":
    try:
        record(sys.argv[1], json.load(sys.stdin), Path(__file__).resolve().parents[2])
    except Exception:
        # A passive hook must also return its normal response for malformed input.
        pass
    print("{}")
