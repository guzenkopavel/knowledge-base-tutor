"""Local-only listening lab. Each listener sees just the next anonymous item."""

import io
import json
import os
import secrets
import sqlite3
import wave
from contextlib import closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
DIMS = ["clarity", "natural", "tempo", "identity"]
DEFECTS = {
    "number",
    "word",
    "negation",
    "start",
    "noise",
    "tag",
    "tempo",
    "language",
    "other",
}


CHECKS = DEFECTS | {"extra", "omitted", "pronunciation", "ending"}


def dimensions(row):
    if row in {"05", "11"}:
        return ["intonation", "english", "russian", "transition"]
    return ["intonation", "russian" if row in {"02", "04", "09"} else "english"]


def validate_check(item, codes, row):
    if (
        not isinstance(item, dict)
        or set(item) != {"preferred", "versions"}
        or item["preferred"] not in [*codes, "tie"]
    ):
        raise ValueError()
    versions = item["versions"]
    if not isinstance(versions, dict) or set(versions) != set(codes):
        raise ValueError()
    metrics = dimensions(row)
    for v in versions.values():
        if not isinstance(v, dict) or set(v) != set(metrics + ["accuracy", "defects"]):
            raise ValueError()
        if not all(type(v[k]) is int and 1 <= v[k] <= 5 for k in metrics):
            raise ValueError()
        if v["accuracy"] not in ("exact", "changed", "unsure"):
            raise ValueError()
        if not isinstance(v["defects"], list) or set(v["defects"]) - CHECKS:
            raise ValueError()


def comparison(db, listener):
    if db.execute(
        "SELECT 1 FROM trial WHERE listener=? AND score IS NULL", (listener,)
    ).fetchone():
        return None
    return db.execute(
        "SELECT id,row_num,choices FROM comparison WHERE listener=? AND rating IS NULL ORDER BY rowid LIMIT 1",
        (listener,),
    ).fetchone()


