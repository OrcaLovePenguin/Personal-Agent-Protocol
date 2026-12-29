"""Bounded products of PAP participants at their asynchronous boundaries."""

from collections.abc import Iterator
from dataclasses import dataclass, replace

from .contract import Model, Progress


@dataclass(frozen=True, order=True)
class Envelope:
    """One message for a fixed authenticated route and business key."""

    kind: str
    epoch: int


def enqueue(queue: tuple[Envelope, ...], envelope: Envelope) -> tuple[Envelope, ...]:
    return tuple(sorted((*queue, envelope)))


def network_steps(
    queue: tuple[Envelope, ...],
) -> Iterator[tuple[str, Envelope, tuple[Envelope, ...]]]:
    # Select any distinct envelope. Equal copies have identical effects.
    for index, envelope in enumerate(queue):
        if index and envelope == queue[index - 1]:
            continue
        remaining = queue[:index] + queue[index + 1 :]
        yield "receive", envelope, remaining
        yield "lose", envelope, remaining
        if len(queue) < 2:
            yield "duplicate", envelope, enqueue(queue, envelope)


@dataclass(frozen=True)
class WorkExchange:
    """Host H, root Agent A, delegate B, and one external execution boundary."""

    # Epochs 1 and 2 are ready. 0 is the interrupted period between them.
    epoch: int = 1
    queue: tuple[Envelope, ...] = ()
    # H journals its prepared request before the initial state.
    host_sent: bool = False
    host_ack: bool = False
    host_order: bool = False
    host_result: bool = False
    # A's inbound admission buffer is volatile. The root and reservation persist.
    root_inbox: bool = False
    root_orders: int = 0
    reserved: bool = False
    assigned: bool = False
    effect_recorded: bool = False
    booked_cost: int = 0
    result_committed: bool = False
    # B retains its child and knows the authorized reservation after admission.
    child_order: bool = False
    delegate_grant: bool = True
    authority_reachable: bool = True
    delegate_grant_known_at_b: bool = True
    local_prepared: bool = False
    external_commits: int = 0
    service_proven: bool = False
    charge_proven: bool = False


DELEGATE_MESSAGES = {"work.delegate", "effect.receipt", "cost.receipt"}


def work_receive(state: WorkExchange, envelope: Envelope, fault: str) -> WorkExchange:
    if state.epoch == 0 or (envelope.epoch != state.epoch and fault != "omit_epoch_fence"):
        return state
    kind = envelope.kind
    if kind in DELEGATE_MESSAGES and not (state.delegate_grant and state.authority_reachable):
        return state
    if kind == "chat.send":
        return replace(state, root_inbox=True)
    if kind == "ack":
        return replace(state, host_ack=True, host_order=state.host_order or fault == "ack_as_admission")
    if kind == "root work.receipt":
        return replace(state, host_order=True)
    if kind == "work.delegate":
        return replace(state, child_order=True)
    if kind == "effect.receipt":
        return replace(state, effect_recorded=True)
    if kind == "cost.receipt":
        if state.booked_cost == 0 or fault == "count_replayed_charge":
            return replace(state, booked_cost=min(state.booked_cost + 1, 2))
    if kind == "work.result":
        return replace(state, host_result=True)
    return state


