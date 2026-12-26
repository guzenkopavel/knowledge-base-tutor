"""Offline checks for observation-only frozen baseline instrumentation."""
import ast
import importlib.util
import os
import shutil
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest


def module():
    spec = importlib.util.spec_from_file_location(
        "latency_baseline", Path(__file__).with_name("latency_baseline.py")
    )
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_semantic_observation_only_emits_allowed_states():
    m = module()
    events = []
    timing = SimpleNamespace(emit=events.append)
    code = compile(textwrap.dedent(m.SEMANTIC).strip(), "<semantic observation>", "exec")
    for state in ("ready", "empty", "unavailable", "disabled", "private text", None):
        exec(code, {"packet": {"coverage": {"semantic": state}}, "course_timing": timing})
    assert events == ["semantic_ready", "semantic_empty", "semantic_unavailable", "semantic_disabled"]


def test_trace_alias_and_worker_do_not_expose_key(monkeypatch, capsys):
    from concurrent.futures import ThreadPoolExecutor
    from services.common import course_timing as timing

    monkeypatch.setenv("COURSES_TIMINGS", "1")
    monkeypatch.setenv("COURSE_PILOT_TRACE_SALT", "s" * 32)
    key = "synthetic-private-operation"
    alias = timing.alias(key)
    assert len(alias) == 32 and alias != key
    with timing.trace("courses", alias):
        with ThreadPoolExecutor(1) as pool:
            pool.submit(timing.wrap(lambda: timing.emit("synthetic_stage"))).result()
    output = capsys.readouterr().out
    assert alias in output and "synthetic_stage" in output and key not in output
    assert timing.code() is None


class RemoveSpans(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        if node.module == "services.common.course_timing":
            return None
        return self.generic_visit(node)

    def visit_With(self, node):
        self.generic_visit(node)
        node.items = [item for item in node.items if not (
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Name)
            and item.context_expr.func.id == "span"
        )]
        return node if node.items else node.body


@pytest.mark.parametrize("parity", [False, True])
def test_frozen_copy_reproduces_and_memory_ast_is_unchanged(tmp_path, monkeypatch, parity):
    control = os.getenv("COURSE_BASELINE_TEST_CONTROL")
    observed = os.getenv("COURSE_BASELINE_TEST_PARITY" if parity else "COURSE_BASELINE_TEST_NEXT")
    if not control or not observed:
        pytest.skip("requires private frozen control and instrumented copy")
    control, observed = Path(control), Path(observed)
    files = (
        "services/voice-api/src/course-call.ts",
        "services/voice-api/src/course-live.ts",
        "services/voice-api/src/providers/course-speech.ts",
        "services/voice-api/src/providers/course-pcm.ts",
        "services/courses/interaction/messages.py",
        "services/courses/http/app.py",
        "services/courses/companion_client.py",
        "services/memory/http.py",
        "services/memory/course_context.py",
    )
    for name in files:
        dest = tmp_path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(control / name, dest)
    (tmp_path / "services/common").mkdir(parents=True)
    m = module()
    monkeypatch.setattr(m, "BASE", tmp_path)
    monkeypatch.setattr(m, "PARITY", parity)
    m.instrument()
    for name in (*files, "services/common/course_timing.py", "services/voice-api/src/course-timing.ts"):
        assert (tmp_path / name).read_bytes() == (observed / name).read_bytes(), name
    name = "services/memory/course_context.py"
    original = ast.parse((control / name).read_text())
    instrumented = RemoveSpans().visit(ast.parse((observed / name).read_text()))
    assert ast.dump(original) == ast.dump(instrumented)


class RemoveObservations(RemoveSpans):
    def visit_Expr(self, node):
        call = node.value
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name) and call.func.value.id == "course_timing"
                and call.func.attr == "emit"):
            return None
        return self.generic_visit(node)

    def visit_Assign(self, node):
        if any(isinstance(target, ast.Name) and target.id == "access" for target in node.targets):
            return None
        return self.generic_visit(node)

    def visit_For(self, node):
        self.generic_visit(node)
        return node if node.body else None

    def visit_If(self, node):
        self.generic_visit(node)
        return node if node.body else None


def test_parity_does_not_change_control_python_behavior():
    root = os.getenv("COURSE_BASELINE_TEST_PARITY")
    previous = os.getenv("COURSE_BASELINE_TEST_NEXT")
    if not root or not previous:
        pytest.skip("requires private observation copies")
    path = "services/courses/interaction/messages.py"
    def normalized(base):
        return ast.dump(RemoveObservations().visit(ast.parse((Path(base) / path).read_text())))
    assert normalized(root) == normalized(previous)
