"""Bound delegation admission, coordination, stopping, budget and reassignment."""

from dataclasses import dataclass, replace
from itertools import permutations

from .contract import Model, Progress
from .coordinated import models as coordinated_models


def models() -> list[Model]:
    """Return the delegation chapter's independent checking obligations."""
    return [
        _admission(), _coordination(), _cancellation(), _budget(), _reassignment(),
        _independent_effects(), _online_boundary(), *coordinated_models(),
    ]


def _admission():
    return Model(
        "delegation-admission", "delegation",
        "Four agent/order pairs, two authenticated roots, two authorized tuples, "
        "one child request, two grant versions, one expiry and one context base.",
        _Admission(), _admission_steps, _admission_violations,
        {
            "matching-chain-binds-and-replays": lambda s: s.accepted == "exact" and s.reply == "replay",
            "visible-changed-body-conflicts": lambda s: s.accepted == "exact" and s.reply == "conflict",
            "missing-base-is-gap": lambda s: s.reply == "gap",
            "context-arrival-allows-admission": lambda s: s.context and s.accepted == "delta",
            "live-binding-allows-return": lambda s: s.returned,
            "revocation-denies-return": lambda s: s.accepted == "exact" and not s.live and s.reply == "denied",
        },
        {
            "skip-lineage": "verified-lineage",
            "mix-tuple-dimensions": "inseparable-authority",
            "omit-parent-scope": "hop-narrows-authority",
            "omit-receiver-policy": "hop-narrows-authority",
            "allow-redelegation-expansion": "constraints-narrow",
            "accept-stale-version": "constraints-narrow",
            "accept-expired": "constraints-narrow",
            "accept-longer-expiry": "constraints-narrow",
            "borrow-context": "exact-context-base",
            "overwrite-binding": "immutable-delegation",
            "skip-current-return-check": "current-return-authority",
        },
        (Progress("resolve-delta", lambda s: s.live and not s.accepted,
                  lambda s: s.accepted == "delta"),),
    )


@dataclass(frozen=True)
class _Admission:
    context: bool = False
    live: bool = True
    accepted: str = ""
    reply: str = ""
    returned: bool = False


@dataclass(frozen=True)
class _Proposal:
    lineage: tuple = (("A", "root"), ("B", "root"))
    scope: tuple = ("evaluate", "data-v1", "read", "C", "report")
    redelegate: bool = False
    grant_version: int = 2
    expiry: int = 1
    delta: bool = False
    goal: str = "original"


_EXACT = _Proposal()
_OTHER = ("review", "data-v2", "compare", "C", "metrics")
_PARENT_ONLY = ("evaluate", "data-v1", "read", "C", "metrics")
_RECEIVER_ONLY = ("evaluate", "data-v2", "read", "C", "report")
_ROOT_GRANT = {_EXACT.scope, _OTHER, _PARENT_ONLY, _RECEIVER_ONLY}
_PARENT_GRANT = _ROOT_GRANT - {_RECEIVER_ONLY}
_RECEIVER_POLICY = _ROOT_GRANT - {_PARENT_ONLY}
_TRUSTED_PARENT = {("B", "root"): ("A", "root"), ("B", "other-parent"): ("D", "other-root")}
_PROPOSALS = {
    "exact": _EXACT,
    "changed-goal": replace(_EXACT, goal="changed"),
    "delta": replace(_EXACT, delta=True),
    "missing-link": replace(_EXACT, lineage=(("A", "root"),)),
    "fabricated-link": replace(_EXACT, lineage=(("A", "root"), ("E", "forged"), ("B", "root"))),
    "cross-root": replace(_EXACT, lineage=(("D", "other-root"), ("B", "root"))),
    "repeated-agent": replace(_EXACT, lineage=(("A", "root"), ("A", "extra"), ("B", "root"))),
    "delegate-in-lineage": replace(_EXACT, lineage=(("A", "root"), ("C", "extra"), ("B", "root"))),
    "mixed-tuple": replace(_EXACT, scope=("review", "data-v1", "compare", "C", "report")),
    "receiver-excludes": replace(_EXACT, scope=_PARENT_ONLY),
    "parent-excludes": replace(_EXACT, scope=_RECEIVER_ONLY),
    "re-delegate": replace(_EXACT, redelegate=True),
    "old-version": replace(_EXACT, grant_version=1),
    "longer-expiry": replace(_EXACT, expiry=2),
}


def _verified_chain(lineage):
    if not lineage or lineage[0] != ("A", "root") or lineage[-1] != ("B", "root"):
        return False
    agents = {agent for agent, _ in lineage}
    edges = zip(lineage, lineage[1:])
    return ("C" not in agents and len(agents) == len(lineage)
            and len(set(lineage)) == len(lineage)
            and all(_TRUSTED_PARENT.get(child) == parent for parent, child in edges))


def _effective_scope(fault):
    tuples = _ROOT_GRANT
    if fault != "omit-parent-scope":
        tuples = tuples & _PARENT_GRANT
    if fault != "omit-receiver-policy":
        tuples = tuples & _RECEIVER_POLICY
    return tuples


