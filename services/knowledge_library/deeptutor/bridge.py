"""Entry point copied to a fresh HOME. Run only in the restricted interpreter."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path


def _id(ref, local):
    return hashlib.sha256(
        json.dumps([ref, local], sort_keys=True).encode()
    ).hexdigest()[:32]


def _block(record):
    from deeptutor.book.context import _payload_for_type
    from deeptutor.book.models import Block

    block = Block.model_validate(record)
    if block.status.value != "ready" or not record.get("id"):
        raise ValueError("incomplete block")
    info = {
        "local": block.id,
        "locator": {"unit": "block", "blockId": block.id},
        "representation": "original",
    }
    kind = block.type.value
    if kind == "quiz":
        questions = block.payload.get("questions", [])
        # DeepTutor's general context serializer also emits corrections. Construct
        # a new input containing only prompts, never pass the original payload.
        safe = {
            "questions": [
                {"question": q["question"]}
                for q in questions
                if isinstance(q.get("question"), str)
            ]
        }
        info.update(
            format="quiz",
            observedAction="Ответить на вопрос",
            text=_payload_for_type(kind, safe),
        )
    elif kind in {"figure", "animation"}:
        safe = {
            k: v
            for k, v in block.payload.items()
            if k in {"description", "summary", "caption"} and isinstance(v, str)
        }
        info.update(
            format="animation" if kind == "animation" else "image",
            text=_payload_for_type(kind, safe),
            representation="description",
        )
    elif kind == "text":
        text = block.payload.get("text", block.payload.get("content"))
        if not isinstance(text, str):
            raise ValueError("invalid text")
        info.update(format="text", text=_payload_for_type(kind, {"text": text}))
    else:
        raise ValueError("unsupported block")
    return info


def _mark(record):
    from deeptutor.video_learning.marks import normalize_mark

    mark = normalize_mark(
        record["material"],
        {
            "kind": "key_point",
            "start_seconds": record["startMs"] / 1000,
            "end_seconds": record["endMs"] / 1000,
        },
    )
    start = round(mark["start_seconds"] * 1000)
    end = round(mark["end_seconds"] * 1000)
    if start >= end or (start, end) != (record["startMs"], record["endMs"]):
        raise ValueError("invalid mark")
    return {
        "format": "video",
        "representation": "transcript",
        "text": mark["quote"],
        "local": f"{start}-{end}",
        "locator": {"unit": "ms", "start": start, "end": end},
    }


def _passages(path, query):
    from deeptutor.book.models import SourceChunk
    from deeptutor.runtime.worker_tasks import extract_document_to_markdown

    output = Path("document.md")
    extract_document_to_markdown(
        str(path), str(output), max_bytes=8 * 1024**2, max_chars=500000
    )
    text = output.read_text()
    terms = set(re.findall(r"\w+", query.casefold()))
    ranked = []
    for match in re.finditer(r"[^\n]+(?:\n(?!\n)[^\n]+)*", text):
        content = match.group()
        matched = terms.intersection(re.findall(r"\w+", content.casefold()))
        if terms and not matched:
            continue
        local = f"{match.start()}-{match.end()}"
        chunk = SourceChunk(
            chunk_id=local,
            source="kb",
            kb_name="allowed",
            ref=path.name,
            text=content,
            query=query,
            score=len(matched) / max(len(terms), 1),
        )
        ranked.append(
            (
                chunk.score,
                {
                    "format": "text",
                    "representation": "original",
                    "text": chunk.text,
                    "local": chunk.chunk_id,
                    "locator": {
                        "unit": "char",
                        "start": match.start(),
                        "end": match.end(),
                    },
                },
            )
        )
    return [row for _, row in sorted(ranked, key=lambda pair: -pair[0])[:12]]


def main():
    sys.path.insert(0, sys.argv[1])
    from deeptutor.knowledge.manifest import build_manifest

    home = Path.cwd()
    if home != Path.home() or home != Path(os.environ["DEEPTUTOR_HOME"]):
        raise ValueError("environment mismatch")
    if any(k.endswith(("_DSN", "_KEY", "_TOKEN", "_PASSWORD")) for k in os.environ):
        raise ValueError("unexpected environment")
    plan = json.loads(Path("inputs.json").read_text())
    inventory = build_manifest(name="allowed", kb_dir=home, limit=len(plan))
    names = {f.name for f in inventory.documents}
    if inventory.total != len(plan) or names != {row["name"] for row in plan}:
        raise ValueError("inventory mismatch")
    results = []
    for row in plan:
        path = home / "raw" / row["name"]
        if row["kind"] == "document":
            parts = _passages(path, row["query"])
        elif row["kind"] == "book":
            parts = [_block(block) for block in json.loads(path.read_text())]
        elif row["kind"] == "mark":
            parts = [_mark(json.loads(path.read_text()))]
        else:
            raise ValueError("invalid input type")
        for part in parts:
            if not part["text"].strip():
                raise ValueError("empty output")
            local = part.pop("local")
            results.append(
                {**part, "ref": row["ref"], "fragmentId": _id(row["ref"], local)}
            )
    Path("results.json").write_text(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
