import json
import sys
from uuid import uuid4

import pytest

from accessreplay.__main__ import main
from accessreplay.db import execute, project_batch, rebuild_counters, verify, workspace
from accessreplay.engine import Problem
from accessreplay.models import Check, Target

CHECK = Check(kind="check", target=Target(subject="nina", resource="billing", action="read"))


def test_stored_anchor_still_valid_after_new_events(store):
    with store.connect() as db:
        anchor = workspace(db, "north")["digest"]
        execute(db, "north", "nina", CHECK, uuid4())
        head = workspace(db, "north")
        assert verify(db, "north", head, anchor=(1, anchor))["checked"] == 1
        with pytest.raises(Problem, match="anchor_disagreement"):
            verify(db, "north", head, anchor=(2, anchor))
        with pytest.raises(Problem, match="anchor_disagreement"):
            verify(db, "north", head, anchor=(3, anchor))


def test_counters_can_be_rebuilt_without_double_counting(store):
    with store.connect() as db:
        for _ in range(7):
            execute(db, "north", "nina", CHECK, uuid4())
        execute(db, "south", "nina", CHECK, uuid4())
        project_batch(db, 3)
        assert rebuild_counters(db, "north") >= 1
        assert rebuild_counters(db, "north") >= 1
        assert project_batch(db) == 1
        totals = db.execute(
            "SELECT tenant,sum(total) AS n FROM hourly_decisions GROUP BY tenant"
        ).fetchall()
        assert {r["tenant"]: r["n"] for r in totals} == {"north": 7, "south": 1}
        assert verify(db, "north", workspace(db, "north"))["checked"] == 7


def test_checkpoints_are_verified_not_trusted_during_audit(store):
    with store.connect() as db:
        for _ in range(65):
            execute(db, "north", "nina", CHECK, uuid4())
        db.execute(
            "UPDATE checkpoints SET state=jsonb_set(state,'{revision}','99') WHERE tenant='north' AND seq=64"
        )
        with pytest.raises(Problem, match="checkpoint_disagreement"):
            verify(db, "north", workspace(db, "north"))


def test_cli_policy_gate_exits_three_for_new_access(store, dsn, tmp_path, monkeypatch, capsys):
    candidate = tmp_path / "candidate.json"
    candidate.write_text(
        json.dumps({"rules": [{"id": "open", "effect": "allow", "actions": ["export"]}]})
    )
    monkeypatch.setenv("ACCESSREPLAY_DATABASE", dsn)
    monkeypatch.setattr(
        sys, "argv", ["accessreplay", "diff", "north", str(candidate), "--fail-on-gain"]
    )
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 3
    report = json.loads(capsys.readouterr().out)
    assert report["added"] > 0
    with store.connect() as db:
        assert workspace(db, "north")["head"] == 1
