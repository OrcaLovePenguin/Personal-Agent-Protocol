"""Check the branch lifecycle at one shared delegation authority."""

from dataclasses import dataclass, replace

from .contract import Model, Progress


def models() -> list[Model]:
    """Check ordering across frozen execution, replacement, stop and settlement."""
    return [
        Model(
            "delegation-coordinated-lifecycle", "delegation and work",
            "Root A, retired B, successor C, one sibling, one independent attempt, "
            "two distinct approved charge keys and one authoritative freeze round.",
            _Lifecycle(), _steps, _violations,
            {
                "late-receipt-and-duplicate-work-refused": _stopped_replay,
                "late-receipt-and-duplicate-work-admit-one": lambda s: (
                    s.deliveries == 2 and s.receipt == "late" and s.work == "accepted" and s.c_effect
                ),
                "cancellation-pending-for-unreconciled-c": lambda s: (
                    _stopped_replay(s) and not s.c_proof and not s.confirmed
                ),
                "root-stop-confirms-after-all-proofs": lambda s: _stopped_replay(s) and s.confirmed,
                "retired-branch-stop-spares-sibling": lambda s: s.stop == "B" and s.sibling_effect,
                "independent-effect-and-late-charge-overrun": lambda s: (
                    _stopped_replay(s) and s.independent_effect and s.late_after_replay and s.booked == 3
                ),
                "current-grant-rechecked-after-work-admission": lambda s: (
                    s.work == "accepted" and s.revoked and s.denied and not s.c_effect
                ),
            },
            {
                "trust-local-stop-before-relay": "root-fence-at-dispatch",
                "admit-work-after-root-stop": "root-fence-at-admission",
                "ignore-revocation-at-dispatch": "current-authorization-at-dispatch",
                "double-admit-replayed-work": "one-work-admission",
                "confirm-without-c-proof": "stop-requires-all-executor-proofs",
                "cancel-sibling-of-retired-branch": "retired-stop-is-local",
                "merge-distinct-charge-keys": "conserve-verified-charges",
                "double-book-a-replay": "conserve-verified-charges",
                "cost-implies-independent-effect": "independent-effect-needs-execution",
                "hide-late-overrun": "flag-actual-exposure",
            },
            (
                Progress("root-stop-can-reconcile", lambda s: s.stop == "A", lambda s: s.confirmed),
                Progress("late-receipt-can-be-recovered",
                         lambda s: s.receipt == "lost", lambda s: s.receipt == "late"),
            ),
        ),
    ]


@dataclass(frozen=True)
class _Lifecycle:
    frozen: bool = False
    b_proof: bool = False
    receipt: str = ""
    stop: str = ""
    c_proof: bool = False
    sibling_proof: bool = False
    confirmed: bool = False
    deliveries: int = 0
    work: str = ""
    admissions: int = 0
    revoked: bool = False
    denied: bool = False
    c_effect: bool = False
    sibling_effect: bool = False
    independent_no_effect: bool = False
    independent_effect: bool = False
    charges: frozenset = frozenset()
    charge_replay: bool = False
    late_after_replay: bool = False
    inferred_effect_for_no_effect_attempt: bool = False
    booked: int = 0
    overrun: bool = False


def _stopped_replay(state):
    return (state.stop == "A" and state.receipt == "late" and state.deliveries == 2
            and state.work == "stopped" and state.admissions == 0)


def _steps(state, fault):
    yield from _assignments(state)
    yield from _cancel(state, fault)
    yield from _replacement_work(state, fault)
    yield from _other_operations(state, fault)


def _assignments(state):
    if not state.frozen and state.stop != "A":
        yield "A commits B freeze", replace(state, frozen=True)
    if state.frozen and not state.b_proof:
        yield "receive B fenced unsent proof", replace(state, b_proof=True)
    if state.b_proof and not state.receipt and state.stop != "A":
        yield "A commits assignment to C and loses receipt", replace(state, receipt="lost")
    if state.receipt == "lost":
        yield "receive late C assignment receipt", replace(state, receipt="late")


