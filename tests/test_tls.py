"""Cloud TLS regressions. All DSNs target the local machine."""

import os
from pathlib import Path
import socket
import subprocess
import sys

import pytest


def cloud_env(home, port=5432):
    env = dict(
        os.environ,
        HOME=str(home),
        RENDER="true",
        REQUIRE_DB_TLS="0",
        DATABASE_URL=f"postgresql://demo@localhost:{port}/postgres?sslmode=require&channel_binding=require",
    )
    env.pop("PGSSLROOTCERT", None)
    assert not (home / ".postgresql" / "root.crt").exists()
    return env


@pytest.mark.parametrize("flag", ["RENDER", "REQUIRE_DB_TLS"])
def test_cloud_context_reaches_both_drivers(tmp_path, flag):
    env = cloud_env(tmp_path)
    if flag == "REQUIRE_DB_TLS":
        env.update(RENDER="false", REQUIRE_DB_TLS="1")
    # Inspect the final arguments at the asyncpg boundary in an isolated process.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio, ssl, asyncpg
from alembic import command
from alembic.config import Config
from backend.database.database import engine

class Inspected(Exception):
    pass

async def inspect(**kwargs):
    context = kwargs["ssl"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.get_ca_certs()
    assert kwargs["host"] == "localhost"
    assert not {"sslmode", "sslrootcert", "channel_binding"} & kwargs.keys()
    raise Inspected

asyncpg.connect = inspect
async def web():
    async with engine.connect():
        pass

for operation in (lambda: asyncio.run(web()), lambda: command.upgrade(Config("alembic.ini"), "head")):
    try:
        operation()
    except Inspected:
        continue
    raise AssertionError("No asyncpg connection attempted")
""",
        ],
        env=env,
        check=True,
    )


@pytest.mark.skipif(
    not os.getenv("TLS_PG_BIN"),
    reason="Set TLS_PG_BIN to a TLS-enabled PostgreSQL bin directory",
)
def test_real_postgres_tls(tmp_path):
    pg = Path(os.environ["TLS_PG_BIN"]).resolve()
    data = tmp_path / "pg"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = cloud_env(tmp_path, port)

    def run(*cmd):
        subprocess.run(cmd, cwd=tmp_path, check=True)

    run(
        pg / "initdb",
        "-D",
        data,
        "-U",
        "demo",
        "--no-locale",
        "-E",
        "UTF8",
        "--auth=trust",
    )
    run(
        "openssl",
        "req",
        "-new",
        "-x509",
        "-nodes",
        "-days",
        "1",
        "-subj",
        "/CN=Local Test CA",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-keyout",
        "ca.key",
        "-out",
        "ca.crt",
    )
    run(
        "openssl",
        "req",
        "-new",
        "-nodes",
        "-subj",
        "/CN=localhost",
        "-keyout",
        "server.key",
        "-out",
        "server.csr",
    )
    (tmp_path / "server.ext").write_text(
        "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n"
    )
    run(
        "openssl",
        "x509",
        "-req",
        "-in",
        "server.csr",
        "-CA",
        "ca.crt",
        "-CAkey",
        "ca.key",
        "-CAcreateserial",
        "-days",
        "1",
        "-extfile",
        "server.ext",
        "-out",
        "server.crt",
    )
    (tmp_path / "server.key").chmod(0o600)
    with (data / "postgresql.conf").open("a") as f:
        f.write(f"""
listen_addresses='127.0.0.1'
port={port}
unix_socket_directories=''
ssl=on
ssl_cert_file='{tmp_path}/server.crt'
ssl_key_file='{tmp_path}/server.key'
""")
    (data / "pg_hba.conf").write_text("hostssl all demo 127.0.0.1/32 trust\n")
    control = [pg / "pg_ctl", "-D", data, "-w"]
    run(*control, "-l", tmp_path / "log", "start")
    try:
        # Trust a temporary CA via OpenSSL's default trust store, only in children.
        env["SSL_CERT_FILE"] = str(tmp_path / "ca.crt")
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )
        probe = [
            sys.executable,
            "-c",
            """
import asyncio, ssl, sys
from sqlalchemy import text
from backend.database.database import engine
async def check():
    try:
        async with engine.connect() as conn:
            assert await conn.scalar(text("select ssl from pg_stat_ssl where pid=pg_backend_pid()"))
            assert await conn.scalar(text("select version_num from alembic_version"))=="03_telegram"
            assert sys.argv[1]=="trusted"
    except ssl.SSLCertVerificationError as exc:
        assert sys.argv[1] in exc.verify_message, exc.verify_message
    finally:
        await engine.dispose()
asyncio.run(check())
""",
        ]
        subprocess.run([*probe, "trusted"], env=env, check=True)
        wrong = dict(
            env, DATABASE_URL=env["DATABASE_URL"].replace("localhost", "127.0.0.1")
        )
        subprocess.run([*probe, "IP address mismatch"], env=wrong, check=True)
        env.pop("SSL_CERT_FILE")
        subprocess.run(
            [*probe, "unable to get local issuer certificate"], env=env, check=True
        )
    finally:
        run(*control, "-m", "fast", "stop")
