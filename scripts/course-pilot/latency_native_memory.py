"""Provision a private PostgreSQL 17 + vector cluster for dry2 Memory/Profile."""
import secrets
import socket
import subprocess

import psycopg
from psycopg import sql

from latency_block import LL, private_json
from latency_provision import write_private

BIN = LL / "build-pg17/install/bin"
HOME = LL / "dry2/native-pg"
PORT = 20447


def ctl(*args):
    subprocess.run([str(BIN / "pg_ctl"), "-D", str(HOME / "data"), *map(str, args)],
                   check=True, stdout=subprocess.DEVNULL)


def prepare():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", PORT))
    HOME.mkdir(mode=0o700)
    admin = secrets.token_hex(32)
    write_private(HOME / "admin", admin)
    with (HOME / "init.log").open("xb") as log:
        subprocess.run([str(BIN / "initdb"), "-D", str(HOME / "data"), "-U", "postgres",
                        "--auth-host=scram-sha-256", "--auth-local=trust", "--pwfile",
                        str(HOME / "admin")], check=True, stdout=log, stderr=subprocess.STDOUT)
    ctl("-l", HOME / "pg.log", "-o",
        f"-h 127.0.0.1 -p {PORT} -c unix_socket_directories= -c track_commit_timestamp=on -c max_prepared_transactions=32",
        "-w", "start")
    credentials = {}
    try:
        with psycopg.connect(f"postgresql://postgres:{admin}@127.0.0.1:{PORT}/postgres", autocommit=True) as db:
            for kind in ("memory", "user-profile"):
                role = "companion_" + kind.replace("-", "_")
                password = secrets.token_hex(32)
                db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
                db.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(role), sql.Identifier(role)))
                db.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(role)))
                credentials[kind] = f"postgresql://{role}:{password}@127.0.0.1:{PORT}/{role}"
        for kind in credentials:
            role = "companion_" + kind.replace("-", "_")
            with psycopg.connect(f"postgresql://postgres:{admin}@127.0.0.1:{PORT}/{role}", autocommit=True) as db:
                db.execute(sql.SQL("ALTER SCHEMA public OWNER TO {}").format(sql.Identifier(role)))
                db.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
                if kind == "memory":
                    db.execute("CREATE EXTENSION vector")
        private_json(HOME / "credentials.json", credentials)
        pid = int((HOME / "data/postmaster.pid").read_text().splitlines()[0])
        private_json(HOME / ".provisioned", dict(data=str(HOME / "data"), port=PORT, pid=pid, version=17))
    except BaseException:
        ctl("-m", "fast", "-w", "stop")
        raise


if __name__ == "__main__":
    prepare()
