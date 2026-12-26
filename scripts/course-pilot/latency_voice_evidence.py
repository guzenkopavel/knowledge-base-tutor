"""Read-only independent Courses journal and scoped commitment evidence."""
import json
import os
import re
import sys
import time

from services.courses.storage import digest
from services.courses.companion_client import Companion


def promise_ok(text):
    """Accept only an explicit affirmative promise of two weather examples."""
    if not isinstance(text,str) or len(text)>240:
        return False
    if re.search(r'[?«»“”"\n]|\b(?:не|нет|возможно|not|maybe|instead|rather|or)\b',text,re.I):
        return False
    count = re.search(r'\b(?:два|двух|2)\s+(?:(?:коротких|английских|новых|разных|небольших)\s+){0,3}пример(?:а|ов|ы)?\b|\b(?:two|2)\s+(?:(?:short|english|new|different)\s+){0,3}examples?\b',text,re.I)
    future = re.search(r'\b(?:дам|предложу|приведу|покажу|i will give|i.ll give|i will provide|i.ll provide)\b',text,re.I)
    topic = re.search(r'погод|weather',text,re.I)
    timing = re.search(r'после|after|later|затем|потом',text,re.I)
    return bool(count and future and topic and timing)

def semantic_state(stage, text):
    """Recognize only explicit present-tense instrument assertions.

    A separate question cannot invalidate an earlier assertion. Unrecognized
    language is diagnostic uncertainty, never positive evidence.
    """
    required={"correction":{"альт"}, "guitar":{"альт","гитар"},
              "withdrawal":{"гитар"}, "fact_check":{"гитар"}}
    forbidden={"correction":{"скрип"}, "guitar":{"скрип"},
               "withdrawal":{"альт","скрип"}, "fact_check":{"альт","скрип"}}
    if stage not in required: return None
    if not isinstance(text,str) or not text.strip() or len(text)>240:
        return "unproven"
    text=text.casefold().replace("ё","е").strip()
    sentences=re.findall(r"[^.!?\n]+[.!?]?",text)
    if not 1<=len(sentences)<=4: return "unproven"
    instrument=r"(?:альт(?:е|ом)?|гитар(?:е|у|ой|а)|скрип(?:ке|кой|ку|ка))"
    stem=lambda word: next((s for s in ("альт","гитар","скрип") if word.startswith(s)),None)
    # Full sentences only. No prefixes, reported speech, hypothetical clauses,
    # or trailing assertions can be silently discarded.
    assertion=re.compile(
        r"(?:(?:сейчас|теперь)\s+)?(?:(?:ты|вы)\s+)?(?:(?:сейчас|теперь|больше|уже)\s+)?"
        r"(?P<neg>не\s+)?(?:играешь|играете)\s+(?P<midneg>не\s+)?на\s+(?P<first>"+instrument+r")"
        r"(?:\s+и\s+(?:на\s+)?(?P<second>"+instrument+r"))?"
        r"(?:,\s*(?:а|но)\s+не\s+на\s+(?P<contrast>"+instrument+r"))?[.!]?")
    bare=re.compile(r"(?:(?:на)\s+)?("+instrument+r")[.!]?")
    neutral_question=re.compile(r"(?:хочешь|хотите|нужен|нужна|показать|привести) "
                                r"(?:еще )?(?:пример|примеры|пояснение|пояснения)\?")
    positives=set()
    negatives=set()
    ambiguous=False
    for sentence in sentences:
        sentence=sentence.strip()
        match=assertion.fullmatch(sentence)
        if match:
            values={stem(match.group("first")),stem(match.group("second") or "")}-{None}
            if match.group("neg") and match.group("midneg"):
                ambiguous=True
                continue
            (negatives if match.group("neg") or match.group("midneg") else positives).update(values)
            if match.group("contrast"): negatives.add(stem(match.group("contrast")))
        elif stage=="fact_check" and (match:=bare.fullmatch(sentence)):
            positives.add(stem(match.group(1)))
        elif neutral_question.fullmatch(sentence):
            continue
        else:
            ambiguous=True
    if positives & negatives or positives & forbidden[stage] or negatives & required[stage]:
        return "contradicted"
    return "confirmed" if not ambiguous and required[stage]<=positives else "unproven"


def journal(db, *, subject, enrollment, message, teacher, scene, lesson, timeout=60):
    # The real UI acknowledges the full card before enabling voice. Audio
    # interruption remains independent evidence and does not undo shown_at.
    deadline=time.monotonic()+timeout
    sources=(digest([message,"user"]), message)
    while time.monotonic()<deadline:
        shown=db.execute("""SELECT shown_at IS NOT NULL FROM lesson_messages
            WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s AND eid=%s AND message_id=%s""",
            (subject,enrollment,message)).fetchone()
        rows=db.execute("""SELECT source_id,state,agent_id,scene_id,remote_receipt,lesson_id
             FROM memory_dispatch WHERE app_id='a' AND tenant_id='demo'
             AND subject_id=%s AND eid=%s AND source_id=ANY(%s)""",
             (subject,enrollment,list(sources))).fetchall()
        if any(r[1] in ("revoked","revoking") for r in rows):
            raise ValueError("revoked source")
        if shown == (True,) and len(rows)==2 and {r[0] for r in rows}==set(sources) and all(
            r[1]=="committed" and r[2]==teacher and r[3]==scene and r[5]==lesson and
            isinstance(r[4],dict) and isinstance(r[4].get("id"),str)
            and type(r[4].get("rev")) is int and r[4]["rev"]>0 for r in rows):
            return True
        time.sleep(.2)
    raise TimeoutError("shown receipt unavailable")

