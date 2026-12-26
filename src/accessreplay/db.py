import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .engine import Problem, apply, identify, require
from .journal import GENESIS, Event, replay
from .models import Check, Command, Definition, Policy, State

Connection = psycopg.Connection[DictRow]
MIGRATIONS = Path(__file__).with_name("migrations")
CHECKPOINT = 64


def migrate(dsn: str) -> None:
    with psycopg.connect(dsn) as db:
        db.execute("SELECT pg_advisory_xact_lock(7024135801)")
        db.execute("""CREATE TABLE IF NOT EXISTS accessreplay_migrations (
            version text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz DEFAULT now())""")
        known: dict[str, str] = dict(
            db.execute("SELECT version, checksum FROM accessreplay_migrations")
        )
        for script in sorted(MIGRATIONS.glob("*.sql")):
            sql = script.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if script.name in known:
                require(known[script.name] == checksum, "migration_changed", 500)
                continue
            db.execute(sql)
            db.execute(
                "INSERT INTO accessreplay_migrations(version,checksum) VALUES (%s,%s)",
                (script.name, checksum),
            )


def _insert(db: Connection, event: Event, state: State) -> None:
    db.execute(
        """INSERT INTO events (tenant, seq, at, actor, command, receipt, previous, digest, request_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            event.tenant,
            event.seq,
            event.at,
            event.actor,
            Jsonb(event.command),
            Jsonb(event.receipt),
            event.previous,
            event.digest,
            event.request_id,
        ),
    )
    if event.seq == 1 or event.seq % CHECKPOINT == 0:
        db.execute(
            "INSERT INTO checkpoints(tenant, seq, state) VALUES (%s,%s,%s)",
            (event.tenant, event.seq, Jsonb(state.model_dump(mode="json"))),
        )
    if event.command["kind"] == "check":
        db.execute(
            "INSERT INTO projection_queue (tenant,seq) VALUES (%s,%s)", (event.tenant, event.seq)
        )


def workspace(db: Connection, tenant: str, *, lock: bool = False) -> DictRow:
    query = "SELECT * FROM workspaces WHERE tenant = %s"
    row = db.execute(query + (" FOR UPDATE" if lock else ""), (tenant,)).fetchone()
    if row is None:
        raise Problem("workspace_not_found", 404)
    return row


def now(db: Connection) -> datetime:
    row = db.execute("SELECT clock_timestamp() AS instant").fetchone()
    assert row is not None
    instant: datetime = row["instant"]
    return instant.astimezone(timezone.utc)


def initial(db: Connection, tenant: str, config: Definition, at: datetime) -> None:
    state = State(directory=config)
    event = Event(
        tenant=tenant,
        seq=1,
        actor="bootstrap",
        at=at,
        request_id=uuid4(),
        command={"kind": "initialize", "definition": config.model_dump(mode="json")},
        receipt={"revision": 1},
        previous=GENESIS,
    ).sealed()
    result = db.execute(
        """INSERT INTO workspaces (tenant,name,created_at,head,last_time,digest,state)
           VALUES (%s,%s,%s,1,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (tenant, config.name, at, at, event.digest, Jsonb(state.model_dump(mode="json"))),
    )
    require(result.rowcount == 1, "workspace_exists")
    _insert(db, event, state)


def execute(
    db: Connection,
    tenant: str,
    actor: str,
    command: Command,
    request_id: UUID,
    *,
    seed_time: datetime | None = None,
) -> dict[str, Any]:
    # Serialize transitions per workspace; unrelated tenants never contend on this row.
    head = workspace(db, tenant, lock=True)
    state = State.model_validate(head["state"])
    identify(state, actor)
    payload = command.model_dump(mode="json")
    existing = db.execute(
        "SELECT seq,command,receipt,at FROM events WHERE tenant=%s AND actor=%s AND request_id=%s",
        (tenant, actor, request_id),
    ).fetchone()
    if existing:
        require(existing["command"] == payload, "idempotency_conflict")
        # Never use an old allow response as a current authorization check.
        require(not isinstance(command, Check), "check_requires_fresh_id")
        return {
            "seq": existing["seq"],
            "at": existing["at"],
            "replayed": True,
            **existing["receipt"],
        }
    at = seed_time or now(db)
    require(at >= head["last_time"], "clock_regression", 503)
    seq = head["head"] + 1
    change = apply(state, actor, command, seq, at)
    event = Event(
        tenant=tenant,
        seq=seq,
        at=at,
        actor=actor,
        command=payload,
        receipt=change.receipt,
        previous=head["digest"],
        request_id=request_id,
    ).sealed()
    _insert(db, event, change.state)
    if change.state is state:
        db.execute(
            "UPDATE workspaces SET head=%s,last_time=%s,digest=%s WHERE tenant=%s",
            (seq, at, event.digest, tenant),
        )
    else:
        db.execute(
            "UPDATE workspaces SET head=%s,last_time=%s,digest=%s,state=%s WHERE tenant=%s",
            (seq, at, event.digest, Jsonb(change.state.model_dump(mode="json")), tenant),
        )
    return {"seq": seq, "at": at, "replayed": False, **change.receipt}


def get_events(db: Connection, tenant: str, start: int, end: int) -> list[Event]:
    return [
        Event.model_validate(row)
        for row in db.execute(
            "SELECT * FROM events WHERE tenant=%s AND seq BETWEEN %s AND %s ORDER BY seq",
            (tenant, start, end),
        )
    ]


def historical(db: Connection, tenant: str, head: DictRow, at: datetime) -> tuple[int, State]:
    require(at.tzinfo is not None, "timezone_required", 422)
    row = db.execute(
        "SELECT seq FROM events WHERE tenant=%s AND at<=%s ORDER BY at DESC,seq DESC LIMIT 1",
        (tenant, at),
    ).fetchone()
    if not row:
        raise Problem("before_creation", 404)
    last: int = row["seq"]
    if last == head["head"]:
        return last, State.model_validate(head["state"])
    checkpoint = db.execute(
        """SELECT c.seq,c.state,e.digest FROM checkpoints c JOIN events e USING(tenant,seq)
           WHERE c.tenant=%s AND c.seq<=%s ORDER BY c.seq DESC LIMIT 1""",
        (tenant, last),
    ).fetchone()
    if not checkpoint:
        raise Problem("missing_checkpoint", 500)
    first = checkpoint["seq"] + 1
    events = get_events(db, tenant, first, last)
    require(len(events) == last - first + 1, "missing_event", 500)
    state, _ = replay(
        events,
        first=first,
        previous=checkpoint["digest"],
        state=State.model_validate(checkpoint["state"]),
    )
    return last, state


def verify(
    db: Connection,
    tenant: str,
    head: DictRow,
    policy: Policy | None = None,
    *,
    anchor: tuple[int, str] | None = None,
) -> dict[str, Any]:
    tip = db.execute(
        "SELECT seq,at FROM events WHERE tenant=%s ORDER BY seq DESC LIMIT 1", (tenant,)
    ).fetchone()
    require(
        tip is not None and tip["seq"] == head["head"] and tip["at"] == head["last_time"],
        "journal_head_disagreement",
        500,
    )
    if anchor is not None:
        seq, digest = anchor
        saved = db.execute(
            "SELECT digest FROM events WHERE tenant=%s AND seq=%s", (tenant, seq)
        ).fetchone()
        require(saved is not None and saved["digest"] == digest, "anchor_disagreement", 500)
    if policy:
        state = State.model_validate(head["state"])
        try:
            policy.validate_targets(state.directory.people, state.directory.resources)
        except ValueError as error:
            raise Problem("unknown_selector", 422) from error
    projection: State | None = None
    first_snapshot = db.execute(
        "SELECT state FROM checkpoints WHERE tenant=%s AND seq=1", (tenant,)
    ).fetchone()
    first_events = get_events(db, tenant, 1, 1)
    require(
        first_snapshot is not None
        and len(first_events) == 1
        and first_events[0].at == head["created_at"]
        and State.model_validate(first_snapshot["state"]) == first_events[0].project(None),
        "checkpoint_disagreement",
        500,
    )
    previous = GENESIS
    last_time = head["created_at"]
    result: dict[str, Any] = {"checked": 0, "changed": 0, "added": 0, "removed": 0, "rows": []}
    for start in range(1, head["head"] + 1, CHECKPOINT):
        end = min(start + CHECKPOINT - 1, head["head"])
        events = get_events(db, tenant, start, end)
        require(len(events) == end - start + 1, "missing_event", 500)
        for event in events:
            require(event.at >= last_time, "journal_time_disagreement", 500)
            last_time = event.at
        projection, page = replay(
            events, candidate=policy, first=start, state=projection, previous=previous
        )
        previous = events[-1].digest
        if end % CHECKPOINT == 0:
            snapshot = db.execute(
                "SELECT state FROM checkpoints WHERE tenant=%s AND seq=%s", (tenant, end)
            ).fetchone()
            require(
                snapshot is not None and State.model_validate(snapshot["state"]) == projection,
                "checkpoint_disagreement",
                500,
            )
        for key in ("checked", "changed", "added", "removed"):
            result[key] += page[key]
        result["rows"].extend(page["rows"][: 100 - len(result["rows"])])
    require(
        projection == State.model_validate(head["state"]) and previous == head["digest"],
        "projection_disagreement",
        500,
    )
    return {
        "head": head["head"],
        "digest": previous,
        "verified": True,
        "truncated": result["changed"] > len(result["rows"]),
        **result,
    }


class Database:
    def __init__(self, dsn: str) -> None:
        self.pool = ConnectionPool[Connection](
            dsn,
            open=False,
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row},
            configure=_configure,
            timeout=5,
        )

    @contextmanager
    def connect(self, *, read: bool = False) -> Iterator[Connection]:
        with self.pool.connection() as db:
            if read:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield db


