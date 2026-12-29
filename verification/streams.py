"""Bounded monitoring and voice models for the PAP draft."""

from collections.abc import Iterator
from dataclasses import dataclass, replace

from .contract import Model, Progress


def models() -> list[Model]:
    """Register monitoring and voice checks."""
    return [_monitor_model(), _voice_model()]


def _monitor_model() -> Model:
    recovered = lambda state: state.status == "live" and state.cursor == state.revision
    return Model(
        "monitor",
        "monitoring",
        "Two sources, runs, epochs and subscription IDs; revisions 0–3; queue capacity 1.",
        _Monitor(),
        _monitor_steps,
        _monitor_violations,
        {
            "topology-without-event": lambda state: state.cursor == 1 and not state.event_count,
            "confirmed-receipt": lambda state: state.cursor == 2 and state.event_count == 1,
            "confirmed-rollback": lambda state: state.cursor == 3 and state.event_count == 2,
            "gap-recovery": lambda state: recovered(state) and state.subscription == 2 and state.revision == 3,
            "work-without-reader": lambda state: state.status == "closed" and state.revision == 3,
            "control-while-slow": lambda state: state.control and state.pending,
            "separately-authorized-source": lambda state: recovered(state) and state.source == "B",
        },
        {
            "authorize-from-discovery": "monitor.snapshot-authority",
            "mix-identity": "monitor.projection-identity",
            "animate-topology": "monitor.confirmed-events",
            "register-after-capture": "monitor.snapshot-baseline",
            "trust-missing-base": "monitor.cursor-continuity",
            "apply-duplicate": "monitor.duplicate",
            "ignore-conflict": "monitor.conflict",
            "partial-graph-update": "monitor.atomic-graph",
            "accept-parent-cycle": "monitor.atomic-graph",
            "accept-duplicate-ids": "monitor.atomic-graph",
            "accept-out-of-order-event": "monitor.atomic-graph",
            "resume-wrong-cursor": "monitor.cursor-continuity",
            "keep-revoked-cursor": "monitor.detach",
            "block-work-on-queue": "monitor.work-isolation",
            "block-control-on-queue": "monitor.control-isolation",
        },
        (
            Progress("reacquire-current-view", lambda state: state.status == "stale" and state.granted, recovered),
            Progress("finish-work", lambda state: state.revision < 3, lambda state: state.revision == 3),
            Progress("service-control", lambda state: not state.control, lambda state: state.control),
        ),
    )


@dataclass(frozen=True)
class _Graph:
    parents: tuple[tuple[str, str], ...] = ()
    edges: tuple[tuple[str, str], ...] = ()


_EMPTY = _Graph()
_TOPOLOGY = _Graph((("work", ""), ("child", "work")), (("work", "child"),))
_REPARENTED = _Graph((("child", ""),))


@dataclass(frozen=True)
class _Monitor:
    source: str = "A"
    run: int = 1
    epoch: int = 1
    granted: bool = True
    discovered: bool = False
    subscription: int = 0
    status: str = "closed"
    revision: int = 0
    cursor: int = -1
    graph: _Graph = _EMPTY
    event_count: int = 0
    last_event: str = ""
    pending: bool = False
    control: bool = False


def _graph_at(revision: int) -> _Graph:
    if revision < 1:
        return _EMPTY
    if revision == 3:
        return _REPARENTED
    return _TOPOLOGY


def _monitor_steps(state: _Monitor, fault: str) -> Iterator[tuple[str, _Monitor]]:
    yield from _projection_steps(state, fault)
    yield from _delta_steps(state, fault)

    if state.revision < 3:
        overflow = state.status == "live" and state.pending
        progressed = replace(
            state,
            revision=state.revision + 1,
            pending=state.status == "live" and not overflow,
            status="stale" if overflow else state.status,
        )
        yield "work.advance", state if state.pending and fault == "block-work-on-queue" else progressed
    if not state.control:
        served = state if state.pending and fault == "block-control-on-queue" else replace(state, control=True)
        yield "priority.control", served


