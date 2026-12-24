"""Run the same contract and scenario tests for a selected implementation."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=("reference", "deeptutor"), required=True)
    args, rest = parser.parse_known_args()
    env = dict(os.environ, COURSES_TEST_ENGINE=args.engine)
    return subprocess.call(
        [sys.executable, "-m", "pytest", "services/courses/tests", *rest],
        env=env,
        cwd=ROOT,
    )


if __name__ == "__main__":
    sys.exit(main())
