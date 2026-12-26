"""Explicit editor release of a reviewed synthetic lesson description.

Run with a JSON request and its independently approved payload checksum.
This command uses the editor credential and is never called by lesson runtime.
"""
import argparse
import json
import os
import re
from pathlib import Path

from scripts.learning_lab import library
from services.courses.learning import tool_catalog as catalog
from services.courses.learning import tool_release
from services.courses.learning.tool_sources import REVIEWED, reference


def issue(editor, request, approved_digest):
    source_ref = request["sourceLibraryRef"]
    source = reference(source_ref)
    composition = request["composition"]
    document = tool_release.payload(source, composition)
    text = tool_release.encode(document)
    catalog._check(tool_release.checksum(text) == approved_digest, "publication_denied")
    key = (source_ref["collectionId"], source_ref["objectId"], source_ref["revision"])
    catalog._check(key in REVIEWED)
    context = catalog.Context(("editor", "lab", "editor"), "release", 1, "release", "release", "release",
                              "training", catalog.all_capabilities(), frozenset(catalog.TOOLS), accepted_training=True)
    catalog.compile_public(source, REVIEWED[key][1], composition, context)
    ident, revision = request["objectId"], request["revision"]
    catalog._check(isinstance(ident, str) and re.fullmatch(r"lesson-[a-z0-9-]{1,80}", ident)
                   and type(revision) is int and revision > 0)
    doc = {"collectionId": source_ref["collectionId"], "objectId": ident, "revision": revision,
           "kind": "source", "title": "Учебная сборка " + ident, "language": "ru", "format": "text",
           "asset": {"kind": "inline", "representation": "original", "text": text},
           "dependencies": [source_ref], "fragments": [], "origin": "Persea · проверенная учебная сборка",
           "rights": ["discover", "store", "display", "derive", "review"]}
    reply = editor.call("importRevision", doc, key=tool_release.checksum(tool_release.encode(doc)))
    return {"ref": reply["ref"], "digest": approved_digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    parser.add_argument("--approved-digest", required=True)
    args = parser.parse_args()
    with library.client(os.environ, "editor") as editor:
        print(json.dumps(issue(editor, json.loads(args.request.read_text()), args.approved_digest), ensure_ascii=False))


if __name__ == "__main__":
    main()
