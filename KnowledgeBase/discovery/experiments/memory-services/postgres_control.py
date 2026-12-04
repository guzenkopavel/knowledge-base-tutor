"""Контрольный FTS-поиск. Python 3 и Docker с образом postgres:16.4-alpine."""
import json
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

CORPUS = Path(__file__).with_name("corpus.json")
IMAGE = "postgres:16.4-alpine"

# Вход — отдельно размеченные синтетические данные. Политика записи принадлежит
# вызывающему адаптеру. Базе передаются только разрешённые исходные реплики.
def allowed(row, pauses):
    for pause in pauses:
        if pause["scope"] == row["scope"]:
            for instant in (row["at"], row["received"]):
                if datetime.fromisoformat(pause["from"]) <= datetime.fromisoformat(instant) < datetime.fromisoformat(pause["before"]):
                    return False
    return True


def permitted_snapshot(corpus):
    snapshot = {}
    for row in sorted(corpus["sources"], key=lambda r: r["received"]):
        if allowed(row, corpus["paused"]) and row["received"] <= corpus["now"]:
            key = row["scope"], row["id"]
            if key not in snapshot or row["rev"] > snapshot[key]["rev"]:
                snapshot[key] = row
    for cut in corpus["withdrawals"]:
        if cut["at"] <= corpus["now"]:
            snapshot.pop((cut["scope"], cut["id"]), None)
    return snapshot


def literal(value):
    raw = json.dumps(value, ensure_ascii=False)
    assert "$fixture$" not in raw
    return "$fixture$" + raw + "$fixture$::jsonb"


def run():
    corpus = json.loads(CORPUS.read_text())
    grants = corpus["scopes"]
    rows = [{**row, **grants[row["scope"]]} for row in corpus["sources"]
            if allowed(row, corpus["paused"])]
    cuts = [{**row, **grants[row["scope"]]} for row in corpus["withdrawals"]]
    queries = [{**q, **grants[q["scope"]], "known_at": q.get("known_at", corpus["now"])}
               for q in corpus["queries"]]
    # Ожидания остаются у оценщика, SQL получает только входные поля запроса.
    inputs = [{k: v for k, v in q.items() if k not in ("want", "want_text")} for q in queries]
    sql = f"""
    CREATE TEMP TABLE docs (
      tenant text, "user" text, persona text, id text, rev int, received timestamptz, body text,
      PRIMARY KEY (tenant, "user", persona, id, rev));
    INSERT INTO docs
      SELECT tenant, "user", persona, id, rev, received, text
      FROM jsonb_to_recordset({literal(rows)}) r(
        tenant text, "user" text, persona text, id text, rev int, received timestamptz, text text)
      ORDER BY received ON CONFLICT DO NOTHING;
    SELECT json_build_object('accepted_revisions',count(*)) FROM docs;
    DELETE FROM docs d USING jsonb_to_recordset({literal(cuts)}) c(
      tenant text, "user" text, persona text, id text, at timestamptz)
      WHERE (d.tenant,d."user",d.persona,d.id)=(c.tenant,c."user",c.persona,c.id)
      AND c.at <= ({literal(corpus['now'])} #>> '{{}}')::timestamptz;
    WITH queries AS (
      SELECT * FROM jsonb_to_recordset({literal(inputs)}) q(
        id text, tenant text, "user" text, persona text, query text, by_id text, known_at timestamptz))
    SELECT json_build_object('query',q.id,'hits',coalesce((
      SELECT json_agg(json_build_object('ref',h.id||'@'||h.rev,'body',h.body)
                      ORDER BY h.score DESC,h.id) FROM (
        SELECT v.*,ts_rank_cd(to_tsvector('russian',body),plainto_tsquery('russian',q.query)) AS score
        FROM (SELECT DISTINCT ON (id) id,rev,body FROM docs d
              WHERE (d.tenant,d."user",d.persona)=(q.tenant,q."user",q.persona)
                AND d.received<=q.known_at ORDER BY id,rev DESC) v
        WHERE (q.by_id IS NOT NULL AND v.id=q.by_id)
           OR (q.by_id IS NULL AND to_tsvector('russian',body) @@ plainto_tsquery('russian',q.query))
        ORDER BY score DESC NULLS LAST,v.id LIMIT 3) h), '[]'::json)) FROM queries q;
    """
    # Кластер находится в tmpfs отдельного контейнера без сети и опубликованных портов.
    start = ('set -eu; initdb -D /tmp/pgdata -A trust >/dev/null; '
             'pg_ctl -D /tmp/pgdata -l /tmp/pg.log -o "-k /tmp -c listen_addresses=" -w start >/dev/null; '
             'exec psql -h /tmp -d postgres -XqtA -v ON_ERROR_STOP=1')
    result = subprocess.run(["docker","run","--rm","--network","none","--tmpfs","/tmp:mode=1777",
                             "--user","postgres","-i","--entrypoint","sh",IMAGE,"-c",start],
                            input=sql, text=True, capture_output=True)
    if result.returncode:
        raise SystemExit(result.stderr)
    records = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    observed = {row["query"]: row["hits"] for row in records[1:]}
    assert len(observed) == len(queries)
    expected_revisions = {(r["tenant"],r["user"],r["persona"],r["id"],r["rev"]) for r in rows}
    assert records[0]["accepted_revisions"] == len(expected_revisions)
    print(f"postgres={IMAGE} input={len(corpus['sources'])} denied={len(corpus['sources'])-len(rows)} "
          f"accepted_unique_revisions={len(expected_revisions)}")
    totals, passed = Counter(), defaultdict(int)
    for q in queries:
        hits = observed[q["id"]]
        refs = [h["ref"] for h in hits]
        if q["kind"] in ("lexical","paraphrase"):
            ok = bool(set(refs).intersection(q["want"]))
        else:
            ok = refs == q["want"]
        if "want_text" in q:
            ok = ok and bool(hits) and hits[0]["body"] == q["want_text"]
        totals[q["kind"]] += 1
        passed[q["kind"]] += int(ok)
        print(f"{q['id']}: {refs} {'OK' if ok else 'MISS'}")
    for kind, count in totals.items():
        print(f"{kind}: {passed[kind]}/{count}")
    return all(passed[k] == totals[k] for k in ("temporal","boundary"))


if __name__ == "__main__":
    raise SystemExit(0 if run() else 1)
