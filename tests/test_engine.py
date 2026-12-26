from datetime import datetime, timedelta, timezone
from itertools import permutations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from accessreplay.engine import Evaluator, Problem, apply, simulate
from accessreplay.models import (
    Ask,
    Check,
    Definition,
    Policy,
    Propose,
    Publish,
    Review,
    Revoke,
    Rule,
    State,
    Suspend,
    Target,
    Terms,
)

AT = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
WHY = "reviewed deployment window"
TARGET = Target(subject="nina", resource="billing", action="deploy")
ASK = Ask(kind="request", resource="billing", action="deploy", minutes=45, reason=WHY)


def vote(ticket, expected, lane="reviewer", approve=True):
    return Review(
        kind="review", ticket=ticket, expected=expected, lane=lane, approve=approve, reason=WHY
    )


def suspend(person, disabled=True):
    return Suspend(kind="suspend", person=person, disabled=disabled, reason=WHY)


def active(state):
    pending = apply(state, "nina", ASK, 2, AT).state
    reviewed = apply(pending, "timur", vote(2, 2), 3, AT).state
    return apply(reviewed, "mira", vote(2, 3, "security"), 4, AT).state


def test_dual_review_then_half_open_expiry(state):
    pending = apply(state, "nina", ASK, 2, AT).state
    reviewed = apply(pending, "timur", vote(2, 2), 3, AT).state
    assert Evaluator(reviewed, AT).decide(TARGET).effect == "approval"
    grant = apply(reviewed, "mira", vote(2, 3, "security"), 4, AT + timedelta(minutes=3)).state
    end = AT + timedelta(minutes=48)
    assert Evaluator(grant, end - timedelta(microseconds=1)).decide(TARGET).grant == 2
    assert Evaluator(grant, end).decide(TARGET).effect == "approval"
    assert grant.tickets[0].status(end) == "expired"


def test_same_actor_cannot_fill_both_roles(state):
    pending = apply(state, "nina", ASK, 2, AT).state
    step = apply(pending, "ian", vote(2, 2), 3, AT).state
    with pytest.raises(Problem, match="repeat_reviewer"):
        apply(step, "ian", vote(2, 3, "security"), 4, AT)
    with pytest.raises(Problem, match="already_reviewed"):
        apply(step, "timur", vote(2, 3), 4, AT)


def test_requester_cannot_review_own_ticket(state):
    pending = apply(state, "timur", ASK, 2, AT).state
    with pytest.raises(Problem, match="self_review"):
        apply(pending, "timur", vote(2, 2), 3, AT)
    with pytest.raises(Problem, match="cannot_review"):
        apply(pending, "max", vote(2, 2), 3, AT)
    with pytest.raises(Problem, match="wrong_lane"):
        apply(pending, "mira", vote(2, 2), 3, AT)
    with pytest.raises(Problem, match="already_open"):
        apply(pending, "timur", ASK, 3, AT)


def test_reviewer_cannot_revive_an_expired_or_rejected_request(state):
    pending = apply(state, "nina", ASK, 2, AT).state
    with pytest.raises(Problem, match="not_pending"):
        apply(pending, "timur", vote(2, 2), 3, AT + timedelta(days=1))
    rejected = apply(pending, "vera", vote(2, 2, approve=False), 3, AT).state
    with pytest.raises(Problem, match="not_pending"):
        apply(rejected, "timur", vote(2, 3), 4, AT)


def test_revocation_ends_access_and_preserves_history(state):
    live = active(state)
    cmd = Revoke(kind="revoke", ticket=2, expected=4, reason=WHY)
    with pytest.raises(Problem, match="cannot_revoke"):
        apply(live, "timur", cmd, 5, AT)
    closed = apply(live, "nina", cmd, 5, AT).state
    assert Evaluator(live, AT).decide(TARGET).reason == "temporary_grant"
    assert Evaluator(closed, AT).decide(TARGET).reason == "needs_review"


@pytest.mark.parametrize("person", ["nina", "timur", "mira"])
def test_suspension_invalidates_dependent_grants_permanently(state, person):
    blocked = apply(active(state), "ian", suspend(person), 5, AT).state
    restored = apply(blocked, "ian", suspend(person, False), 6, AT).state
    assert restored.tickets[0].status(AT) == "superseded"
    assert Evaluator(restored, AT).decide(TARGET).effect == "approval"
    with pytest.raises(Problem, match="inactive_principal"):
        apply(blocked, person, ASK, 7, AT)


