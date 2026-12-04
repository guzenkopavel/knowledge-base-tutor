import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


WORKFLOW = Path(__file__).resolve().parents[1]
SDD = Path("KnowledgeBase/SDD")
CHANGES = SDD / "changes"
PROVIDER = SDD / "specs/answers/response/spec.md"
CLIENT = SDD / "specs/client/answer-view/spec.md"
ARTICLE = Path("KnowledgeBase/product/answer-sources.md")
ARCHIVE = CHANGES / "archive/2026-12-03-answer-source"
PROVIDER_TEXT = "Когда источник известен, сервис передаёт ссылку в необязательном поле `sourceUrl`. Если ссылки нет, ответ сохраняет прежний формат."
CLIENT_TEXT = "Приложение даёт открыть ссылку, когда она получена. Ответ без ссылки отображается как прежде."


class ChangeScopeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.checker = self.root / "workflow/check_sdd.py"
        self.checker.parent.mkdir()
        shutil.copy(WORKFLOW / "check_sdd.py", self.checker)
        self.change = self.root / CHANGES / "answer-source"
        shutil.copytree(WORKFLOW / "evals/examples/answer-source", self.change)
        self.plan = self.change / "tasks.md"
        self.spec = self.change / "spec.md"

    def check(self, *options, path=None, error=None):
        result = subprocess.run(
            [sys.executable, "-B", str(self.checker), *options, str(path or self.change)],
            capture_output=True, text=True,
        )
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        return result

    def replace(self, path, old, new):
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new))

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def ready(self):
        # The final review is complete. The last task has started but is still open.
        text = self.plan.read_text().replace("Status: draft", "Status: active")
        work, archive = text.split("### T-ARCHIVE")
        work = work.replace("Status: pending", "Status: done").replace("Verdict: pending", "Verdict: ready")
        for field in ("Changed", "Contract", "Boundaries", "Leading risk", "Evidence", "verify_now"):
            work = work.replace(f"- {field}: pending", f"- {field}: проверено на согласованных примерах")
        work = work.replace("Knowledge result: pending", f"Knowledge result: `{ARTICLE}` и `KnowledgeBase/index.md` — описано поле `sourceUrl`")
        archive = archive.replace("Status: pending", "Status: active").replace("Archive path: none", f"Archive path: {ARCHIVE}")
        self.plan.write_text(work + "### T-ARCHIVE" + archive)
        self.write(ARTICLE, "# Источники ответа\n")
        self.write("KnowledgeBase/index.md", "[Продукт](product/index.md)\n")
        self.write("KnowledgeBase/product/index.md", "[Источники](answer-sources.md)\n")
        self.write(PROVIDER, "### REQ-1: Источник в ответе\n\n" + PROVIDER_TEXT + "\n")
        self.write(CLIENT, "### REQ-1: Открытие источника\n\n" + CLIENT_TEXT + "\n")

    def test_one_kb_many_owners_and_qualified_ids(self):
        self.check()
        self.replace(self.plan, f"Covers: {CLIENT}#REQ-1", "Covers: REQ-1")
        self.check(error="уточните Covers")
        self.replace(self.plan, "Covers: REQ-1", f"Covers: wrong/{CLIENT}#REQ-1")
        self.check(error="уточните Covers")

    def test_duplicate_within_same_owner_is_rejected(self):
        self.replace(self.spec, str(CLIENT), str(PROVIDER))
        self.check(error="повтор требования одной области")

    def test_local_kb_cannot_own_change_or_target(self):
        local = self.root / "services/example" / CHANGES / "local"
        shutil.copytree(self.change, local)
        self.check(path=local, error="KnowledgeBase/SDD/changes")
        for path in (CLIENT, PROVIDER):
            with self.subTest(path=path):
                original = self.spec.read_text()
                self.replace(self.spec, str(path), f"apps/client/{path}")
                self.check(error="KnowledgeBase/SDD/specs")
                self.spec.write_text(original)

    def test_none_contract_cannot_carry_requirements(self):
        self.replace(self.spec, "Contract impact: changed", "Contract impact: none")
        self.replace(self.spec, f"Canonical spec: {PROVIDER}", "Canonical spec: none")
        self.check(error="несовместим")

    def test_generic_types_and_explicit_placeholders(self):
        self.replace(self.plan, "сервис передаёт известную ссылку", "метод возвращает Promise<Reply>")
        self.check()
        self.replace(self.plan, "Promise<Reply>", "{{TODO}}")
        self.check(error="Done when")

    def test_only_active_tracked_and_new_central_plans_count(self):
        self.replace(self.plan, "Status: draft", "Status: active")
        self.write(".gitignore", "tmp/\nnode_modules/\n**/ignored-plan/\n")
        for prefix in ("tmp/backup", "node_modules/dependency", ".claude/worktrees/other"):
            shutil.copytree(self.change, self.root / prefix / CHANGES / "copy")
        self.write(".claude/worktrees/other/.git", "gitdir: /example/.git/worktrees/other\n")
        ignored = self.root / CHANGES / "ignored-plan"
        shutil.copytree(self.change, ignored)
        self.check()
        subprocess.run(["git", "add", "-f", "--", str(ignored / "tasks.md")], cwd=self.root, check=True)
        self.check(error="несколько активных")
        self.replace(ignored / "tasks.md", "Status: active", "Status: paused")
        shutil.copytree(self.change, self.root / CHANGES / "untracked-plan")
        self.check(error="несколько активных")

    def test_knowledge_decision_is_part_of_plan_even_without_contract_delta(self):
        self.spec.write_text(self.spec.read_text().replace(f"Canonical spec: {PROVIDER}", "Canonical spec: none")
                             .replace("Contract impact: changed", "Contract impact: none")
                             .split("## Contract delta")[0] + "## Приёмка\n\nВнутренняя проверка.\n")
        update = next(line for line in self.plan.read_text().splitlines() if line.startswith("Knowledge update:"))
        self.replace(self.plan, update, "Knowledge update: none — изменена только реализация")
        self.check()
        self.replace(self.plan, "none — изменена только реализация", "none")
        self.check(error="Knowledge update")
        self.replace(self.plan, "Knowledge update: none\n", f"Knowledge update: `{PROVIDER}` — перенесена дельта\n")
        self.check(error="долговременные знания")

    def test_finish_requires_last_task_review_evidence_and_indexed_knowledge(self):
        self.ready()
        ready = self.plan.read_text()
        cases = [
            ("### T-ARCHIVE:", "### T-OTHER:", "последние задачи"),
            ("Verdict: ready", "Verdict: pending", "Verdict: ready"),
            ("- Depends on: T-FINAL", "- Depends on: T-001", "следует за T-FINAL"),
            ("- Evidence: проверено на согласованных примерах", "- Evidence: pending", "Evidence"),
            (f"Knowledge result: `{ARTICLE}` и `KnowledgeBase/index.md` — описано поле `sourceUrl`",
             "Knowledge result: none — пропущено", "Knowledge update"),
        ]
        for old, new, error in cases:
            with self.subTest(old=old):
                self.plan.write_text(ready.replace(old, new))
                self.check("--finish", error=error)
                self.assertTrue(self.change.is_dir())
        self.plan.write_text(ready)
        self.write("KnowledgeBase/product/index.md", "# Продукт\n")
        self.check("--finish", error="путь от KnowledgeBase/index.md")
        self.assertFalse((self.root / ARCHIVE).exists())

    def test_finish_preserves_both_owner_blocks_and_is_idempotent(self):
        self.ready()
        self.write(CLIENT, "### REQ-1: Открытие источника\n\n" + PROVIDER_TEXT)
        self.check("--finish", error="целевой блок отличается")
        self.write(CLIENT, "### REQ-1: Открытие источника\n\n" + CLIENT_TEXT + "\n")
        self.check("--archive-check")
        self.assertTrue(self.change.is_dir())
        self.check("--finish")
        self.assertFalse(self.change.exists())
        final = self.root / ARCHIVE / "tasks.md"
        self.assertIn("\nStatus: complete\n", final.read_text())
        self.assertIn("- Status: done", final.read_text().split("### T-ARCHIVE")[1])
        previous = final.read_bytes()
        self.write(CLIENT, "Следующая версия контракта\n")
        self.check("--finish", path=final.parent)
        self.assertEqual(final.read_bytes(), previous)

    def test_retry_after_move_and_destination_collision(self):
        self.ready()
        destination = self.root / ARCHIVE
        destination.mkdir(parents=True)
        self.check("--finish", error="Archive path занят")
        self.assertTrue(self.change.exists())
        destination.rmdir()
        self.change.rename(destination)
        self.check("--finish", path=destination)
        self.assertIn("\nStatus: complete\n", (destination / "tasks.md").read_text())

    def test_contract_anchors_survive_path_rebasing(self):
        self.ready()
        self.write("KnowledgeBase/events.md", "# События\n\n## Started\n\n## Finished\n")
        self.replace(self.spec, PROVIDER_TEXT, PROVIDER_TEXT + " [Событие](../../../../events.md#started)")
        good = " [Событие](../../../../events.md#started)"
        self.replace(self.root / PROVIDER, PROVIDER_TEXT, PROVIDER_TEXT + good.replace("#started", "#finished"))
        self.check("--archive-check", error="целевой блок отличается")
        self.replace(self.root / PROVIDER, "#finished", "#started")
        self.check("--finish")
