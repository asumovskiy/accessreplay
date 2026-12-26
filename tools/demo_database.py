"""Run the browser demo using an isolated PostgreSQL cluster on a loopback port."""

import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from accessreplay.__main__ import main


def port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, help="directory containing pg_ctl and initdb")
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args()
    if not args.bin and not shutil.which("pg_ctl"):
        parser.error("PostgreSQL 16+ is required. Set --bin to the PostgreSQL bin directory.")
    folder = Path(__file__).resolve().parents[1] / "build" / "demo-db"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = folder / "data"
    password = folder / "password"

    def executable(name: str) -> str:
        if os.name == "nt":
            name += ".exe"
        return str(args.bin / name) if args.bin else name

    if not data.exists():
        with password.open("x", encoding="ascii") as f:
            os.chmod(password, 0o600)
            f.write(secrets.token_hex(32) + "\n")
        subprocess.run(
            [
                executable("initdb"),
                "-D",
                str(data),
                "-U",
                "demo",
                "--pwfile",
                str(password),
                "-E",
                "UTF8",
                "--locale=C",
                "-A",
                "scram-sha-256",
            ],
            check=True,
        )
    db_port = port()
    ctl = [executable("pg_ctl"), "-D", str(data), "-w"]
    subprocess.run(
        [*ctl, "-l", str(folder / "server.log"), "-o", f"-h 127.0.0.1 -p {db_port}", "start"],
        check=True,
    )
    try:
        secret = password.read_text(encoding="ascii").strip()
        os.environ["ACCESSREPLAY_DATABASE"] = (
            f"postgresql://demo:{secret}@127.0.0.1:{db_port}/postgres"
        )
        sys.argv = ["accessreplay", "serve", "--demo", "--port", str(args.port)]
        main()
    finally:
        subprocess.run([*ctl, "stop", "-m", "fast"], check=True)


if __name__ == "__main__":
    run()