def _decide_admission(state, name, proposal, fault):
    if not _verified_chain(proposal.lineage) and fault != "skip-lineage":
        return "invalid"
    scopes = _effective_scope(fault)
    allowed = proposal.scope in scopes
    if fault == "mix-tuple-dimensions":
        allowed = all(value in column for value, column in zip(proposal.scope, zip(*scopes)))
    if (not allowed
        or (proposal.redelegate and fault != "allow-redelegation-expansion")
        or (proposal.grant_version != 2 and fault != "accept-stale-version")
        or (proposal.expiry > 1 and fault != "accept-longer-expiry")
        or (not state.live and fault != "accept-expired")):
        return "denied"
    if proposal.delta and not state.context and fault != "borrow-context":
        return "gap"
    if state.accepted and state.accepted != name and fault != "overwrite-binding":
        return "conflict"
    return "replay" if state.accepted == name else "accepted"


def _admission_steps(state, fault):
    if not state.context:
        yield "receive authorized matching context base", replace(state, context=True)
    if state.live:
        yield "expire grant", replace(state, live=False)
    for name, proposal in _PROPOSALS.items():
        reply = _decide_admission(state, name, proposal, fault)
        binding = name if reply == "accepted" else state.accepted
        yield f"deliver delegate {name}", replace(state, accepted=binding, reply=reply)
    if state.accepted:
        authorized = state.live or fault == "skip-current-return-check"
        yield "resolve and return result", replace(
            state, returned=state.returned or authorized, reply="returned" if authorized else "denied"
        )


def _admission_violations(before, event, after):
    if after.reply == "returned" and event == "resolve and return result" and not before.live:
        yield "current-return-authority"
    if after.accepted == before.accepted:
        return
    if before.accepted:
        yield "immutable-delegation"
    proposal = _PROPOSALS[after.accepted]
    if proposal.lineage != (("A", "root"), ("B", "root")):
        yield "verified-lineage"
    if proposal.scope not in _ROOT_GRANT:
        yield "inseparable-authority"
    elif proposal.scope != _EXACT.scope and proposal.scope != _OTHER:
        yield "hop-narrows-authority"
    if not before.live or proposal.grant_version != 2 or proposal.expiry != 1 or proposal.redelegate:
        yield "constraints-narrow"
    if proposal.delta and not before.context:
        yield "exact-context-base"


def _coordination():
    return Model(
        "delegation-coordination", "delegation",
        "Three orders, independently evidenced wait routes, current candidate, "
        "one exposed reviewer and one eligible reviewer, two channel generations.",
        _Coordination(), _coordination_steps, _coordination_violations,
        {
            "stopped-waiter-rejects-prepared-edge": lambda s: s.wait_rejected == "0->1",
            "stopped-target-rejects-prepared-edge": lambda s: s.wait_rejected == "1->0",
            "stop-clears-outgoing-and-preserves-incoming": lambda s: (
                s.stopped and s.stop_saw_both_directions and any(target == 0 for _, target in s.waits)
            ),
            "incoming-wait-settles-after-target-stops": lambda s: s.incoming_closed == "resolve",
            "incoming-wait-withdraws-after-target-stops": lambda s: s.incoming_closed == "withdraw",
            "exposed-reviewer-selection-rejected": lambda s: s.review_rejected and s.exposed and not s.revoked,
            "revoked-reviewer-selection-rejected": lambda s: s.review_rejected and s.revoked and not s.exposed,
            "verified-chain-and-sibling-work": lambda s: len(s.waits) == 2 and s.sibling_done,
            "opposite-waits-prepared-concurrently": lambda s: s.proposals == {(0, 1), (1, 0)},
            "review-by-distinct-eligible-identity": lambda s: s.reviewer == "eligible",
            "exposure-survives-reconnect": lambda s: s.exposed and s.reconnected and s.reviewer == "eligible",
        },
        {"allow-cycle": "acyclic-waits", "commit-stale-wait-check": "acyclic-waits",
         "assume-unknown-safe": "verified-waits",
         "forget-exposure": "independent-review",
         "commit-after-waiter-stop": "stopped-wait-endpoint-has-no-new-edge",
         "commit-after-target-stop": "stopped-wait-endpoint-has-no-new-edge",
         "drop-incoming-on-stop": "stop-only-clears-originated-waits",
         "keep-outgoing-on-stop": "stop-only-clears-originated-waits",
         "release-cached-reviewer": "independent-review"},
        (
            Progress("sibling-remains-runnable", lambda s: bool(s.waits), lambda s: s.sibling_done),
            Progress("eligible-review-available", lambda s: s.exposed, lambda s: bool(s.reviewer)),
        ),
    )


@dataclass(frozen=True)
class _Coordination:
    verified: bool = False
    waits: frozenset = frozenset()
    proposals: frozenset = frozenset()
    exposed: bool = False
    reconnected: bool = False
    reviewer: str = ""
    sibling_done: bool = False
    stopped: bool = False
    wait_rejected: str = ""
    stop_saw_both_directions: bool = False
    incoming_closed: str = ""
    selected: bool = False
    revoked: bool = False
    review_rejected: bool = False


# Only one path can be initially verified. A graph hint is not the missing proof.
_KNOWN_WAIT = (0, 1)


def _reachable_from(edges, start):
    reached = {start}
    while True:
        next_reached = reached | {end for origin, end in edges if origin in reached}
        if next_reached == reached:
            return reached
        reached = next_reached


