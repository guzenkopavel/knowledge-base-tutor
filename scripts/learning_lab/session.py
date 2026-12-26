"""Run a group of local test commands in one disposable lab session.

Usage: python -m scripts.learning_lab.session -- command [args...]
The detached guard stops the command group before releasing the lab watchdog.
"""

import os
import select
import signal
import subprocess
import sys
import time

from .pytest_resources import active_root, start_watchdog, stop_watchdog


def stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        process.wait()
        return
    except PermissionError:
        if process.poll() is None:
            raise
        return
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        process.poll()
        try:
            os.killpg(process.pid, 0)
        except (ProcessLookupError, PermissionError):
            process.wait()
            return
        time.sleep(0.1)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def guard(command):
    if active_root() is not None:
        raise ValueError("Nested lab sessions must use the existing owner")
    os.environ["LEARNING_LAB_TEST"] = "1"
    start_watchdog()
    child = None
    try:
        tty_fd = os.environ.pop("PERSEA_SESSION_INPUT_FD", None)
        child = subprocess.Popen(
            command, start_new_session=True,
            stdin=int(tty_fd) if tty_fd is not None else subprocess.DEVNULL,
        )
        if tty_fd is not None:
            os.close(int(tty_fd))
        while child.poll() is None:
            # EOF means the caller exited, including after SIGKILL.
            if select.select([sys.stdin.buffer], [], [], 0.25)[0] and not sys.stdin.buffer.read(1):
                stop_group(child)
                child = None
                return 130
        return child.returncode if child.returncode >= 0 else 128 - child.returncode
    finally:
        try:
            if child is not None:
                stop_group(child)
        finally:
            stop_watchdog()


def main():
    args = sys.argv[1:]
    if args[:1] == ["--guard"]:
        if args[1:2] != ["--"] or len(args) < 3:
            raise SystemExit("Missing guarded command")
        return guard(args[2:])
    if args[:1] == ["--"]:
        args = args[1:]
    if not args:
        raise SystemExit("Usage: python -m scripts.learning_lab.session -- command [args...]")
    if active_root() is not None:
        raise SystemExit("A lab session is already active")
    # The guard survives signals sent to the caller's terminal process group.
    tty_fd = os.dup(sys.stdin.fileno()) if sys.stdin.isatty() else None
    env = os.environ.copy()
    parent_pipe = env.pop("PERSEA_SESSION_PARENT_PIPE", None) == "1"
    if tty_fd is not None:
        env["PERSEA_SESSION_INPUT_FD"] = str(tty_fd)
    try:
        proc = subprocess.Popen(
            [sys.executable, "-B", "-m", "scripts.learning_lab.session", "--guard", "--", *args],
            stdin=subprocess.PIPE, start_new_session=True, env=env,
            pass_fds=() if tty_fd is None else (tty_fd,),
        )
    finally:
        if tty_fd is not None:
            os.close(tty_fd)
    try:
        if parent_pipe:
            while proc.poll() is None:
                if select.select([sys.stdin.buffer], [], [], 0.25)[0] and not sys.stdin.buffer.read(1):
                    proc.stdin.close()
                    return proc.wait(timeout=210)
            return proc.returncode
        return proc.wait()
    finally:
        if not proc.stdin.closed:
            proc.stdin.close()
        if proc.poll() is None:
            proc.wait(timeout=210)


if __name__ == "__main__":
    raise SystemExit(main())