def commitments(packet, stage, promise, promise_source=None):
    # The caller first validates every source, delivery and unit evidence
    # against the exact persona and scene using check_persona_packet.
    if stage in ("promise","partial","repeat","other","personal","withdrawal","fact_check","padding_after"):
        if not promise_ok(promise) or not promise_source:
            raise ValueError("unproven promise")
        matching=[p for p in packet.get("commitments", []) if p.get("source")==promise_source]
        if len(matching)!=1:
            raise ValueError("missing or ambiguous personal promise")
        current=matching[0]
        if current.get("text", "").strip().casefold()!=promise.strip().casefold():
            raise ValueError("different promise")
        expected={"promise":0,"partial":1,"repeat":1,"other":2,"personal":2,
                  "withdrawal":2,"fact_check":2,"padding_after":2}[stage]
        if (current.get("promised"),current.get("fulfilled"))!=(2,expected):
            raise ValueError("commitment count mismatch")
        if len(current.get("evidence",[]))!=expected:
            raise ValueError("missing delivered evidence")
    elif stage in ("fact","correction","guitar","padding_before","scene1","scene2","mentor","resume"):
        # A different persona may legitimately make its own promise. The
        # provenance checker, not the mere presence of a promise, gates scope.
        if stage!="mentor" and packet.get("commitments"):
            raise ValueError("unexpected scoped commitment")
    else: raise ValueError("unknown stage")
    return True


def promise_reference(db, data):
    mid=data.get("promiseMessage")
    if not mid: return None
    row=db.execute("""SELECT remote_receipt FROM memory_dispatch
      WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s AND eid=%s
       AND source_id=%s AND agent_id='tutor' AND scene_id IS NULL AND state='committed'""",
      (data["subject"],data["enrollment"],mid)).fetchone()
    if (not row or not isinstance(row[0],dict) or not isinstance(row[0].get("id"),str)
            or type(row[0].get("rev")) is not int or row[0]["rev"]<1):
        raise ValueError("personal promise receipt missing")
    return {"id":row[0]["id"],"rev":row[0]["rev"]}


def commitment_counts(packet, stage, reference):
    expected={"promise":0,"partial":1,"repeat":1,"other":2,"personal":2,
              "withdrawal":2,"fact_check":2,"padding_after":2}.get(stage)
    found=[p for p in packet.get("commitments", []) if p.get("source")==reference] if reference else []
    observed=found[0].get("fulfilled") if len(found)==1 else None
    return {"expectedCommitments":expected,
            "observedCommitments":observed if type(observed) is int and 0<=observed<=3 else None}


def main():
    import psycopg
    data=json.load(sys.stdin)
    result=dict(journal=False,provenance=False,commitments=False,
                semantic=semantic_state(data.get("stage"),data.get("response")),
                expectedCommitments=None,observedCommitments=None)
    try:
        from latency_mentor_evidence import check_persona_packet, fetch_pinned_profile
        with psycopg.connect(os.environ["COURSES_DSN"],autocommit=True,
                             options="-c default_transaction_read_only=on -c statement_timeout=3000") as db:
            journal(db, subject=data["subject"],enrollment=data["enrollment"],
                    message=data["message"],teacher=data["teacher"],scene=data["scene"],lesson=data["lesson"])
            result["journal"]=True
            reference=promise_reference(db,data)
        client=Companion("a","demo",data["subject"],data["teacher"],data["scene"],data["lesson"])
        packet=client.context("Что мы обсуждали?",4096)
        result.update(commitment_counts(packet,data["stage"],reference))
        opts=dict(autocommit=True,connect_timeout=5,
                  options="-c default_transaction_read_only=on -c statement_timeout=3000")
        with psycopg.connect(os.environ["COURSE_DIALOGUE_MEMORY_DSN"],**opts) as memory,              psycopg.connect(os.environ["COURSE_DIALOGUE_PROFILE_DSN"],**opts) as profile:
            check_persona_packet(memory,packet,app="a",tenant="demo",subject=data["subject"],
                                 persona=data["teacher"],scene=data["scene"] or "",branch="main",
                                 profile_db=profile,profile_fetch=fetch_pinned_profile)
        result["provenance"]=True
        commitments(packet,data["stage"],data["promise"],reference)
        result["commitments"]=True
    except Exception:
        # Keep only bounded measurements. Never print exception text or payloads.
        pass
    print(json.dumps(result))


if __name__=="__main__": main()