def prepare(folder):
    rows = [
        json.loads(line) for line in (folder / "index.jsonl").read_text().splitlines()
    ]
    valid = [r for r in rows if r["status"] == "ok"]
    if not valid:
        raise ValueError("No complete samples")
    grouped = {}
    for r in valid:
        grouped.setdefault(r["row"], []).append(r)
    db = sqlite3.connect(folder / "blind.sqlite")
    db.execute(
        "CREATE TABLE IF NOT EXISTS trial(listener INTEGER, position INTEGER, code TEXT UNIQUE, slot TEXT, first INTEGER, score TEXT, PRIMARY KEY(listener,position), UNIQUE(listener,slot))"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS comparison(
        id TEXT PRIMARY KEY,listener INTEGER,row_num TEXT,take INTEGER,choices TEXT,
        rating TEXT,UNIQUE(listener,row_num,take))""")
    rng = secrets.SystemRandom()
    for listener in (1, 2):
        previous = {
            r[0]
            for r in db.execute("SELECT slot FROM trial WHERE listener=?", (listener,))
        }
        order = list(grouped)
        index = len(previous)
        for j in range(max(map(len, grouped.values()))):
            # Two and Two(s) are intentionally in different listening blocks.
            for split in (0, 1):
                block = [r for r in order if (int(r) % 2) == (split + listener) % 2]
                rng.shuffle(block)
                for row in block:
                    options = sorted(grouped[row], key=lambda r: (r["pass"], r["code"]))
                    if j >= len(options):
                        continue
                    item = options[(j + listener + int(row)) % len(options)]
                    if item["slot"] in previous:
                        continue
                    first = not any(x["slot"] in previous for x in options)
                    code = secrets.token_hex(5)
                    db.execute(
                        "INSERT INTO trial VALUES(?,?,?,?,?,NULL)",
                        (listener, index, code, item["slot"], first),
                    )
                    index += 1
                    previous.add(item["slot"])
        # The pilot may expand before either listener starts. Keep scored
        # positions and aliases intact, but present all new texts before repeats.
        remaining = db.execute(
            "SELECT position,code FROM trial WHERE listener=? AND score IS NULL "
            "ORDER BY first DESC,position",
            (listener,),
        ).fetchall()
        positions = sorted(pos for pos, _ in remaining)
        if positions != [pos for pos, _ in remaining]:
            db.execute(
                "UPDATE trial SET position=-position-1 WHERE listener=? AND score IS NULL",
                (listener,),
            )
            db.executemany(
                "UPDATE trial SET position=? WHERE listener=? AND code=? AND score IS NULL",
                [
                    (pos, listener, code)
                    for pos, (_, code) in zip(positions, remaining, strict=True)
                ],
            )
        aliases = dict(
            db.execute("SELECT slot,code FROM trial WHERE listener=?", (listener,))
        )
        for take in (1, 2):
            for number, variants in grouped.items():
                batch = [v for v in variants if v["pass"] == take]
                if len(batch) != 4 or {v["code"] for v in batch} != set("LGXF"):
                    continue
                choices = [aliases[v["slot"]] for v in batch]
                rng.shuffle(choices)
                db.execute(
                    "INSERT OR IGNORE INTO comparison VALUES(?,?,?,?,?,NULL)",
                    (
                        secrets.token_hex(10),
                        listener,
                        number,
                        take,
                        json.dumps(choices),
                    ),
                )
        link = folder / f"listener-{listener}"
        if not link.exists():
            link.write_text(secrets.token_urlsafe(24))
    db.commit()
    return db


def normalize(folder):
    # One common feasible RMS, just a constant gain per file. No trimming,
    # compressor, rate change or modification of source samples.
    levels = {}
    for path in folder.glob("*.pcm"):
        pcm = np.fromfile(path, dtype="<i2").astype(float)
        rms = np.sqrt(np.mean(pcm**2))
        if not rms > 0:
            raise ValueError("Silent recording")
        levels[path.stem] = (rms, abs(pcm).max())
    target = min(2600, min(31000 * r / p for r, p in levels.values()))
    return {key: target / r for key, (r, _) in levels.items()}


def serve(folder, port=18984):
    os.umask(0o077)
    from tts_series import corpus

    texts = corpus()
    prepare(folder).close()
    gain = normalize(folder)
    listeners = {(folder / f"listener-{i}").read_text(): i for i in (1, 2)}
    host = f"127.0.0.1:{port}"
    for token, listener in listeners.items():
        (folder / f"listen-{listener}.html").write_text(
            '<!doctype html><meta name="referrer" content="no-referrer">'
            f'<meta http-equiv="refresh" content="0;url=http://{host}/#{token}">'
        )

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *_):
            pass

        def output(self, content=b"", mime="application/json", status=200):
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; media-src blob:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'",
            )
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def handle_request(self, save=False):
            # A browser can hold an idle preconnect while the other listener
            # is saving. Never share a SQLite connection between HTTP threads.
            with closing(sqlite3.connect(folder / "blind.sqlite")) as db:
                self.handle_entry(db, save)

        def handle_entry(self, db, save):
            if self.headers.get("Host") != host:
                return self.output(status=403)
            if self.path == "/" and not save:
                return self.output(
                    (ROOT / "tts-blind.html").read_bytes(), "text/html; charset=utf-8"
                )
            listener = listeners.get(self.headers.get("X-Listener"))
            if not listener:
                return self.output(status=403)
            entry = db.execute(
                "SELECT position,code,slot,first FROM trial WHERE listener=? AND score IS NULL ORDER BY position LIMIT 1",
                (listener,),
            ).fetchone()
            total = db.execute(
                "SELECT count(*) FROM trial WHERE listener=?", (listener,)
            ).fetchone()[0]
            group = comparison(db, listener) if not entry else None
            if group:
                gid, number, raw = group
                choices = json.loads(raw)
                if self.path == "/next" and not save:
                    n, count = db.execute(
                        "SELECT count(rating),count(*) FROM comparison WHERE listener=?",
                        (listener,),
                    ).fetchone()
                    return self.output(
                        json.dumps(
                            {
                                "compare": gid,
                                "text": texts[number],
                                "codes": choices,
                                "metrics": dimensions(number),
                                "n": n + 1,
                                "total": count,
                            }
                        ).encode()
                    )
                if save and self.path == "/compare/" + gid:
                    try:
                        length = int(self.headers["Content-Length"])
                        if (
                            not 0 < length <= 4096
                            or self.headers.get("Origin") != "http://" + host
                        ):
                            raise ValueError()
                        item = json.loads(self.rfile.read(length))
                        validate_check(item, choices, number)
                    except (TypeError, ValueError, RecursionError, KeyError):
                        return self.output(status=400)
                    item.update(at=datetime.now(UTC).isoformat())
                    with db:
                        changed = db.execute(
                            "UPDATE comparison SET rating=? WHERE id=? AND listener=? AND rating IS NULL",
                            (json.dumps(item), gid, listener),
                        )
                    return self.output(
                        b"{}" if changed.rowcount else b"",
                        status=200 if changed.rowcount else 409,
                    )
                if not save and self.path[1:] in choices:
                    entry = db.execute(
                        "SELECT position,code,slot,first FROM trial WHERE listener=? AND code=?",
                        (listener, self.path[1:]),
                    ).fetchone()
            if self.path == "/next" and not save:
                body = (
                    {
                        "n": entry[0] + 1,
                        "code": entry[1],
                        "first": bool(entry[3]),
                        "total": total,
                    }
                    if entry
                    else {"done": True, "total": total}
                )
                return self.output(json.dumps(body).encode())
            if not entry or self.path != "/" + entry[1]:
                return self.output(status=409)
            if not save:
                data = np.fromfile(folder / (entry[2] + ".pcm"), dtype="<i2").astype(
                    float
                )
                out = io.BytesIO()
                with wave.open(out, "wb") as w:
                    w.setparams((1, 2, 24000, 0, "NONE", ""))
                    w.writeframes(
                        np.rint(data * gain[entry[2]]).astype("<i2").tobytes()
                    )
                return self.output(out.getvalue(), "audio/wav")
            try:
                length = int(self.headers["Content-Length"])
                if (
                    not 0 < length <= 4096
                    or self.headers.get("Origin") != "http://" + host
                ):
                    raise ValueError()
                item = json.loads(self.rfile.read(length))
                if set(item) != set(DIMS + ["heard", "language", "defects", "plays"]):
                    raise ValueError()
                if not all(type(item[k]) == int and 1 <= item[k] <= 5 for k in DIMS):
                    raise ValueError()
                if (
                    item["language"] not in ("EN", "RU", "mixed")
                    or type(item["plays"]) != int
                    or item["plays"] < 1
                ):
                    raise ValueError()
                if (
                    not isinstance(item["defects"], list)
                    or set(item["defects"]) - DEFECTS
                ):
                    raise ValueError()
                if (
                    not isinstance(item["heard"], str)
                    or not item["heard"].strip()
                    or len(item["heard"]) > 400
                ):
                    raise ValueError()
            except (TypeError, ValueError, RecursionError, KeyError):
                return self.output(status=400)
            item.update(at=datetime.now(UTC).isoformat())
            with db:
                changed = db.execute(
                    "UPDATE trial SET score=? WHERE code=? AND listener=? AND score IS NULL",
                    (json.dumps(item), entry[1], listener),
                )
            self.output(
                b"{}" if changed.rowcount else b"",
                status=200 if changed.rowcount else 409,
            )

        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request(True)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    serve(Path(os.environ["COURSES_TTS_DIRECTORY"]) / "corpus")