def _coordination_steps(state, fault):
    if not state.verified:
        yield "verify remaining live dependencies", replace(state, verified=True)
    if not state.stopped:
        yield "stop waiter 0", _stop_waiter(state, fault)
    yield from _wait_steps(state, fault)
    yield from _review_steps(state, fault)


def _stop_waiter(state, fault):
    outgoing = {edge for edge in state.waits if edge[0] == 0}
    incoming = {edge for edge in state.waits if edge[1] == 0}
    removed = set() if fault == "keep-outgoing-on-stop" else outgoing
    if fault == "drop-incoming-on-stop":
        removed = removed | incoming
    return replace(
        state, stopped=True, waits=state.waits - removed,
        stop_saw_both_directions=bool(outgoing and incoming),
    )


def _wait_steps(state, fault):
    for origin, target in permutations(range(3), 2):
        edge = (origin, target)
        if edge in state.waits:
            for operation in ("resolve", "withdraw"):
                closed = operation if state.stopped and target == 0 else state.incoming_closed
                yield f"{operation} wait {origin}->{target}", replace(
                    state, waits=state.waits - {edge}, incoming_closed=closed,
                )
            continue
        if state.stopped and 0 in edge:
            if edge in state.proposals:
                yield f"reject stopped wait {origin}->{target}", replace(
                    state, wait_rejected=f"{origin}->{target}", proposals=state.proposals - {edge},
                )
                if fault == ("commit-after-waiter-stop" if origin == 0 else "commit-after-target-stop"):
                    yield f"wait {origin}->{target}", replace(state, waits=state.waits | {edge})
            continue
        if not state.verified and edge != _KNOWN_WAIT and fault != "assume-unknown-safe":
            continue
        clears_cycle = origin not in _reachable_from(state.waits, target)
        # These two proposals can pass independent reads before either commits.
        if edge in {(0, 1), (1, 0)} and edge not in state.proposals and clears_cycle:
            yield f"prepare wait {origin}->{target}", replace(state, proposals=state.proposals | {edge})
        stale_quote = edge in state.proposals and fault == "commit-stale-wait-check"
        if clears_cycle or stale_quote or fault == "allow-cycle":
            yield f"wait {origin}->{target}", replace(
                state, waits=state.waits | {edge}, proposals=state.proposals - {edge}
            )


def _review_steps(state, fault):
    if not state.exposed and not state.reviewer:
        yield "first reviewer sees candidate before assignment", replace(state, exposed=True)
    if not state.reconnected:
        yield "open another channel", replace(state, reconnected=True)
    if not state.reviewer:
        yield "assign eligible reviewer", replace(state, reviewer="eligible")
        if not state.selected and not state.exposed and not state.revoked:
            yield "select first reviewer", replace(state, selected=True)
        if state.selected and not state.revoked:
            yield "revoke first reviewer", replace(state, revoked=True)
        if state.selected:
            eligible = not state.revoked and (not state.exposed or state.reconnected and fault == "forget-exposure")
            if eligible or fault == "release-cached-reviewer":
                yield "release review to first reviewer", replace(state, reviewer="first")
            else:
                yield "reject stale reviewer release", replace(state, review_rejected=True)
    if not state.sibling_done:
        yield "complete independent authorized work", replace(state, sibling_done=True)


def _coordination_violations(before, event, after):
    if event == "stop waiter 0" and after.waits != frozenset(
        edge for edge in before.waits if edge[0] != 0
    ):
        yield "stop-only-clears-originated-waits"
    removed = before.waits - after.waits
    if any(target == 0 and event not in {f"resolve wait {origin}->0", f"withdraw wait {origin}->0"}
           for origin, target in removed):
        yield "incoming-wait-needs-settlement-or-withdrawal"
    for edge in after.waits - before.waits:
        if before.stopped and 0 in edge:
            yield "stopped-wait-endpoint-has-no-new-edge"
        if edge != _KNOWN_WAIT and not before.verified:
            yield "verified-waits"
    for order in range(3):
        if any((left, order) in after.waits for left in _reachable_from(after.waits, order)):
            yield "acyclic-waits"
            break
    if (before.exposed or before.revoked) and after.reviewer == "first":
        yield "independent-review"


def _cancellation():
    return Model(
        "delegation-cancellation", "delegation and work",
        "Root, two children and one grandchild, one stable cancel per branch, "
        "grandchild link partition, one late or recovered acceptance, atomic effect boundary.",
        _Cancellation(), _cancel_steps, _cancel_violations,
        {
            "tombstone-before-delivery-replays": lambda s: s.stop_replayed and s.phase[1] == _PENDING,
            "late-acceptance-with-unconfirmed-grandchild": lambda s: (
                s.acceptance_after_stop and s.stops & {1} and 1 not in s.confirmed
                and s.phase[2] >= _PENDING and not s.grandchild_link
            ),
            "branch-stops-with-sibling-complete": lambda s: (
                s.target == 1 and 1 in s.confirmed and s.phase[3] == _DONE
            ),
            "root-fence-before-grandchild-relay": lambda s: (
                s.target == 0 and s.phase[2] == _BOUND and 2 not in s.stops
            ),
            "root-cascades-through-grandchild": lambda s: s.target == 0 and s.confirmed == {0, 1, 2, 3},
            "completed-effect-survives-stop": lambda s: 1 in s.confirmed and s.phase[1] == _DONE,
        },
        {"ignore-tombstone": "tombstone-blocks-admission",
         "start-after-stop": "stop-blocks-new-effect",
         "rely-on-local-stop": "ancestor-fence-blocks-effect",
         "spawn-before-relayed-stop": "ancestor-fence-blocks-child",
         "spawn-after-stop": "stop-blocks-new-child",
         "confirm-before-descendants": "recursive-stop-proof",
         "late-acceptance-reopens": "durable-stop",
         "relay-to-sibling": "branch-local-cancellation"},
        (
            Progress("stop-confirmation", lambda s: s.target >= 0,
                     lambda s: s.target in s.confirmed),
            Progress("unaffected-sibling", lambda s: s.target == 1, lambda s: s.phase[3] == _DONE),
        ),
    )


