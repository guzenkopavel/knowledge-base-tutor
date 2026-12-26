# AT-06 platform load

This is a separate, manually gated platform experiment. It uses the real Voice
course.v2 server, quota scheduler, provider adapters and shared PilotLedger.
Synthetic, fixed teaching utterances isolate platform admission from model
generation. No learner data or model grading is sent. This experiment does
not establish teaching quality or the cost of a fully graded lesson.

The registration contains 22 versioned groups. Each version has four single
calls (G, F, X, L) and seven two-call combinations (G/G, G/F, F/G, F/F, X/X,
G/X, X/G). Same-resource pairs cancel the waiting request and the first
playback, then issue a fresh command. Different-resource pairs require
simultaneous leases and then issue a fresh command. The second call is
initiated after the first real ledger dispatch, before PCM. A fully buffered
response can finish before the second admission. Such an observation remains
unproven. No quota is artificially held. PCM is consumed by a paced simulated
player, not by the system audio device. Cross-call equal nonzero packet hashes
are treated conservatively as ambiguous. This does not replace listening or
speaker/semantic evaluation.

The upper estimate for all registered speech attempts is 2,615,040 microUSD
(20 G, 14 F, 14 X and 2 L). It includes the potentially cancelled attempt and
is not an invoice. The operator admits one group at a time against the current
shared ledger, with the existing tariff policy and reconciliation. F must have
the approved zero tariff and X must have its full byte bound. The global
10 USD ceiling is unchanged. Unused reservations are not reported as charges.

## Offline checks

Run from the repository root.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$PWD/scripts/course-pilot:$PWD/scripts/course-load" \
  .venv/bin/python -B -m pytest --noconftest -p no:cacheprovider -q scripts/course-load
node --import tsx --test scripts/course-load/fixture.test.mjs scripts/course-load/owner.test.mjs
.venv/bin/ruff check --no-cache --select F401,F821 scripts/course-load/*.py
```

The tests use temporary ledgers and injected transports. They do not read
Keychain or contact providers. The A fixture uses the existing baseline-parity
source snapshot. The L fixture injects PCM and does not invoke system speech.
The package dependencies and the frozen baseline must already be available.

## Operator procedure

The following commands are for the separately authorized operator only.
They do not start automatically. Use a private absolute router credential
file path in ROUTER without printing its contents. The existing shared ledger
must be reconciled and no other pilot may be running.

```sh
.venv/bin/python -B scripts/course-load/course_load.py plan
.venv/bin/python -B scripts/course-load/course_load.py prepare
.venv/bin/python -B scripts/course-load/course_load.py prepare-group 0 --router "$ROUTER"
# Independently review the private manifest and its printed SHA256.
.venv/bin/python -B scripts/course-load/course_load.py run 0 --approve "$APPROVAL" --router "$ROUTER" --allow-paid
```

Repeat prepare-group and independent approval for the next index only after
the previous group is complete and reconciled. A consumed group is never
retried. A failed or unproven group quarantines the campaign. Reconciliation
uses the existing account-statement procedure and may take several minutes.
Review the private observation and ledger window before any separate decision.
If the operator or child is interrupted, do not delete markers or rerun the
group. Reconcile and investigate ownership and the unresolved ledger first.

The operator fingerprints both source trees, installed runtime dependencies,
operator code and the approved credential file without printing credential
hashes. Each child checks the group claim and configuration before opening
the real pilot owner. The result contains only numeric counters and statuses.
The shared ledger remains the authority for charges and reservations.

This experiment covers course.v2 platform admission and cancellation. The
existing rollback and ordinary-call suites remain required for course.v1,
voice-off recovery and normal platform calls. Full lesson costs, grading,
restoration and semantic checks require the separate registered course tests.
An offline pass is not a live AT-06 acceptance result.
