"""Bounded channel operations and recovery under explicit weak fairness."""

from dataclasses import dataclass, replace

from .contract import Model, Progress


@dataclass(frozen=True)
class _Recovery:
    phase: str
    receipt: str = ""


def models() -> list[Model]:
    """State which recovery claims rely on a usable link and service."""
    return [
        Model(
            name="receipt_recovery_under_weak_fairness",
            chapter="core / input / work",
            bounds=(
                "One accepted request, one missed receipt, one retained work ID and one stale "
                "receipt. A usable link remains usable once available. Weak fairness assumes "
                "eventual reconnect and eventual readback while each remains enabled. "
                "A permanent outage falls outside those availability assumptions."
            ),
            initial=_Recovery("offline"),
            steps=_steps,
            violations=lambda before, event, after: (),
            invariants=_invariants,
            goals={
                "reconnect": lambda state: state.phase == "online",
                "recover_original_receipt": _recovered,
                "reject_stale_receipt": lambda state: state.phase == "retry",
            },
            mutations={
                "permanent_partition": "fairness:recover",
                "stale_readback_loop": "fairness:recover",
                "accept_stale_receipt": "original_receipt_only",
            },
            progress=(
                Progress(
                    "recover",
                    lambda state: state.phase != "complete",
                    _recovered,
                    fair_events=("reconnect", "readback_original"),
                ),
            ),
        ),
        _quiet_model(),
        _duplex_model(),
    ]


def _steps(state: _Recovery, fault: str):
    if state.phase == "offline":
        yield "wait_offline", state
        if fault != "permanent_partition":
            yield "reconnect", _Recovery("online")
    elif state.phase == "online":
        yield "wait_for_service", state
        yield "readback_original", _Recovery("complete", "original")
        if fault == "accept_stale_receipt":
            yield "receive_stale_receipt", _Recovery("complete", "stale")
        else:
            yield "receive_stale_receipt", _Recovery("retry", "stale")
    elif state.phase == "retry":
        yield "retry_original_request", _Recovery("online")
        if fault != "stale_readback_loop":
            yield "readback_original", _Recovery("complete", "original")


def _invariants(state: _Recovery):
    if state.phase == "complete" and state.receipt != "original":
        yield "original_receipt_only"


def _recovered(state: _Recovery) -> bool:
    return state.phase == "complete" and state.receipt == "original"


@dataclass(frozen=True)
class _Quiet:
    host_final: bool = False
    agent_final: bool = False
    baseline: str = "pending"
    host_ready: bool = False
    agent_ready: bool = False
    unrelated: bool = False
    outage: bool = False
    closed: bool = False


def _quiet_model() -> Model:
    return Model(
        name="quiet_subscription_reconciliation",
        chapter="core / input",
        bounds=(
            "One old change subscription with zero new events, one final sync page per peer, "
            "one correlated resume response or refusal, and one unrelated authorized operation. "
            "Page and ready events abstract sending and receiving the matching envelope. "
            "When usable, enabled exchanges and responses receive service. An optional "
            "outage disables exchanges and enables a deterministic timeout to closure."
        ),
        initial=_Quiet(),
        steps=_quiet_steps,
        violations=_quiet_violations,
        goals={
            "explicit_empty_resume": lambda state: state.baseline == "empty_resume",
            "unrelated_after_restore": lambda state: state.baseline == "empty_resume" and state.unrelated,
            "unrelated_after_refusal": lambda state: state.baseline == "refusal" and state.unrelated,
            "timeout_without_admission": lambda state: state.closed and not state.unrelated,
        },
        mutations={
            "wait_for_next_event": "fairness:finish_quiet_round",
            "uncorrelated_resume": "quiet_response_correlated",
            "early_ready": "quiet_ready_after_entry_resolution",
        },
        progress=(
            Progress(
                "finish_quiet_round",
                lambda state: not state.unrelated and not state.closed,
                lambda state: state.unrelated or state.closed,
                fair_events=(
                    "receive_host_final_sync",
                    "receive_agent_final_sync",
                    "serve_cursor",
                    "exchange_host_ready",
                    "exchange_agent_ready",
                    "serve_unrelated",
                    "reconciliation_timeout",
                ),
            ),
        ),
    )


def _quiet_steps(state: _Quiet, fault: str):
    if state.closed or state.unrelated:
        return
    yield "wait", state
    if state.outage:
        yield "reconciliation_timeout", replace(state, closed=True)
        return
    yield "link_outage", replace(state, outage=True)
    if not state.host_final:
        yield "receive_host_final_sync", replace(state, host_final=True)
    if not state.agent_final:
        yield "receive_agent_final_sync", replace(state, agent_final=True)
    if not (state.host_final and state.agent_final):
        return
    if state.baseline == "pending" and fault != "wait_for_next_event":
        baseline = "wrong_page" if fault == "uncorrelated_resume" else "empty_resume"
        yield "serve_cursor", replace(state, baseline=baseline)
        yield "refuse_cursor", replace(state, baseline="refusal")
    if state.baseline != "pending" or fault == "early_ready":
        if not state.host_ready:
            yield "exchange_host_ready", replace(state, host_ready=True)
        if not state.agent_ready:
            yield "exchange_agent_ready", replace(state, agent_ready=True)
    if state.host_ready and state.agent_ready:
        yield "serve_unrelated", replace(state, unrelated=True)