_ABSENT = 0
_PENDING = 1
_BOUND = 2
_DONE = 3
_PARENT = {1: 0, 2: 1, 3: 0}
_BRANCH = {0: {0, 1, 2, 3}, 1: {1, 2}, 2: {2}, 3: {3}}


@dataclass(frozen=True)
class _Cancellation:
    phase: tuple = (_BOUND, _PENDING, _ABSENT, _PENDING)
    requested: int = -1
    target: int = -1
    stops: frozenset = frozenset()
    confirmed: frozenset = frozenset()
    grandchild_link: bool = True
    acceptance_seen: bool = False
    acceptance_after_stop: bool = False
    stop_replayed: bool = False


def _change_phase(state, order, phase):
    return replace(state, phase=state.phase[:order] + (phase,) + state.phase[order + 1:])


def _cancel_steps(state, fault):
    yield "toggle grandchild link", replace(state, grandchild_link=not state.grandchild_link)
    if state.requested < 0:
        for order in (0, 1):
            yield f"request cancel at {order}", replace(state, requested=order)
    if state.requested >= 0 and state.target < 0:
        order = state.requested
        yield f"commit branch fence at {order}", replace(state, target=order, stops=frozenset({order}))
    yield from _propagate_stops(state, fault)
    yield from _deliver_work(state, fault)
    if state.phase[1] >= _BOUND and not state.acceptance_seen:
        stops = state.stops - {1} if fault == "late-acceptance-reopens" else state.stops
        yield "recover acceptance from child", replace(
            state, acceptance_seen=True, acceptance_after_stop=1 in state.stops, stops=stops
        )


def _propagate_stops(state, fault):
    for order, parent in _PARENT.items():
        if state.phase[order] == _ABSENT or order in state.stops:
            continue
        if order == 2 and not state.grandchild_link:
            continue
        if parent in state.stops or (order == 3 and state.target == 1 and fault == "relay-to-sibling"):
            yield f"deliver stop to {order}", replace(state, stops=state.stops | {order})
    for order in sorted(state.stops - state.confirmed):
        outstanding = [
            child for child, parent in _PARENT.items()
            if parent == order and state.phase[child] != _ABSENT and child not in state.confirmed
        ]
        if not outstanding or fault == "confirm-before-descendants":
            yield f"confirm stop at {order}", replace(state, confirmed=state.confirmed | {order})


def _deliver_work(state, fault):
    affected = _BRANCH.get(state.target, set())
    if (state.phase[1] >= _BOUND and state.phase[2] == _ABSENT
        and (1 not in state.stops or fault == "spawn-after-stop")
        and (1 not in affected or fault in {"spawn-before-relayed-stop", "spawn-after-stop"})):
        yield "persist grandchild request", _change_phase(state, 2, _PENDING)
    for order, phase in enumerate(state.phase):
        if phase == _PENDING and (order != 2 or state.grandchild_link):
            if (order not in affected and order not in state.stops) or fault == "ignore-tombstone":
                yield f"deliver request to {order}", _change_phase(state, order, _BOUND)
            elif order == 1:
                yield "recover child tombstone via request-only status", replace(state, stop_replayed=True)
        if (phase == _BOUND and (order not in state.stops or fault == "start-after-stop")
            and (order not in affected or fault in {"rely-on-local-stop", "start-after-stop"})):
            # The same authorization boundary also verifies the assignment and current grant.
            yield f"commit external action at {order}", _change_phase(state, order, _DONE)


def _cancel_violations(before, event, after):
    if not before.stops <= after.stops:
        yield "durable-stop"
    if after.target >= 0 and not after.stops <= _BRANCH[after.target]:
        yield "branch-local-cancellation"
    if event == "persist grandchild request" and before.target in (0, 1):
        yield "ancestor-fence-blocks-child"
    for order in range(4):
        changed = before.phase[order] != after.phase[order]
        if changed and order in _BRANCH.get(before.target, set()) and after.phase[order] == _DONE:
            yield "ancestor-fence-blocks-effect"
        if changed and order in before.stops:
            if after.phase[order] == _BOUND:
                yield "tombstone-blocks-admission"
            if after.phase[order] == _DONE:
                yield "stop-blocks-new-effect"
        if changed and before.phase[order] == _ABSENT and _PARENT.get(order) in before.stops:
            yield "stop-blocks-new-child"
        if order in after.confirmed and any(
            after.phase[child] != _ABSENT and child not in after.confirmed
            for child in _BRANCH[order] - {order}
        ):
            yield "recursive-stop-proof"


