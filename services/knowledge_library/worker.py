"""Lease one Library operation at a time. No external paid provider in this pilot."""

import argparse
import os
import time
from dataclasses import dataclass
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import budget, catalog, graph, wire
from .auth import Failure
from .deeptutor import POLICY


@dataclass(frozen=True)
class Receipt:
    key: str
    id: str
    cost: int
    candidate: dict


@dataclass
class SyntheticProvider:
    """Local ledger with independent commit and explicit, controllable failure modes.

    Price includes all components of the job. Delayed receipts cannot trigger retries.
    Textual descriptions of planned media never claim an audio/video asset exists.
    """

    dsn: str
    prices: tuple[int | None, ...] = (60, 40)
    text: str = "Материал для редакторской проверки"
    lose_response: bool = False
    hide_receipt: bool = False
    charge: int | None = None

    def quote(self, request):
        if request["policy"] == POLICY and request["task"] == "extract":
            return 0
        if not self.prices or any(type(p) is not int or p < 0 for p in self.prices):
            return None
        return sum(self.prices)

    def send(self, key, request, upper):
        amount = self.charge if self.charge is not None else upper
        if not 0 <= amount <= upper:
            raise ValueError("provider would exceed the approved quote")
        if request["policy"] == POLICY:
            from .deeptutor.provider import candidate as prepare

            candidate = prepare(self.dsn, key, request, self.text)
            if "error" in candidate:
                amount = 0
        else:
            candidate = {"text": self.text}
        with psycopg.connect(self.dsn) as db:
            row = db.execute(
                """INSERT INTO library_synthetic_provider
              (provider_key,receipt,cost,candidate,visible) VALUES (%s,%s,%s,%s,%s)
              ON CONFLICT (provider_key) DO NOTHING RETURNING receipt,cost,candidate""",
                (key, uuid4().hex, amount, Jsonb(candidate), not self.hide_receipt),
            ).fetchone()
        if self.lose_response or self.hide_receipt:
            raise TimeoutError("synthetic lost response")
        return Receipt(key, *row) if row else self.lookup(key)

    def lookup(self, key):
        with psycopg.connect(self.dsn) as db:
            row = db.execute(
                """SELECT receipt,cost,candidate FROM library_synthetic_provider
                              WHERE provider_key=%s AND visible""",
                (key,),
            ).fetchone()
        return Receipt(key, *row) if row else None

    def reveal(self, key):
        with psycopg.connect(self.dsn) as db:
            db.execute(
                "UPDATE library_synthetic_provider SET visible=true WHERE provider_key=%s",
                (key,),
            )


def _locked(db, work_id):
    with db.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            "SELECT * FROM library_work WHERE id=%s FOR UPDATE", (work_id,)
        ).fetchone()


def _mark(db, work, state, reason=None, delay=0):
    db.execute(
        """UPDATE library_work SET state=%s,reason=%s,
         available_at=clock_timestamp()+%s*interval '1 second' WHERE id=%s""",
        (state, reason, delay, work["id"]),
    )


def _expire(db, work):
    if work["reserved"]:
        budget.adjust(db, work, -work["reserved"])
        db.execute("UPDATE library_work SET reserved=0 WHERE id=%s", (work["id"],))
    db.execute("UPDATE library_work SET candidate=NULL WHERE id=%s", (work["id"],))
    _mark(db, work, "stale", "input_changed")


def claim(dsn, provider, *, work_id=None, lease_seconds=60):
    """Reserve before dispatch. Retried leases retain the original provider key."""
    with psycopg.connect(dsn) as db:
        row = db.execute(
            """SELECT id FROM library_work
            WHERE state IN ('accepted','deferred','running','unknown')
              AND available_at<=clock_timestamp() AND (%s::text IS NULL OR id=%s)
            ORDER BY available_at,id LIMIT 1 FOR UPDATE SKIP LOCKED""",
            (work_id, work_id),
        ).fetchone()
        if not row:
            return None
        work = _locked(db, row[0])
        if not work["dispatch_started"]:
            if not budget.current(db, work):
                _expire(db, work)
                return None
            if work["state"] != "running":
                quote = provider.quote(work["request"])
                if type(quote) is not int or not 0 <= quote <= 9007199254740991:
                    _mark(db, work, "deferred", "price_unknown", 30)
                    return None
                if not budget.adjust(db, work, quote):
                    _mark(db, work, "deferred", "insufficient_budget", 30)
                    return None
                db.execute(
                    "UPDATE library_work SET reserved=%s WHERE id=%s",
                    (quote, work["id"]),
                )
        db.execute(
            """UPDATE library_work SET generation=generation+1,reason=NULL,state='running',
              available_at=clock_timestamp()+%s*interval '1 second' WHERE id=%s""",
            (lease_seconds, work["id"]),
        )
        return _locked(db, work["id"])


def _live(db, work, lease):
    return (
        work["generation"] == lease["generation"]
        and work["state"] == "running"
        and db.execute(
            "SELECT available_at>clock_timestamp() FROM library_work WHERE id=%s",
            (work["id"],),
        ).fetchone()[0]
    )


def start_dispatch(dsn, lease):
    """Commit the intent independently. Never send if a prior lease crossed this boundary."""
    with psycopg.connect(dsn) as db:
        work = _locked(db, lease["id"])
        if not _live(db, work, lease) or work["dispatch_started"]:
            return False
        if not budget.current(db, work):
            _expire(db, work)
            return False
        db.execute(
            "UPDATE library_work SET dispatch_started=true WHERE id=%s", (lease["id"],)
        )
        return True


