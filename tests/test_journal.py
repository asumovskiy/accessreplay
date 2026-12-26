from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from accessreplay.engine import Problem, apply
from accessreplay.journal import GENESIS, Event, replay
from accessreplay.models import Check, State, Target


def recorded(state):
    at = datetime(2026, 1, 2, tzinfo=timezone.utc)
    first = Event(
        tenant="team",
        seq=1,
        actor="bootstrap",
        request_id=uuid4(),
        at=at,
        previous=GENESIS,
        command={"kind": "initialize", "definition": state.directory.model_dump(mode="json")},
        receipt={"revision": 1},
    ).sealed()
    cmd = Check(kind="check", target=Target(subject="nina", resource="billing", action="read"))
    second = Event(
        tenant="team",
        seq=2,
        actor="nina",
        request_id=uuid4(),
        at=at + timedelta(seconds=1),
        previous=first.digest,
        command=cmd.model_dump(mode="json"),
        receipt=apply(state, "nina", cmd, 2, at).receipt,
    ).sealed()
    return first, second


def test_event_hash_survives_timezone_and_mapping_order(state):
    first, second = recorded(state)
    changed = second.model_copy(
        update={
            "at": second.at.astimezone(timezone(timedelta(hours=8))),
            "receipt": dict(reversed(list(second.receipt.items()))),
        }
    )
    assert changed.checksum() == second.digest
    assert replay([first, changed])[0] == state


def test_replay_checks_receipts_as_well_as_bytes(state):
    first, second = recorded(state)
    wrong = second.model_copy(update={"receipt": {"effect": "deny"}})
    with pytest.raises(Problem, match="journal_disagreement"):
        replay([first, wrong])
    with pytest.raises(Problem, match="receipt_disagreement"):
        replay([first, wrong.sealed()])


def test_replay_rejects_gap_and_unlinked_predecessor(state):
    first, second = recorded(state)
    for change in [{"seq": 3}, {"previous": GENESIS}]:
        with pytest.raises(Problem, match="journal_disagreement"):
            replay([first, second.model_copy(update=change).sealed()])


def test_editor_with_security_role_still_needs_an_independent_publisher(state):
    from accessreplay.models import Policy, Propose, Publish

    person = state.directory.people[0].model_copy(update={"roles": ("editor", "security")})
    directory = state.directory.model_copy(update={"people": (person, *state.directory.people[1:])})
    when = datetime(2026, 1, 1, tzinfo=timezone.utc)
    cmd = Propose(kind="propose", base=1, policy=Policy(rules=()), reason="Freeze changes")
    pending = apply(State(directory=directory), "nina", cmd, 2, when).state
    vote = Publish(kind="publish", proposal=2, approve=True, reason="Accept changes")
    with pytest.raises(Problem, match="self_review"):
        apply(pending, "nina", vote, 3, when)
