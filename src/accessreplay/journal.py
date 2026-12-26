import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import RootModel

from .engine import Evaluator, Problem, apply, require, with_policy
from .models import Check, Command, Definition, Model, Policy, State

GENESIS = "0" * 64


class RecordedCommand(RootModel[Command]):
    pass


class Event(Model):
    tenant: str
    seq: int
    at: datetime
    actor: str
    request_id: UUID
    command: dict[str, Any]
    receipt: dict[str, Any]
    previous: str
    digest: str = ""

    def checksum(self) -> str:
        payload = self.model_dump(mode="json", exclude={"digest"})
        payload["at"] = self.at.astimezone(timezone.utc).isoformat(timespec="microseconds")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def sealed(self) -> "Event":
        return self.model_copy(update={"digest": self.checksum()})

    def project(self, state: State | None) -> State:
        if self.seq == 1:
            return State(directory=Definition.model_validate(self.command["definition"]))
        if state is None:
            raise Problem("missing_genesis", 500)
        cmd = RecordedCommand.model_validate(self.command).root
        result = apply(state, self.actor, cmd, self.seq, self.at)
        require(result.receipt == self.receipt, "receipt_disagreement", 500)
        return result.state


def replay(
    events: list[Event],
    *,
    candidate: Policy | None = None,
    state: State | None = None,
    previous: str = GENESIS,
    first: int = 1,
) -> tuple[State, dict[str, Any]]:
    """Re-run original commands. A shadow policy may observe checks, never rewrite the past."""
    changed = checks = gained = lost = 0
    sample: list[dict[str, Any]] = []
    for number, event in enumerate(events, start=first):
        require(
            event.seq == number and event.previous == previous and event.digest == event.checksum(),
            "journal_disagreement",
            500,
        )
        if event.command["kind"] == "check":
            checks += 1
        if state and candidate and event.command["kind"] == "check":
            cmd = Check.model_validate(event.command)
            shadow = Evaluator(with_policy(state, candidate, -1), event.at).decide(cmd.target)
            actual = event.receipt["effect"]
            if actual != shadow.effect:
                changed += 1
                gained += int(shadow.effect == "allow")
                lost += int(actual == "allow")
                if len(sample) < 100:
                    sample.append(
                        {
                            "seq": number,
                            "target": cmd.target,
                            "before": actual,
                            "after": shadow.effect,
                            "reason": shadow.reason,
                        }
                    )
        state = event.project(state)
        previous = event.digest
    if state is None:
        raise Problem("missing_genesis", 500)
    return state, {
        "checked": checks,
        "changed": changed,
        "added": gained,
        "removed": lost,
        "truncated": len(sample) < changed,
        "rows": sample,
    }