def settle(dsn, lease, receipt):
    """A stale lease can report accounting evidence, never publish a result."""
    with psycopg.connect(dsn) as db:
        work = _locked(db, lease["id"])
        if (
            not work["dispatch_started"]
            or work["provider_key"] != receipt.key
            or work["provider_receipt"] is not None
        ):
            return
        if type(receipt.cost) is not int or not 0 <= receipt.cost <= work["reserved"]:
            raise ValueError("invalid supplier charge")
        if not budget.adjust(db, work, -work["reserved"], receipt.cost):
            raise RuntimeError("reserved budget unavailable")
        db.execute(
            """UPDATE library_work SET reserved=0,charged=%s,
                     provider_receipt=%s,candidate=%s WHERE id=%s""",
            (receipt.cost, receipt.id, Jsonb(receipt.candidate), work["id"]),
        )


def _draft(db, actor, work):
    request = work["request"]
    target = request.get("criterion") or request.get("target") or request["inputs"][0]
    rights = set(work["authority"]["grants"])
    for _, allowed in work["authority"]["inputs"]:
        rights.intersection_update(allowed)
    if not {"discover", "store"} <= rights:
        raise Failure(403, "forbidden")
    fmt = request["format"]
    representation = (
        "original" if fmt in {"text", "quiz", "document"} else "description"
    )
    content = work["candidate"]
    if not isinstance(content, dict) or not isinstance(content.get("text"), str):
        raise Failure(422, "invalid_request")
    doc = {
        "collectionId": work["collection"],
        "objectId": "draft-" + work["id"],
        "revision": 1,
        "kind": "resource",
        "title": "Черновик · " + request["task"],
        "language": request["language"],
        "format": fmt,
        "rights": sorted(rights - {"import", "review", "enrich", "evaluate"}),
        "dependencies": request["inputs"],
        "fragments": [],
        "asset": {
            "kind": "inline",
            "text": content["text"],
            "representation": representation,
        },
    }
    if "observedAction" in content:
        doc["observedAction"] = content["observedAction"]
    if request["policy"] == POLICY:
        doc["origin"] = content["origin"]
        if "representation" in content:
            doc["asset"]["representation"] = content["representation"]
        if (
            request["role"] == "demonstrate"
            and doc["asset"]["representation"] != "original"
        ):
            raise Failure(422, "invalid_request")
    if not wire.validator("Import").is_valid(doc):
        raise Failure(422, "invalid_request")
    ref = catalog.ingest(db, actor, doc)["ref"]
    link = {
        "from": ref,
        "to": target,
        "role": request["role"],
        "scope": "default",
        "basis": "Проверить новую версию и её условия",
        "provenance": request["inputs"][0],
    }
    if "observedAction" in doc:
        link["observedAction"] = doc["observedAction"]
    graph._check_link(db, actor, link)
    lid = graph._propose(
        db, actor, link, request["purpose"], "Требуется независимая проверка"
    )
    return ref, lid


def attach(dsn, lease):
    """Admit a private candidate to editorial review, never directly to a learner."""
    with psycopg.connect(dsn) as db:
        db.execute(
            "SELECT id FROM collections WHERE id=%s FOR UPDATE", (lease["collection"],)
        )
        work = _locked(db, lease["id"])
        if not _live(db, work, lease) or not work["provider_receipt"]:
            return
        if not budget.current(db, work):
            _expire(db, work)
            return
        try:
            with db.transaction():
                ref, lid = _draft(db, budget.requester(db, work), work)
        except Failure:
            _mark(db, work, "rejected", "invalid_candidate")
            return
        db.execute(
            "UPDATE library_work SET result=%s,candidate=%s WHERE id=%s",
            (Jsonb(ref), Jsonb({**work["candidate"], "linkId": lid}), work["id"]),
        )
        _mark(db, work, "review")


def _ready_to_send(dsn, lease):
    # The dispatch marker is already committed. An intervening revoke or cancel
    # can still abort this first and only call without holding locks over I/O.
    with psycopg.connect(dsn) as db:
        work = _locked(db, lease["id"])
        if not _live(db, work, lease) or work["provider_receipt"]:
            return False
        if not budget.current(db, work):
            _expire(db, work)
            return False
        return True


def run_lease(dsn, provider, lease):
    key = lease["provider_key"]
    if lease["provider_receipt"]:
        attach(dsn, lease)
        return
    try:
        if lease["dispatch_started"]:
            receipt = provider.lookup(key)
        elif start_dispatch(dsn, lease) and _ready_to_send(dsn, lease):
            receipt = provider.send(key, lease["request"], lease["reserved"])
        else:
            return
    except (TimeoutError, ConnectionError):
        receipt = None
    if receipt is None:
        with psycopg.connect(dsn) as db:
            work = _locked(db, lease["id"])
            if _live(db, work, lease) and not work["provider_receipt"]:
                _mark(db, work, "unknown", "awaiting_receipt", 10)
        return
    settle(dsn, lease, receipt)
    attach(dsn, lease)


def tick(provider=None, *, dsn=None, work_id=None):
    dsn = dsn or os.environ["KNOWLEDGE_LIBRARY_DSN"]
    provider = provider or SyntheticProvider(dsn)
    lease = claim(dsn, provider, work_id=work_id)
    if lease:
        run_lease(dsn, provider, lease)
        return True
    return False


def main():
    parser = argparse.ArgumentParser(
        description="Library local synthetic enrichment worker"
    )
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    while True:
        did_work = tick()
        if args.once:
            return
        if not did_work:
            time.sleep(1)


if __name__ == "__main__":
    main()