def _budget():
    return Model(
        "delegation-budget", "delegation",
        "Ten units, eight booked, one uncertain descendant charge and two competitors "
        "for the final unit, one nested pass-through, fixed evidence keys.",
        _Budget(), _budget_steps, _budget_violations,
        {
            "both-compete-for-one-unit": lambda s: s.quoted == {0, 1} and len(s.reserved) == 1 and s.old_charge == 0,
            "overrun-recorded-from-late-charge": lambda s: s.old_charge == 2 and s.overrun,
            "unknown-bound-freezes-then-resolves": lambda s: s.bound == "resolved" and s.lost_bound,
            "nested-reservation-dispatches": lambda s: bool(s.nested & s.dispatched),
            "duplicates-leave-ledger-alone": lambda s: s.replayed and 0 in s.new_charges and s.old_charge > 0,
        },
        {"non-atomic-reserve": "no-unauthorized-commitment",
         "release-unknown-hold": "unknown-exposure-held",
         "allow-unbounded-spending": "no-spend-without-bound",
         "dispatch-overrun": "no-dispatch-during-overrun",
         "clip-late-cost": "record-full-verified-cost",
         "double-book-charge": "unique-charge-conservation",
         "double-count-pass-through": "reservation-conservation",
         "omit-overrun-flag": "overrun-flag-matches-exposure"},
        (
            Progress("uncertain-charge-resolves", lambda s: s.old_charge == 0,
                     lambda s: s.old_charge > 0),
            Progress("unused-overrun-reservation-can-release",
                     lambda s: s.overrun and bool(s.reserved - s.dispatched),
                     lambda s: not s.overrun),
        ),
    )


@dataclass(frozen=True)
class _Budget:
    bound: str = "bounded"
    lost_bound: bool = False
    dropped_hold: bool = False
    quoted: frozenset = frozenset()
    reserved: frozenset = frozenset()
    nested: frozenset = frozenset()
    dispatched: frozenset = frozenset()
    new_charges: frozenset = frozenset()
    released: frozenset = frozenset()
    old_charge: int = 0
    booked: int = 8
    held: int = 1
    overrun: bool = False
    replayed: bool = False


def _budget_steps(state, fault):
    if state.bound == "bounded":
        yield "lose trusted maximum cost", replace(state, bound="unbounded", lost_bound=True)
    if not state.old_charge:
        for actual in (1, 2):
            booked = state.booked + (min(actual, 1) if fault == "clip-late-cost" else actual)
            held = state.held - (0 if state.dropped_hold else 1)
            yield f"book old charge of {actual}", _ledger(
                state, fault, booked=booked, held=held, old_charge=actual, bound="resolved"
            )
    else:
        yield "replay old charge evidence", _replay_cost(state, state.old_charge, fault)
    if fault == "release-unknown-hold" and state.bound == "unbounded" and not state.dropped_hold:
        yield "drop old reservation at timeout", replace(state, held=state.held - 1, dropped_hold=True)
    for request in range(2):
        yield from _commitment_steps(state, request, fault)
        yield from _expense_steps(state, request, fault)


def _ledger(state, fault, **changes):
    updated = replace(state, **changes)
    return replace(updated, overrun=updated.booked + updated.held > 10 and fault != "omit-overrun-flag")


def _commitment_steps(state, request, fault):
    within_budget = state.booked + state.held < 10
    bounded = state.bound != "unbounded" or fault == "allow-unbounded-spending"
    if request not in state.quoted and bounded and within_budget:
        yield f"quote unit for {request}", replace(state, quoted=state.quoted | {request})
    if (request in state.quoted - state.reserved - state.new_charges - state.released and bounded
        and (within_budget or fault == "non-atomic-reserve")):
        yield f"reserve unit for {request}", _ledger(
            state, fault, held=state.held + 1, reserved=state.reserved | {request}
        )
    if request in state.reserved - state.dispatched:
        if request not in state.nested and bounded and not state.overrun:
            extra = int(fault == "double-count-pass-through")
            yield f"allocate reserved unit downstream for {request}", _ledger(
                state, fault, held=state.held + extra, nested=state.nested | {request}
            )
        if bounded and (not state.overrun or fault == "dispatch-overrun"):
            yield f"dispatch reserved request {request}", replace(state, dispatched=state.dispatched | {request})
        yield f"release unused reservation {request}", _ledger(
            state, fault, held=state.held - 1, reserved=state.reserved - {request},
            nested=state.nested - {request}, released=state.released | {request},
        )


def _expense_steps(state, request, fault):
    if request in state.new_charges:
        yield f"replay charge key for {request}", _replay_cost(state, 1, fault)
    elif request in state.dispatched:
        yield f"book charge key for {request}", _ledger(
            state, fault, booked=state.booked + 1, held=state.held - 1,
            reserved=state.reserved - {request}, new_charges=state.new_charges | {request},
        )


def _replay_cost(state, amount, fault):
    if not state.replayed:
        return _ledger(
            state, fault, replayed=True,
            booked=state.booked + (amount if fault == "double-book-charge" else 0),
        )
    return state


