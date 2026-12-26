"""AC-26/28/38. Reports use original exposures, never copies of transferred credits."""

import os
from contextlib import nullcontext

import pytest
from pydantic import ValidationError

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.programs import programs
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import assessment
from services.courses.learning import effectiveness as effects
from services.courses.learning.port import Observation
from services.courses.storage import J, connect

PLAN = effects.Study(
    edition="cohort",
    step="practice",
    placement="practice-worksheet",
    criterion="visibility",
    baseline="incorrect",
    assessment="homework",
    transfer="transfer",
    review="repeat",
)


def test_scopes_and_uncertainty():
    with pytest.raises(ValidationError):
        effects.Study(**PLAN.model_dump(), teacher="persona")
    assert effects._aggregate([]) == {"state": "unmeasured"}
    assert effects._aggregate([(None, None)] * 4) == {"state": "insufficient"}
    assert effects._metric([True, None, False]) == {"state": "insufficient"}


def cohort(db, scope, teacher, *, placement=None, published=None):
    manifest = published[1] if published else programs()["mobile-appsec"]
    if placement is not None:
        manifest["placements"][PLAN.placement] = placement
    if not published:
        manifest["steps"]["repeat"] = dict(
            manifest["steps"]["homework"],
            mode="review",
            variant={"id": "repeat", "revision": 1},
        )
    rev = manifest["criteria"]["visibility"]["criterion"]["revision"]
    for edition in (() if published else ("cohort", "next")):
        db.execute(
            "INSERT INTO learning_editions VALUES(%s,%s,%s,'mobile-appsec',%s,'digest',%s,'{}',now())",
            (*scope, edition, edition, J(manifest)),
        )
    edition_id = published[0] if published else "cohort"
    db.execute(
        "INSERT INTO accounts(app_id,tenant_id,subject_id,grants) SELECT %s,%s,'person'||i,'{learn}' FROM generate_series(1,20) i",
        scope,
    )
    db.execute(
        """
    INSERT INTO learning_enrollments(id,app_id,tenant_id,subject_id,edition_id,teacher,stage,state)
    SELECT 'e'||i,%s,%s,'person'||i,%s,%s,'feedback','{}' FROM generate_series(1,20) i
    """,
        (*scope, edition_id, teacher),
    )
    for step_id, count, passed, days in (
        ("proposal", 20, 0, 10),
        ("practice", 20, 0, 9),
        ("homework", 16, 12, 8),
        ("transfer", 10, 5, 7),
        ("repeat", 8, 6, 1),
    ):
        step = manifest["steps"][step_id]
        db.execute(
            """INSERT INTO learning_attempts
            (id,enrollment,step,variant,variant_revision,family,mode,subject_type,evaluation_ref,criteria,assistance,context,closed,created)
            SELECT %s::text||i,'e'||i,%s,%s,1,%s,%s,'appsec.v1','prompt',%s,%s,%s,true,
            now()-%s*interval '1 day' FROM generate_series(1,%s) i""",
            (
                step_id,
                step_id,
                step["variant"]["id"],
                step_id,
                step["mode"],
                J({"visibility": rev}),
                J(
                    {"visibility": [PLAN.placement, "preview-hint"]}
                    if step_id == "practice"
                    else {}
                ),
                J({"method": step["method"], "recommended": step["placements"]}),
                days,
                count,
            ),
        )
        if step_id == "practice":
            placement = manifest["placements"][PLAN.placement]
            db.execute(
                """INSERT INTO learning_presentations SELECT id,%s,%s,%s,%s,family,'{visibility}',created
                FROM learning_attempts WHERE step='practice'""",
                (PLAN.placement, teacher, J(step["method"]), J(placement["resource"])),
            )
    db.execute("""INSERT INTO learning_effect_consent
        SELECT attempt,placement,1,true,'useful' FROM learning_presentations""")
    db.execute("""INSERT INTO learning_work(attempt,revision,parts,attachments,input,confirmed,edits)
        SELECT id,1,'{}','{}','text',true,'{}' FROM learning_attempts WHERE mode<>'training'""")
    db.execute("""INSERT INTO learning_operations SELECT a.id,e.app_id,e.tenant_id,e.subject_id,a.id,a.id,'{}'
        FROM learning_attempts a JOIN learning_enrollments e ON e.id=a.enrollment""")
    db.execute(
        """INSERT INTO learning_submissions
        SELECT a.id,a.id,1,a.id,CASE WHEN a.id='homework3' THEN '{}'::jsonb
        ELSE jsonb_build_object('teacher',e.teacher) END,a.created
        FROM learning_attempts a JOIN learning_enrollments e ON e.id=a.enrollment
        WHERE a.mode<>'training'"""
    )
    db.execute(
        """INSERT INTO learning_observations(id,submission,criterion,revision,observation)
        SELECT id,id,'visibility',%s,'{}' FROM learning_submissions""",
        (rev,),
    )
    db.execute("""INSERT INTO decision_revisions(observation,revision,decision,status,reason)
        SELECT o.id,1,jsonb_build_object('criterionId','visibility','part','part','revision',o.revision,
        'assistance','[]'::jsonb,'uncertain',false,'reason','initial',
        'level',case when substr(a.enrollment,2)::int <= case a.step when 'homework' then 12
          when 'transfer' then 5 when 'repeat' then 6 else 0 end then 'complete' else 'incorrect' end),
        'current','initial' FROM learning_observations o JOIN learning_attempts a ON a.id=o.id""")
    if published:
        db.execute("""INSERT INTO learning_credits SELECT 'homework1',1,'e1','visibility',false""")
        return rev
    db.execute("""INSERT INTO learning_enrollments(id,app_id,tenant_id,subject_id,edition_id,teacher,stage,state)
        SELECT 'prior',app_id,tenant_id,subject_id,'next',teacher,'complete','{}' FROM learning_enrollments WHERE id='e1'""")
    db.execute(
        """INSERT INTO learning_credits SELECT 'homework1',1,e,'visibility',false FROM unnest(ARRAY['e1','prior']) e"""
    )
    return rev


