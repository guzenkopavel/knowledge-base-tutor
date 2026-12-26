"""Correlate only exact pseudonymous identifiers. No raw browser or service output."""
import json
import re
from pathlib import Path
from coordinator import GlobalStop

ALIAS=re.compile(r"[0-9a-f]{32}\Z")

def correlate(raw, directory):
    trace=raw.get("trace") or {}
    if not isinstance(trace,dict): raise GlobalStop("invalid trace")
    for key in ("message","call","turn","delivery"):
        if key in trace and (not isinstance(trace[key],str) or not ALIAS.fullmatch(trace[key])):
            raise GlobalStop("invalid trace identity")
    message,call,turn=(trace.get(k) for k in ("message","call","turn"))
    path=Path(directory)/"spans.jsonl"
    if not path.exists(): return "unknown"
    states=set()
    for line in path.read_text().splitlines():
        event=json.loads(line)
        if not isinstance(event,dict): raise GlobalStop("invalid span")
        # Voice aliases must match both call and turn. A voice call alone
        # cannot prove which turn produced a semantic result.
        if event.get("service")=="courses" and message and event.get("trace")==message:
            stage=event.get("stage")
            if stage in ("semantic_ready","semantic_empty","semantic_unavailable","semantic_disabled"):
                states.add(stage.removeprefix("semantic_"))
        if call and turn and event.get("call")==call and event.get("turn") not in (None,turn):
            continue
    if len(states)>1: return "unknown"
    return next(iter(states),"unknown")


def observation_offset(directory, arm):
    """Read only the arm's precreated private append-only observation file."""
    from matrix_lifecycle import private_file
    if arm not in ("A", "D"):
        raise ValueError("invalid observation arm")
    path = private_file(Path(directory) / ("hindsight-status-" + arm))
    if path.stat().st_mode & 0o777 != 0o600:
        raise ValueError("invalid observation permissions")
    return path.stat().st_size


def hindsight_evidence(directory, arm, offset, raw):
    """Only exact trace matches count. An absent trace or signal stays unknown."""
    from collections import Counter
    from matrix_lifecycle import private_file
    trace = raw.get("trace") if isinstance(raw, dict) else None
    tag = trace.get("message") if isinstance(trace, dict) else None
    unknown = {"state": "unknown", "counts": {}, "classes": {}}
    if not isinstance(tag, str) or not ALIAS.fullmatch(tag):
        return unknown
    if arm not in ("A", "D") or type(offset) is not int or offset < 0:
        raise ValueError("invalid observation scope")
    path = private_file(Path(directory) / ("hindsight-status-" + arm))
    if path.stat().st_mode & 0o777 != 0o600:
        raise ValueError("invalid observation permissions")
    import os
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    counts = Counter()
    with os.fdopen(fd, "rb") as f:
        if offset > os.fstat(f.fileno()).st_size:
            raise ValueError("observation truncated")
        f.seek(offset)
        for line in f:
            match = re.fullmatch(rb"[0-9]+ ([1-5][0-9]{2}|timeout|connection|error) ([0-9a-f]{32}|-)\n", line)
            if not match:
                raise ValueError("invalid observation")
            status, observed = (x.decode("ascii") for x in match.groups())
            if observed == tag:
                counts[status] += 1
    if not counts:
        return unknown
    classes = Counter()
    for status, n in counts.items():
        classes[status[0] + "xx" if status.isdigit() else status] += n
    return {"state": "observed", "counts": dict(sorted(counts.items())),
            "classes": dict(sorted(classes.items()))}
