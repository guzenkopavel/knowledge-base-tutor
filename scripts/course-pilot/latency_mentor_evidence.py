"""Strict provenance checks for a personal persona packet. No network or writes."""
import json
import hashlib
import os
from datetime import datetime
from pathlib import Path

from services.common.course_units import unit_id, unit_tag


class DialogueProvenanceError(ValueError):
    """A packet cannot be attributed to the requested persona."""


class ProfileProvenanceUnconfirmed(AssertionError):
    """Shared profile evidence needs an owner snapshot to establish its scope."""


def _ref(ref, *, target=False):
    if (not isinstance(ref, dict) or (set(ref) != {"id", "rev"} and
            not (target and set(ref) == {"id", "rev", "authority"}))
            or not isinstance(ref["id"], str) or not ref["id"]
            or type(ref["rev"]) is not int or ref["rev"] < 1):
        raise DialogueProvenanceError("invalid_reference")
    return ref["id"], ref["rev"]


def _profile_request_hash(request):
    """Use the same wire normalization as the profile projection owner."""
    from services.user_profile.projection_models import ViewRequest
    try:
        model = ViewRequest.model_validate(request)
        command = model.model_dump(mode="json", by_alias=True, exclude_unset=True)
        command["purpose"] = model.purpose
        command.pop("profile_snapshot", None)
        command.pop("cursor", None)
        return hashlib.sha256(json.dumps(command, sort_keys=True, separators=(",", ":"),
                                         ensure_ascii=False).encode()).digest()
    except (ValueError, TypeError):
        raise ProfileProvenanceUnconfirmed("invalid_profile_request") from None


def fetch_pinned_profile(scope, request, snapshot):
    """Reauthorize one pinned projection on the isolated voice-memory owner only."""
    root = "http://127.0.0.1:19943"
    route = Path(os.environ.get("MEMORY_PROFILE_ROUTES_FILE", ""))
    pilot = Path.home() / ".local/share/persea-tts-pilot/ll5"
    arm = os.environ.get("LATENCY_ARM")
    try:
        from services.memory.profile_projection_client import _request, _digest, Projection, ProfileUnavailable
        from services.memory.events import StaleContext
        import requests
    except ImportError:
        raise ProfileProvenanceUnconfirmed("profile_projection_unconfirmed") from None
    try:
        from latency_voice2 import campaign_name, arm_name
        voice_campaign=campaign_name(os.environ.get("COURSES_VOICE_CAMPAIGN","voice-memory1"))
        if (arm not in ("A", "D") or os.environ.get("USER_PROFILE_API_URL") != root
                or route != pilot / arm_name(voice_campaign,arm) / "memory/profile.json"
                or route.resolve(strict=True) != route or not route.is_file()
                or route.stat().st_uid != os.getuid() or route.stat().st_mode & 0o077):
            raise ValueError()
        from time import monotonic
        with requests.Session() as session:
            session.trust_env = False
            def post(url, **kwargs):
                if url != root + "/v1/users/" + scope[2] + "/views":
                    raise ValueError()
                kwargs["allow_redirects"] = False
                return session.post(url, **kwargs)
            body = dict(request, profile_snapshot=snapshot)
            features, cursors, pinned = [], set(), None
            deadline = monotonic() + 15
            while True:
                page, expiry = _request(scope, body, post=post, deadline=deadline)
                stamp = (page["profile_snapshot"], page["profile_version"],
                         page["dictionary_revision"], expiry)
                if stamp[0] != snapshot or pinned is not None and stamp != pinned:
                    raise ValueError()
                pinned = stamp
                features.extend(page["features"])
                if len(features) > 128:
                    raise ValueError()
                cursor = page["next_cursor"]
                if not cursor:
                    break
                if not page["features"] or cursor in cursors:
                    raise ValueError()
                cursors.add(cursor)
                body["cursor"] = cursor
            if len({f["view_id"] for f in features}) != len(features):
                raise ValueError()
            return Projection(scope, (), request, pinned[0], pinned[1], pinned[2], pinned[3],
                              tuple(features), _digest(features))
    except (OSError, ValueError, TypeError, KeyError, ImportError, ProfileUnavailable, StaleContext):
        raise ProfileProvenanceUnconfirmed("profile_projection_unconfirmed") from None


