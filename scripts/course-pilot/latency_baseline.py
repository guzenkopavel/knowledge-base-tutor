"""Add observation-only hooks to the private frozen baseline copy."""
import shutil
import difflib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LL = Path.home() / ".local/share/persea-tts-pilot/ll5"
CONTROL = LL / "control"
BASE = LL / "baseline-next"
PARITY = False


pending = {}
originals = {}
patches = {}
SEMANTIC = ("\n                        coverage = packet.get('coverage', {}).get('semantic')\n"
            "                        if coverage in ('ready', 'empty', 'unavailable', 'disabled'):\n"
            "                            course_timing.emit('semantic_' + coverage)")


def change(path, edits):
    file = BASE / path
    text = pending.get(file, file.read_text())
    originals.setdefault(file, text)
    patches.setdefault(file, []).extend(edits)
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError("Unexpected frozen source: " + path)
        text = text.replace(old, new)
    pending[file] = text


def prepare():
    """Create a new private copy without modifying the frozen control."""
    if BASE.exists():
        raise ValueError("baseline-next already exists")
    shutil.copytree(CONTROL, BASE, symlinks=True,
                    ignore=shutil.ignore_patterns("node_modules", "__pycache__", ".git"))
    (BASE / "node_modules").symlink_to(CONTROL / "node_modules", target_is_directory=True)


def observation_diff():
    """Verify that reversing the recorded edits recovers every control file."""
    lines = []
    for file, original in originals.items():
        changed = pending[file]
        restored = changed
        for old, new in reversed(patches[file]):
            if restored.count(new) != 1:
                raise ValueError("Ambiguous observation edit: " + str(file.relative_to(BASE)))
            restored = restored.replace(new, old, 1)
        if restored != original:
            raise ValueError("Observation is not reversible: " + str(file.relative_to(BASE)))
        name = str(file.relative_to(BASE))
        lines.extend(difflib.unified_diff(original.splitlines(keepends=True),
                                          changed.splitlines(keepends=True),
                                          fromfile="control/" + name, tofile="baseline-next/" + name))
    for file in sorted(pending.keys() - originals.keys()):
        name = str(file.relative_to(BASE))
        lines.extend(difflib.unified_diff([], pending[file].splitlines(keepends=True),
                                          fromfile="/dev/null", tofile="baseline-next/" + name))
    return "".join(lines)


