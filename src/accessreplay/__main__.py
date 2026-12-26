import argparse
import json
import os
import time
from pathlib import Path

import uvicorn
from fastapi.encoders import jsonable_encoder
from pydantic import TypeAdapter, ValidationError

from accessreplay.api import create_app, project
from accessreplay.auth import Authentication
from accessreplay.db import Database, initial, migrate, now, rebuild_counters, verify, workspace
from accessreplay.demo import DEMO, seed
from accessreplay.engine import Problem, simulate
from accessreplay.models import Definition, Policy, Slug, State


def parse_anchor(value: str) -> tuple[int, str]:
    number, _, digest = value.partition(":")
    if (
        not number.isascii()
        or not number.isdigit()
        or not 0 < int(number) < 2**63
        or len(digest) != 64
    ):
        raise argparse.ArgumentTypeError("Expected EVENT_NUMBER:SHA256")
    try:
        if len(bytes.fromhex(digest)) != 32:
            raise ValueError()
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected a hexadecimal SHA-256 digest") from exc
    return int(number), digest.lower()


def main() -> None:
    parser = argparse.ArgumentParser(description="Temporary access and policy replay service")
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("migrate", help="apply pending schema migrations")
    bootstrap = commands.add_parser(
        "init", help="create a workspace from a directory and initial policy"
    )
    bootstrap.add_argument("tenant")
    bootstrap.add_argument("directory", type=Path)
    check = commands.add_parser("verify", help="reconstruct a workspace from its journal")
    check.add_argument("tenant")
    check.add_argument("--anchor", type=parse_anchor, help="previously trusted EVENT_NUMBER:SHA256")
    preview = commands.add_parser("diff", help="preview policy changes from JSON")
    preview.add_argument("tenant")
    preview.add_argument("candidate", type=Path)
    preview.add_argument(
        "--history",
        action="store_true",
        help="compare recorded checks instead of current permissions",
    )
    preview.add_argument(
        "--fail-on-gain", action="store_true", help="exit 3 when new access is allowed"
    )
    rebuild = commands.add_parser(
        "rebuild-counters", help="recalculate hourly counters from the journal"
    )
    rebuild.add_argument("tenant")
    jobs = commands.add_parser("worker", help="project hourly decision counters")
    jobs.add_argument("--once", action="store_true")
    serve = commands.add_parser("serve", help="start an authenticated API or the loopback demo")
    serve.add_argument("--port", type=int, default=8770)
    serve.add_argument(
        "--demo", action="store_true", help="synthetic directory with a role selector"
    )
    serve.add_argument("--external-worker", action="store_true")
    serve.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    dsn = os.getenv("ACCESSREPLAY_DATABASE")
    if not dsn:
        parser.error("Set ACCESSREPLAY_DATABASE to a PostgreSQL connection string")
    if args.operation == "migrate":
        migrate(dsn)
        return
    try:
        if args.operation == "serve":
            if args.demo:
                if args.host != "127.0.0.1":
                    parser.error("The demo only accepts the loopback host 127.0.0.1")
                migrate(dsn)
                db = Database(dsn)
                with db.pool, db.connect() as conn:
                    conn.execute("SELECT pg_advisory_xact_lock(7024135802)")
                    if not conn.execute(
                        "SELECT 1 FROM workspaces WHERE tenant=%s", (DEMO,)
                    ).fetchone():
                        seed(conn)
            key = os.getenv("ACCESSREPLAY_PUBLIC_KEY")
            auth = Authentication(
                Path(key) if key else None,
                os.getenv("ACCESSREPLAY_ISSUER", ""),
                os.getenv("ACCESSREPLAY_AUDIENCE", ""),
                demo=args.demo,
            )
            uvicorn.run(
                create_app(dsn, auth, run_worker=not args.external_worker),
                host=args.host,
                port=args.port,
                proxy_headers=False,
                ws="none",
                access_log=False,
            )
            return
        store = Database(dsn)
        with store.pool:
            if args.operation == "worker":
                while True:
                    if project(store) == 0:
                        if args.once:
                            return
                        time.sleep(1)
            with store.connect() as conn:
                tenant = TypeAdapter(Slug).validate_python(args.tenant)
                if args.operation == "init":
                    if tenant == DEMO:
                        parser.error("Reserved demo tenant")
                    definition = Definition.model_validate_json(args.directory.read_bytes())
                    initial(conn, tenant, definition, now(conn))
                    print(f"Created {tenant}")
                elif args.operation == "rebuild-counters":
                    print(f"Recomputed {rebuild_counters(conn, tenant)} hourly groups")
                else:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    head = workspace(conn, tenant)
                    if args.operation == "verify":
                        report = verify(conn, tenant, head, anchor=args.anchor)
                    else:
                        candidate = Policy.model_validate_json(args.candidate.read_bytes())
                        if args.history:
                            report = verify(conn, tenant, head, candidate)
                        else:
                            state = State.model_validate(head["state"])
                            report = {"head": head["head"], **simulate(state, candidate, now(conn))}
                    print(json.dumps(jsonable_encoder(report), indent=2))
                    if args.operation == "diff" and args.fail_on_gain and report["added"]:
                        raise SystemExit(3)
    except Problem as exc:
        parser.error(exc.code)
    except (ValueError, ValidationError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