def work_steps(state: WorkExchange, fault: str) -> Iterator[tuple[str, WorkExchange]]:
    for action, envelope, queue in network_steps(state.queue):
        successor = replace(state, queue=queue)
        if action == "receive":
            successor = work_receive(successor, envelope, fault)
        yield f"{action} {envelope.kind} e{envelope.epoch}", successor

    if state.epoch == 1:
        yield "A outage: retire both channels and discard volatile inbox", replace(
            state, epoch=0, root_inbox=False, host_ack=False
        )
    if state.epoch == 0:
        yield "A recovers; reconcile and ready in epoch 2", replace(
            state, epoch=2, delegate_grant_known_at_b=state.delegate_grant
        )
    if state.epoch:
        yield "toggle live A/B authority route", replace(state, authority_reachable=not state.authority_reachable)
    if state.delegate_grant:
        yield "revoke only A/B delegation authority", replace(
            state, delegate_grant=False, delegate_grant_known_at_b=state.epoch == 0
        )
    if state.child_order and state.delegate_grant_known_at_b and not state.local_prepared:
        yield "B durably completes approved local computation", replace(state, local_prepared=True)
    online = state.epoch != 0 and state.authority_reachable
    if fault == "treat_ready_channel_as_live_authority":
        online = state.epoch != 0
    if fault == "trust_offline_grant_cache":
        online = online or state.epoch == 0
    # Current grant and reachability are checked in the external commit transition.
    grant_valid = state.delegate_grant or fault == "omit_effect_grant_check"
    if fault == "trust_offline_grant_cache" and state.epoch == 0:
        grant_valid = state.delegate_grant_known_at_b
    if state.local_prepared and not state.external_commits and online and grant_valid:
        yield "B commits external effect", replace(state, external_commits=1)
    if state.epoch and state.external_commits and not state.service_proven:
        yield "B observes authoritative service outcome", replace(state, service_proven=True)
    if state.epoch and state.external_commits and not state.charge_proven:
        yield "B observes independent charge evidence", replace(state, charge_proven=True)
    if state.epoch == 0:
        return

    if state.root_inbox:
        # One immutable request can recover the existing order after duplicate arrival.
        orders = min(state.root_orders + 1, 1)
        if fault == "omit_durable_request_binding":
            orders = min(state.root_orders + 1, 2)
        yield "A admit or recover root work", replace(state, root_orders=orders, root_inbox=False)
    if state.root_orders and not state.reserved and state.delegate_grant and state.authority_reachable:
        yield "A durably reserve one budget unit for child request", replace(state, reserved=True)
    if state.effect_recorded and not state.result_committed:
        yield "A persist root report and formal outcome", replace(state, result_committed=True)

    if len(state.queue) == 2:
        return
    outgoing = []
    if not state.host_sent:
        outgoing.append(("H chat.send", "chat.send", replace(state, host_sent=True)))
    if state.root_inbox:
        outgoing.append(("A ack received chat.send", "ack", state))
    if state.root_orders:
        if state.epoch == 1:
            outgoing.append(("A emit initial work.receipt", "root work.receipt", state))
        else:
            outgoing.append(("H work.status → A regenerated receipt", "root work.receipt", state))
    if state.reserved and not state.assigned and state.delegate_grant and state.authority_reachable:
        outgoing.append(("A work.delegate", "work.delegate", replace(state, assigned=True)))
    if state.external_commits and state.delegate_grant and state.authority_reachable:
        # These are separately negotiated evidence messages. The same evidence can
        # be recovered after reconnection, and may arrive in either order.
        if state.service_proven or fault == "omit_service_proof":
            outgoing.append(("B emit effect.receipt", "effect.receipt", state))
        if state.charge_proven or fault == "omit_charge_proof":
            outgoing.append(("B emit cost.receipt", "cost.receipt", state))
    if state.host_order and state.result_committed:
        outgoing.append(("H work.result.get → A result", "work.result", state))
    for event, kind, successor in outgoing:
        queue = enqueue(state.queue, Envelope(kind, state.epoch))
        yield event, replace(successor, queue=queue)


def work_violations(
    before: WorkExchange, event: str, after: WorkExchange
) -> Iterator[str]:
    if after.host_order and not after.root_orders:
        yield "admission_requires_binding"
    if after.root_orders > 1:
        yield "one_order_per_request"
    if after.child_order and not (after.root_orders and after.reserved and after.assigned):
        yield "child_requires_reserved_parent"
    if after.booked_cost > int(after.reserved) or after.booked_cost > after.external_commits:
        yield "cost_requires_distinct_charge"
    if after.booked_cost and not after.charge_proven:
        yield "charge_requires_independent_proof"
    if after.effect_recorded and not (after.external_commits and after.service_proven):
        yield "effect_requires_attempt_evidence"
    if after.result_committed and not after.effect_recorded:
        yield "success_requires_effect_evidence"
    if after.host_result and not (after.host_order and after.result_committed):
        yield "host_result_requires_formal_result"
    if after.external_commits > before.external_commits:
        if not before.delegate_grant:
            yield "no_revoked_external_commit"
        if not before.epoch:
            yield "no_offline_external_commit"
        if not before.authority_reachable:
            yield "external_commit_requires_live_authority_route"
    if event.startswith("receive") and not event.endswith(f"e{before.epoch}"):
        if replace(before, queue=after.queue) != after:
            yield "old_channel_cannot_admit"
    if event == "revoke only A/B delegation authority":
        if replace(before, delegate_grant=False, delegate_grant_known_at_b=before.epoch == 0) != after:
            yield "link_revocation_is_scoped"


