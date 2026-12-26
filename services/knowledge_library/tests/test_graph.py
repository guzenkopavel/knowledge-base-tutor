"""Graph acceptance through real HTTP, separate application grants and PostgreSQL."""

import pytest

from .test_isolation import RIGHTS, USE, denied, resource, scope, write

EDITOR = RIGHTS + ["review"]


def put(client, doc):
    return write(client, "importRevision", doc)["ref"]


def decide(p, ref, action="approve", reason="Сверены условия", **extra):
    return write(
        p,
        "review",
        {"ref": ref, "action": action, "purpose": "display", "reason": reason, **extra},
    )


def propose(p, origin, target, role, **extra):
    link = {
        "from": origin,
        "to": target,
        "role": role,
        "scope": "default",
        "basis": "Разметка редактора",
        "provenance": origin,
        **extra,
    }
    return write(
        p,
        "review",
        {
            "action": "propose",
            "link": link,
            "purpose": "display",
            "reason": "Предложение",
        },
    )["linkId"]


def card(p, ref, role="explain", fmt="text", purpose="review"):
    return p.call(
        "resolve", {"refs": [ref], "format": fmt, "role": role, "purpose": purpose}
    )["items"][0]


@pytest.fixture
def lab(clients):
    p = clients["P"]
    cid = scope(clients, "shared", EDITOR)
    common = {"collectionId": cid, "language": "ru", "rights": RIGHTS, "revision": 1}
    concept = put(
        p,
        {
            **common,
            "kind": "concept",
            "objectId": "c",
            "title": "Механика",
            "aliases": ["mechanics"],
        },
    )
    source = put(
        p, {**resource(cid), "kind": "source", "objectId": "s", "origin": "book:1"}
    )

    def knowledge(oid, title="Покой", draft=False):
        evidence = (
            []
            if draft
            else [{"source": source, "location": "p.5", "basis": "Проверено"}]
        )
        return put(
            p,
            {
                **common,
                "kind": "knowledge",
                "objectId": oid,
                "title": title,
                "knowledge": {
                    "concept": concept,
                    "statement": title,
                    "conditions": "На интервале",
                    "limits": "В системе отсчёта",
                    "knowledgeType": "rule",
                    "evidence": evidence,
                },
            },
        )

    return p, cid, source, knowledge


def test_no_evidence_no_display(lab):
    p, _cid, source, knowledge = lab
    k = knowledge("K1", draft=True)
    assert card(p, k)["item"]["coverage"]["state"] == "missing"
    assert card(p, k, purpose="display")["status"] == "unavailable"
    denied(decide, p, k, status=422)
    lid = propose(p, source, k, "evidence")
    decide(p, source, linkId=lid)
    decide(p, k)
    entry = card(p, k, purpose="display")
    assert entry["knowledge"]["evidence"][0]["source"] == source
    assert entry["item"]["coverage"]["state"] == "available"
    assert entry["item"]["decision"]["by"] == "product"
    assert (
        card(p, k, "demonstrate", "video", "display")["item"]["coverage"]["state"]
        == "missing"
    )
    assert p.call("read", {**USE, "ref": k})["text"].startswith("Покой")
    denied(decide, p, k, expectedDecisionId="stale", status=409)
    decide(p, source, "suspend", linkId=lid)
    denied(p.call, "read", {**USE, "ref": k})


@pytest.mark.parametrize("reverse", [True, False])
def test_suggestions_and_rejection(lab, reverse):
    p, cid, _source, knowledge = lab
    scene = {
        "fragmentId": "scene",
        "label": "Покой",
        "locator": {"unit": "ms", "start": 12000, "end": 18000},
        "classification": "open",
    }
    video = {**resource(cid), "objectId": "V1", "format": "video", "fragments": [scene]}
    if reverse:
        v = put(p, video)
    k = knowledge("K1")
    decide(p, k)
    if not reverse:
        v = put(p, video)
    entry = card(p, k, "demonstrate", "video")
    assert entry["item"]["coverage"]["state"] == "pending"
    rel = next(r for r in entry["relations"] if r["link"]["role"] == "demonstrate")
    ref = {**v, "fragmentId": "scene"}
    assert rel["link"]["from"] == ref
    assert propose(p, ref, k, "demonstrate") == rel["linkId"]
    decide(p, ref, "reject", "Не видны оси", linkId=rel["linkId"])
    assert put(p, video) == v
    assert propose(p, ref, k, "demonstrate") == rel["linkId"]
    review = card(p, k, "demonstrate", "video")
    assert review["item"]["coverage"]["reason"] == "Не видны оси"
    assert len([r for r in review["relations"] if r["link"]["from"] == ref]) == 1
    v2 = put(p, {**video, "revision": 2, "fragments": [{**scene, "fragmentId": "new"}]})
    assert card(p, v2, "demonstrate", "video")["item"]["coverage"]["state"] == "pending"
    assert card(p, v, "demonstrate", "video")["item"]["coverage"]["state"] == "missing"
    new = {**v2, "fragmentId": "new"}
    lid = propose(p, new, k, "demonstrate")
    decide(p, new, linkId=lid)
    assert card(p, k, "demonstrate", "video", "display")["item"]["coverage"][
        "covered"
    ] == [lid]
    assert (
        card(p, k, "explain", "video", "display")["item"]["coverage"]["state"]
        == "missing"
    )
    assert (
        card(p, k, "demonstrate", "audio", "display")["item"]["coverage"]["state"]
        == "missing"
    )