def _projection_steps(state: _Monitor, fault: str) -> Iterator[tuple[str, _Monitor]]:
    if state.granted and not state.discovered:
        yield "discover", replace(state, discovered=True)
    if state.status != "live" and (state.granted or (state.discovered and fault == "authorize-from-discovery")):
        yield "snapshot.subscribe", replace(
            state,
            cursor=state.revision,
            graph=_graph_at(state.revision),
            status="live",
            subscription=min(state.subscription + 1, 2),
            event_count=0,
            last_event="",
            pending=False,
        )
        if state.revision < 3:
            # One publication can race with snapshot capture and registration.
            yield "snapshot.racing-publication", replace(
                state,
                revision=state.revision + 1,
                cursor=state.revision,
                graph=_graph_at(state.revision),
                status="live",
                subscription=min(state.subscription + 1, 2),
                event_count=0,
                last_event="",
                pending=fault != "register-after-capture",
            )
    detached = replace(state, status="closed", cursor=-1, graph=_EMPTY, event_count=0, last_event="", pending=False)
    if state.granted:
        revoked = replace(state if fault == "keep-revoked-cursor" else detached, granted=False)
        yield "scope.revoke", revoked
    else:
        yield "scope.grant", replace(state, granted=True)
    if state.status != "closed":
        yield "unsubscribe", detached
    if state.epoch == 1:
        status = "stale" if state.cursor >= 0 else "closed"
        yield "channel.reconnect", replace(state, epoch=2, discovered=False, status=status, pending=False)
    if state.source == "A":
        yield "presenter.switch", replace(detached, source="B", granted=False, discovered=False)
    if state.run == 1:
        yield "run.switch", replace(detached, run=2, granted=False, discovered=False)


def _delta_steps(state: _Monitor, fault: str) -> Iterator[tuple[str, _Monitor]]:
    if state.status != "live":
        yield "delta.closed-or-stale", state
        return

    gap = replace(state, status="stale", pending=False)
    if state.pending:
        stage = {1: "", 2: "received", 3: "rolledBack"}[state.revision]
        if fault == "animate-topology" and state.revision == 1:
            stage = "received"
        yield "delta.next", replace(
            state,
            cursor=state.revision,
            graph=_graph_at(state.revision),
            pending=False,
            event_count=min(3, state.event_count + bool(stage)),
            last_event=stage or state.last_event,
        )
        yield "delta.dropped", gap
        if state.revision >= 2:
            yield from _invalid_deltas(state, fault)
    yield "cursor.continue", state
    yield "cursor.invalid", state if fault == "resume-wrong-cursor" else gap
    if state.cursor > 0:
        duplicate = replace(state, event_count=min(3, state.event_count + 1)) if fault == "apply-duplicate" else state
        yield "delta.exact-duplicate", duplicate
        yield "delta.conflict", state if fault == "ignore-conflict" else gap
    if state.cursor + 2 <= 3:
        if fault == "trust-missing-base":
            yield "delta.missing-base", replace(state, cursor=state.cursor + 2, revision=state.cursor + 2, pending=False)
        else:
            yield "delta.missing-base", gap
    identity = (state.source, state.run, state.epoch, state.subscription)
    candidates = (
        ("source", ("other", state.run, state.epoch, state.subscription)),
        ("run", (state.source, 3, state.epoch, state.subscription)),
        ("epoch", (state.source, state.run, 0, state.subscription)),
        ("subscription", (state.source, state.run, state.epoch, 0)),
    )
    for field, incoming in candidates:
        if fault == "mix-identity" or incoming == identity:
            yield f"delta.wrong-{field}", replace(state, graph=_TOPOLOGY)
        else:
            yield f"delta.wrong-{field}", state


def _invalid_deltas(state: _Monitor, fault: str) -> Iterator[tuple[str, _Monitor]]:
    # A payload is evaluated against a candidate graph before any field is committed.
    payloads = (
        ("dangling-removal", _Graph((("child", "work"),), (("work", "child"),)), 2, "partial-graph-update"),
        ("parent-cycle", _Graph((("a", "b"), ("b", "a"))), 2, "accept-parent-cycle"),
        ("duplicate-id", _Graph((("a", ""), ("a", ""))), 2, "accept-duplicate-ids"),
        ("out-of-order-event", _TOPOLOGY, 0, "accept-out-of-order-event"),
    )
    for name, graph, ordinal, bypass in payloads:
        accepted = _valid_graph(graph) and ordinal > 0
        change = replace(state, graph=graph, event_count=min(3, state.event_count + 1))
        yield f"delta.{name}", change if accepted or fault == bypass else state


def _valid_graph(graph: _Graph) -> bool:
    parents = dict(graph.parents)
    if len(parents) != len(graph.parents) or len(set(graph.edges)) != len(graph.edges):
        return False
    if any(left not in parents or right not in parents for left, right in graph.edges):
        return False
    for node in parents:
        visited = set()
        while node:
            if node in visited or node not in parents:
                return False
            visited.add(node)
            node = parents[node]
    return True