@pytest.mark.skipif(
    os.getenv("LEARNING_LAB_TEST") != "1", reason="Requires isolated PostgreSQL"
)
def test_live_decisions_and_revocations(monkeypatch):
    old = os.environ.copy()
    try:
        bootstrap("effectiveness-tests")
        with connect() as db, db.transaction(force_rollback=True):
            monkeypatch.setattr(effects, "connect", lambda: nullcontext(db))
            actors = seed()["actors"]
            scope = ("a", actors["learner"]["tenant_id"])
            author = authorize(db, *scope, "author", 1)
            teacher = authorize(db, *scope, actors["teacher"]["subject_id"], 1)
            rev = cohort(db, scope, teacher.subject)
            participant = authorize(db, *scope, "person1", 1)

            class Access:
                allowed = True

                def inspect(self, placements):
                    return {pid: self.allowed for pid in placements}

            gate = Access()

            def report(plan=PLAN, actor=author):
                return effects.summary(
                    actor, plan, access=lambda owner: nullcontext(gate)
                )

            with pytest.raises(Failure):
                report(actor=participant)
            result = report()
            assert (
                result["attribution"] == "material-and-method"
                and not result["ranking"]
                and not result["causal"]
            )
            assert "person1" not in repr(result) and teacher.subject not in repr(result)
            out = result["outcomes"]
            assert out["learners"] == 20 and out["usability"] == {"useful": 20}
            assert out["assessment"] == {
                "state": "observed",
                "eligible": 20,
                "checked": 16,
                "succeeded": 12,
                "unknown": 4,
            }
            assert out["review"] == {
                "state": "observed",
                "eligible": 12,
                "checked": 8,
                "succeeded": 6,
                "unknown": 4,
            }
            assert out["transfer"]["succeeded"] == 5
            assert (
                report(PLAN.model_copy(update={"edition": "next"}))["outcomes"]["state"]
                == "unmeasured"
            )
            assert (
                report(PLAN.model_copy(update={"baseline": "unknown"}))["growth"]
                == "unknown"
            )
            with pytest.raises(Failure):
                effects.consent(
                    db, participant, "e2", "practice2", PLAN.placement, allowed=True
                )
            # An unsigned legacy submission cannot authorize a reviewer.
            with pytest.raises(Failure), db.transaction():
                assessment.revise(
                    db, teacher, "e3", "homework3", "visibility", 1, "review"
                )
            db.execute("""INSERT INTO decision_revisions(observation,revision,decision,status,reason)
                SELECT observation,2,decision,'disputed','appeal' FROM decision_revisions WHERE observation='homework1'""")
            assert report()["outcomes"]["assessment"]["checked"] == 15
            correction = Observation(
                criterionId="visibility",
                revision=rev,
                part="part",
                level="incorrect",
                assistance=[],
                uncertain=False,
                reason="corrected",
            )
            assessment.revise(
                db,
                teacher,
                "e1",
                "homework1",
                "visibility",
                2,
                "appeal",
                correction=correction,
            )
            out = report()["outcomes"]
            assert (
                out["assessment"]["succeeded"] == 11 and out["review"]["eligible"] == 11
            )
            assessment.revise(
                db, teacher, "e2", "homework2", "visibility", 1, "withdrawn"
            )
            assert report()["outcomes"]["assessment"]["checked"] == 15
            effects.consent(
                db, participant, "e1", "practice1", PLAN.placement, allowed=False
            )
            assert report()["outcomes"]["learners"] == 19
            gate.allowed = False
            assert report()["outcomes"]["state"] == "unmeasured"
            gate.allowed = True
            db.execute(
                "UPDATE learning_attempts SET assistance='{}' WHERE id='practice2'"
            )
            assert report()["outcomes"]["state"] == "incomparable"
            db.execute(
                "UPDATE accounts SET revoked=true WHERE subject_id LIKE 'person%%' AND subject_id NOT IN ('person2','person3')"
            )
            assert "learners" not in report()["outcomes"]
    finally:
        os.environ.clear()
        os.environ.update(old)
