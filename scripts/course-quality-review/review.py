"""Offline AT-04 listening sessions. No server, provider, or campaign writes."""
import argparse
import base64
import hashlib
import io
import json
import math
import os
import re
import secrets
import stat
import sys
import wave
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/course-pilot"))
import latency_quality as quality

HEX = re.compile(r"[0-9a-f]{32}\Z")
CELL = ("version", "engine", "mode", "profile", "lesson")
CRITERIA = ("meaning", "intelligible", "natural")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode()


def regular(path, private=False):
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError("symlink")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size > 64 * 1024 * 1024:
        raise ValueError("file")
    if private and (st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise ValueError("private file required")
    return path.read_bytes()


def directory(path, private=False):
    path = Path(path).absolute()
    if path.resolve() != path or not path.is_dir():
        raise ValueError("directory")
    st = path.stat()
    if private and (st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise ValueError("private directory required")
    return path


def write_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())


def wav_bytes(folder, ident):
    if not isinstance(ident, str) or not HEX.fullmatch(ident):
        raise ValueError("sample id")
    raw = regular(folder / (ident + ".wav"), private=True)
    with wave.open(io.BytesIO(raw), "rb") as src:
        channels, width, rate, count, compression, _ = src.getparams()
        if (channels != 1 or width != 2 or compression != "NONE" or
                not 8000 <= rate <= 96000 or not 0 < count <= rate * 60):
            raise ValueError("invalid PCM")
        pcm = src.readframes(count)
        if len(pcm) != count * 2:
            raise ValueError("truncated PCM")
    # Rewrap PCM without ancillary metadata. No gain, trim or resampling.
    output = io.BytesIO()
    with wave.open(output, "wb") as dst:
        dst.setparams((1, 2, rate, count, "NONE", "not compressed"))
        dst.writeframes(pcm)
    return digest(raw), output.getvalue()


def duration_ms(data):
    with wave.open(io.BytesIO(data), "rb") as src:
        return src.getnframes() * 1000 / src.getframerate()


def rubric(cell, check):
    version, engine, mode, profile, lesson = cell
    if (version not in ("A", "D") or engine not in quality.ENGINES or
            mode not in quality.MODES or profile not in quality.PROFILES or
            lesson not in quality.LESSONS):
        return None
    if check.startswith("C7:"):
        spec = quality.C7.get(check[3:])
        return spec["claims"] if spec and lesson in spec["lessons"] else None
    if check.startswith("long:") and engine == "reference" and mode == "review" and lesson == "cafe":
        match = re.fullmatch(r"long:(\d\d)-([12])", check)
        spec = quality.CORPUS.get(match[1]) if match else None
        return spec["claims"] if spec else None
    if check == "pedagogy" and mode == "review" and lesson == "cafe":
        return quality.protocol()["pedagogy"]
    return None


def pairs(rows):
    """Return only unambiguous A/D samples in the exact same registered cell."""
    if not isinstance(rows, list):
        raise TypeError("rows")
    buckets, seen = {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") != "voice":
            continue
        cell = tuple(row.get(k) for k in CELL)
        check = row.get("check")
        if not isinstance(check, str) or not rubric(cell, check):
            continue
        for sample in row.get("samples", []):
            if (not isinstance(sample, dict) or not isinstance(sample.get("id"), str) or
                    not HEX.fullmatch(sample["id"]) or not isinstance(sample.get("group"), str) or
                    not HEX.fullmatch(sample["group"]) or sample["id"] in seen):
                raise ValueError("invalid or repeated sample")
            seen.add(sample["id"])
        key = (*cell[1:], check)
        buckets.setdefault(key, {}).setdefault(cell[0], []).append(row)
    result = []
    for key, versions in buckets.items():
        if set(versions) != {"A", "D"} or any(len(v) != 1 for v in versions.values()):
            continue
        a, d = (versions[v][0] for v in ("A", "D"))
        # Listening cannot repair missing source, cursor, or meaning evidence.
        if any(r.get("outcome") not in ("pass", "open") or not all(
                r.get(k) is True for k in ("text", "cursor", "meaning", "nextStep", "source"))
               for r in (a, d)):
            continue
        if all(r.get("acoustic") == "confirmed" and r.get("needsListening") is False for r in (a, d)):
            continue
        sa, sd = a.get("samples", []), d.get("samples", [])
        check = key[-1]
        n = quality.expected_playbacks(check)
        if not n or len(sa) != n or len(sd) != n:
            continue
        # Position is part of the pairing: repeated text may share a group.
        for x, y in zip(sa, sd, strict=True):
            if x["group"] != y["group"] or x["id"] == y["id"]:
                continue
            claims = rubric(("A", *key[:-1]), check)
            for sample in (x, y):
                result.append({"id": sample["id"], "group": sample["group"],
                               "profile": key[2], "claims": claims})
    return result


def prepare(rows, samples, out):
    samples, out = directory(samples, private=True), Path(out).absolute()
    directory(out.parent, private=True)
    if out.exists() or out.resolve() != out:
        raise ValueError("new private directory required")
    items = pairs(rows)
    if not items:
        raise ValueError("no comparable samples")
    audio = {}
    for item in items:
        sha, data = wav_bytes(samples, item["id"])
        audio[item["id"]] = (sha, base64.b64encode(data).decode())
    out.mkdir(mode=0o700)
    mapping = {"rowsSha256": digest(canonical(rows)), "sessions": {}, "samples": {}}
    template = (Path(__file__).parent / "review.html").read_text()
    for item in items:
        mapping["samples"][item["id"]] = {
            "group": item["group"], "profile": item["profile"], "sha256": audio[item["id"]][0],
            "durationMs": duration_ms(base64.b64decode(audio[item["id"]][1]))}
    for participant in (1, 2):
        session = secrets.token_hex(16)
        order = items.copy()
        secrets.SystemRandom().shuffle(order)
        aliases, page = {}, []
        for item in order:
            code = secrets.token_hex(16)
            aliases[code] = item["id"]
            page.append({"code": code, "claims": item["claims"], "wav": audio[item["id"]][1]})
        mapping["sessions"][session] = aliases
        payload = json.dumps({"session": session, "items": page}, ensure_ascii=True).replace("<", "\\u003c")
        write_new(out / f"review-{participant}.html", template.replace("/*DATA*/null", payload).encode())
    write_new(out / "map.json", canonical(mapping))
    return len(items)


def parse_export(data, mapping):
    if not isinstance(data, dict) or set(data) != {"session", "independent", "records"}:
        raise ValueError("export shape")
    session = data["session"]
    if session not in mapping["sessions"] or type(data["independent"]) is not bool:
        raise ValueError("session")
    aliases = mapping["sessions"][session]
    if not isinstance(data["records"], list) or len(data["records"]) > len(aliases):
        raise ValueError("records")
    found = {}
    for record in data["records"]:
        if not isinstance(record, dict) or set(record) != {"code", "position", "note", *CRITERIA}:
            raise ValueError("record shape")
        code, pos = record["code"], record["position"]
        if (code not in aliases or code in found or not isinstance(record["note"], str) or
                len(record["note"]) > 500 or
                any(record[k] is not None and type(record[k]) is not bool for k in CRITERIA) or
                (pos is not None and (type(pos) not in (int, float) or not math.isfinite(pos)
                                      or not 0 <= pos <= 60000))):
            raise ValueError("record values")
        found[code] = record
    return session, data["independent"], {aliases[c]: r for c, r in found.items()}


def report(rows, samples, mapping, exports):
    if digest(canonical(rows)) != mapping["rowsSha256"]:
        raise ValueError("changed rows")
    items = pairs(rows)
    if {i["id"] for i in items} != set(mapping["samples"]):
        raise ValueError("changed pairing")
    for item in items:
        info = mapping["samples"][item["id"]]
        if (info["group"], info["profile"]) != (item["group"], item["profile"]):
            raise ValueError("changed binding")
    samples = directory(samples, private=True)
    for ident, info in mapping["samples"].items():
        sha, data = wav_bytes(samples, ident)
        if sha != info["sha256"] or duration_ms(data) != info["durationMs"]:
            raise ValueError("changed WAV")
    reviews, sessions = [], {}
    for export in exports:
        session, independent, records = parse_export(export, mapping)
        if session in sessions:
            raise ValueError("duplicate session")
        if any(v["position"] is not None and v["position"] > mapping["samples"][k]["durationMs"] + 1
               for k, v in records.items()):
            raise ValueError("position outside WAV")
        sessions[session] = (independent, records)
    # Missing, uncertain, or conflicting answers remain open. Delegate the
    # actual verdict to the registered voice_state, never to this adapter.
    if len(sessions) == 2:
        for ident, info in mapping["samples"].items():
            votes = [records.get(ident) if independent else None
                     for independent, records in sessions.values()]
            if any(v is None or v["position"] is None or
                   any(v[k] is None for k in CRITERIA) for v in votes):
                continue
            if (any(votes[0][k] != votes[1][k] for k in CRITERIA) or
                    abs(votes[0]["position"] - votes[1]["position"]) > 80):
                continue
            for session, vote in zip(sessions, votes, strict=True):
                reviews.append({"sample": ident, "group": info["group"], "profile": info["profile"],
                                "reviewer": session, "independent": True,
                                "wordPositionMs": vote["position"], **{k: vote[k] for k in CRITERIA}})
    return quality.separate_report(rows, reviews)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("prepare", "report"):
        p = sub.add_parser(command)
        p.add_argument("--rows", required=True, type=Path)
        p.add_argument("--samples", required=True, type=Path)
        p.add_argument("--out" if command == "prepare" else "--session-dir", required=True, type=Path)
        if command == "report":
            p.add_argument("--review", action="append", default=[], type=Path)
    save = sub.add_parser("save")
    save.add_argument("--session-dir", required=True, type=Path)
    save.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "save":
            folder = directory(args.session_dir, private=True)
            mapping = json.loads(regular(folder / "map.json", private=True))
            raw = sys.stdin.buffer.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("export too large")
            data = json.loads(raw)
            parse_export(data, mapping)
            out = args.out.absolute()
            directory(out.parent, private=True)
            write_new(out, canonical(data))
            print("{}")
            return
        rows = json.loads(regular(args.rows))["rows"]
        if args.command == "prepare":
            print(json.dumps({"samples": prepare(rows, args.samples, args.out)}))
        else:
            folder = directory(args.session_dir, private=True)
            mapping = json.loads(regular(folder / "map.json", private=True))
            exports = [json.loads(regular(p, private=True)) for p in args.review]
            print(json.dumps(report(rows, args.samples, mapping, exports), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, wave.Error):
        parser.exit(1, "Review input rejected. Check private files and pair bindings.\n")


if __name__ == "__main__":
    main()