def _profile_facts(memory, owner, packet, facts, *, app, tenant, subject, persona, scene, branch,
                   profile_fetch=None):
    """Check a current, unqualified shared projection against its owner snapshot.

    The owner stores snapshot metadata, not feature values. Match each value
    against the current owner claim and its authorized projection scope.
    Unsupported or stale projections remain unconfirmed.
    """
    if owner is None or not isinstance(packet.get("packet_id"), str):
        raise ProfileProvenanceUnconfirmed("profile_snapshot_required")
    if scene:
        raise DialogueProvenanceError("foreign_profile_scope")
    row = memory.execute("""SELECT p.profile_request,p.profile_snapshot,p.profile_version,
        p.profile_dictionary,p.profile_value_hash,r.relation_id
      FROM memory_context_packets p JOIN memory_sessions s ON s.session_id=p.session_id
        AND (s.app_id,s.tenant_id,s.user_id,s.persona_id)=
            (p.app_id,p.tenant_id,p.user_id,p.persona_id)
      JOIN memory_relationships r ON (r.app_id,r.tenant_id,r.user_id,r.persona_id)=
            (p.app_id,p.tenant_id,p.user_id,p.persona_id)
      WHERE (p.packet_id,p.app_id,p.tenant_id,p.user_id,p.persona_id,s.scene_key,s.branch)
          =(%s,%s,%s,%s,%s,%s,%s)
        AND p.course_evidence AND p.expires_at>clock_timestamp()""",
      (packet["packet_id"],app,tenant,subject,persona,scene,branch)).fetchone()
    if not row:
        raise ProfileProvenanceUnconfirmed("profile_packet_unconfirmed")
    request, snapshot, version, dictionary, value_hash, relation = row
    expected_scope = dict(tenant=tenant,user=subject,persona=persona,relation=relation,
                          channel="web",audience="private",scene=None,branch=branch)
    if not isinstance(request,dict) or request.get("scope") != expected_scope or request.get("purpose") != "direct_answer":
        raise DialogueProvenanceError("foreign_profile_scope")
    if (request.get("mode") != "live" or not isinstance(snapshot,str) or not snapshot
        or type(version) is not int or version < 0 or type(dictionary) is not int
        or not isinstance(value_hash,(bytes,memoryview)) or len(value_hash)!=32):
        raise ProfileProvenanceUnconfirmed("profile_packet_unconfirmed")
    request_hash = _profile_request_hash(request)
    projection = None
    if profile_fetch is not None:
        scope = (app, tenant, subject, persona)
        projection = profile_fetch(scope, request, snapshot)
        if (projection.scope != scope or projection.snapshot != snapshot or projection.version != version
                or projection.dictionary != dictionary or projection.value_hash != bytes(value_hash)):
            raise DialogueProvenanceError("profile_projection_mismatch")
    from services.user_profile.claims import matches_definition
    from services.user_profile.projection import _in_interval
    try:
        as_of=datetime.fromisoformat(request["as_of"].replace("Z","+00:00"))
        known_at=datetime.fromisoformat(request["known_at"].replace("Z","+00:00"))
        if as_of.tzinfo is None or known_at.tzinfo is None or known_at > as_of:
            raise ValueError()
    except (KeyError,TypeError,ValueError):
        raise ProfileProvenanceUnconfirmed("profile_time_unconfirmed") from None
    with owner.transaction():
        owner.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snap=owner.execute("""SELECT principal,read_id,request_hash,profile_version,
            dictionary_revision,grant_version,expires_at>clock_timestamp()
          FROM user_profile_projection_snapshots
          WHERE (snapshot_id,app_id,tenant_id,user_id)=(%s,%s,%s,%s)""",
          (snapshot,app,tenant,subject)).fetchone()
        if not snap:
            raise ProfileProvenanceUnconfirmed("profile_snapshot_unconfirmed")
        principal, read_id, stored_hash, v, d, grant_version, live = snap
        if (read_id != request.get("read_id") or bytes(stored_hash)!=request_hash
            or (v,d)!=(version,dictionary)):
            raise DialogueProvenanceError("profile_snapshot_mismatch")
        state=owner.execute("""SELECT profile_version,access FROM user_profile_state
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)""",(app,tenant,subject)).fetchone()
        grant=owner.execute("""SELECT grant_version,allowed_fields FROM user_profile_projection_grants
          WHERE (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch)
            =(%s,%s,%s,%s,%s,%s,'web','private',%s,%s)""",
          (app,tenant,principal,subject,persona,relation,scene,branch)).fetchone()
        definitions=owner.execute("""SELECT fields FROM profile_dictionary_revisions
          WHERE app_id=%s AND revision=%s AND is_current""",(app,dictionary)).fetchone()
        if not live or not state or state[0]!=version or not grant or grant[0]!=grant_version or not definitions:
            raise ProfileProvenanceUnconfirmed("profile_snapshot_stale")
        access=state[1]
        readers=access.get("readers",{})
        if (readers.get("mode")!="product_policy" and persona not in readers.get("personas",[])):
            raise DialogueProvenanceError("profile_access_denied")
        defs={d["field"]:d for d in definitions[0]}
        seen=set()
        for fact in facts:
            source=fact["source"]
            if (set(source)!={"id","rev","profile"} or not isinstance(source["id"],str)
                or not source["id"] or type(source["rev"]) is not int or source["rev"]<1
                or set(fact)!={"field","value","source"} or source["id"] in seen):
                raise DialogueProvenanceError("invalid_profile_reference")
            seen.add(source["id"])
            field=fact["field"]
            if (not isinstance(field,str) or field not in defs or field in access.get("excluded_fields",[])
                or grant[1] is not None and field not in grant[1]):
                raise DialogueProvenanceError("profile_field_denied")
            claim=owner.execute("""SELECT r.fact,r.qualifier,r.state,r.profile_version,c.created_at,r.basis
              FROM user_profile_claims c JOIN user_profile_claim_revisions r
                ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
              WHERE (c.app_id,c.tenant_id,c.user_id,c.claim_id,r.revision)=(%s,%s,%s,%s,%s)
                AND user_profile_known_by_app(r.commit_transaction,%s,%s)""",
              (app,tenant,subject,source["id"],source["rev"],known_at,app)).fetchone()
            if not claim:
                raise ProfileProvenanceUnconfirmed("profile_claim_unconfirmed")
            value, qualifier, status, changed, created, basis=claim
            if (value.get("field")!=field or type(value.get("value")) is not type(fact["value"])
                or value.get("value")!=fact["value"] or qualifier or status!="active"
                or changed>version or not matches_definition(value,defs[field])):
                raise DialogueProvenanceError("profile_claim_mismatch")
            # A snapshot hash alone cannot establish current Memory admission.
            # Never treat an unverified memory/import basis as a setting.
            if not isinstance(basis,dict) or basis.get("type") not in ("setting", "memory", "import"):
                raise ProfileProvenanceUnconfirmed("profile_basis_unconfirmed")
            if basis.get("type") != "setting" and projection is None:
                raise ProfileProvenanceUnconfirmed("profile_basis_unconfirmed")
            if projection is not None:
                matching = [f for f in projection.features if (f.get("view_id"), f.get("revision"))
                            == (source["id"], source["rev"])]
                if (len(matching) != 1 or matching[0].get("field") != field
                        or type(matching[0].get("value")) is not type(fact["value"])
                        or matching[0].get("value") != fact["value"]
                        or matching[0].get("qualifier") != qualifier
                        or matching[0].get("use") not in ("on_request", "apply_silently")):
                    raise DialogueProvenanceError("profile_projection_mismatch")
            # Temporal or competing claims require the full owner projection.
            if any(value.get(k) for k in ("when","effective_at","effective_until","until_event")):
                raise ProfileProvenanceUnconfirmed("profile_time_unconfirmed")
            if not _in_interval(value,created,as_of):
                raise ProfileProvenanceUnconfirmed("profile_time_unconfirmed")
            conflict=owner.execute("""SELECT count(*) FROM user_profile_claims c
              JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
              WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s) AND c.claim_id<>%s
                AND r.state IN ('active','disputed') AND r.fact->>'field'=%s
                AND r.qualifier=%s::jsonb AND r.fact->'value' IS DISTINCT FROM %s::jsonb""",
              (app,tenant,subject,source["id"],field,json.dumps(qualifier),
               json.dumps(fact["value"]))).fetchone()[0]
            if conflict:
                raise ProfileProvenanceUnconfirmed("profile_claim_ambiguous")


