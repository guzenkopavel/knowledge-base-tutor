"""Fixed paired extension for an undersampled control. Keep original receipts."""

import importlib.util
import sys
from pathlib import Path

path = Path(__file__).with_name("live-series.py")
spec = importlib.util.spec_from_file_location("runner", path)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
full_schedule = runner.schedule
full_inputs = runner.inputs


def personal(engine, replicate_chat):
    assert engine == "reference" and replicate_chat
    for job in full_schedule(engine, replicate_chat):
        if job[0] == "personal":
            yield job


def inputs():
    return {**full_inputs(), "extension": runner.checksum(Path(__file__))}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Supply a distinct campaign name")
    runner.schedule = personal
    runner.inputs = inputs
    sys.argv.extend(["reference", "--replicate-chat"])
    runner.main()
