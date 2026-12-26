"""Pure transition functions. Time always comes from the event, never from the host clock."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .models import (
    Approval,
    Ask,
    Check,
    Command,
    Decision,
    Person,
    Policy,
    Proposal,
    Propose,
    Publish,
    Review,
    Revoke,
    State,
    Suspend,
    Target,
    Terms,
    Ticket,
)


class Problem(Exception):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


def require(condition: bool, code: str, status: int = 409) -> None:
    if not condition:
        raise Problem(code, status)


def identify(state: State, actor: str) -> Person:
    person = next((p for p in state.directory.people if p.id == actor), None)
    if person is None or actor in state.suspended:
        raise Problem("inactive_principal", 403)
    return person


class Evaluator:
    """Compile lookup tables once per state, especially for exhaustive policy diffs."""

    def __init__(self, state: State, at: datetime):
        self.state = state
        self.people = {p.id: p for p in state.directory.people}
        self.resources = {r.id: r for r in state.directory.resources}
        self.grants = {t.target: t for t in state.tickets if t.status(at) == "active"}

    def decide(self, target: Target) -> Decision:
        person = self.people.get(target.subject)
        resource = self.resources.get(target.resource)
        if not person or not resource or target.action not in resource.actions:
            return Decision(effect="deny", reason="unknown_target")
        if person.id in self.state.suspended:
            return Decision(effect="deny", reason="suspended")
        if person.clearance < resource.level:
            return Decision(effect="deny", reason="clearance")
        matched = [
            r
            for r in self.state.directory.policy.rules
            if target.action in r.actions
            and (not r.resources or resource.id in r.resources)
            and (not r.environments or resource.environment in r.environments)
            and (not r.groups or any(g in person.groups for g in r.groups))
        ]
        ids = tuple(sorted(rule.id for rule in matched))
        if not matched:
            return Decision(effect="deny", reason="default_deny")
        if any(r.effect == "deny" for r in matched):
            return Decision(effect="deny", matched=ids, reason="explicit_deny")
        restrictions = [rule.terms for rule in matched if rule.terms]
        if not restrictions:
            return Decision(effect="allow", matched=ids, reason="standing_access")
        terms = Terms(
            max_minutes=min(t.max_minutes for t in restrictions),
            security_review=any(t.security_review for t in restrictions),
        )
        grant = self.grants.get(target)
        if grant and grant.terms == terms:
            return Decision(
                effect="allow", reason="temporary_grant", matched=ids, grant=grant.id, terms=terms
            )
        return Decision(effect="approval", matched=ids, reason="needs_review", terms=terms)


def with_policy(state: State, policy: Policy, seq: int) -> State:
    # Replay can overlay rules while preserving the original grant history.
    directory = state.directory.model_copy(update={"policy": policy})
    return state.model_copy(update={"directory": directory, "revision": seq})


def _invalidate(state: State, at: datetime, seq: int, person: str | None = None) -> State:
    def update(ticket: Ticket) -> Ticket:
        if ticket.status(at) not in ("pending", "active"):
            return ticket
        if (
            person
            and ticket.target.subject != person
            and not any(a.actor == person for a in ticket.approvals)
        ):
            return ticket
        return ticket.model_copy(update={"closed": "superseded", "updated": seq})

    return state.model_copy(update={"tickets": tuple(map(update, state.tickets))})


@dataclass(frozen=True)
class Change:
    state: State
    receipt: dict[str, Any]


def _ask(state: State, actor: Person, cmd: Ask, seq: int, at: datetime) -> Change:
    target = Target(subject=actor.id, resource=cmd.resource, action=cmd.action)
    require(
        not any(
            t.target == target and t.status(at) in ("pending", "active") for t in state.tickets
        ),
        "already_open",
    )
    decision = Evaluator(state, at).decide(target)
    if decision.effect != "approval" or not decision.terms:
        raise Problem("not_requestable", 403)
    require(cmd.minutes <= decision.terms.max_minutes, "duration_exceeded", 422)
    ticket = Ticket(
        id=seq,
        target=target,
        reason=cmd.reason,
        requested=at,
        minutes=cmd.minutes,
        terms=decision.terms,
        deadline=at + timedelta(hours=24),
        updated=seq,
    )
    return Change(
        state.model_copy(update={"tickets": (*state.tickets, ticket)}),
        {"ticket": seq, "status": "pending"},
    )


def _review(state: State, actor: Person, cmd: Review | Revoke, seq: int, at: datetime) -> Change:
    ticket = next((t for t in state.tickets if t.id == cmd.ticket), None)
    if not ticket:
        raise Problem("ticket_not_found", 404)
    require(
        ticket.target.subject == actor.id or bool(set(actor.roles) & {"reviewer", "security"}),
        "cannot_review" if isinstance(cmd, Review) else "cannot_revoke",
        403,
    )
    require(ticket.updated == cmd.expected, "stale_ticket")
    fields: dict[str, Any] = {"updated": seq}
    if isinstance(cmd, Revoke):
        require(
            actor.id == ticket.target.subject or "security" in actor.roles, "cannot_revoke", 403
        )
        require(ticket.status(at) in ("pending", "active"), "already_closed")
        fields["closed"] = "revoked"
    else:
        require(ticket.target.subject != actor.id, "self_review", 403)
        require(cmd.lane in actor.roles and cmd.lane in ticket.terms.lanes, "wrong_lane", 403)
        require(ticket.status(at) == "pending", "not_pending")
        require(all(a.actor != actor.id for a in ticket.approvals), "repeat_reviewer", 403)
        require(all(a.lane != cmd.lane for a in ticket.approvals), "already_reviewed")
        if cmd.approve:
            vote = Approval(lane=cmd.lane, actor=actor.id, at=at, reason=cmd.reason)
            approvals = (*ticket.approvals, vote)
            fields["approvals"] = approvals
            if len(approvals) == len(ticket.terms.lanes):
                fields["expires"] = at + timedelta(minutes=ticket.minutes)
        else:
            fields["closed"] = "rejected"
    changed = ticket.model_copy(update=fields)
    tickets = tuple(changed if t.id == ticket.id else t for t in state.tickets)
    return Change(
        state.model_copy(update={"tickets": tickets}),
        {"ticket": ticket.id, "status": changed.status(at)},
    )


def _propose(state: State, actor: Person, cmd: Propose, seq: int) -> Change:
    require("editor" in actor.roles, "editor_only", 403)
    require(state.revision == cmd.base, "stale_policy")
    require(cmd.policy != state.directory.policy, "no_changes")
    try:
        cmd.policy.validate_targets(state.directory.people, state.directory.resources)
    except ValueError as error:
        raise Problem("unknown_selector", 422) from error
    pending = Proposal(id=seq, author=actor.id, base=cmd.base, reason=cmd.reason, policy=cmd.policy)
    return Change(
        state.model_copy(update={"proposals": (*state.proposals, pending)}), {"proposal": seq}
    )


def _publish(state: State, actor: Person, cmd: Publish, seq: int, at: datetime) -> Change:
    require("security" in actor.roles, "security_only", 403)
    found = next((p for p in state.proposals if p.id == cmd.proposal), None)
    if not found:
        raise Problem("proposal_not_found", 404)
    require(actor.id != found.author, "self_review", 403)
    require(found.author not in state.suspended, "author_suspended")
    require(found.result is None, "already_closed")
    require(found.base == state.revision, "stale_policy")
    updated = found.model_copy(update={"result": "published" if cmd.approve else "rejected"})
    proposals = tuple(updated if p.id == found.id else p for p in state.proposals)
    state = state.model_copy(update={"proposals": proposals})
    if cmd.approve:
        # Publication closes every open ticket, even when only one rule changed.
        state = _invalidate(with_policy(state, found.policy, seq), at, seq)
    return Change(
        state, {"proposal": found.id, "revision": state.revision, "result": updated.result}
    )


def apply(state: State, actor_id: str, cmd: Command, seq: int, at: datetime) -> Change:
    actor = identify(state, actor_id)
    if isinstance(cmd, Ask):
        return _ask(state, actor, cmd, seq, at)
    if isinstance(cmd, (Review, Revoke)):
        return _review(state, actor, cmd, seq, at)
    if isinstance(cmd, Propose):
        return _propose(state, actor, cmd, seq)
    if isinstance(cmd, Publish):
        return _publish(state, actor, cmd, seq, at)
    if isinstance(cmd, Suspend):
        require("security" in actor.roles, "security_only", 403)
        require(actor.id != cmd.person, "self_suspension", 403)
        require(any(p.id == cmd.person for p in state.directory.people), "person_not_found", 404)
        disabled = set(state.suspended)
        require(cmd.disabled != (cmd.person in disabled), "no_changes")
        if cmd.disabled:
            disabled.add(cmd.person)
            state = _invalidate(state, at, seq, cmd.person)
        else:
            disabled.remove(cmd.person)
        return Change(
            state.model_copy(update={"suspended": tuple(sorted(disabled))}),
            {"person": cmd.person, "disabled": cmd.disabled},
        )
    if isinstance(cmd, Check):
        require(cmd.target.subject == actor.id or "auditor" in actor.roles, "self_only", 403)
        result = Evaluator(state, at).decide(cmd.target)
        return Change(state, result.model_dump(mode="json"))
    raise AssertionError("unknown command")


def simulate(state: State, candidate: Policy, at: datetime, limit: int = 250) -> dict[str, Any]:
    try:
        candidate.validate_targets(state.directory.people, state.directory.resources)
    except ValueError as error:
        raise Problem("unknown_selector", 422) from error
    current = Evaluator(state, at)
    future = (
        current
        if candidate == state.directory.policy
        else Evaluator(_invalidate(with_policy(state, candidate, -1), at, -1), at)
    )
    rows: list[dict[str, Any]] = []
    checked = added = removed = changed = 0
    for person in state.directory.people:
        for asset in state.directory.resources:
            for action in asset.actions:
                target = Target(subject=person.id, resource=asset.id, action=action)
                checked += 1
                before, after = current.decide(target), future.decide(target)
                if (before.effect, before.terms) == (after.effect, after.terms):
                    continue
                changed += 1
                added += int(after.effect == "allow" and before.effect != "allow")
                removed += int(before.effect == "allow" and after.effect != "allow")
                if len(rows) < limit:
                    rows.append({"target": target, "before": before, "after": after})
    return {
        "checked": checked,
        "changed": changed,
        "added": added,
        "removed": removed,
        "truncated": changed > len(rows),
        "rows": rows,
    }
