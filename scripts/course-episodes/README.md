# AT-03 independent episode

This is a new paired episode. It does not resume a previously started slot.
Both arms use the same scenario in `scenario-at03.json` and fresh identities.
The dialogue first establishes a weather-example promise and an explanation
language preference. It exercises interruption, repetition and another example,
switches lessons and teachers, restores scenes, then corrects violin to viola,
adds guitar and withdraws viola. Later checks request the current instrument
and the earlier language preference.

The browser uses the existing course and voice paths. Python checks the
journal, scoped source provenance, target promise and instrument windows.
The language check verifies the original scoped course-context source and
revision. The course-context field is not an owner-profile window, so this
check does not establish durable profile publication. Unknown wording stays
unproven. Confirmed contradictions, scope violations and authorization failures
stop the affected arm. A signed window proof binds the subject and exact source
revisions. The withdrawal check verifies the earlier proof without requiring
the withdrawn claim to remain active.

## Offline checks

From the repository root

```sh
env -i HOME="$HOME" PATH="$PATH" \
  PYTHONPATH="$PWD:$PWD/scripts/course-episodes:$HOME/.local/share/persea-tts-pilot/ll5/pydeps" \
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -q -p no:cacheprovider \
  scripts/course-episodes/test_episode_stage.py scripts/course-episodes/test_episode_harness.py
.venv/bin/python -B scripts/course-episodes/episode_operator.py --preview
```

The smoke test renders the actual staged Python and shell sources in a
temporary directory. It exercises preparation, sealing, verification, A/D
account claims, replay rejection and runtime guards with synthetic
infrastructure. HTTP, sockets, database connections, builds and service
startup are mocked or prohibited. It does not establish live audio, actual
database behavior or paid acceptance.

## Staging and approval boundary

The preview returns the episode source hash and the deterministic staged
manifest hash. The independent reviewer must supply the exact SHA256 of
`ll5/matrix-audit/at03-episode2-source-approval.json` before any preparation.
Its fields are `baseApproval`, `episodeTree`, `stageSha`, `predecessor`,
`reviewer` and `verdict`. The reviewer is Astra and the verdict is approved.
`baseApproval` pins the existing D2 source approval. The predecessor is the
read-only historical lineage, including the five previous voice attempts and the quarantined first episode, with
its independently reviewed shutdown and accounting. No previous result is
reclassified and no missing accounting is synthesized.

The operator has separate explicit actions for building the private staged
harness, preparing a new campaign, sealing it, and admitting each arm. A
source approval alone does not authorize preparation or paid execution.
The staged harness uses a checked transformation of the existing pilot
sources, a private exact inventory, and the original repository as the
runtime root. Shell files are invoked with Bash. The stage is created once,
and altered, linked or extra files are rejected. Legacy entrypoints in the
stage are disabled. The current runtime guard also binds the plan, arm,
seal and one-shot claims.

Each arm has a maximum of 3 G, 3 F, 3 X, 38 tutor, 6 grader and 256 memory
requests, with a nominal upper bound of 7,006,080 microUSD. The common
10 USD ceiling and current reconciled ledger remain authoritative. D is first. A
separate approval is required for the second arm. A stopped or unproven
attempt is retained; it cannot be replayed or used to replace an earlier
result. An unproven browser outcome can only establish quiescence during
cleanup, and is never promoted to a confirmed window or live acceptance.