def recovered(state: WorkExchange) -> bool:
    return state.epoch == 2 and state.host_result and state.booked_cost == 1


def work_model() -> Model:
    return Model(
        "async-work-delegation",
        "Core / Input / Work / Delegation",
        "Three principals; one fixed order, assignment, effect, charge and outage; two in-flight copies.",
        WorkExchange(),
        work_steps,
        work_violations,
        {
            "ack_before_admission": lambda state: state.host_ack and state.root_orders == 0,
            "durable_root_before_receipt": lambda state: state.root_orders == 1 and not state.host_order,
            "local_computation_while_root_offline": lambda state: (
                state.epoch == 0 and state.local_prepared and not state.external_commits
            ),
            "ready_channel_with_local_work_and_authority_unreachable": lambda state: (
                state.epoch != 0 and state.local_prepared and not state.authority_reachable
                and not state.external_commits and state.delegate_grant
            ),
            "committed_effect_without_service_proof": lambda state: (
                state.external_commits == 1 and not state.service_proven and not state.result_committed
            ),
            "outcome_and_cost_recovered": recovered,
            "cost_without_outcome": lambda state: state.booked_cost == 1 and not state.effect_recorded,
            "outcome_without_cost": lambda state: state.host_result and state.booked_cost == 0,
            "revoked_delegate_original_result_visible": lambda state: not state.delegate_grant and state.host_result,
        },
        {
            "ack_as_admission": "admission_requires_binding",
            "omit_durable_request_binding": "one_order_per_request",
            "omit_epoch_fence": "old_channel_cannot_admit",
            "omit_effect_grant_check": "no_revoked_external_commit",
            "omit_service_proof": "effect_requires_attempt_evidence",
            "omit_charge_proof": "charge_requires_independent_proof",
            "trust_offline_grant_cache": "no_offline_external_commit",
            "treat_ready_channel_as_live_authority": "external_commit_requires_live_authority_route",
            "count_replayed_charge": "cost_requires_distinct_charge",
        },
        (
            Progress(
                "committed_root_result_recoverable_even_after_child_revocation",
                lambda state: state.result_committed,
                lambda state: state.host_result,
            ),
            Progress(
                "admitted_child_recoverable_under_continued_authority",
                lambda state: state.child_order and state.delegate_grant,
                lambda state: state.host_result and state.booked_cost == 1,
            ),
        ),
    )


@dataclass(frozen=True)
class DesktopExchange:
    """Host desktop and two presenters on unchanged transport channels."""

    # A is presenter at desktop epochs 1 and 3. B is presenter at epoch 2.
    desktop_epoch: int = 1
    queue: tuple[Envelope, ...] = ()
    proposed: int = 0
    draft: bool = False
    confirmed: bool = False
    submitted: bool = False
    # A owns an already accepted order from H. UI handback grants no read to B.
    work_complete: bool = False
    host_read: bool = False
    successor_read: bool = False
    action_epoch: int = 0
    action_completed: int = 0
    action_interrupted: bool = False


