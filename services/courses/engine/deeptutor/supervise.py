"""Run the stock CLI. Inherited stdin is a pipe held only by the lease owner."""

import os
import runpy
import sys
import threading


def watch(fd):
    try:
        while os.read(fd, 1):
            pass
    finally:
        os._exit(1)


if __name__ == "__main__":
    # Keep a reference to the open file description holding flock for the
    # lifetime of the child, even on abrupt death of the parent worker.
    lock = int(sys.argv.pop(1))
    if lock >= 0:
        os.set_inheritable(lock, False)
    threading.Thread(target=watch, args=(os.dup(0),), daemon=True).start()
    runpy.run_module("deeptutor_cli", run_name="__main__", alter_sys=True)