def _monitor_violations(before: _Monitor, event: str, after: _Monitor) -> Iterator[str]:
    if event.startswith("snapshot.") and not before.granted:
        yield "monitor.snapshot-authority"
    if event.startswith("delta.wrong-") or event == "delta.closed-or-stale":
        if after != before:
            yield "monitor.projection-identity"
    if event == "delta.next":
        expected = {1: "", 2: "received", 3: "rolledBack"}[before.revision]
        if after.event_count != before.event_count + bool(expected) or after.last_event != (expected or before.last_event):
            yield "monitor.confirmed-events"
        if (after.cursor, after.graph) != (before.cursor + 1, _graph_at(before.cursor + 1)):
            yield "monitor.cursor-continuity"
    if event.startswith("snapshot."):
        if after.cursor != before.revision or after.graph != _graph_at(before.revision) or after.event_count:
            yield "monitor.snapshot-baseline"
    if after.status == "live" and after.revision != after.cursor + int(after.pending):
        yield "monitor.snapshot-baseline"
    if event in {"delta.missing-base", "cursor.invalid"} and after.status != "stale":
        yield "monitor.cursor-continuity"
    if event == "delta.exact-duplicate" and after != before:
        yield "monitor.duplicate"
    if event == "delta.conflict" and (after.status != "stale" or after.graph != before.graph):
        yield "monitor.conflict"
    invalid = {"delta.dangling-removal", "delta.parent-cycle", "delta.duplicate-id", "delta.out-of-order-event"}
    if event in invalid and before != after:
        yield "monitor.atomic-graph"
    if event in {"scope.revoke", "presenter.switch", "run.switch", "unsubscribe"}:
        if after.cursor >= 0 or after.status != "closed" or after.pending:
            yield "monitor.detach"
    if event == "work.advance" and after.revision != before.revision + 1:
        yield "monitor.work-isolation"
    if event == "priority.control" and not after.control:
        yield "monitor.control-isolation"


def _voice_model() -> Model:
    return Model(
        "voice",
        "voice",
        "Two user dials and peer identities, two directions, three speaking bindings, one interrupt and sample slot.",
        _Voice(),
        _voice_steps,
        _voice_violations,
        {
            "capture": lambda state: state.captured,
            "play-current-source": lambda state: state.rendered == 1,
            "actual-played-receipt": lambda state: state.credited == 1,
            "local-fence-before-ack": lambda state: state.fence == 1 and not state.ack,
            "replacement-while-ack-missing": lambda state: state.fence == 1 and not state.ack and state.answer == 2 and state.rendered == 1,
            "second-user-dial": lambda state: state.call == 2 and state.captured,
            "handoff-without-voice": lambda state: state.peer == 2 and state.phase == "closed",
        },
        {
            "preference-invites": "voice.fresh-consent",
            "accept-wrong-destination": "voice.target",
            "accept-opens-input": "voice.input-readiness",
            "one-sided-output-ready": "voice.output-readiness",
            "play-unbound-source": "voice.source-binding",
            "play-old-answer": "voice.current-answer",
            "credit-discarded-buffer": "voice.rendered-credit",
            "wait-for-interrupt-ack": "voice.local-interrupt",
            "late-interrupt-stops-replacement": "voice.interrupt-scope",
            "keep-media-after-close": "voice.terminal-close",
            "redial-on-handoff": "voice.no-redial",
        },
        (
            Progress(
                "ack-while-call-reachable",
                lambda state: state.phase == "accepted" and state.fence > 0,
                lambda state: state.ack,
            ),
            Progress(
                "close-locally",
                lambda state: state.phase in {"invited", "accepted"},
                lambda state: state.phase == "closed",
            ),
        ),
    )


@dataclass(frozen=True)
class _Voice:
    peer: int = 1
    online: bool = True
    call: int = 0
    phase: str = "closed"
    # Bits 0 and 1 mark Host and Agent readiness for input; bits 2 and 3 for output.
    ready: int = 0
    transport: bool = False
    # A/1, A/2, B/1 represent a replacement revision and then a separate turn.
    answer: int = 0
    binding: int = 0
    fence: int = 0
    ack: bool = False
    buffered: bool = False
    rendered: int = 0
    credited: int = 0
    captured: bool = False


def _voice_steps(state: _Voice, fault: str) -> Iterator[tuple[str, _Voice]]:
    yield from _call_steps(state, fault)
    if state.phase != "accepted":
        return
    for bit, sender in enumerate(("host-input", "agent-input", "host-output", "agent-output")):
        if not state.ready & (1 << bit):
            yield f"ready.{sender}", replace(state, ready=state.ready | (1 << bit))
    if not state.transport:
        yield "media.transport-verified", replace(state, transport=True)
    if not state.captured:
        capture = state.transport and state.ready & 3 == 3
        yield "media.capture", replace(state, captured=capture or fault == "accept-opens-input")
    yield from _answer_steps(state, fault)