def _quiet_violations(before: _Quiet, event: str, after: _Quiet):
    if event == "serve_cursor" and after.baseline != "empty_resume":
        yield "quiet_response_correlated"
    if (after.host_ready or after.agent_ready) and after.baseline == "pending":
        yield "quiet_ready_after_entry_resolution"


@dataclass(frozen=True)
class _Direction:
    data_pending: bool = True
    advertised_credit: int = 0
    control_pending: int = 1
    control_applied: bool = False
    new_data_sent: bool = False


@dataclass(frozen=True)
class _Duplex:
    host_to_agent: _Direction = _Direction()
    agent_to_host: _Direction = _Direction()
    closed: bool = False


def _duplex_model() -> Model:
    return Model(
        name="full_duplex_windows_under_weak_fairness",
        chapter="core",
        bounds=(
            "One full admitted data envelope per direction, one stop or revoke slot and "
            "one ACK slot per direction, and one fresh data send per direction. Each "
            "consumer is blocked until its pending stop or revoke is applied. ACK delivery "
            "abstracts returning absolute credit over the opposite direction's control "
            "path. An excess stop or revoke arrival can close the channel. The modeled "
            "service events assume a usable link and scheduled receivers. This model does "
            "not measure wall-clock deadlines."
        ),
        initial=_Duplex(),
        steps=_duplex_steps,
        violations=lambda before, event, after: (),
        invariants=_duplex_invariants,
        goals={
            "apply_both_controls_while_data_full": _controls_under_saturation,
            "restore_both_windows": _duplex_finished,
            "overflow_closes_without_more_output": lambda state: state.closed,
        },
        mutations={
            "controls_depend_on_data_credit": "fairness:controls_finish",
            "omit_restored_credit_ack": "fairness:windows_finish",
            "accept_control_overflow": "control_reservation_bounded",
        },
        progress=(
            Progress(
                "controls_finish",
                lambda state: not state.closed,
                lambda state: state.closed or _both_controls_applied(state),
                fair_events=("apply_host_stop", "apply_agent_revoke"),
            ),
            Progress(
                "windows_finish",
                lambda state: _both_controls_applied(state) and not state.closed,
                lambda state: state.closed or _duplex_finished(state),
                fair_events=(
                    "consume_data_at_agent", "consume_data_at_host",
                    "ack_to_host", "ack_to_agent", "send_from_host", "send_from_agent",
                ),
            ),
        ),
    )


def _duplex_steps(state: _Duplex, fault: str):
    if state.closed or _duplex_finished(state):
        return
    yield "wait", state
    for direction, events in (
        ("host_to_agent", ("apply_host_stop", "consume_data_at_agent", "ack_to_host", "send_from_host")),
        ("agent_to_host", ("apply_agent_revoke", "consume_data_at_host", "ack_to_agent", "send_from_agent")),
    ):
        window = getattr(state, direction)
        for event, changed in _direction_steps(window, events, fault):
            yield event, replace(state, **{direction: changed})
        if window.control_pending == 1:
            overflow = replace(window, control_pending=2)
            if fault == "accept_control_overflow":
                yield "control_overflow_" + direction, replace(state, **{direction: overflow})
            else:
                yield "control_overflow_" + direction, replace(state, closed=True)


def _direction_steps(window: _Direction, events: tuple[str, str, str, str], fault: str):
    apply_control, consume, ack, send = events
    if window.control_pending == 1 and not window.control_applied:
        if fault != "controls_depend_on_data_credit" or window.advertised_credit:
            yield apply_control, replace(window, control_pending=0, control_applied=True)
    if window.data_pending and window.control_applied:
        yield consume, replace(window, data_pending=False)
    if not window.data_pending and not window.advertised_credit and not window.new_data_sent:
        if fault != "omit_restored_credit_ack":
            yield ack, replace(window, advertised_credit=1)
    if window.advertised_credit and not window.new_data_sent:
        yield send, replace(window, advertised_credit=0, new_data_sent=True)


def _duplex_invariants(state: _Duplex):
    if any(window.control_pending > 1 for window in (state.host_to_agent, state.agent_to_host)):
        yield "control_reservation_bounded"


def _both_controls_applied(state: _Duplex) -> bool:
    return state.host_to_agent.control_applied and state.agent_to_host.control_applied


def _controls_under_saturation(state: _Duplex) -> bool:
    return _both_controls_applied(state) and state.host_to_agent.data_pending and state.agent_to_host.data_pending


def _duplex_finished(state: _Duplex) -> bool:
    return state.host_to_agent.new_data_sent and state.agent_to_host.new_data_sent