def _budget_violations(before, event, after):
    if after.booked != 8 + after.old_charge + len(after.new_charges):
        if event.startswith("book old charge"):
            yield "record-full-verified-cost"
        yield "unique-charge-conservation"
    if after.held != len(after.reserved) + int(not after.old_charge):
        if event == "drop old reservation at timeout":
            yield "unknown-exposure-held"
        yield "reservation-conservation"
    if after.overrun != (after.booked + after.held > 10):
        yield "overrun-flag-matches-exposure"
    if event.startswith(("reserve unit", "dispatch reserved", "allocate reserved")) and before.bound == "unbounded":
        yield "no-spend-without-bound"
    if event.startswith("reserve unit") and after.overrun:
        yield "no-unauthorized-commitment"
    if event.startswith("dispatch reserved") and before.booked + before.held > 10:
        yield "no-dispatch-during-overrun"


def _reassignment():
    return Model(
        "delegation-reassignment", "delegation",
        "One operation, two possible old executors, one existing send right, two freeze "
        "rounds, two competing assignment writers and one-way return loss.",
        _Reassignment(), _assignment_steps, _assignment_violations,
        {
            "old-action-reconciles-after-cost": lambda s: s.cost and s.effect == "done" and not s.replacements,
            "cost-without-established-effect": lambda s: s.cost and s.effect == "",
            "effect-without-established-cost": lambda s: s.effect == "done" and not s.cost,
            "verified-no-effect-still-forbids-reassign": lambda s: s.effect == "notExecuted" and not s.replacements,
            "older-round-report-does-not-count": lambda s: s.round == 2 and s.reports == (1, 2) and not s.replacements,
            "unknown-report-does-not-count": lambda s: -1 in s.reports and not s.replacements,
            "lost-assign-receipt-recovered": lambda s: s.missed_receipt and s.lookup and s.new_effect,
            "late-freeze-notice-keeps-current-round": lambda s: s.late_notice and s.round == 2,
            "dispatch-wins-before-freeze": lambda s: s.attempted and s.round > 0 and -1 in s.reports,
            "first-writer-can-win": lambda s: s.replacements == {0} and s.new_effect,
            "second-writer-can-win": lambda s: s.replacements == {1} and s.new_effect,
        },
        {"skip-an-executor": "same-round-all-executors",
         "accept-stale-report": "same-round-all-executors",
         "count-unknown-as-unsent": "same-round-all-executors",
         "count-not-executed-as-unsent": "same-round-all-executors",
         "do-not-fence": "unsent-requires-fence",
         "dispatch-until-notified": "committed-freeze-fences-dispatch",
         "rollback-freeze-on-notice": "freeze-monotonic",
         "bypass-assignment-cas": "one-replacement-binding",
         "assignment-receipt-executes": "matching-work-required",
         "cost-implies-effect": "effect-needs-proof",
         "effect-implies-cost": "cost-needs-proof",
         "retry-old-attempt": "at-most-one-external-effect"},
        (
            Progress("recover-old-outcome", lambda s: s.old_outcome == "done", lambda s: s.effect == "done"),
            Progress("fully-fenced-old-executors-can-reassign",
                     lambda s: s.notices == (s.round, s.round) and s.round > 0 and not s.attempted, lambda s: s.new_effect),
            Progress("recover-assignment-binding", lambda s: bool(s.replacements), lambda s: s.acknowledged),
        ),
    )


@dataclass(frozen=True)
class _Reassignment:
    return_link: bool = True
    requested_round: int = 0
    round: int = 0
    notices: tuple = (0, 0)
    late_notice: bool = False
    reports: tuple = (0, 0)
    attempted: bool = False
    old_outcome: str = ""
    effect: str = ""
    cost: bool = False
    replacements: frozenset = frozenset()
    acknowledged: bool = False
    missed_receipt: bool = False
    lookup: bool = False
    work: bool = False
    new_effect: bool = False
    old_effect_count: int = 0


def _assignment_steps(state, fault):
    yield "toggle executor-to-coordinator link", replace(state, return_link=not state.return_link)
    if state.round == state.requested_round < 2 and not state.replacements:
        yield f"request freeze round {state.round + 1}", replace(state, requested_round=state.round + 1)
    if state.round < state.requested_round and not state.replacements:
        yield f"commit freeze round {state.requested_round}", replace(state, round=state.requested_round)
    # Online authorization and reserved exposure are the atomic precondition
    # checked separately by the online-boundary model. The return link is independent.
    yield from _old_execution(state, fault)
    yield from _freeze_reports(state, fault)
    yield from _replacement_steps(state, fault)


def _old_execution(state, fault):
    allowed = not state.round or (fault == "dispatch-until-notified" and not state.notices[0])
    if not state.attempted and allowed:
        yield "old executor submits external attempt", replace(state, attempted=True)
    if state.attempted and not state.old_outcome:
        yield "external service commits old action", replace(state, old_outcome="done", old_effect_count=1)
        yield "external service proves old attempt never executed", replace(state, old_outcome="notExecuted")
    if state.old_outcome == "done" and state.old_effect_count == 1 and fault == "retry-old-attempt":
        yield "old executor retries external attempt", replace(state, old_effect_count=2)
    if state.attempted and state.return_link:
        if not state.cost:
            effect = "done" if fault == "cost-implies-effect" else state.effect
            yield "receive verified cost", replace(state, cost=True, effect=effect)
        if state.old_outcome and not state.effect:
            cost = True if fault == "effect-implies-cost" else state.cost
            yield "receive verified external outcome", replace(state, effect=state.old_outcome, cost=cost)


