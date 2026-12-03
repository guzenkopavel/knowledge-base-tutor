import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CONFIGS = {
    "codex": ".codex/hooks.json",
    "claude": ".claude/settings.json",
    "grok": ".grok/hooks/ledger.json",
    "antigravity": ".agents/hooks.json",
}


class LedgerClientTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ledger clients ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        shutil.copytree(ROOT / "workflow/ledger", self.root / "workflow/ledger")
        self.cwd = self.root / "component"
        self.cwd.mkdir()
        self.state = self.root / ".git/execution-ledger/state.json"
        self.env = dict(os.environ, GROK_WORKSPACE_ROOT=str(self.root), TUTOR_EXECUTION_LEDGER="1",
                        SDD_EXECUTION_LEDGER="1")

    def invoke(self, host, event, payload):
        config = json.loads((ROOT / CONFIGS[host]).read_text(encoding="utf-8"))
        hooks = config["execution-ledger"] if host == "antigravity" else config["hooks"]
        command = hooks[event][0]["hooks"][0]["command"]
        result = subprocess.run(
            command, shell=True, cwd=self.cwd, env=self.env, input=json.dumps(payload),
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def grok(self, tool, args, event="PostToolUse", **extra):
        return self.invoke("grok", event, {
            "hookEventName": "post_tool_use_failure" if event == "PostToolUseFailure" else "post_tool_use",
            "sessionId": "same-session", "workspaceRoot": str(self.root), "cwd": str(self.cwd),
            "toolName": tool, "toolInput": args, **extra,
        })

    def antigravity(self, tool, args, **extra):
        return self.invoke("antigravity", "PostToolUse", {
            "hookEventName": "PostToolUse", "conversationId": "same-session",
            "cwd": str(self.cwd), "toolCall": {"name": tool, "args": args}, **extra,
        })

    def test_native_configs_share_storage_and_isolate_four_clients(self):
        base = {"session_id": "same-session", "cwd": str(self.cwd)}
        self.invoke("codex", "PostToolUse", dict(base, hook_event_name="PostToolUse", tool_name="Bash",
                    tool_input={"command": "git status"}, tool_response={"exit_code": 0}))
        self.invoke("claude", "PostToolBatch", dict(base, hook_event_name="PostToolBatch", tool_calls=[
            {"tool_name": "Glob", "tool_input": {"pattern": "*.md"}}
        ]))
        self.grok("run_terminal_command", {"command": "git status"})
        self.assertEqual(json.loads(self.antigravity("read_file", {"Path": "file.md"})), {})
        owners = json.loads(self.state.read_text())["owners"]
        self.assertEqual(sorted(s["interactionCount"] for s in owners.values()), [1, 1, 1, 1])
        self.assertTrue(all(not s["observations"] for s in owners.values()))

    def test_failed_or_truncated_events_invalidate_without_storing_payload(self):
        marker = "sample-private-content"
        self.grok("run_terminal_command", {"command": "cat " + marker}, toolInputTruncated=True)
        self.grok("search_replace", {"new_string": marker}, event="PostToolUseFailure")
        self.antigravity("edit_file", {"Path": "file.md", "Replacement": marker}, error=marker)
        saved = self.state.read_text()
        self.assertNotIn(marker, saved)
        self.assertEqual(json.loads(saved)["shared"]["repositoryEpoch"], 3)

    def test_missing_session_and_disabled_capture_leave_no_state(self):
        self.antigravity("read_file", {"Path": "file.md"}, conversationId="")
        self.grok("read_file", {}, sessionId="")
        self.assertFalse(self.state.exists())
        self.env["SDD_EXECUTION_LEDGER"] = "0"
        self.grok("read_file", {})
        self.antigravity("read_file", {"Path": "file.md"})
        self.assertFalse(self.state.exists())

    def test_status_counts_only_the_requested_owner_without_writing(self):
        command = [sys.executable, "-B", str(self.root / "workflow/ledger/ledger_hook.py"),
                   "status", "--host", "grok", "--session", "same-session"]
        first = subprocess.run(command, cwd=self.cwd, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertFalse(self.state.exists())
        self.grok("read_file", {})
        self.antigravity("read_file", {"Path": "file.md"})
        saved = self.state.read_bytes()
        result = subprocess.run(command, cwd=self.cwd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Interactions: 1", result.stdout)
        self.assertEqual(self.state.read_bytes(), saved)
