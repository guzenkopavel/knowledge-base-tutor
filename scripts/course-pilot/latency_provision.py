"""Create dedicated native clusters for the sealed latency block, without model calls."""
import argparse
import os
import secrets
import shlex
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

from latency_block import LL, load_env, private_json

BIN = Path.home() / ".local/share/persea-live-dialogue/native/pg/bin"


def checked(args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


def write_private(path, text):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def verify_old(home, port):
    data = (home / "data").resolve(strict=True)
    lines = (data / "postmaster.pid").read_text().splitlines()
    pid = int(lines[0])
    if Path(lines[1]).resolve() != data or int(lines[3]) != port:
        raise ValueError("Unexpected native cluster identity")
    checked(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP:" + str(port),
             "-sTCP:LISTEN", "-t"], stdout=subprocess.DEVNULL)
    command = subprocess.check_output(["ps", "-p", str(pid), "-o", "command="], text=True)
    if str(BIN / "postgres") not in command:
        raise ValueError("Unexpected native process")
    env = load_env(home / "local.env")
    url = urlsplit(env["COURSES_DSN"])
    if (url.hostname, url.port, url.path, url.username) != ("127.0.0.1", port, "/companion_courses", "companion_courses"):
        raise ValueError("Unexpected native DSN")
    with psycopg.connect(env["COURSES_DSN"]) as db:
        if db.execute("SELECT count(*) FROM pg_stat_activity WHERE backend_type='client backend' AND pid<>pg_backend_pid()").fetchone()[0]:
            raise ValueError("Native cluster has other clients")
    return env


def prepare():
    specs = []
    for old_name, name, port in (("native-A", "native-canonical-A", 19749),
                                  ("native", "native-canonical-D", 19949)):
        old, new = LL / old_name, LL / name
        env = verify_old(old, port)
        if new.exists():
            raise ValueError("Canonical cluster directory already exists")
        specs.append((old, new, port, env))
    for old, new, port, env in specs:
        new.mkdir(mode=0o700)
        admin = secrets.token_hex(32)
        password = secrets.token_hex(32)
        write_private(new / "admin", admin)
        with (new / "init.log").open("xb") as log:
            checked([BIN / "initdb", "-D", new / "data", "-U", "postgres",
                     "--auth-host=scram-sha-256", "--auth-local=trust",
                     "--pwfile", new / "admin"], stdout=log, stderr=subprocess.STDOUT)
        values = {k: env[k] for k in ("COURSES_SERVER_A", "COURSES_SERVER_B", "COURSES_PILOT")}
        values.update(COURSES_HOME=str(new),
                      COURSES_DSN=f"postgresql://companion_courses:{password}@127.0.0.1:{port}/companion_courses")
        for k in ("COURSES_SERVER_A", "COURSES_SERVER_B"):
            values[k] = secrets.token_hex(32)
        write_private(new / "local.env", "".join("export " + k + "=" + shlex.quote(v) + "\n" for k,v in values.items()))
        write_private(new / "init-password", password)
    for old, new, port, env in specs:
        verify_old(old, port)
        checked([BIN / "pg_ctl", "-D", old / "data", "-m", "fast", "-w", "stop"],
                stdout=subprocess.DEVNULL)
        try:
            checked([BIN / "pg_ctl", "-D", new / "data", "-l", new / "pg.log",
                     "-o", f"-h 127.0.0.1 -p {port} -c unix_socket_directories=", "-w", "start"],
                    stdout=subprocess.DEVNULL)
            admin = (new / "admin").read_text()
            password = (new / "init-password").read_text()
            with psycopg.connect(f"postgresql://postgres:{admin}@127.0.0.1:{port}/postgres", autocommit=True) as db:
                db.execute(sql.SQL("CREATE ROLE companion_courses LOGIN PASSWORD {}").format(sql.Literal(password)))
                db.execute("CREATE DATABASE companion_courses OWNER companion_courses")
            dsn = load_env(new / "local.env")["COURSES_DSN"]
            with psycopg.connect(dsn) as db:
                if db.execute("SELECT current_user,current_database()").fetchone() != ("companion_courses", "companion_courses"):
                    raise ValueError("Canonical database identity mismatch")
            private_json(new / ".provisioned", dict(data=str(new / "data"), port=port,
                         pid=int((new / "data/postmaster.pid").read_text().splitlines()[0])))
        except BaseException:
            subprocess.run([str(BIN / "pg_ctl"), "-D", str(new / "data"), "-m", "fast", "-w", "stop"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            checked([BIN / "pg_ctl", "-D", old / "data", "-l", old / "pg.log",
                     "-o", f"-h 127.0.0.1 -p {port} -c unix_socket_directories=", "-w", "start"],
                    stdout=subprocess.DEVNULL)
            raise
        print(new.name, "canonical cluster verified")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--prepare-local", action="store_true", required=True)
    p.parse_args()
    prepare()