def _freeze_reports(state, fault):
    if not state.round:
        return
    for executor in range(2):
        for notice in range(1, state.round + 1):
            notices = list(state.notices)
            notices[executor] = max(notices[executor], notice)
            round_number = notice if fault == "rollback-freeze-on-notice" else state.round
            yield f"deliver freeze {notice} to executor {executor}", replace(
                state, notices=tuple(notices), round=round_number,
                late_notice=state.late_notice or notice < state.round,
            )
        if not state.return_link or state.replacements:
            continue
        if executor == 0 and state.attempted:
            report = -2 if state.effect == "notExecuted" else -1
        elif state.notices[executor] or fault == "do-not-fence":
            report = state.notices[executor] or state.round
        else:
            continue
        reports = list(state.reports)
        reports[executor] = report
        yield f"receive report {report} from executor {executor}", replace(state, reports=tuple(reports))


def _may_reassign(state, fault):
    if not state.round:
        return False
    eligible = {state.round}
    if fault == "accept-stale-report":
        eligible = {1, 2}
    if fault == "count-unknown-as-unsent":
        eligible.add(-1)
    if fault == "count-not-executed-as-unsent":
        eligible.add(-2)
    if fault == "skip-an-executor":
        return any(report in eligible for report in state.reports)
    return all(report in eligible for report in state.reports)


def _replacement_steps(state, fault):
    if _may_reassign(state, fault):
        for writer in range(2):
            if not state.replacements or (writer not in state.replacements and fault == "bypass-assignment-cas"):
                yield f"commit v2 assignment from writer {writer}", replace(
                    state, replacements=state.replacements | {writer},
                    missed_receipt=state.missed_receipt or not state.return_link,
                )
    if state.replacements and not state.acknowledged and state.return_link:
        yield "recover exact assignment by status", replace(state, lookup=True, acknowledged=True)
        yield "receive assignment receipt", replace(state, acknowledged=True)
    if state.acknowledged and not state.work:
        yield "accept matching authorized replacement work", replace(state, work=True)
    if not state.new_effect and (state.work or state.acknowledged and fault == "assignment-receipt-executes"):
        yield "perform replacement external action", replace(state, new_effect=True)


def _assignment_violations(before, event, after):
    if after.round < before.round:
        yield "freeze-monotonic"
    if event == "old executor submits external attempt" and before.round:
        yield "committed-freeze-fences-dispatch"
    if after.replacements != before.replacements:
        if after.reports != (after.round, after.round) or before.attempted:
            yield "same-round-all-executors"
        if len(after.replacements) > 1:
            yield "one-replacement-binding"
    for executor, report in enumerate(after.reports):
        if report > 0 and (not after.notices[executor] or executor == 0 and after.attempted):
            yield "unsent-requires-fence"
    if after.new_effect and not after.work:
        yield "matching-work-required"
    if (after.effect != before.effect
        and (event != "receive verified external outcome" or after.effect != before.old_outcome)):
        yield "effect-needs-proof"
    if after.cost != before.cost and event != "receive verified cost":
        yield "cost-needs-proof"
    if after.old_effect_count + int(after.new_effect) > 1:
        yield "at-most-one-external-effect"


def _independent_effects():
    return Model(
        "delegation-independent-effects", "delegation",
        "Two independently authorized effects for the same purpose and source, "
        "same executor-local attempt label, one peer partition, distinct proof keys.",
        _IndependentEffects(), _independent_steps, _independent_violations,
        {
            "both-execute-during-peer-partition": lambda s: not s.peer_link and s.executed == {0, 1},
            "reconcile-both-after-peer-reconnect": lambda s: s.reconnected and s.evidence == {0, 1},
            "exact-proof-replay-is-idempotent": lambda s: s.replayed and s.evidence == {0, 1},
        },
        {"borrow-other-agents-authority": "independent-authority",
         "execute-without-authority-service": "online-authority-at-effect",
         "collapse-evidence-by-purpose": "keep-distinct-effects",
         "replay-proof-as-action": "reconcile-without-execution"},
        (Progress("resolve-produced-evidence", lambda s: bool(s.executed),
                  lambda s: s.executed == s.evidence),),
    )


@dataclass(frozen=True)
class _IndependentEffects:
    peer_link: bool = True
    partitioned: bool = False
    reconnected: bool = False
    authority_online: bool = True
    grants: frozenset = frozenset()
    executed: frozenset = frozenset()
    evidence: frozenset = frozenset()
    replayed: bool = False
    repeated_effect: bool = False


def _independent_steps(state, fault):
    if state.peer_link and not state.partitioned:
        yield "partition peer direction", replace(state, peer_link=False, partitioned=True)
    if not state.peer_link:
        yield "reconnect peers", replace(state, peer_link=True, reconnected=True)
    yield "toggle authority service reachability", replace(state, authority_online=not state.authority_online)
    for index in range(2):
        yield from _independent_action(state, index, fault)
        yield from _independent_evidence(state, index, fault)


def _independent_action(state, index, fault):
    if index not in state.grants:
        yield f"verify independent grant {index}", replace(state, grants=state.grants | {index})
    else:
        yield f"revoke independent grant {index}", replace(state, grants=state.grants - {index})
    own_grant = index in state.grants or (bool(state.grants) and fault == "borrow-other-agents-authority")
    online = state.authority_online or fault == "execute-without-authority-service"
    if index not in state.executed and own_grant and online:
        yield f"execute independent operation {index}", replace(state, executed=state.executed | {index})


