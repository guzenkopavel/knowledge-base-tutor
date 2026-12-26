"""SRC-36 и SRC-38. Проверка изменений и повторений учебного пути DeepTutor 37d9d984 на временной SQLite.

Вызовы инструментов заданы вручную. Нет модели, сети, реальных зачислений и публикации Courses.
Команда воспроизведения в persea-learning-core/tasks.md.
"""

import asyncio
import json
import os
import time
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

# Модули задают цель и одну исходную точку для проверки пересмотра.
EXAMPLES = {
    "A17": [
        ("Владелец", "Определить владельца документа"),
        ("Видимость", "Ограничить показ сведений на общем планшете"),
        ("Защита", "Обосновать правило для другого отчёта"),
    ],
    "G6": [
        ("Шкала", "Определить положение тележки по отметкам"),
        ("Путь", "Различить путь и положение при возврате"),
        ("Остановка", "Указать начало и конец остановки"),
    ],
    "G9": [
        ("Координата", "Прочитать график координаты от времени"),
        ("Проекция", "Объяснить знак проекции скорости"),
        ("Путь", "Сопоставить координату с пройденным путём"),
    ],
}


async def exercise(case, store):
    from deeptutor.capabilities.mastery.tools import MasteryBuildTool, MasteryReviseTool

    common = {"_mastery_path_id": case, "_mastery_session_mode": "outline"}
    result = await MasteryBuildTool().execute(
        **common,
        _session_id="author",
        path_name=case,
        modules=[
            {
                "name": name,
                "objective": goal,
                "knowledge_points": [{"name": goal, "type": "procedure"}],
            }
            for name, goal in EXAMPLES[case]
        ],
    )
    assert result.success, result.content
    initial = store.load(case)
    ids = [module.id for module in initial.modules]
    original_goals = {m.id: m.objective for m in initial.modules}

    async def revise(action, request, session="author", error=None, **edits):
        response = await MasteryReviseTool().execute(
            **common,
            _session_id=session,
            _revision_request_id=request,
            action=action,
            **edits,
        )
        if error is not None:
            assert not response.success and error in response.content, response.content
            return None
        assert response.success, response.content
        return json.loads(response.content)

    def add(index, name):
        return {"module_id": ids[index], "add": [{"name": name, "type": "procedure"}]}

    if case == "A17":
        change = {
            "modules": [
                add(1, "Сформулировать правило до сравнения макетов"),
                add(2, "Проверить применимость своего правила в другой ситуации"),
            ]
        }
    elif case == "G6":
        change = {"module_order": [ids[0], ids[2], ids[1]]}
    else:
        change = {
            "modules": [
                add(1, "Сопоставить направление движения и наклон на участке возврата")
            ]
        }

    await revise("preview", "unchanged", module_order=ids, error="changes nothing")
    competing = await revise("preview", "alternative", module_order=ids[::-1])
    preview = await revise("preview", "draft", **change)
    assert preview["status"] == "preview_only_not_saved" and preview["changes"]
    assert preview["base_revision"] == initial.version and store.load(case) == initial
    # Drafts share a revision. A revision filter alone loses both receipts.
    drafts = {preview["preview_id"], competing["preview_id"]}
    assert len(drafts) == 2
    assert drafts == {
        e.id
        for e in store.list_events(case)
        if e.event_type == "path.modules_previewed" and e.revision == initial.version
    }
    assert drafts.isdisjoint(
        e.id for e in store.list_events(case, after_revision=initial.version)
    )
    assert preview["module_order_changed"] == (case == "G6")
    assert preview["proposed_module_order"] == change.get("module_order", ids)
    selection = {"preview_id": preview["preview_id"]}
    await revise("commit", "draft", error="later model round", **selection)
    await revise(
        "commit", "review", session="another", error="unavailable", **selection
    )
    with patch("deeptutor.learning.storage.time.time", return_value=time.time() + 3601):
        await revise(
            "commit", "review", error="expired", preview_id=competing["preview_id"]
        )
    assert store.load(case) == initial

    applied = await revise("commit", "review", **selection)
    after = store.load(case)
    assert after.version == initial.version + 1 and not applied["replayed"]
    assert {m.id: m.objective for m in after.modules} == original_goals
    assert [m.id for m in after.modules] == change.get("module_order", ids)
    assert [len(m.knowledge_points) for m in after.modules] == {
        "A17": [1, 2, 2],
        "G6": [1, 1, 1],
        "G9": [1, 2, 1],
    }[case]
    replay = await revise("commit", "retry", **selection)
    assert replay["replayed"] and replay["applied_revision"] == after.version
    await revise(
        "commit",
        "stale",
        error="changed concurrently",
        preview_id=competing["preview_id"],
    )
    assert store.load(case) == after
    events = store.list_events(case)
    assert sum(e.event_type == "path.modules_revision_committed" for e in events) == 1
    print(
        case,
        initial.version,
        "→",
        after.version,
        "|",
        "modules reordered"
        if case == "G6"
        else f"{len(change['modules'])} modules extended",
        "| two drafts at base revision, none in delta | apply, replay and refusals OK",
    )


async def exercise_schedule(store):
    """One read projection can change without another persisted revision."""
    from deeptutor.api.routers import mastery_path
    from deeptutor.learning.models import (
        KnowledgePoint,
        KnowledgeType,
        LearningModule,
        LearningProgress,
        RepetitionState,
    )

    due = 1_800_000_000
    goal = KnowledgePoint(
        id="distance", name="Путь", type=KnowledgeType.MEMORY, module_id="g6"
    )
    module = LearningModule(id="g6", name="Ф6", order=0, knowledge_points=[goal])
    progress = LearningProgress(
        book_id="review_g6", modules=[module], current_module_id="g6"
    )
    progress.knowledge_types[goal.id] = goal.type
    progress.mastery_levels[goal.id] = 0.95
    progress.repetition_states[goal.id] = RepetitionState(next_review_at=due)
    store.save(progress)

    async def read_at(moment):
        with (
            patch.object(mastery_path, "LearningStore", return_value=store),
            patch.object(mastery_path, "time") as clock,
        ):
            clock.time.return_value = moment
            return await mastery_path.get_topic(progress.book_id)

    before, after = await read_at(due - 1), await read_at(due + 1)
    assert before["path_revision"] == after["path_revision"]
    assert before["next"]["action"] == "complete"
    assert after["next"]["action"] == "review"
    first, current = before["reviews"][0], after["reviews"][0]
    assert first["due_at"] == current["due_at"] == due
    assert not first["due"] and current["due"]
    # Simulate changed scheduling data only. No assertion about real learning.
    changed = store.load(progress.book_id)
    changed.repetition_states[goal.id].next_review_at = due + 86400
    store.save(changed)
    later = await read_at(due + 1)
    assert later["path_revision"] > after["path_revision"]
    updated = later["reviews"][0]
    assert first["id"] == current["id"] == updated["id"]
    assert updated["due_at"] == due + 86400 and not updated["due"]
    print("G6 | complete → review at same revision | same review id at new due date OK")


async def main(root):
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    store = LearningStore(root / "learning")
    with patch(
        "deeptutor.capabilities.mastery.tools._new_service",
        return_value=LearningService(store),
    ):
        for case in EXAMPLES:
            await exercise(case, store)
    await exercise_schedule(store)


if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        patch.dict(os.environ, {"DEEPTUTOR_HOME": tmp, "HOME": tmp}),
        chdir(tmp),
    ):
        asyncio.run(main(Path(tmp)))