def _call_steps(state: _Voice, fault: str) -> Iterator[tuple[str, _Voice]]:
    if state.phase == "closed" and state.online and state.call < 2:
        invited = replace(state, call=state.call + 1, phase="invited")
        yield "user.dial", invited
        yield "preference.reconnect", invited if fault == "preference-invites" else state
    if state.phase == "invited":
        accepted = replace(state, phase="accepted")
        yield "signal.accept-current-destination", accepted
        yield "signal.changed-destination", accepted if fault == "accept-wrong-destination" else state
        yield "signal.wrong-call-or-epoch", state
    if state.phase != "closed":
        closed = _Voice(peer=state.peer, online=state.online, call=state.call)
        if fault == "keep-media-after-close":
            closed = replace(state, phase="closed")
        for reason in ("user", "expired", "revoked", "suspended"):
            yield f"close.{reason}", closed
        yield "close.disconnected", replace(closed, online=False)
    if not state.online:
        yield "reconnect", replace(state, online=True)
    if state.peer == 1:
        handoff = _Voice(peer=2, call=state.call, online=state.online)
        if fault == "redial-on-handoff" and state.call:
            handoff = replace(handoff, phase="invited")
        yield "handoff", handoff
    yield "media.old-call", state


def _answer_steps(state: _Voice, fault: str) -> Iterator[tuple[str, _Voice]]:
    if state.answer < 3:
        yield "turn.next", replace(
            state, answer=state.answer + 1, binding=0, buffered=False, rendered=0, credited=0
        )
    if state.answer == 0:
        return
    if state.binding == 0 and state.fence != state.answer:
        yield "output.bind-current", replace(state, binding=state.answer)
    yield "media.unknown-source", state
    late = replace(state, rendered=1) if fault == "play-old-answer" and state.answer > 1 else state
    yield "media.previous-answer", late
    if not state.buffered and not state.rendered:
        bound = state.binding == state.answer and state.fence != state.answer
        if bound or fault == "play-unbound-source":
            yield "media.queue", replace(state, buffered=True)
    if state.buffered and not state.rendered:
        ready = state.ready & 12 == 12
        if fault == "one-sided-output-ready":
            ready = bool(state.ready & 12)
        if state.transport and ready:
            yield "media.render", replace(state, buffered=False, rendered=1)
    if not state.credited and (state.rendered or fault == "credit-discarded-buffer" and state.buffered):
        yield "played.report", replace(state, credited=1)
    if not state.fence:
        interrupted = replace(state, fence=state.answer, binding=0, buffered=False)
        if fault == "wait-for-interrupt-ack":
            interrupted = replace(state, fence=state.answer)
        yield "user.interrupt", interrupted
    else:
        ack = replace(state, ack=True)
        if fault == "late-interrupt-stops-replacement" and state.answer != state.fence:
            ack = replace(ack, binding=0, buffered=False)
        yield "interrupt.deliver-or-repeat", ack


def _voice_violations(before: _Voice, event: str, after: _Voice) -> Iterator[str]:
    if after.call != before.call and event != "user.dial":
        yield "voice.fresh-consent"
    if event == "signal.changed-destination" and after != before:
        yield "voice.target"
    if event == "media.capture" and after.captured:
        if not before.transport or before.ready & 3 != 3:
            yield "voice.input-readiness"
    if event == "media.render":
        if not before.transport or before.ready & 12 != 12:
            yield "voice.output-readiness"
    if event in {"media.queue", "media.render"} and before.binding != before.answer:
        yield "voice.source-binding"
    if event in {"media.previous-answer", "media.unknown-source", "media.old-call"} and after != before:
        yield "voice.current-answer"
    if event == "played.report" and after.credited > before.rendered:
        yield "voice.rendered-credit"
    if event == "user.interrupt" and (after.binding or after.buffered or after.fence != before.answer):
        yield "voice.local-interrupt"
    if event == "interrupt.deliver-or-repeat" and before.answer != before.fence:
        if after != replace(before, ack=True):
            yield "voice.interrupt-scope"
    if event.startswith("close."):
        if (after.phase, after.transport, after.ready, after.binding, after.buffered, after.captured) != (
            "closed", False, 0, 0, False, False
        ):
            yield "voice.terminal-close"
    if event in {"reconnect", "handoff"} and after.phase != "closed":
        yield "voice.no-redial"