def test_merge_split_and_cycles(lab):
    p, _cid, _, knowledge = lab
    a, b, c = [knowledge(n, n) for n in ("combined", "distance", "displacement")]
    for ref in (a, b, c):
        decide(p, ref)
    for origin, target in [(a, b), (b, c)]:
        decide(p, origin, linkId=propose(p, origin, target, "prerequisite"))
    denied(decide, p, c, linkId=propose(p, c, a, "prerequisite"), status=422)
    decide(p, c, linkId=propose(p, c, a, "related"))

    def change(action, ref, **extra):
        return write(
            p,
            "review",
            {"ref": ref, "action": action, "reason": "Разные смыслы", **extra},
        )

    change("merge", a, into=b)
    assert card(p, a)["replacements"] == [b]
    denied(change, "merge", b, into=a, status=422)
    change("undo", a)
    assert card(p, a)["replacements"] == []
    change("split", a, parts=[b, c])
    entry = card(p, a)
    assert entry["replacements"] == [b, c]
    assert p.call("read", {**USE, "ref": a})["text"].startswith("combined")
    assert len([r for r in entry["history"] if r["purpose"] == "review"]) == 3


def test_translation_and_subject_visibility(lab, clients):
    p, cid, _source, knowledge = lab
    k = knowledge("K1")
    decide(p, k)
    translated = put(p, {**resource(cid), "language": "en", "title": "Rest"})
    lid = propose(p, translated, k, "translation")
    decide(p, translated, linkId=lid)
    assert len(card(p, k)["knowledge"]["evidence"]) == 1
    assert card(p, k, "translation", purpose="display")["item"]["coverage"][
        "covered"
    ] == [lid]
    write(
        p,
        "setGrant",
        {
            "collectionId": cid,
            "expectedPolicyRevision": 1,
            "recipient": {
                "application": clients["Pid"],
                "tenant": "school",
                "subject": "peer",
            },
            "rights": [],
            "ref": translated,
        },
    )
    peer = clients["P2"]
    assert card(peer, translated)["status"] == "unavailable"
    assert lid not in str(card(peer, k))
    assert (
        card(peer, k, "translation", purpose="display")["item"]["coverage"]["state"]
        == "missing"
    )
    private = scope(clients, "personal", EDITOR)
    secret = put(p, resource(private))
    denied(propose, p, secret, k, "explain", status=422)
    assert secret["collectionId"] not in str(card(peer, k))


def test_partial_criteria_and_observed_action(lab):
    p, cid, _, _ = lab
    ref = put(p, {**resource(cid), "format": "image", "title": "Список документов"})

    def criterion(name):
        return {
            "namespace": "courses",
            "skillId": "case-17",
            "revision": 1,
            "criterionId": name,
        }

    criteria = [
        criterion(x) for x in ("title", "preview", "content", "author", "retention")
    ]
    denied(propose, p, ref, criteria[0], "assess", status=422)
    for target in criteria[:2]:
        lid = propose(p, ref, target, "assess", observedAction="Проверить список")
        decide(p, ref, linkId=lid)

    def coverage(language, checks):
        request = {
            "refs": [ref],
            "format": "image",
            "role": "assess",
            "purpose": "display",
            "criteria": checks,
            "language": language,
        }
        return p.call("resolve", request)["items"][0]["item"]["coverage"]

    result = coverage("ru", criteria)
    assert result["state"] == "partial"
    assert result["covered"] == ["title", "preview"]
    assert result["missing"] == ["content", "author", "retention"]
    assert coverage("en", criteria)["state"] == "missing"
    assert coverage("ru", [{**criteria[0], "revision": 2}])["state"] == "missing"
    assert coverage("ru", [{**criteria[0], "namespace": "other"}])["state"] == "missing"


def test_visual_description_and_multi_resource_graph(lab):
    p, cid, _, knowledge = lab
    k = knowledge("K1")
    second = knowledge("K4", "Проекция скорости")
    decide(p, k)
    decide(p, second)
    for fmt, role in [
        ("text", "explain"),
        ("audio", "example"),
        ("animation", "demonstrate"),
        ("quiz", "assess"),
    ]:
        doc = {**resource(cid), "objectId": "r-" + fmt, "format": fmt}
        action = {}
        if fmt == "quiz":
            action["observedAction"] = "Показать остановку"
            doc.update(action)
        ref = put(p, doc)
        decide(p, ref, linkId=propose(p, ref, k, role, **action))
    doc = {
        **resource(cid),
        "objectId": "V1",
        "format": "video",
        "fragments": [
            {
                "fragmentId": "stop",
                "classification": "open",
                "locator": {"unit": "ms", "start": 12000, "end": 18000},
            },
            {
                "fragmentId": "axes",
                "classification": "open",
                "locator": {"unit": "ms", "start": 18000, "end": 24000},
            },
        ],
    }
    v = put(p, doc)
    for frag, target in [("stop", k), ("axes", second)]:
        part = {**v, "fragmentId": frag}
        decide(p, part, linkId=propose(p, part, target, "demonstrate"))
    assert len(card(p, v, "demonstrate", "video", "display")["relations"]) == 2
    links = card(p, k, purpose="display")["relations"]
    assert {r["link"]["from"]["objectId"] for r in links if r["link"]["to"] == k} == {
        "V1",
        "r-audio",
        "r-text",
        "r-animation",
        "r-quiz",
    }
    desc = put(
        p,
        {
            **resource(cid),
            "objectId": "desc",
            "format": "animation",
            "title": "Покой",
            "asset": {
                "kind": "inline",
                "text": "Кадры отсутствуют",
                "representation": "description",
            },
        },
    )
    row = card(p, desc, "demonstrate", "animation")
    assert row["item"]["coverage"]["state"] == "pending"
    assert "кадров" in row["item"]["coverage"]["reason"]
    denied(decide, p, desc, linkId=row["relations"][0]["linkId"], status=422)
