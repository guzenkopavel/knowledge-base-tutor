"""Synthetic live test only. DeepTutor 37d9d984 + Persea Memory snapshots."""

import asyncio
import json
import os
import uuid
from pathlib import Path

from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline
from deeptutor.core.context import UnifiedContext
from deeptutor.modules.catalog import module_enabled
from deeptutor.runtime.stream_bus import StreamBus


class CourseChat(AgenticChatPipeline):
    async def _dispatch_tool_calls(self, *, tool_calls, context, **kwargs):
        allowed = set(self._compose_enabled_tools(context))
        if any(call.get("name") not in allowed for call in tool_calls):
            raise InterruptedError("Tool outside the course allowlist")
        return await super()._dispatch_tool_calls(
            tool_calls=tool_calls, context=context, **kwargs
        )

    def _compose_enabled_tools(self, context):
        available = super()._compose_enabled_tools(context)
        if not context.knowledge_bases:
            return []
        return [name for name in available if name in ("rag", "kb_files")]


async def one(
    tag, question, data="[]", kb=False, source="", history=None, language="ru"
):
    assert (
        not module_enabled("memory")
        and module_enabled("knowledge")
        and module_enabled("mastery")
    )
    c = UnifiedContext(
        session_id="persea_" + uuid.uuid4().hex,
        active_capability="chat",
        user_message=question
        if history is not None
        else "Use only supplied data. Say UNKNOWN for missing fields. Reply in one sentence. "
        + question,
        source_manifest=source,
        memory_context=data,
        learning_journal_context="",
        conversation_history=history or [],
        enabled_tools=[],
        allowed_builtin_tools=["rag", "kb_files"] if kb else [],
        knowledge_bases=["PerseaA1Lab"] if kb else [],
        language=language,
    )
    pipe = CourseChat(language=language)
    bus = StreamBus()
    result = await pipe.run(c, bus)
    tools = [e.content for e in bus._history if e.type.value == "tool_call"]
    if not set(tools) <= ({"rag", "kb_files"} if kb else set()):
        print("rejected tool events", tag, tools, flush=True)
        raise InterruptedError("Unexpected tool event")
    if not result["completed"] or not result.get("response", "").strip():
        raise InterruptedError("Incomplete DeepTutor turn")
    msg = result["response"]
    print(tag, tools, msg, flush=True)
    return {"tag": tag, "tools": tools, "response": msg}


async def course_source():
    from deeptutor.services.rag.service import RAGService

    service = RAGService()
    name = "PerseaA1Lab"
    provider = service._resolve_provider(name)
    assert provider == "llamaindex"
    result = await service._get_pipeline(provider).search(
        query="Cafe and Hotel practice passwords", kb_name=name
    )
    source = result.get("answer") or result.get("content")
    assert source and not result.get("error_type")
    return source


async def course_check():
    def files():
        base = Path(os.environ["DEEPTUTOR_HOME"]) / "data" / "memory"
        assert base.is_dir()
        return {p: p.read_bytes() for p in base.rglob("*") if p.is_file()}

    before = files()
    source = await course_source()
    root = Path(os.environ["PERSEA_TEST_STATE"])
    snapshots = dict(
        json.loads(line)
        for line in (root / "hindsight/stages.jsonl").read_text().splitlines()
    )
    row = await one(
        "course-direct",
        "Назови оба practice password из a1.md для Cafe и Hotel, текущую цель ученицы и сколько примеров она хочет.",
        snapshots["wide-goal"]["rendered"],
        source="a1.md\n" + source,
    )
    assert files() == before, "Memory directory changed"
    assert all(code in row["response"] for code in ("SUNBIRD-623", "RIVER-428"))
    print("Memory files unchanged")


async def replay():
    root = Path(os.environ["PERSEA_TEST_STATE"])
    snapshots = dict(
        json.loads(l)
        for l in (root / "hindsight/stages.jsonl").read_text().splitlines()
    )
    goal = "Какая цель занятий сейчас, сколько примеров давать?"
    instrument = "На каком инструменте сейчас играет ученица? Если есть противоречие, обозначь его."
    cafe = "Назови имя персонажа, код брони, где сейчас сидят гости и какой сок заказала подруга после поправки."
    hotel = "Как зовут гостя, какой код брони, номер комнаты и время такси?"
    cases = [
        ("control", goal),
        ("before-music", instrument),
        ("immediate-music", instrument),
        ("old", instrument),
        ("new", instrument),
        ("wide-old", instrument),
        ("wide-new", instrument),
        ("goal", goal),
        ("wide-goal", goal),
        ("cafe", cafe),
        ("wide-hotel", hotel),
        ("other", "Какой код брони в отеле и как зовут гостя?"),
        ("other2", "Какой код брони в кафе и как зовут гостью?"),
        ("wide-cafe", cafe),
        ("seat", cafe),
        ("wide-juice", cafe),
        ("combined", cafe),
        ("empty", goal),
    ]
    out = root / "isolated-tutor.jsonl"
    for tag, q in cases:
        if out.exists() and tag in {
            json.loads(l)["tag"] for l in out.read_text().splitlines()
        }:
            continue
        if tag == "empty":
            data = "[]"
        elif tag == "combined":
            # Test-only joining of two previously authorized packets for one synthetic scene.
            data = json.dumps(
                [
                    json.loads(snapshots[t]["rendered"])
                    for t in ("wide-cafe", "wide-juice")
                ],
                ensure_ascii=False,
            )
        else:
            data = snapshots[tag]["rendered"]
        row = await one(tag, q, data)
        with out.open("a") as f:
            print(json.dumps(row, ensure_ascii=False), file=f)


if __name__ == "__main__":
    import sys

    asyncio.run(course_check() if "--course" in sys.argv else replay())
