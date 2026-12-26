# AT-03 episode review

The report reads existing evidence only. It never runs an episode, calls a
provider, writes a ledger, or grants acceptance. Run from the repository root
with Python 3. The ordinary report needs only the standard library.

```sh
python3 -B scripts/course-episode-report/episode_report.py \
  --campaign "$CAMPAIGN" --arm-a "$ARM_A" --arm-d "$ARM_D" \
  --ledger "$LEDGER" --source-approval "$SOURCE_APPROVAL" \
  --episode-source "$FROZEN_TREE" --source-sha "$SOURCE_SHA" \
  --seal-sha "$SEAL_SHA" --episode-tree-sha "$TREE_SHA" --format markdown
```

Use absolute paths and independently supplied hashes. JSON is the default.
The source tree hash covers Python and TypeScript files using the same canonical
inventory as the episode stage. The report checks the registered plan, seal,
arm boundaries, progress, voice claims and ledger windows. An unfinished arm
remains unknown or not started. Reconciliation is distinct from an invoice.
The report does not establish audible C4 onset, prove historical semantic
content, or authorize a replay. It never reports an overall pass.

## Stopped A diagnostic

This optional diagnostic is specific to the stopped first A arm. It requires
the project environment, `psycopg`, `requests`, and the existing local PG17
binary used by `latency_dialogue_report.clone`. It checks that both source
clusters lack a PID file, then starts **temporary Unix-only read-only clones**
and stops them on exit. It does not connect to the original clusters. Do not
use it during a running campaign. Supply the frozen tree and its independently
verified hash, never a mutable episode module directory.

```sh
PYTHONPATH="$HOME/.local/share/persea-tts-pilot/ll5/pydeps" \
  .venv/bin/python -B scripts/course-episode-report/episode_report.py \
  --inspect-stopped "$HOME/.local/share/persea-tts-pilot/ll5/at03-episode1-A" \
  --episode-source "$FROZEN_TREE" --episode-tree-sha "$TREE_SHA"
```

The diagnostic follows committed teacher receipts to exact session/turn pairs,
checks current scoped sources and reconstructs cumulative projections. It emits
counts and provenance outcomes only. The earlier message/delivery-only slice
excluded other event kinds and did not represent complete turns. Projection of
the stopped state is not a recording of the original request. A newly created
one-example promise can conflict with the initial-step commitment expectation;
the original handler suppresses exceptions, so this is a plausible explanation
and not proof of the historical exception.

## Offline tests

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m pytest -q -p no:cacheprovider \
  scripts/course-episode-report/test_episode_report.py
```

Tests use temporary synthetic files and SQLite. They do not start PostgreSQL or
call external services.