def _cancel(state, fault):
    if not state.stop:
        yield "A commits root stop", replace(state, stop="A")
        sibling_proof = fault == "cancel-sibling-of-retired-branch"
        yield "A stops retired B branch", replace(state, stop="B", sibling_proof=sibling_proof)
    if state.stop != "A" or state.confirmed:
        return
    if state.receipt and not state.c_proof:
        yield "verify C stopped", replace(state, c_proof=True)
    if not state.sibling_proof:
        yield "verify sibling stopped", replace(state, sibling_proof=True)
    if not state.b_proof:
        yield "verify B stopped", replace(state, b_proof=True)
    if (state.b_proof and state.sibling_proof
        and (not state.receipt or state.c_proof or fault == "confirm-without-c-proof")):
        yield "confirm root stop", replace(state, confirmed=True)


def _replacement_work(state, fault):
    if state.receipt != "late":
        return
    if not state.revoked:
        yield "revoke C grant", replace(state, revoked=True)
    if state.deliveries < 2:
        reply = state.work
        admissions = state.admissions
        if state.stop == "A" and fault != "admit-work-after-root-stop":
            reply = "stopped"
        elif state.revoked:
            reply = "denied"
        elif not state.work or fault == "double-admit-replayed-work":
            reply = "accepted"
            admissions += 1
        yield "deliver bound C work", replace(state, deliveries=state.deliveries + 1,
                                             work=reply, admissions=admissions)
    if state.work != "accepted" or state.c_effect:
        return
    active_branch = state.stop != "A" or (fault == "trust-local-stop-before-relay" and not state.c_proof)
    valid_grant = not state.revoked or fault == "ignore-revocation-at-dispatch"
    if active_branch and valid_grant:
        yield "C dispatches at shared boundary", replace(state, c_effect=True)
    else:
        yield "shared boundary refuses C dispatch", replace(state, denied=True)


def _other_operations(state, fault):
    if not state.sibling_effect and not state.sibling_proof and state.stop != "A":
        yield "sibling executes at shared boundary", replace(state, sibling_effect=True)
    if not state.independent_effect:
        yield "independently authorized operation completes", replace(state, independent_effect=True)
    if not state.independent_no_effect:
        yield "provider proves no effect for separate attempt", replace(state, independent_no_effect=True)
        return
    for key, amount in (("base", 1), ("late", 2)):
        if key in state.charges:
            if key == "base" and not state.charge_replay:
                booked = state.booked + (amount if fault == "double-book-a-replay" else 0)
                yield "replay base charge proof", _book(state, fault, booked, state.charges, replayed=True)
            continue
        already_booked = state.charges and fault == "merge-distinct-charge-keys"
        booked = state.booked if already_booked else state.booked + amount
        next_state = _book(state, fault, booked, state.charges | {key})
        if key == "late" and state.charge_replay:
            next_state = replace(next_state, late_after_replay=True)
        yield f"receive {key} charge proof", next_state


def _book(state, fault, booked, keys, replayed=False):
    return replace(
        state, charges=keys, booked=booked,
        charge_replay=state.charge_replay or replayed, overrun=booked > 2 and fault != "hide-late-overrun",
        inferred_effect_for_no_effect_attempt=fault == "cost-implies-independent-effect",
    )


def _violations(before, event, after):
    if not before.c_effect and after.c_effect:
        if before.stop == "A":
            yield "root-fence-at-dispatch"
        if before.revoked or before.receipt != "late" or before.work != "accepted":
            yield "current-authorization-at-dispatch"
    if before.stop == "A" and after.admissions > before.admissions:
        yield "root-fence-at-admission"
    if after.admissions > 1:
        yield "one-work-admission"
    if after.confirmed and (not after.b_proof or not after.sibling_proof or after.receipt and not after.c_proof):
        yield "stop-requires-all-executor-proofs"
    if after.stop == "B" and after.sibling_proof:
        yield "retired-stop-is-local"
    if after.booked != sum({"base": 1, "late": 2}[key] for key in after.charges):
        yield "conserve-verified-charges"
    if after.overrun != (after.booked > 2):
        yield "flag-actual-exposure"
    if after.inferred_effect_for_no_effect_attempt:
        yield "independent-effect-needs-execution"
