"""Durable catalog instances and variants. Callers own the transaction.

Authorization and resolution are server ports. A resolver must recheck the
underlying Library permission for the requested purpose on every call.
"""

from dataclasses import replace

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..storage import digest, uid
from . import tool_catalog as catalog
from . import tool_release


def _row(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchone()


def _check(condition, code="version_conflict"):
    if not condition:
        raise Failure(409, code)


def _owner(ctx):
    return digest(list(ctx.owner))


def _permit(authorize, ctx, operation):
    if authorize(ctx, operation) is not True:
        raise Failure(403, "action_denied")


def _scope(row, ctx):
    _check(
        row
        and row["owner"] == _owner(ctx)
        and row["enrollment"] == ctx.enrollment
        and row["generation"] == ctx.generation
        and row["edition"] == ctx.edition
        and row["task"] == ctx.task
        and row["criterion"] == ctx.criterion
        and row["public_data"]["mode"] == ctx.mode
    )


def _source(db, ctx, ref, resolve, purpose):
    _check(
        isinstance(ref, dict)
        and set(ref) == {"id", "revision", "digest"}
        and isinstance(ref["id"], str)
    )
    variant = _row(db, "SELECT * FROM learning_tool_variants WHERE id=%s", (ref["id"],))
    if not variant:
        source = resolve(ref, purpose)
    else:
        _check(
            variant["owner"] == _owner(ctx)
            and ref["revision"] == 1
            and ref["digest"] == digest(variant["data"])
        )
        base = variant["base_ref"]
        _check(
            not _row(
                db, "SELECT id FROM learning_tool_variants WHERE id=%s", (base["id"],)
            )
        )
        catalog.validate_source(base, resolve(base, purpose))
        source = variant["data"]
    catalog.validate_source(ref, source)
    return source


def _compile(db, ctx, ref, proposal, resolve, authorize):
    _permit(authorize, ctx, "compile")
    source = _source(db, ctx, ref, resolve, "teach")
    if ctx.mode == "assessment":
        # Only the independent evaluator can resolve this reference.
        key = resolve(ctx.evaluation_ref, "evaluate") if ctx.evaluation_ref else None
        name = proposal.get("id") if isinstance(proposal, dict) else None
        template = catalog.TEMPLATES.get(name) if isinstance(name, str) else None
        _check(
            template
            and isinstance(key, dict)
            and key.get("criterion") == ctx.criterion
            and key.get("source") == ref
            and key.get("rule") == template.rule,
            "assessment_not_approved",
        )
    seen = {
        r[0]
        for r in db.execute(
            """SELECT DISTINCT i.semantic FROM learning_tool_instances i
        JOIN learning_tool_deliveries d ON d.instance=i.id WHERE i.owner=%s""",
            (_owner(ctx),),
        )
    }
    result = catalog.compile(ref, source, proposal, ctx, seen=seen)
    _permit(authorize, ctx, "compile")
    return result


def reserved(db, owner, semantic, exclude=None):
    """An unbound, never delivered proposal is not a learner's assessment."""
    return bool(
        db.execute(
            """SELECT 1 FROM learning_tool_instances i WHERE i.owner=%s AND i.semantic=%s
        AND (%s::text IS NULL OR i.id<>%s) AND (
          EXISTS(SELECT 1 FROM learning_tool_deliveries d WHERE d.instance=i.id)
          OR (i.public_data->>'mode'='assessment' AND NOT EXISTS(
            SELECT 1 FROM learning_lesson_presentations p
            JOIN learning_mastery_commands c ON c.id=p.command
            WHERE p.instance=i.id AND p.question_id IS NULL
            AND coalesce(p.context->>'attemptId','')=''
            AND c.status IN ('confirmed','rejected','review')
            AND NOT EXISTS(SELECT 1 FROM learning_lesson_presentation_observations o WHERE o.presentation=p.id)
          ))
        ) LIMIT 1""",
            (owner, semantic, exclude, exclude),
        ).fetchone()
    )


def create(db, ctx, ref, proposal, key, *, resolve, authorize):
    """Pin one composition. The same key cannot purchase or create it twice."""
    _check(isinstance(key, str) and 0 < len(key) <= 128)
    _permit(authorize, ctx, "create")
    owner = _owner(ctx)
    fingerprint = digest(
        [
            owner,
            ctx.enrollment,
            ctx.generation,
            ctx.edition,
            ctx.task,
            ctx.criterion,
            ctx.mode,
            ref,
            proposal,
        ]
    )
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 41))", (owner + key,))
    old = _row(
        db,
        "SELECT * FROM learning_tool_operations WHERE owner=%s AND key=%s",
        (owner, key),
    )
    if old:
        if old["fingerprint"] != fingerprint:
            raise Failure(409, "key_conflict")
        return read(db, ctx, old["instance"], resolve=resolve, authorize=authorize)
    compiled = _compile(db, ctx, ref, proposal, resolve, authorize)
    if ctx.mode == "assessment":
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,43))",
            (digest([owner, compiled["semantic"]]),),
        )
        _check(not reserved(db, owner, compiled["semantic"]), "fresh_task_required")
    ident = uid()
    db.execute(
        """INSERT INTO learning_tool_instances
        (id,owner,enrollment,generation,edition,task,criterion,fingerprint,semantic,source_ref,
         proposal,public_data,verification) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            ident,
            owner,
            ctx.enrollment,
            ctx.generation,
            ctx.edition,
            ctx.task,
            ctx.criterion,
            fingerprint,
            compiled["semantic"],
            Jsonb(ref),
            Jsonb(proposal),
            Jsonb(compiled["public"]),
            Jsonb(compiled["private"]),
        ),
    )
    db.execute(
        "INSERT INTO learning_tool_operations VALUES(%s,%s,%s,%s)",
        (owner, key, fingerprint, ident),
    )
    return {"id": ident, "version": compiled["digest"], "public": compiled["public"]}


def read(db, ctx, ident, *, resolve, authorize):
    _permit(authorize, ctx, "read")
    row = _row(db, "SELECT * FROM learning_tool_instances WHERE id=%s", (ident,))
    _scope(row, ctx)
    publication = row["public_data"].get("_publication")
    if publication:
        pinned = _row(
            db,
            "SELECT * FROM learning_tool_publications WHERE id=%s AND revision=%s",
            (publication["id"], publication["revision"]),
        )
        _check(
            pinned
            and pinned["source_ref"] == row["source_ref"]
            and pinned["proposal"]["composition"] == row["proposal"]
        )
        _check(
            resolve.publication(pinned["proposal"]["library"])
            == tool_release.payload(row["source_ref"], row["proposal"])
        )
        _source(db, ctx, row["source_ref"], resolve, "publish")
    # Recheck the pinned source and current policy without changing the work.
    source = _source(db, ctx, row["source_ref"], resolve, "teach")
    compiled = catalog.compile(
        row["source_ref"],
        source,
        row["proposal"],
        replace(ctx, capabilities=catalog.all_capabilities()),
        seen=(),
    )  # Existing work retains its original admission.
    stable = lambda public: {
        k: v for k, v in public.items() if k not in {"capabilities", "_publication"}
    }
    _check(
        compiled["semantic"] == row["semantic"]
        and stable(compiled["public"]) == stable(row["public_data"])
        and compiled["private"] == row["verification"]
    )
    if ctx.mode == "assessment":
        key = resolve(ctx.evaluation_ref, "evaluate")
        _check(
            isinstance(key, dict)
            and key.get("criterion") == ctx.criterion
            and key.get("source") == row["source_ref"]
            and key.get("rule") == compiled["private"]["rule"],
            "assessment_not_approved",
        )
    _permit(authorize, ctx, "read")
    return {
        "id": ident,
        "version": compiled["digest"],
        "public": catalog.project_capabilities(compiled["public"], ctx.capabilities),
    }


def observe(db, ctx, ident, key, receipt, *, authorize, resolve):
    """Record actual delivery separately from preparation and learner input."""
    _permit(authorize, ctx, "observe")
    row = _row(
        db, "SELECT * FROM learning_tool_instances WHERE id=%s FOR UPDATE", (ident,)
    )
    _scope(row, ctx)
    read(db, ctx, ident, resolve=resolve, authorize=authorize)
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,43))",
        (digest([_owner(ctx), row["semantic"]]),),
    )
    _check(
        isinstance(key, str)
        and 0 < len(key) <= 128
        and isinstance(receipt, dict)
        and set(receipt) == {"kind", "tools"}
        and isinstance(receipt["kind"], str)
        and receipt["kind"] in {"shown", "played", "interrupted", "unknown"}
        and isinstance(receipt["tools"], list)
        and receipt["tools"]
        and all(isinstance(t, str) for t in receipt["tools"])
        and len(set(receipt["tools"])) == len(receipt["tools"])
        and set(receipt["tools"]) <= {t["id"] for t in row["proposal"]["tools"]}
    )
    fp = digest(receipt)
    old = _row(
        db,
        "SELECT fingerprint FROM learning_tool_deliveries WHERE instance=%s AND key=%s",
        (ident, key),
    )
    if old:
        if old["fingerprint"] != fp:
            raise Failure(409, "key_conflict")
    else:
        db.execute(
            "INSERT INTO learning_tool_deliveries(instance,key,fingerprint,receipt) VALUES(%s,%s,%s,%s)",
            (ident, key, fp, Jsonb(receipt)),
        )
    return {"id": ident, "recorded": True}


def independent(db, ctx, ident, *, authorize, resolve):
    """Check evidence before confirmation. Existing work remains reopenable."""
    _permit(authorize, ctx, "evaluate")
    row = _row(db, "SELECT * FROM learning_tool_instances WHERE id=%s", (ident,))
    _scope(row, ctx)
    if ctx.mode != "assessment":
        return False
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,43))",
        (digest([_owner(ctx), row["semantic"]]),),
    )
    read(db, ctx, ident, resolve=resolve, authorize=authorize)
    return not db.execute(
        """SELECT 1 FROM learning_tool_instances i JOIN learning_tool_deliveries d
        ON d.instance=i.id WHERE i.owner=%s AND i.semantic=%s AND i.id<>%s LIMIT 1""",
        (_owner(ctx), row["semantic"], ident),
    ).fetchone()


def propose_variant(db, ctx, base, template, raw, *, resolve, authorize):
    """Register bounded data locally. No model or paid operation is invoked."""
    _permit(authorize, ctx, "propose")
    _check(isinstance(base, dict) and isinstance(base.get("id"), str))
    _check(
        not _row(db, "SELECT id FROM learning_tool_variants WHERE id=%s", (base["id"],))
    )
    original = _source(db, ctx, base, resolve, "teach")
    _check(original["kind"] == "motion.linear")
    _, source = catalog.candidate(template, raw)
    ident = "variant-" + digest([_owner(ctx), base, template, source])
    ref = {"id": ident, "revision": 1, "digest": digest(source)}
    db.execute(
        """INSERT INTO learning_tool_variants(id,owner,base_ref,template,data,fingerprint)
        VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING""",
        (ident, _owner(ctx), Jsonb(base), template, Jsonb(source), ref["digest"]),
    )
    _permit(authorize, ctx, "propose")
    return ref


def publish(
    db,
    ctx,
    ident,
    expected,
    ref,
    proposal,
    *,
    resolve,
    authorize,
    approve,
    library_release,
):
    """Rebuild a shared description from approved sources without personal work."""
    _permit(authorize, ctx, "publish")
    _check(
        isinstance(ident, str)
        and 0 < len(ident) <= 128
        and type(expected) is int
        and expected >= 0
    )
    _check(
        isinstance(proposal, dict)
        and ctx.publisher
        and not ctx.private_source
        and ctx.mode == "training"
        and "selection" not in proposal
    )
    _check(
        callable(approve) and approve(ctx, ref, digest(proposal)) is True,
        "publication_denied",
    )
    _check(
        resolve.publication(library_release) == tool_release.payload(ref, proposal),
        "publication_denied",
    )
    _check(
        not _row(db, "SELECT id FROM learning_tool_variants WHERE id=%s", (ref["id"],))
    )
    source = _source(db, ctx, ref, resolve, "publish")
    compiled = catalog.compile_public(ref, source, proposal, ctx)
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,42))", (ident,))
    old = _row(
        db,
        "SELECT revision,owner FROM learning_tool_publications WHERE id=%s ORDER BY revision DESC LIMIT 1",
        (ident,),
    )
    _check(
        (not old and expected == 0)
        or (old and old["revision"] == expected and old["owner"] == _owner(ctx))
    )
    revision = expected + 1
    db.execute(
        """INSERT INTO learning_tool_publications(id,revision,owner,source_ref,proposal,fingerprint)
        VALUES(%s,%s,%s,%s,%s,%s)""",
        (
            ident,
            revision,
            _owner(ctx),
            Jsonb(ref),
            Jsonb({"composition": proposal, "library": library_release}),
            digest([ref, proposal, compiled["semantic"], library_release]),
        ),
    )
    _permit(authorize, ctx, "publish")
    return {"id": ident, "revision": revision}


def use_publication(db, ctx, ident, revision, key, *, resolve, authorize):
    """Rebuild a shared description with this learner's own grants and work."""
    _permit(authorize, ctx, "use_publication")
    row = _row(
        db,
        "SELECT * FROM learning_tool_publications WHERE id=%s AND revision=%s",
        (ident, revision),
    )
    _check(row)
    ref, proposal = row["source_ref"], row["proposal"]["composition"]
    library_release = row["proposal"]["library"]
    _check(resolve.publication(library_release) == tool_release.payload(ref, proposal))
    _check(
        not _row(db, "SELECT id FROM learning_tool_variants WHERE id=%s", (ref["id"],))
    )
    source = _source(db, ctx, ref, resolve, "teach")
    _source(db, ctx, ref, resolve, "publish")
    _, semantic = catalog.validate_source(ref, source)
    _check(row["fingerprint"] == digest([ref, proposal, semantic, library_release]))
    result = create(
        db,
        ctx,
        ref,
        proposal,
        digest(["publication", ident, revision, key]),
        resolve=resolve,
        authorize=authorize,
    )
    db.execute(
        """UPDATE learning_tool_instances SET public_data=public_data || %s
                  WHERE id=%s AND NOT (public_data ? '_publication')""",
        (Jsonb({"_publication": {"id": ident, "revision": revision}}), result["id"]),
    )
    return result
