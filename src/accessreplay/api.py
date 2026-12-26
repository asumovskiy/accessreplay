import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import Response

from .auth import Authentication, Identity
from .db import Connection, Database, execute, historical, now, project_batch, verify, workspace
from .engine import Evaluator, Problem, identify, require, simulate
from .models import Command, Person, Policy, State, Target, Ticket

WEB = Path(__file__).with_name("web")
log = logging.getLogger(__name__)


def project(database: Database) -> int:
    with database.connect() as db:
        return project_batch(db)


async def worker(database: Database, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            if await asyncio.to_thread(project, database):
                continue
        except (psycopg.Error, PoolTimeout):
            log.exception("Decision projection will retry")
        try:
            await asyncio.wait_for(stop.wait(), timeout=1)
        except asyncio.TimeoutError:
            pass


def context(db: Connection, identity: Identity) -> tuple[dict[str, Any], State, Person]:
    head = workspace(db, identity.tenant)
    state = State.model_validate(head["state"])
    return head, state, identify(state, identity.subject)


def visible(ticket: Ticket, actor: Person) -> bool:
    return (
        ticket.target.subject == actor.id
        or "auditor" in actor.roles
        or "security" in actor.roles
        or "reviewer" in actor.roles
    )


def create_app(dsn: str, auth: Authentication, *, run_worker: bool = True) -> FastAPI:
    database = Database(dsn)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        database.pool.open(wait=True, timeout=10)
        stop = asyncio.Event()
        task = asyncio.create_task(worker(database, stop)) if run_worker else None
        try:
            yield
        finally:
            stop.set()
            if task:
                await task
            database.pool.close()

    app = FastAPI(
        title="AccessReplay", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None
    )
    if auth.demo:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def policy_headers(request: Request, call_next: Any) -> Response:
        origin = request.headers.get("origin")
        if origin and request.method == "POST" and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"error": "origin_not_allowed"}, status_code=403)
        response: Response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(Problem)
    async def problem(_request: Request, error: Problem) -> JSONResponse:
        return JSONResponse({"error": error.code}, status_code=error.status)

    @app.exception_handler(PoolTimeout)
    @app.exception_handler(psycopg.OperationalError)
    async def unavailable(_request: Request, _error: Exception) -> JSONResponse:
        return JSONResponse(
            {"error": "database_unavailable"}, status_code=503, headers={"Retry-After": "2"}
        )

    Principal = Annotated[Identity, Depends(auth)]

    @app.get("/health")
    def health() -> dict[str, str]:
        with database.connect(read=True) as db:
            db.execute("SELECT 1 FROM accessreplay_migrations LIMIT 1")
        return {"service": "accessreplay", "status": "ready"}

    @app.post("/api/commands")
    def command(
        request: Request,
        cmd: Command,
        who: Principal,
        request_id: Annotated[UUID, Header(alias="Idempotency-Key")],
    ) -> dict[str, Any]:
        require(len(request.headers.getlist("Idempotency-Key")) == 1, "duplicate_header", 422)
        with database.connect() as db:
            return execute(db, who.tenant, who.subject, cmd, request_id)

    @app.get("/api/workspace")
    def read(who: Principal) -> dict[str, Any]:
        with database.connect(read=True) as db:
            head, state, actor = context(db, who)
            at = now(db)
            policy_role = bool(set(actor.roles) & {"security", "editor", "auditor"})
            people = state.directory.people if actor.roles else (actor,)
            return {
                "name": head["name"],
                "demo": auth.demo,
                "actor": actor,
                "head": head["head"],
                "revision": state.revision,
                "at": at,
                "directory": people,
                "resources": state.directory.resources,
                "suspended": [s for s in state.suspended if s in {p.id for p in people}],
                "policy": state.directory.policy if policy_role else None,
                "proposals": state.proposals if policy_role else [],
                "tickets": [
                    {**t.model_dump(), "status": t.status(at), "lanes": t.terms.lanes}
                    for t in reversed(state.tickets)
                    if visible(t, actor)
                ],
            }

    @app.get("/api/history")
    def events(
        who: Principal,
        before: Annotated[int, Query(gt=0, le=2**63 - 1)] = 2**63 - 1,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        kind: Annotated[str, Query(max_length=30)] = "",
    ) -> dict[str, Any]:
        with database.connect(read=True) as db:
            head, _, actor = context(db, who)
            require("auditor" in actor.roles, "auditor_only", 403)
            rows = db.execute(
                """SELECT seq,at,actor,command,receipt,digest,previous,request_id
                   FROM events WHERE tenant=%s AND seq<%s AND (%s='' OR command->>'kind'=%s)
                   ORDER BY seq DESC LIMIT %s""",
                (who.tenant, before, kind, kind, limit + 1),
            ).fetchall()
            return {
                "head": head["head"],
                "rows": rows[:limit],
                "before": rows[limit - 1]["seq"] if len(rows) > limit else None,
            }

    @app.post("/api/explain")
    def explain(who: Principal, target: Target, at: datetime | None = None) -> dict[str, Any]:
        with database.connect(read=True) as db:
            head, state, actor = context(db, who)
            require(
                "auditor" in actor.roles or (target.subject == actor.id and at is None),
                "auditor_only",
                403,
            )
            current = now(db)
            instant = at or current
            require(instant.tzinfo is not None and instant <= current, "invalid_time", 422)
            seq = head["head"]
            if at is not None:
                seq, state = historical(db, who.tenant, head, instant)
            decision = Evaluator(state, instant).decide(target)
            return {"seq": seq, "at": instant, "revision": state.revision, "decision": decision}

    @app.post("/api/simulate")
    def diff(who: Principal, policy: Policy, history: bool = False) -> dict[str, Any]:
        with database.connect(read=True) as db:
            head, state, actor = context(db, who)
            require(
                bool(set(actor.roles) & {"auditor", "editor", "security"}), "cannot_simulate", 403
            )
            if history:
                require("auditor" in actor.roles, "auditor_only", 403)
                return verify(db, who.tenant, head, policy)
            return {
                "head": head["head"],
                "revision": state.revision,
                **simulate(state, policy, now(db)),
            }

    @app.get("/api/integrity")
    def integrity(who: Principal) -> dict[str, Any]:
        with database.connect(read=True) as db:
            head, _, actor = context(db, who)
            require("auditor" in actor.roles, "auditor_only", 403)
            return verify(db, who.tenant, head)

    @app.get("/api/activity")
    def activity(who: Principal) -> dict[str, Any]:
        with database.connect(read=True) as db:
            _, _, actor = context(db, who)
            require("auditor" in actor.roles, "auditor_only", 403)
            lag = db.execute(
                "SELECT count(*) AS n FROM projection_queue WHERE tenant=%s", (who.tenant,)
            ).fetchone()
            assert lag is not None
            rows = db.execute(
                """SELECT hour,effect,sum(total)::bigint AS n FROM hourly_decisions
                   WHERE tenant=%s AND hour>=date_trunc('hour',now())-interval '23 hours'
                   GROUP BY hour,effect ORDER BY hour""",
                (who.tenant,),
            ).fetchall()
            return {"pending": lag["n"], "rows": rows}

    if auth.demo:

        @app.get("/api/demo/actors")
        def actors(who: Principal) -> dict[str, Any]:
            # The selector must remain usable if another tab suspended the current demo actor.
            with database.connect(read=True) as db:
                state = State.model_validate(workspace(db, who.tenant)["state"])
                return {"people": state.directory.people, "suspended": state.suspended}

        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app
