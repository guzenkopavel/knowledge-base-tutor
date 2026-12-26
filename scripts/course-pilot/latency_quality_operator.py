"""Explicit operator entry point. No network or process startup on import."""
import argparse
import json
import os
from pathlib import Path

import latency_quality_ops as ops


def main():
    p = argparse.ArgumentParser(
        description="Quality operator. Set COURSES_QUALITY_TAIL=1 for the isolated quality2 suffix.")
    sub = p.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--retain-synthetic-samples", action="store_true")
    sub.add_parser("seal")
    sub.add_parser("blocks")
    run = sub.add_parser("run")
    run.add_argument("--seal-sha", required=True)
    run.add_argument("--block-sha", required=True)
    run.add_argument("--router-env", required=True, type=Path)
    run.add_argument("--allow-paid", action="store_true", required=True)
    args = p.parse_args()
    if args.command == "prepare":
        ops.prepare(args.retain_synthetic_samples)
        print("Prepared. No paid requests authorized.")
    elif args.command == "seal":
        print(ops.seal())
    elif args.command == "blocks":
        plan = json.loads((ops.BASE/"plan.json").read_text())
        print(json.dumps([{k:b[k] for k in ("index","group","sha","bound")} for b in plan["blocks"]]))
    else:
        path = args.router_env
        st = path.lstat()
        if path.is_symlink() or not path.is_file() or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Private router file required")
        trusted = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR","CHROME_CHANNEL","USER")
                   if k in os.environ}
        rows = ops.approve(args.seal_sha, args.block_sha, path.resolve(strict=True), trusted)
        print(json.dumps({"rows":len(rows), "status":"recorded"}))


if __name__ == "__main__":
    main()