def check_persona_packet(db, packet, *, subject, persona, scene="", branch="main",
                         app="a", tenant="demo", forbidden=(), profile_db=None, profile_fetch=None):
    """Verify live source and delivery ownership, including each commitment's evidence."""
    if not isinstance(packet, dict) or not all(isinstance(packet.get(k), list)
                                               for k in ("facts", "history", "commitments")):
        raise DialogueProvenanceError("invalid_packet")
    if any(marker.casefold() in json.dumps(packet, ensure_ascii=False).casefold() for marker in forbidden):
        raise DialogueProvenanceError("foreign_marker")
    cache = {}

    def event(ref, kind, role=None):
        source, rev = _ref(ref)
        key = (source, rev)
        if key not in cache:
            row = db.execute("""SELECT s.session_id,s.turn_id,r.event
              FROM memory_event_sources s JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
              WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch,s.service_id,s.current_rev)
                =(%s,%s,%s,%s,%s,%s,%s,%s) AND s.revoked_at IS NULL AND s.source_kind='event'""",
              (app, tenant, subject, persona, scene, branch, source, rev)).fetchone()
            if not row:
                raise DialogueProvenanceError("foreign_or_missing_source")
            cache[key] = row
        sid, turn, value = cache[key]
        meta, data = value.get("meta", {}), value.get("data", {})
        if (data.get("kind") != kind or (role and meta.get("role") != role)
                or (role and meta.get("speaker") != (subject if role == "user" else persona))
                or meta.get("origin") != "conversation"
                or (kind == "message" and data.get("stage") !=
                    ("final_input" if role == "user" else "generated"))):
            raise DialogueProvenanceError("wrong_event_kind_or_role")
        return sid, turn, value

    def delivered(source_ref, delivery_ref, *, full):
        sid, turn, message = event(source_ref, "message", "agent")
        dsid, dturn, delivery = event(delivery_ref, "delivery", "agent")
        data = delivery["data"]
        if ((sid, turn) != (dsid, dturn) or _ref(data.get("target"), target=True) != _ref(source_ref)
                or data.get("confirmed") not in ("shown", "played")
                or type(data.get("prefix_chars")) is not int
                or not 0 < data["prefix_chars"] <= len(message["data"].get("text", ""))
                or (full and data["prefix_chars"] != len(message["data"].get("text", "")))):
            raise DialogueProvenanceError("delivery_mismatch")
        return message["data"]["text"][:data["prefix_chars"]]

    profile_facts = []
    for fact in packet["facts"]:
        if not isinstance(fact, dict):
            raise DialogueProvenanceError("invalid_fact")
        source = fact.get("source")
        if isinstance(source, dict) and source.get("profile") is True:
            # A shared profile feature is legitimate, but its view ID is not an
            # event source. Without an owner snapshot it remains unproven.
            profile_facts.append(fact)
            continue
        event(source, "message", "user")
    for item in packet["history"]:
        if not isinstance(item, dict) or item.get("role") not in ("user", "agent"):
            raise DialogueProvenanceError("invalid_history")
        if item["role"] == "user":
            _, _, message = event(item.get("source"), "message", "user")
            text = message["data"]["text"]
        else:
            text = delivered(item.get("source"), item.get("delivery"), full=False)
        if item.get("text") != text:
            raise DialogueProvenanceError("history_text_mismatch")
    evidence_count = 0
    all_evidence = set()
    for promise in packet["commitments"]:
        if not isinstance(promise, dict) or not isinstance(promise.get("evidence"), list):
            raise DialogueProvenanceError("invalid_commitment")
        source_id, source_rev = _ref(promise.get("source"))
        promised = promise.get("promised")
        if (type(promised) is not int or not 1 <= promised <= 3 or promise.get("id") != source_id
                or type(promise.get("fulfilled")) is not int or not 0 <= promise["fulfilled"] <= promised):
            raise DialogueProvenanceError("invalid_promise")
        _, _, origin = event(promise.get("source"), "message", "agent")
        if origin["meta"].get("event_id", "").startswith("fragment."):
            raise DialogueProvenanceError("fragment_promise")
        tags = {unit_tag(unit_id(source_id, source_rev, i)) for i in range(1, promised + 1)}
        text = delivered(promise.get("source"), promise.get("delivery"), full=True)
        if promise.get("text") != text:
            raise DialogueProvenanceError("commitment_text_mismatch")
        seen = set()
        for evidence in promise["evidence"]:
            if not isinstance(evidence, dict):
                raise DialogueProvenanceError("invalid_evidence")
            ref = _ref(evidence.get("source"))
            if ref in seen or ref in all_evidence or ref == _ref(promise["source"]):
                raise DialogueProvenanceError("duplicate_evidence")
            seen.add(ref)
            all_evidence.add(ref)
            delivered(evidence.get("source"), evidence.get("delivery"), full=True)
            _, _, value = event(evidence.get("source"), "message", "agent")
            event_id = value["meta"].get("event_id", "")
            if event_id.startswith("fragment."):
                raise DialogueProvenanceError("fragment_credit")
            tag = event_id.split(".")[1] if event_id.startswith("unit.") else None
            if tag not in tags:
                raise DialogueProvenanceError("foreign_unit")
            tags.remove(tag)
            evidence_count += 1
        if type(promise.get("fulfilled")) is not int or promise["fulfilled"] != len(seen):
            raise DialogueProvenanceError("credit_mismatch")
    if profile_facts:
        _profile_facts(db,profile_db,packet,profile_facts,app=app,tenant=tenant,subject=subject,
                       persona=persona,scene=scene,branch=branch,profile_fetch=profile_fetch)
    return {"commitments": len(packet["commitments"]), "evidence": evidence_count,
            "verifiedReferences": len(cache)}