def test_most_restrictive_matching_rule_wins_for_all_orderings(state):
    rules = [
        Rule(id="all", effect="allow", actions=("deploy",)),
        Rule(id="short", effect="approval", actions=("deploy",), terms=Terms(max_minutes=10)),
        Rule(
            id="dual",
            effect="approval",
            actions=("deploy",),
            terms=Terms(max_minutes=40, security_review=True),
        ),
    ]
    for sequence in permutations(rules):
        updated = state.directory.model_copy(update={"policy": Policy(rules=sequence)})
        d = Evaluator(State(directory=updated), AT).decide(TARGET)
        assert d.effect == "approval" and d.terms.max_minutes == 10 and d.terms.security_review
    rules.append(Rule(id="block", effect="deny", actions=("deploy",)))
    for sequence in permutations(rules):
        updated = state.directory.model_copy(update={"policy": Policy(rules=sequence)})
        assert Evaluator(State(directory=updated), AT).decide(TARGET).reason == "explicit_deny"


def test_policy_proposal_immutable_and_prunes_grants(state):
    live = active(state)
    policy = Policy(rules=())
    cmd = Propose(kind="propose", base=1, policy=policy, reason=WHY)
    proposed = apply(live, "nina", cmd, 5, AT).state
    assert proposed.revision == 1
    publish = Publish(kind="publish", proposal=5, approve=True, reason=WHY)
    with pytest.raises(Problem, match="security_only"):
        apply(proposed, "nina", publish, 6, AT)
    result = apply(proposed, "mira", publish, 6, AT).state
    assert result.revision == 6 and result.tickets[0].status(AT) == "superseded"
    assert Evaluator(result, AT).decide(TARGET).effect == "deny"
    with pytest.raises(Problem, match="stale_policy"):
        apply(result, "nina", cmd, 7, AT)


def test_explicit_deny_clearance_and_unknown_inputs(state):
    model = Evaluator(state, AT)
    assert (
        model.decide(Target(subject="ada", resource="orders", action="export")).reason
        == "explicit_deny"
    )
    assert (
        model.decide(Target(subject="leo", resource="billing", action="read")).reason == "clearance"
    )
    assert (
        model.decide(Target(subject="noone", resource="logs", action="read")).reason
        == "unknown_target"
    )
    with pytest.raises(Problem, match="self_only"):
        apply(state, "leo", Check(kind="check", target=TARGET), 2, AT)
    with pytest.raises(Problem, match="duration_exceeded"):
        apply(state, "nina", ASK.model_copy(update={"minutes": 61}), 2, AT)


def test_preview_matches_published_effects(state):
    state = active(state)
    assert simulate(state, state.directory.policy, AT)["changed"] == 0
    candidate = Policy(rules=(Rule(id="view", effect="allow", actions=("read",)),))
    report = simulate(state, candidate, AT)
    proposal = Propose(kind="propose", base=1, policy=candidate, reason=WHY)
    vote = Publish(kind="publish", proposal=5, approve=True, reason=WHY)
    new = apply(apply(state, "nina", proposal, 5, AT).state, "mira", vote, 6, AT).state
    assert report["checked"] == 120 and report["removed"] > 0 and report["added"] > 0
    for row in report["rows"]:
        assert Evaluator(new, AT).decide(row["target"]) == row["after"]


def test_policy_rejects_duplicate_names_and_unknown_references(directory):
    with pytest.raises(ValidationError):
        Policy(rules=(directory.policy.rules[0],) * 2)
    unknown = Policy(
        rules=(Rule(id="oops", groups=("missing",), actions=("read",), effect="allow"),)
    )
    with pytest.raises(ValueError, match="unknown group"):
        Definition.model_validate({**directory.model_dump(), "policy": unknown})


@given(
    st.integers(min_value=1, max_value=1440),
    st.integers(min_value=1, max_value=1440),
    st.booleans(),
)
def test_approval_intersection_uses_strictest_bound(a, b, dual):
    from accessreplay.demo import EXAMPLE

    directory = Definition.model_validate_json(EXAMPLE.read_bytes())
    rules = tuple(
        Rule(
            id=f"r{i}",
            actions=("deploy",),
            effect="approval",
            terms=Terms(max_minutes=n, security_review=i == 1 and dual),
        )
        for i, n in enumerate([a, b])
    )
    config = directory.model_copy(update={"policy": Policy(rules=rules)})
    decision = Evaluator(State(directory=config), AT).decide(TARGET)
    assert decision.terms == Terms(max_minutes=min(a, b), security_review=dual)