def desktop_steps(state: DesktopExchange, fault: str) -> Iterator[tuple[str, DesktopExchange]]:
    presenter_is_a = state.desktop_epoch != 2
    if state.desktop_epoch < 3:
        yield "H switch presenter", replace(state, desktop_epoch=state.desktop_epoch + 1)
    if presenter_is_a and len(state.queue) < 2 and not state.draft:
        # This Envelope's epoch represents report.authority's desktop binding.
        proposal = Envelope("A report.propose", state.desktop_epoch)
        yield "A queue report.propose under current authority", replace(
            state, queue=enqueue(state.queue, proposal)
        )
    for action, envelope, queue in network_steps(state.queue):
        successor = replace(state, queue=queue)
        fresh = envelope.epoch == state.desktop_epoch or fault == "omit_desktop_epoch_check"
        if action == "receive" and presenter_is_a and fresh and not state.draft:
            successor = replace(successor, proposed=envelope.epoch)
        yield f"{action} {envelope.kind} desktop-e{envelope.epoch}", successor

    if presenter_is_a and not state.action_epoch:
        yield "H accepts A native action sequence", replace(state, action_epoch=state.desktop_epoch)
    if state.action_epoch and state.action_completed < 2 and not state.action_interrupted:
        actions_authorized = state.action_epoch == state.desktop_epoch
        if actions_authorized or fault == "omit_native_commit_recheck":
            yield "H commits next native action", replace(
                state, action_completed=state.action_completed + 1
            )
        if not actions_authorized:
            yield "H records interrupted native prefix", replace(state, action_interrupted=True)

    if state.proposed and not state.draft and presenter_is_a:
        if state.proposed == state.desktop_epoch or fault == "omit_draft_open_recheck":
            yield "Human opens proposal as native draft", replace(state, draft=True)
    if state.draft and not state.confirmed and not state.submitted:
        yield "Human confirms exact native draft", replace(state, confirmed=True)
    if state.confirmed and not state.submitted:
        yield "H records one external submission", replace(state, submitted=True, confirmed=False)
    if state.proposed and not state.confirmed and fault == "proposal_grants_submission" and not state.submitted:
        yield "H records one external submission", replace(state, submitted=True)
    if not state.work_complete:
        yield "A commits independent order outcome", replace(state, work_complete=True)
    if state.work_complete and not state.host_read:
        yield "H queries original A work pair", replace(state, host_read=True)
    if state.work_complete and not presenter_is_a and not state.successor_read:
        yield "B queries A work pair as current presenter", replace(
            state, successor_read=fault == "presenter_inherits_work_scope"
        )


def desktop_violations(
    before: DesktopExchange, event: str, after: DesktopExchange
) -> Iterator[str]:
    if before.proposed != after.proposed and after.proposed != before.desktop_epoch:
        yield "proposal_requires_current_desktop_binding"
    if after.draft and not before.draft and before.proposed != before.desktop_epoch:
        yield "draft_open_requires_current_original_authority"
    if after.submitted and not before.submitted and not (before.draft and before.confirmed):
        yield "submission_requires_local_confirmation"
    if after.action_completed > before.action_completed and before.action_epoch != before.desktop_epoch:
        yield "native_commit_requires_current_offer"
    if after.successor_read:
        yield "presenter_cannot_inherit_work_access"
    if event == "H switch presenter":
        if replace(before, desktop_epoch=before.desktop_epoch + 1) != after:
            yield "presenter_does_not_change_work_or_local_draft"


def desktop_model() -> Model:
    return Model(
        "desktop-work-reporting",
        "Presentation / Work / Reporting",
        "A → B → A; two proposals in flight; one draft, work lookup and two-action sequence.",
        DesktopExchange(),
        desktop_steps,
        desktop_violations,
        {
            "outcome_recovered_during_handoff": lambda state: state.desktop_epoch == 2 and state.host_read,
            "proposal_pending_at_handback": lambda state: state.desktop_epoch == 3 and state.proposed == 1,
            "fresh_proposal_after_handback": lambda state: state.desktop_epoch == 3 and state.proposed == 3,
            "local_draft_survives_presentation_switch": lambda state: state.desktop_epoch == 2 and state.draft,
            "locally_confirmed_submission": lambda state: state.submitted,
            "native_prefix_interrupted_while_work_remains_queryable": lambda state: (
                state.action_interrupted and state.action_completed == 1 and state.host_read
            ),
        },
        {
            "omit_desktop_epoch_check": "proposal_requires_current_desktop_binding",
            "omit_draft_open_recheck": "draft_open_requires_current_original_authority",
            "proposal_grants_submission": "submission_requires_local_confirmation",
            "presenter_inherits_work_scope": "presenter_cannot_inherit_work_access",
            "omit_native_commit_recheck": "native_commit_requires_current_offer",
        },
        (
            Progress(
                "original_owner_remains_queryable",
                lambda state: state.work_complete,
                lambda state: state.host_read,
            ),
            Progress(
                "accepted_native_sequence_has_terminal_prefix",
                lambda state: state.action_epoch != 0,
                lambda state: state.action_interrupted or state.action_completed == 2,
            ),
            Progress(
                "valid_local_draft_can_be_confirmed_after_handoff",
                lambda state: state.draft,
                lambda state: state.submitted,
            ),
        ),
    )


