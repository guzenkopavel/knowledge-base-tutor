"""Build a review receipt from independently collected shutdown evidence.

This utility never stops services, creates campaigns, or dispatches requests.
"""
import argparse
import hashlib
import json
from pathlib import Path

import tail as t


def candidate(base, shutdown, current):
    files, plan, accounting = t.quarantine_sources(base)
    terminal = t.terminal_snapshot(plan, accounting)
    t.require(terminal == current, "AT03 accounting is not the current reconciled snapshot")
    digest = t.private_sha(shutdown)
    t.validate_shutdown(t.c.read(shutdown), files, plan, accounting)
    return dict(files=files, snapshot=terminal, servicesStopped=True, pending=0, shutdownSha=digest)


def review_sha(review):
    # Exact bytes written by latency_block.private_json.
    return hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--approve")
    args = parser.parse_args()
    output = args.output
    t.require(output.is_absolute() and output.parent.resolve(strict=True) == output.parent,
              "Absolute private output required")
    t.c.directory(output.parent)
    t.require(output.suffix == ".json" and not output.name.endswith(".shutdown.json"),
              "Invalid output name")
    shutdown = output.with_name(output.stem + ".shutdown.json")
    with t.c.operator_lock():
        snapshot, paid, _ = t.c.boundary()
        t.c.require_reconciled(t.c.OLD / "cost.sqlite", paid)
        review = candidate(t.c.LL / "at03-episode1", shutdown, snapshot)
        digest = review_sha(review)
        if args.approve is None:
            print(digest)
        else:
            t.require(args.approve == digest, "Review not approved")
            t.require(not output.exists() and not output.is_symlink(), "Review already exists")
            t.c.private_json(output, review)


if __name__ == "__main__":
    main()