def instrument():
    for path in ("services/voice-api/src/course-timing.ts", "services/common/course_timing.py"):
        dest = BASE / path
        if dest.exists():
            raise ValueError("Baseline already instrumented")
        pending[dest] = (ROOT / path).read_text()
    change("services/voice-api/src/course-call.ts", [
        ("import {admission,", "import {measureOutput,voiceTrace} from './course-timing.ts';\nimport {admission,"),
        ("void output.run().catch(", "void measureOutput(this.callId,c.requestId,()=>output.run()).catch("),
        ("    this.callId=c.callId;\n    const lease=admission.parse(await this.ingress(c,this.scope.signal));",
         "    this.callId=c.callId;\n    const mark=voiceTrace(c.callId);\n    const admissionStart=performance.now();\n    const lease=admission.parse(await this.ingress(c,this.scope.signal));\n    mark?.('admission',admissionStart);"),
        ("    try{\n      this.input=await (this.o.connect??connectPipecat)",
         "    const inputStart=performance.now();\n    try{\n      this.input=await (this.o.connect??connectPipecat)"),
        ("    this.send({type:'course.v1.ready',callId:c.callId});",
         "    mark?.('connectPipecat',inputStart);\n    this.send({type:'course.v1.ready',callId:c.callId});"),
    ])
    change("services/voice-api/src/course-live.ts", [
        ("import { setTimeout as delay } from 'node:timers/promises'",
         "import {voiceMark} from './course-timing.ts';\nimport { setTimeout as delay } from 'node:timers/promises'"),
        ("        this.ctx.send({\n          type: 'course.v2.audio',",
         "        if (!segment) voiceMark('first_send', undefined, samples)\n        this.ctx.send({\n          type: 'course.v2.audio',"),
        ("      const raw = await this.ctx.post(this.event('speak'), signal, Boolean(cloud))",
         "      const checking = performance.now()\n      const raw = await this.ctx.post(this.event('speak'), signal, Boolean(cloud))\n      voiceMark('permission', checking)"),
        ("      this.window.finish()\n      this.ctx.send({ type: 'course.v2.audioEnd',",
         "      voiceMark('audio_end', started)\n      this.window.finish()\n      this.ctx.send({ type: 'course.v2.audioEnd',"),
    ])
    change("services/voice-api/src/providers/course-speech.ts", [
        ("import { readConfig } from '../config.ts'",
         "import {voiceMark} from '../course-timing.ts';\nimport { readConfig } from '../config.ts'"),
        ("          await authorize()", "          const checking = performance.now()\n          await authorize()\n          voiceMark('dispatch_permission', checking)"),
        ("          response = await network(url, { ...init, redirect: 'error' })",
         "          const sent = performance.now()\n          voiceMark('dispatch')\n          response = await network(url, { ...init, redirect: 'error' })\n          voiceMark('headers', sent)"),
        ("          first ??= Math.round(performance.now() - start)",
         "          if (first === undefined) voiceMark('provider_pcm')\n          first ??= Math.round(performance.now() - start)"),
    ])
    change("services/voice-api/src/providers/course-pcm.ts", [
        ("// 80 phases for 44100 -> 24000.", "import {voiceMark} from '../course-timing.ts';\n// 80 phases for 44100 -> 24000."),
        ("    for (let offset = 0; offset < pcm.length; offset += 8192)\n      await this.push(this.convert(pcm.subarray(offset, offset + 8192)))",
         "    for (let offset = 0; offset < pcm.length; offset += 8192) {\n      const start = performance.now()\n      const normalized = this.convert(pcm.subarray(offset, offset + 8192))\n      voiceMark('normalize', start, normalized.length / 2)\n      await this.push(normalized)\n    }"),
    ])
    change("services/courses/interaction/messages.py", [
        ("    cfg = (", "    prep = time.monotonic_ns()\n    cfg = ("),
        ("            response = _router().post(", "            course_timing.emit('prompt', prep)\n            network = time.monotonic_ns()\n            response = _router().post("),
        ("            result = response.json()", "            course_timing.emit('completion_http', network, size=len(response.content) if course_timing.code() else None)\n            parsing = time.monotonic_ns()\n            result = response.json()"),
        ("    return answer, unit", "    course_timing.emit('validate_completion', parsing)\n    return answer, unit"),
        ("    mid = old[\"message_id\"] if old else uid()", "    course_timing.emit('authorize')\n    mid = old[\"message_id\"] if old else uid()"),
        ("                    _settle_card(s, e, l)", "                    with course_timing.span('previous_receipts'):\n                        _settle_card(s, e, l)"),
        ("from services.common.course_units import unit_id",
         "from services.common import course_timing\nfrom services.common.course_units import unit_id"),
        ("_styles.submit(client.style)", "_styles.submit(course_timing.wrap(client.style))"),
        ("                        packet = client.context(text)",
         "                        with course_timing.span('context'):\n"
         "                            packet = client.context(text)" + SEMANTIC),
        ("                pump(source)", "                with course_timing.span('journal'):\n                    pump(source)"),
        ("                        if client.valid(packet[\"packet_id\"]):",
         "                        with course_timing.span('validate_before'):\n                            valid = client.valid(packet[\"packet_id\"])\n                        if valid:"),
        ("                    style = style_job.result(timeout=0.25)",
         "                    with course_timing.span('style_wait'):\n                        style = style_job.result(timeout=0.25)"),
        ("        answer, unit = generate(text, role, style, packet, active)",
         "        with course_timing.span('model'):\n            answer, unit = generate(text, role, style, packet, active)"),
        ("    if packet and not client.valid(packet[\"packet_id\"]):\n        raise Failure(412, \"stale_version\")",
         "    with course_timing.span('validate_after'):\n        if packet and not client.valid(packet[\"packet_id\"]):\n            raise Failure(412, \"stale_version\")"),
        ("    current = s.load(eid, lock=True)", "    saving = time.monotonic_ns()\n    current = s.load(eid, lock=True)"),
        ("    return result(mid, answer, state)", "    course_timing.emit('save', saving)\n    return result(mid, answer, state)"),
    ])
    change("services/courses/http/app.py", [
        ("            return send(s, eid, token, body, expected, key)",
         '            from services.common.course_timing import alias, trace\n'
         '            with trace("courses", alias(key)):\n'
         '                return send(s, eid, token, body, expected, key)'),
    ])
    change("services/courses/companion_client.py", [
        ("from services.common.course_units import unit_tag",
         "from services.common import course_timing\nfrom services.common.course_units import unit_tag"),
        ('        if key:\n            headers["Idempotency-Key"] = key',
         '        if name == "memory" and path.endswith("/course-context") and course_timing.code():\n'
         '            headers[course_timing.HEADER] = course_timing.code()\n'
         '        if key:\n            headers["Idempotency-Key"] = key'),
        ("            r = client.send(request)",
         '            with course_timing.span("companion_" + name):\n'
         '                r = client.send(request)'),
    ])
    change("services/memory/http.py", [
        ("    from services.memory.course_context import course_context\n",
         "    from services.common.course_timing import HEADER, trace\n"
         "    from services.memory.course_context import course_context\n"),
        ("        with request.app.state.memory_connect() as db:\n"
         "            return course_context(db, identity, session_id, body.query, body.tokens,",
         '        with trace("memory", request.headers.get(HEADER)), request.app.state.memory_connect() as db:\n'
         "            return course_context(db, identity, session_id, body.query, body.tokens,"),
    ])
    change("services/memory/course_context.py", [
        ("from services.common.course_units import unit_id, unit_tag",
         "from services.common.course_timing import span\nfrom services.common.course_units import unit_id, unit_tag"),
        ("    with db.transaction():\n        session, scope, epoch = read()",
         '    with span("authorize"), db.transaction():\n        session, scope, epoch = read()'),
        ("    profile = capture(db, identity, sid, body) if not session[5] else None",
         '    with span("capture"):\n        profile = capture(db, identity, sid, body) if not session[5] else None'),
        ("        try:\n            engine = Hindsight(\n",
         '        with span("serial_search"), span("recall"):\n'
         '            try:\n                engine = Hindsight(\n'),
        ("                timeout=(0.08, float(os.getenv(\"COURSE_SEARCH_TIMEOUT\", \"0.42\"))),\n"
         "            )\n"
         "            documents = set(\n"
         "                engine.recall_document_ids(_opaque(\"bank-\", bank_parts), query)\n"
         "            )\n"
         '            status = "ready" if documents else "empty"\n'
         "        except (requests.RequestException, ValueError, TypeError):\n"
         '            status = "unavailable"',
         "                    timeout=(0.08, float(os.getenv(\"COURSE_SEARCH_TIMEOUT\", \"0.42\"))),\n"
         "                )\n"
         "                documents = set(\n"
         '                    engine.recall_document_ids(_opaque("bank-", bank_parts), query)\n'
         "                )\n"
         '                status = "ready" if documents else "empty"\n'
         "            except (requests.RequestException, ValueError, TypeError):\n"
         '                status = "unavailable"'),
        ("    with db.transaction():\n        active, _, policy = read()",
         '    with span("recheck" if recheck else "assemble"), db.transaction():\n        active, _, policy = read()'),
        ("            ids = select(db, contact, bank_parts, version, documents, _buckets)\n"
         "            rows = db.execute(_SQL, (*contact, ids)).fetchall()\n"
         "            packet = project(\n"
         "                rows, session[5], documents, bank_parts, profile, tokens - 55, query\n"
         "            )",
         '            with span("history"):\n'
         "                ids = select(db, contact, bank_parts, version, documents, _buckets)\n"
         "                rows = db.execute(_SQL, (*contact, ids)).fetchall()\n"
         '            with span("facts_and_commitments"):\n'
         "                packet = project(\n"
         "                    rows, session[5], documents, bank_parts, profile, tokens - 55, query\n"
         "                )"),
    ])
    if PARITY:
        instrument_parity()
    report = observation_diff()
    for file, content in pending.items():
        file.write_text(content)
    (BASE / ".observation.diff").write_text(report)