def _independent_evidence(state, index, fault):
    if not state.peer_link or index not in state.executed:
        return
    if index in state.evidence:
        yield f"replay independent proof {index}", replace(
            state, replayed=True, repeated_effect=state.repeated_effect or fault == "replay-proof-as-action"
        )
    else:
        effects = {index} if fault == "collapse-evidence-by-purpose" else state.evidence | {index}
        yield f"reconcile independent proof {index}", replace(state, evidence=frozenset(effects))


def _independent_violations(before, event, after):
    newly_executed = after.executed - before.executed
    if newly_executed - before.grants:
        yield "independent-authority"
    if newly_executed and not before.authority_online:
        yield "online-authority-at-effect"
    if not before.evidence <= after.evidence:
        yield "keep-distinct-effects"
    if after.repeated_effect:
        yield "reconcile-without-execution"


def _online_boundary():
    return Model(
        "delegation-online-boundary", "delegation",
        "One durable assignment and work binding, one exact reservation, "
        "one current grant, three effect classes, one revocation, and two ancestors in distinct operations.",
        _OnlineBoundary(), _online_steps, _online_violations,
        {
            "current-authorization-permits-each-boundary": lambda s: s.committed == _EXTERNAL_CLASSES,
            "revocation-obsoletes-online-queued-intent": lambda s: s.revoked and bool(s.queued - s.committed),
            "reservation-loss-leaves-queued-intent": lambda s: not s.reserved and bool(s.queued - s.committed),
            "authority-outage-leaves-queued-intent": lambda s: not s.authority_online and bool(s.queued - s.committed),
            "ancestor-stop-before-relay-keeps-intent-queued": lambda s: s.stopped_ancestors - s.relayed_stops and bool(s.queued - s.committed),
            "unknown-ancestor-authority-holds-effect": lambda s: not s.ancestors_verified and bool(s.queued - s.committed),
        },
        {"skip-boundary-online-check": "current-online-boundary-proof",
         "trust-prepared-grant": "current-online-boundary-proof",
         "skip-current-reservation": "current-online-boundary-proof",
         "check-only-nearest-ancestor": "current-ancestor-stop-proof",
         "trust-relayed-ancestor-stops": "current-ancestor-stop-proof",
         "assume-unverifiable-ancestors-live": "current-ancestor-stop-proof"},
        tuple(_boundary_progress(action) for action in sorted(_EXTERNAL_CLASSES)),
    )


_EXTERNAL_CLASSES = frozenset({"send", "charge", "disclose"})


@dataclass(frozen=True)
class _OnlineBoundary:
    authority_online: bool = True
    revoked: bool = False
    reserved: bool = True
    queued: frozenset = frozenset()
    committed: frozenset = frozenset()
    ancestors_verified: bool = True
    stopped_ancestors: frozenset = frozenset()
    relayed_stops: frozenset = frozenset()


_ANCESTOR_OPERATIONS = ("parent", "root")


def _boundary_progress(action):
    return Progress(
        f"authorized-queued-{action}-can-commit",
        lambda state: not state.revoked and not state.stopped_ancestors and action in state.queued,
        lambda state: action in state.committed,
    )


def _online_steps(state, fault):
    yield "toggle authority service reachability", replace(state, authority_online=not state.authority_online)
    yield "change availability of exact reservation", replace(state, reserved=not state.reserved)
    if not state.revoked:
        yield "revoke under shared authority", replace(state, revoked=True)
    yield "toggle authoritative ancestor proof", replace(state, ancestors_verified=not state.ancestors_verified)
    for ancestor in _ANCESTOR_OPERATIONS:
        if ancestor not in state.stopped_ancestors:
            yield f"commit stop in {ancestor} operation", replace(
                state, stopped_ancestors=state.stopped_ancestors | {ancestor},
            )
        elif ancestor not in state.relayed_stops:
            yield f"relay {ancestor} stop", replace(state, relayed_stops=state.relayed_stops | {ancestor})
    stops = state.stopped_ancestors
    if fault == "trust-relayed-ancestor-stops":
        stops = state.relayed_stops
    if fault == "check-only-nearest-ancestor":
        stops = stops & {"parent"}
    ancestors_allow = not stops and (
        state.ancestors_verified or fault == "assume-unverifiable-ancestors-live"
    )
    for action in sorted(_EXTERNAL_CLASSES - state.committed):
        if action not in state.queued and state.authority_online and state.reserved and not state.revoked:
            yield f"prepare {action}", replace(state, queued=state.queued | {action})
        if (action in state.queued
            and (state.authority_online or fault == "skip-boundary-online-check")
            and (not state.revoked or fault == "trust-prepared-grant")
            and (state.reserved or fault == "skip-current-reservation") and ancestors_allow):
            yield f"commit {action}", replace(state, committed=state.committed | {action})


def _online_violations(before, event, after):
    if before.committed != after.committed:
        if (before.authority_online, before.revoked, before.reserved) != (True, False, True):
            yield "current-online-boundary-proof"
        if before.stopped_ancestors or not before.ancestors_verified:
            yield "current-ancestor-stop-proof"