def models() -> list[Model]:
    return [work_model(), desktop_model(), assignment_model(), commit_model()]


@dataclass(frozen=True)
class AssignmentExchange:
    """One durable assignment and its original, possibly delayed submission."""

    sent: bool = False
    in_flight: bool = False
    retired: bool = False
    old_child: bool = False
    frozen_unsent: bool = False
    resolution: str = ""
    replacement: bool = False


def assignment_steps(state: AssignmentExchange, fault: str) -> Iterator[tuple[str, AssignmentExchange]]:
    if not state.sent:
        yield "A sends original assignment work", replace(state, sent=True, in_flight=True)
    if state.in_flight:
        yield "lose original work.delegate", replace(state, in_flight=False)
        if state.retired and fault != "accept_retired_assignment":
            yield "discard stale original work.delegate", replace(state, in_flight=False)
        else:
            yield "B admits original work.delegate", replace(state, in_flight=False, old_child=True)
    if state.sent and not state.retired:
        yield "retire old A/B epoch and reconcile", replace(state, retired=True)
    if not state.retired:
        return
    resolution = "accepted" if state.old_child else "unknown"
    if state.resolution != resolution and state.resolution != "fenced":
        yield f"A queries original work.status: {resolution}", replace(state, resolution=resolution)
    if not state.old_child and not state.frozen_unsent:
        yield "B freezes original assignment without executing", replace(state, frozen_unsent=True)
    if state.frozen_unsent and state.resolution != "fenced":
        yield "A verifies B's same-round fenced unsent proof", replace(state, resolution="fenced")
    can_replace = state.resolution == "fenced"
    if fault == "unknown_grants_reassignment":
        can_replace = can_replace or state.resolution == "unknown"
    if can_replace and not state.replacement:
        yield "A authorizes version 2 under the same operation", replace(state, replacement=True)


def assignment_violations(
    before: AssignmentExchange, event: str, after: AssignmentExchange
) -> Iterator[str]:
    if after.old_child and not before.old_child and before.retired:
        yield "old_envelope_cannot_create_child"
    if after.replacement and not before.replacement:
        if not before.frozen_unsent or before.old_child or before.resolution != "fenced":
            yield "replacement_requires_proof_original_cannot_run"


def assignment_model() -> Model:
    return Model(
        "lost-delegation-assignment",
        "Core / Delegation / Work",
        "One durable assignment, one possible old executor, one delayed copy, one new version.",
        AssignmentExchange(),
        assignment_steps,
        assignment_violations,
        {
            "missing_submission_remains_unknown": lambda state: (
                state.resolution == "unknown" and not state.in_flight and not state.replacement
            ),
            "admitted_original_discovered": lambda state: state.resolution == "accepted",
            "next_version_after_fence": lambda state: state.replacement and not state.in_flight,
        },
        {
            "accept_retired_assignment": "old_envelope_cannot_create_child",
            "unknown_grants_reassignment": "replacement_requires_proof_original_cannot_run",
        },
        (
            Progress(
                "durable_assignment_has_authorized_status_resolution",
                lambda state: True,
                lambda state: state.resolution in {"accepted", "unknown", "fenced"},
            ),
            Progress(
                "unknown_can_resolve_if_original_executor_returns_authoritative_evidence",
                lambda state: state.resolution == "unknown",
                lambda state: state.resolution in {"accepted", "fenced"},
            ),
        ),
    )


@dataclass(frozen=True)
class CommitExchange:
    """B's journal, external effect, and an independently reachable authority."""

    pap_channel_up: bool = True
    authority_reachable: bool = True
    revoked: bool = False
    cached_allow: bool = False
    attempt_journaled: bool = False
    dispatch_claimed: bool = False
    dispatch_permit: bool = False
    b_up: bool = True
    crashed: bool = False
    sends: int = 0
    service_has_effect: bool = False
    service_has_charge: bool = False
    effect_at_b: bool = False
    charge_at_b: bool = False


