from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest

from accessreplay.db import execute, historical, migrate, now, project_batch, verify, workspace
from accessreplay.demo import DEMO, seed
from accessreplay.engine import Evaluator, Problem
from accessreplay.models import Ask, Check, Policy, Review, State, Target

ASK = Ask(kind="request", resource="billing", action="deploy", minutes=15, reason="release a patch")
TARGET = Target(subject="nina", resource="billing", action="deploy")
CHECK = Check(kind="check", target=TARGET)


def test_reapply_migrations(store, dsn):
    migrate(dsn)
    with store.connect(read=True) as db:
        assert db.execute("SELECT count(*) AS n FROM accessreplay_migrations").fetchone()["n"] == 2
        assert workspace(db, "north")["head"] == 1


def test_one_request_accepted_during_concurrent_retries(store):
    gate = Barrier(10, timeout=10)
    key = uuid4()

    def submit(i):
        gate.wait()
        with store.connect() as db:
            return execute(db, "north", "nina", ASK, key)

    with ThreadPoolExecutor(10) as pool:
        receipts = list(pool.map(submit, range(10)))
    assert {r["seq"] for r in receipts} == {2}
    assert sum(r["replayed"] for r in receipts) == 9
    with store.connect() as db:
        assert workspace(db, "north")["head"] == 2
        assert workspace(db, "south")["head"] == 1
        with pytest.raises(Problem, match="idempotency_conflict"):
            execute(db, "north", "nina", ASK.model_copy(update={"minutes": 25}), key)


def test_simultaneous_incompatible_reviews_are_not_merged(store):
    with store.connect() as db:
        execute(db, "north", "nina", ASK, uuid4())
    gate = Barrier(2, timeout=8)

    def submit(approve):
        gate.wait()
        command = Review(
            kind="review",
            ticket=2,
            expected=2,
            lane="reviewer",
            approve=approve,
            reason="concurrent vote",
        )
        try:
            with store.connect() as db:
                return execute(db, "north", "timur" if approve else "vera", command, uuid4())[
                    "status"
                ]
        except Problem as err:
            return err.code

    with ThreadPoolExecutor(2) as pool:
        result = list(pool.map(submit, [True, False]))
    assert result.count("stale_ticket") == 1
    with store.connect(read=True) as db:
        assert verify(db, "north", workspace(db, "north"))["head"] == 3


def test_queue_claim_rolls_back_and_parallel_workers_count_once(store):
    with store.connect() as db:
        for _ in range(75):
            execute(db, "north", "nina", CHECK, uuid4())
    with pytest.raises(RuntimeError), store.connect() as db:
        assert project_batch(db, 10) == 10
        raise RuntimeError("worker stopped")

    def drain(_):
        with store.connect() as db:
            return project_batch(db, 9)

    with ThreadPoolExecutor(5) as pool:
        assert sum(pool.map(drain, range(15))) == 75
    with store.connect() as db:
        assert project_batch(db) == 0
        assert db.execute("SELECT sum(total) AS n FROM hourly_decisions").fetchone()["n"] == 75


@pytest.mark.parametrize(
    "sql", ["UPDATE events SET actor='changed'", "DELETE FROM events", "TRUNCATE events CASCADE"]
)
def test_event_journal_rejects_mutation(store, sql):
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"), store.connect() as db:
        db.execute(sql)


def test_replay_reconstructs_expiry_without_timer_and_crosses_snapshot_boundary(store):
    with store.connect() as db:
        seed(db)
        head = workspace(db, DEMO)
        at = head["created_at"] + timedelta(hours=24)
        for minutes, effect in [
            (165, "approval"),
            (140, "allow"),
            (130, "approval"),
            (5, "approval"),
        ]:
            instant = at - timedelta(minutes=minutes)
            seq, state = historical(db, DEMO, head, instant)
            assert seq > 128
            assert Evaluator(state, instant).decide(TARGET).effect == effect
        report = verify(db, DEMO, head, Policy(rules=()))
        assert report["checked"] > 150 and report["removed"] > 0 and report["added"] == 0
        assert report["verified"] and report["head"] == head["head"]
        assert workspace(db, DEMO) == head


def test_replay_detects_a_divergent_cached_state(store):
    with store.connect() as db:
        db.execute(
            "UPDATE workspaces SET state=jsonb_set(state,'{revision}','99') WHERE tenant='north'"
        )
        with pytest.raises(Problem, match="projection_disagreement"):
            verify(db, "north", workspace(db, "north"))


def test_checks_never_return_stale_receipts(store):
    key = uuid4()
    with store.connect() as db:
        assert execute(db, "north", "nina", CHECK, key)["effect"] == "approval"
        with pytest.raises(Problem, match="check_requires_fresh_id"):
            execute(db, "north", "nina", CHECK, key)


def test_rollback_covers_journal_state_and_projection(store):
    with pytest.raises(RuntimeError), store.connect() as db:
        execute(db, "north", "nina", ASK, uuid4())
        execute(db, "north", "nina", CHECK, uuid4())
        raise RuntimeError("interrupted")
    with store.connect() as db:
        head = workspace(db, "north")
        assert not State.model_validate(head["state"]).tickets
        assert head["head"] == 1 and project_batch(db) == 0
        assert verify(db, "north", head)["verified"]


def test_older_clock_cannot_shorten_or_reorder_the_journal(store):
    with store.connect() as db:
        with pytest.raises(Problem, match="clock_regression"):
            execute(db, "north", "nina", ASK, uuid4(), seed_time=now(db) - timedelta(hours=2))