def instrument_parity():
    """Align trace points with D while retaining the control's execution path."""
    change("services/voice-api/src/providers/course-speech.ts", [
        ("        onAudio: async (chunk) => {\n          if (first === undefined) voiceMark('provider_pcm')",
         "        trace: (event, detail) => {\n"
         "          if (event === 'tts.budget' && detail?.phase === 'dispatch' && typeof detail.durationMs === 'number')\n"
         "            voiceMark('slot', performance.now() - Math.max(0, detail.durationMs))\n"
         "          if (event === 'tts.budget' && detail?.phase === 'release') voiceMark('release')\n"
         "          if (event === 'tts.first_pcm') voiceMark('provider_pcm')\n"
         "        },\n        onAudio: async (chunk) => {"),
    ])
    change("services/voice-api/src/course-live.ts", [
        ("import {voiceMark} from './course-timing.ts';",
         "import {currentVoiceTrace,voiceMark} from './course-timing.ts';"),
        ("  private readonly turn: Turn", "  private readonly turn: Turn\n  private mark?: ReturnType<typeof currentVoiceTrace>"),
        ("    if (!this.gate.cancel(this.turn.id)) return", "    if (!this.gate.cancel(this.turn.id)) return\n    this.mark?.('cancel')"),
        ("  async run() {", "  async run() {\n    this.mark = currentVoiceTrace()"),
    ])
    change("services/courses/interaction/messages.py", [
        ("    try:\n        for attempt in range(2):\n            course_timing.emit('prompt', prep)",
         "    course_timing.emit('prompt', prep)\n"
         "    if course_timing.code():\n"
         "        course_timing.emit('policy_bytes', size=len(policy.encode()))\n"
         "        for block, value in data.items():\n"
         "            course_timing.emit('bytes_' + block, size=len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()))\n"
         "    try:\n        for attempt in range(2):"),
        ("def send(s, eid, token, body, expected, request_key):\n    text =",
         "def send(s, eid, token, body, expected, request_key):\n    access = time.monotonic_ns()\n    text ="),
        ("    course_timing.emit('authorize')", "    course_timing.emit('authorize', access)"),
    ])


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--parity", action="store_true")
    args = parser.parse_args()
    if args.parity:
        PARITY = True
        BASE = LL / "baseline-parity"
    prepare()
    instrument()