def commit_steps(state: CommitExchange, fault: str) -> Iterator[tuple[str, CommitExchange]]:
    yield "toggle PAP channel", replace(state, pap_channel_up=not state.pap_channel_up)
    yield "toggle authority reachability", replace(state, authority_reachable=not state.authority_reachable)
    if not state.revoked:
        yield "authority durably revokes A/B scope", replace(state, revoked=True)
    if not state.b_up:
        yield "B restarts from durable attempt journal", replace(state, b_up=True)
        return
    if state.authority_reachable and not state.revoked and not state.cached_allow:
        yield "B reads preliminary authorization", replace(state, cached_allow=True)
    if not state.attempt_journaled:
        yield "B durably reserves attempt ID before dispatch", replace(state, attempt_journaled=True)
    if state.attempt_journaled and not state.dispatch_claimed:
        yield "B durably marks attempt as possibly sent", replace(
            state, dispatch_claimed=True, dispatch_permit=True
        )
    if state.sends == 1 and not state.effect_at_b and not state.crashed:
        yield "B crashes after service commit before effect receipt", replace(
            state, b_up=False, crashed=True, cached_allow=False, dispatch_permit=False
        )

    # The grant check and the external action share this transition. A flipped
    # reachability or revocation between precheck and commit invalidates precheck.
    authorized = state.pap_channel_up and state.authority_reachable and not state.revoked
    if fault == "split_authority_check_from_commit":
        authorized = state.pap_channel_up and state.cached_allow
    if state.dispatch_permit and authorized:
        yield "B commits through live authority fence", replace(
            state, sends=state.sends + 1, service_has_effect=True, dispatch_permit=False
        )
    if fault == "resend_after_crash":
        if state.crashed and state.dispatch_claimed and not state.effect_at_b and state.sends < 2:
            yield "B reacquires spent dispatch permit after restart", replace(state, dispatch_permit=True)

    if state.sends and not state.service_has_charge and authorized:
        yield "service records independently authorized charge", replace(state, service_has_charge=True)
    if state.attempt_journaled and state.service_has_effect and not state.effect_at_b:
        yield "B reconciles effect by original attempt ID", replace(state, effect_at_b=True)
    if state.service_has_charge and not state.charge_at_b:
        yield "B reconciles charge by original attempt ID", replace(state, charge_at_b=True)


def commit_violations(
    before: CommitExchange, event: str, after: CommitExchange
) -> Iterator[str]:
    external_commit = after.sends > before.sends or (after.service_has_charge and not before.service_has_charge)
    if external_commit and (before.revoked or not before.authority_reachable):
        yield "external_commit_requires_atomic_authority_fence"
    if after.sends > 1:
        yield "recover_original_attempt_without_resending"
    if after.effect_at_b and not after.service_has_effect:
        yield "recover_effect_only_from_service"
    if after.charge_at_b and not after.service_has_charge:
        yield "recover_charge_only_from_independent_service_record"
    if before.service_has_effect and not after.service_has_effect:
        yield "durable_service_effect_survives_crash_and_revocation"


def commit_model() -> Model:
    return Model(
        "external-commit-recovery",
        "Core / Delegation",
        "One B restart, grant revocation and two independently toggleable links; one fixed attempt ID.",
        CommitExchange(),
        commit_steps,
        commit_violations,
        {
            "pap_ready_with_authority_unreachable": lambda state: (
                state.pap_channel_up and not state.authority_reachable and state.attempt_journaled
            ),
            "prechecked_grant_revoked_before_commit": lambda state: (
                state.cached_allow and state.revoked and not state.sends
            ),
            "crashed_after_effect_before_receipt": lambda state: (
                state.crashed and not state.b_up and state.service_has_effect and not state.effect_at_b
            ),
            "revoked_attempt_recovered_without_resend_or_charge": lambda state: (
                state.crashed and state.revoked and state.sends == 1 and state.effect_at_b and not state.charge_at_b
            ),
            "independent_charge_recovered": lambda state: state.charge_at_b,
        },
        {
            "split_authority_check_from_commit": "external_commit_requires_atomic_authority_fence",
            "resend_after_crash": "recover_original_attempt_without_resending",
        },
        (
            Progress(
                "committed_service_effect_can_reconcile_after_crash",
                lambda state: state.service_has_effect,
                lambda state: state.effect_at_b,
            ),
            Progress(
                "verified_service_charge_can_reconcile_after_crash",
                lambda state: state.service_has_charge,
                lambda state: state.charge_at_b,
            ),
        ),
    )