def _configure(db: Connection) -> None:
    with db.transaction():
        db.execute("SET TIME ZONE 'UTC'")
        db.execute("SET statement_timeout = '15s'")


def project_batch(db: Connection, limit: int = 100) -> int:
    # Both the dequeue and counter increments roll back if the worker disappears mid-batch.
    rows = db.execute(
        """WITH claimed AS (
               SELECT tenant,seq FROM projection_queue ORDER BY tenant,seq
               LIMIT %s FOR UPDATE SKIP LOCKED
           ), consumed AS (
               DELETE FROM projection_queue q USING claimed c
               WHERE q.tenant=c.tenant AND q.seq=c.seq RETURNING q.tenant,q.seq
           ), counts AS (
               SELECT e.tenant, date_trunc('hour',e.at,'UTC') AS hour,
                      e.command->'target'->>'resource' AS resource,
                      e.receipt->>'effect' AS effect, count(*) AS total
               FROM consumed c JOIN events e USING(tenant,seq) GROUP BY 1,2,3,4
           ), written AS (
               INSERT INTO hourly_decisions(tenant,hour,resource,effect,total)
               SELECT * FROM counts ORDER BY 1,2,3,4
               ON CONFLICT(tenant,hour,resource,effect) DO UPDATE
               SET total=hourly_decisions.total+EXCLUDED.total
           ) SELECT count(*) AS n FROM consumed""",
        (limit,),
    ).fetchone()
    assert rows is not None
    return int(rows["n"])


def rebuild_counters(db: Connection, tenant: str) -> int:
    """Block new events and drain concurrent claims before rebuilding just this tenant."""
    # NO KEY UPDATE also serializes with writers, while allowing workers to validate their FK.
    locked = db.execute(
        "SELECT tenant FROM workspaces WHERE tenant=%s FOR NO KEY UPDATE", (tenant,)
    ).fetchone()
    require(locked is not None, "workspace_not_found", 404)
    # Workers take queue rows before updating the counters. Keep the same lock order here.
    db.execute("DELETE FROM projection_queue WHERE tenant=%s", (tenant,))
    db.execute("DELETE FROM hourly_decisions WHERE tenant=%s", (tenant,))
    groups = db.execute(
        """INSERT INTO hourly_decisions (tenant,hour,resource,effect,total)
           SELECT tenant,date_trunc('hour',at,'UTC'),command->'target'->>'resource',
                  receipt->>'effect',count(*)
           FROM events WHERE tenant=%s AND command->>'kind'='check' GROUP BY 1,2,3,4""",
        (tenant,),
    )
    return groups.rowcount
