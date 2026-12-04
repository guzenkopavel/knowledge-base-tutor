"""Single-relation pilot of explicit commands, context assembly and answer generation."""
import hashlib
import json
from pathlib import Path
from urllib.error import URLError
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class Conflict(Exception):
    pass


class MemoryAdapter:
    def __init__(self, dsn, scope, engine):
        self.dsn, self.scope, self.engine = dsn, scope, engine
        with self.connect() as db:
            db.execute(Path(__file__).with_name("schema.sql").read_text())
            db.execute("INSERT INTO pilot_scopes(scope) VALUES (%s) ON CONFLICT DO NOTHING", (scope,))

    def connect(self):
        return psycopg.connect(self.dsn, row_factory=dict_row)

    def lock(self, db, *, write=False):
        clause = "FOR UPDATE" if write else "FOR SHARE"
        return db.execute("SELECT version, policy_epoch FROM pilot_scopes WHERE scope=%s " + clause,
                          (self.scope,)).fetchone()

    def apply(self, key, command):
        """Commit the revision/withdrawal and its receipt under the same scope lock."""
        digest = hashlib.sha256(json.dumps(command, sort_keys=True).encode()).hexdigest()
        with self.connect() as db:
            stamp = self.lock(db, write=True)
            prior = db.execute("SELECT digest,receipt FROM pilot_commands WHERE scope=%s AND key=%s",
                               (self.scope, key)).fetchone()
            if prior:
                if prior["digest"] != digest:
                    raise Conflict("idempotency key reused for different input")
                return prior["receipt"]
            op = command["op"]
            if op not in ("remember", "revise", "forget"):
                raise ValueError("unsupported pilot command")
            if command.get("if_version", stamp["version"]) != stamp["version"]:
                raise Conflict("version mismatch")
            if op == "remember":
                record, revision = uuid4().hex, 1
            else:
                if op == "forget" and "source" in command["target"]:
                    ref = command["target"]["source"]
                    if ref["authority"] != "service":
                        raise ValueError("unsupported source authority")
                    old = db.execute("""SELECT * FROM pilot_sources WHERE scope=%s AND source_id=%s
                        AND source_rev=%s AND text_value IS NOT NULL""", (self.scope, ref["id"], ref["rev"])).fetchone()
                else:
                    record_id = command["target"]["record_id"] if op == "forget" else command["record_id"]
                    old = db.execute("""SELECT * FROM pilot_sources WHERE scope=%s AND record_id=%s
                        AND text_value IS NOT NULL""", (self.scope, record_id)).fetchone()
                if old is None:
                    raise Conflict("source is no longer current")
                record, revision = old["record_id"], old["record_rev"] + 1
                db.execute("UPDATE pilot_sources SET text_value=NULL WHERE scope=%s AND document_id=%s",
                           (self.scope, old["document_id"]))
                self.enqueue_cleanup(db, old["document_id"])
            version = stamp["version"] + 1
            epoch = stamp["policy_epoch"] + int(op == "forget")
            receipt = {"receipt_id": uuid4().hex, "applied": "accepted", "area": "relation",
                       "stamp": {"version": version, "policy_epoch": epoch, "branch_rev": 1}}
            if op != "forget":
                basis = command["basis"]["inline"]
                # The normalized explicit value is what can be passed to the model.
                value = command["fact"]["value"]
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("this pilot accepts non-empty text facts")
                db.execute("""INSERT INTO pilot_sources(scope,record_id,record_rev,source_id,source_rev,
                    document_id,text_value) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (self.scope, record, revision, basis["id"], basis["rev"], uuid4().hex, value))
                receipt.update(record_id=record, record_rev=revision,
                               source={"authority":"service", "id":basis["id"], "rev":basis["rev"]})
            db.execute("UPDATE pilot_scopes SET version=%s,policy_epoch=%s WHERE scope=%s",
                       (version, epoch, self.scope))
            db.execute("INSERT INTO pilot_commands VALUES (%s,%s,%s,%s)",
                       (self.scope, key, digest, Jsonb(receipt)))
            return receipt

    def enqueue_cleanup(self, db, document_id):
        db.execute("INSERT INTO pilot_cleanup VALUES (%s) ON CONFLICT DO NOTHING", (document_id,))

    def sources(self, db):
        return db.execute("""SELECT document_id,record_id,record_rev,source_id,source_rev,text_value
            FROM pilot_sources WHERE scope=%s AND text_value IS NOT NULL ORDER BY record_id""",
            (self.scope,)).fetchall()

    def build_summary(self):
        # Give this immutable snapshot its own bank, containing precisely these active inputs.
        with self.connect() as db:
            version = self.lock(db)["version"]
            rows = self.sources(db)
        bank_id = self.engine.build_summary(rows)
        with self.connect() as db:
            if self.lock(db, write=True)["version"] != version:
                return False
            db.execute("""INSERT INTO pilot_summaries VALUES (%s,%s,%s)
                ON CONFLICT (scope,version) DO UPDATE SET bank_id=excluded.bank_id""",
                       (self.scope, version, bank_id))
        return True

    def prepare_context(self, query, minimum=0):
        try:
            candidates = self.engine.recall(query)
        except (URLError, TimeoutError):
            candidates = []
        # Reading the model text may race a command. Recheck its original version afterwards.
        with self.connect() as db:
            current = self.lock(db)["version"]
            cached = db.execute("SELECT version,bank_id FROM pilot_summaries WHERE scope=%s AND version=%s",
                                (self.scope, current)).fetchone()
        try:
            summary = self.engine.summary(cached["bank_id"]) if cached else None
        except (URLError, TimeoutError):
            summary = None
        with self.connect() as db:
            stamp = self.lock(db)
            if stamp["version"] < minimum:
                raise Conflict("read barrier not available")
            rows = self.sources(db)
            by_id = {r["document_id"]: r for r in rows}
            # Backend hits only rank current, locally resolved source text. Unknown, retired,
            # and derived hits with no current source never supply text to the answer.
            order = list(dict.fromkeys(i for i in candidates if i in by_id))
            order.extend(i for i in by_id if i not in order)
            blocks = [{"kind": "fact", "text": by_id[i]["text_value"], "refs": [i]} for i in order]
            if summary and cached["version"] == stamp["version"]:
                blocks.append({"kind": "summary", "text": summary, "refs": list(by_id)})
            return {"version": stamp["version"], "blocks": blocks,
                    "rendered": [b["text"] for b in blocks]}

    def answer(self, query, minimum=0):
        for _ in range(3):
            context = self.prepare_context(query, minimum)
            answer = self.engine.generate(query, context["rendered"])
            with self.connect() as db:
                if self.lock(db)["version"] == context["version"]:
                    return {"answer": answer, "context": context}
        raise Conflict("context changed during generation")

    def start_retain(self, record_id):
        with self.connect() as db:
            self.lock(db)
            row = db.execute("""SELECT document_id,text_value FROM pilot_sources WHERE scope=%s
                AND record_id=%s AND text_value IS NOT NULL""", (self.scope, record_id)).fetchone()
            if row is None:
                raise Conflict("retired record")
            # The worker ID and immutable document ID are durable before submitting to Hindsight.
            job = str(uuid4())
            db.execute("INSERT INTO pilot_retains(job_id,scope,document_id) VALUES (%s,%s,%s)",
                       (job, self.scope, row["document_id"]))
        self.engine.submit(job, row["document_id"], row["text_value"])
        return job

    def finish_retain(self, job):
        self.engine.wait_for(job)
        with self.connect() as db:
            self.lock(db, write=True)
            row = db.execute("""SELECT j.document_id,s.text_value IS NOT NULL AS live
                FROM pilot_retains j JOIN pilot_sources s USING (scope,document_id)
                WHERE j.scope=%s AND job_id=%s""", (self.scope, job)).fetchone()
            if row is None:
                raise Conflict("unknown job")
            if not row["live"]:
                self.enqueue_cleanup(db, row["document_id"])
            db.execute("UPDATE pilot_retains SET published=%s WHERE scope=%s AND job_id=%s",
                       (row["live"], self.scope, job))
            return row["live"]

    def cleanup(self):
        removed = []
        with self.connect() as db:
            self.lock(db, write=True)
            rows = db.execute("""SELECT c.document_id FROM pilot_cleanup c JOIN pilot_sources s
                USING (document_id) WHERE s.scope=%s AND s.text_value IS NULL""", (self.scope,)).fetchall()
            for row in rows:
                self.engine.erase(row["document_id"])
                db.execute("DELETE FROM pilot_cleanup WHERE document_id=%s", (row["document_id"],))
                removed.append(row["document_id"])
        return removed
