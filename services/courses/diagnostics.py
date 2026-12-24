"""Content-free local operator summary."""

from .storage import connect


def metrics():
    with connect() as db:
        return {
            "operations": dict(
                db.execute("SELECT state,count(*) FROM operations GROUP BY state")
            ),
            "queue": db.execute("""SELECT count(*),count(*) FILTER(WHERE available IS NULL),
                coalesce(max(extract(epoch FROM now()-created_at))::int,0)
                FROM outbox JOIN operations USING(op)""").fetchone(),
            "transfers": dict(
                db.execute("SELECT state,count(*) FROM transfers GROUP BY state")
            ),
            "cleanup": dict(
                db.execute(
                    "SELECT cleanup,count(*) FROM bindings WHERE cleanup IS NOT NULL GROUP BY cleanup"
                )
            ),
        }


def operation(op):
    with connect() as db:
        row = db.execute(
            """SELECT contract_version,generation,state,tries,reason_code,
            extract(epoch FROM coalesce(completed_at,now())-created_at)::float8
            FROM operations WHERE op=%s""",
            (op,),
        ).fetchone()
        return (
            dict(
                zip(
                    ("contract", "generation", "state", "tries", "reason", "seconds"),
                    row,
                )
            )
            if row
            else None
        )


def reconcile(op):
    # A parked step may be looked up again, never reset to its first delivery.
    with connect() as db:
        return (
            db.execute(
                """UPDATE outbox SET available=now()
          WHERE op=%s AND tries>0 AND available IS NULL AND lease IS NULL
          AND EXISTS(SELECT FROM operations WHERE operations.op=outbox.op AND state='reconciling')""",
                (op,),
            ).rowcount
            == 1
        )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("operation_id", nargs="?")
    parser.add_argument("--reconcile", action="store_true")
    args = parser.parse_args()
    if args.reconcile and not reconcile(args.operation_id):
        parser.error("Expected parked operation id")
    print(operation(args.operation_id) if args.operation_id else metrics())
