"""Verify cancellation receipts separately from terminal work and descendant evidence."""

from dataclasses import dataclass, replace

from .contract import Model, Progress


@dataclass(frozen=True)
class _State:
    root: str = "absent"
    result: str = ""
    root_stopped_here: bool = False
    child: str = "none"
    child_started: bool = False
    cancel: str = ""
    first_cancel: str = ""
    permit: bool = True
    lost: str = ""
    shown: tuple[str, ...] = ()


_TERMINAL = {"completed": "success", "failed": "failure", "cancelled": "cancelled"}
_UNSETTLED_CHILD = ("offered", "running")


def models() -> list[Model]:
    """Return the root and descendant cancellation verification obligations."""
    return [
        Model(
            "work-terminal-cancellation", "work",
            "One root, one possibly delayed descendant, one stop ID, one conflicting visible target, "
            "one dropped receipt, and current authority represented by a Boolean.",
            _State(), _steps, _violations,
            {
                "completed-root-child-pending": lambda s: (
                    s.root == "completed" and s.child in _UNSETTLED_CHILD
                    and s.shown == ("cancel", "pending")
                ),
                "lost-pending-replayed-as-already-terminal": lambda s: (
                    s.lost == "pending" and s.first_cancel == "pending"
                    and s.shown == ("cancel", "alreadyTerminal", "completed")
                ),
                "pending-cancellation-preserves-visible-success": lambda s: (
                    s.cancel == "pending" and s.shown == ("result", "success")
                ),
                "prior-independent-cancellation": lambda s: (
                    not s.root_stopped_here and s.shown == ("cancel", "alreadyTerminal", "cancelled")
                ),
                "cancellation-wins-after-child-settles": lambda s: (
                    s.root_stopped_here and s.child == "settled" and s.shown == ("cancel", "stopped")
                ),
                "preacceptance-cancel-blocks-late-work": lambda s: (
                    s.root == "absent" and s.shown == ("submission", "stopped")
                ),
                "delayed-child-fenced-before-start": lambda s: (
                    s.child == "settled" and not s.child_started and s.root == "completed"
                    and s.shown == ("cancel", "alreadyTerminal", "completed")
                ),
                "incompatible-replay-refused": lambda s: s.shown == ("error", "conflict"),
                "revoked-replay-refused": lambda s: s.cancel != "" and not s.permit
                and s.shown == ("error", "denied"),
            },
            {
                "root-alone-is-enough": "WC-branch-settlement",
                "replay-first-receipt": "WC-replay-latest",
                "rewrite-completed-root": "WC-original-outcome",
                "mask-outcome-with-cancel": "WC-original-read",
                "release-late-descendant": "WC-fence",
                "release-tombstoned-root": "WC-fence",
                "ignore-revoked-replay": "WC-replay-authority",
            },
            (
                Progress(
                    "pending-branch-can-settle",
                    lambda s: s.cancel == "pending" and s.permit,
                    lambda s: s.cancel in ("alreadyTerminal", "stopped") and s.shown[0:1] == ("cancel",),
                ),
                Progress(
                    "completed-outcome-readable-while-child-pending",
                    lambda s: s.permit and s.root == "completed" and s.cancel == "pending",
                    lambda s: s.cancel == "pending" and s.shown == ("result", "success"),
                ),
            ),
        ),
    ]


def _steps(state, fault):
    yield "toggle cancel and read authority", replace(state, permit=not state.permit, shown=())
    yield "submit original work", _submit(state, fault)
    if not state.cancel:
        yield "request stop c1", _request_stop(state, fault)
    else:
        yield "replay same stop c1", _repeat_stop(state, fault)
        yield "reuse stop c1 for a different visible target", replace(
            state, shown=("error", "conflict" if state.permit else "denied")
        )
    if not state.lost and state.shown[0:1] == ("cancel",):
        yield "lose the cancellation receipt", replace(state, lost=state.shown[1], shown=())
    for view in ("status", "result"):
        yield f"read root {view}", _read_root(state, view, fault)
    yield from _root_events(state, fault)
    yield from _child_events(state, fault)


def _submit(state, fault):
    if not state.permit:
        return replace(state, shown=("error", "denied"))
    if state.root != "absent":
        return replace(state, shown=("submission", "existing"))
    if state.cancel and fault != "release-tombstoned-root":
        return replace(state, shown=("submission", "stopped"))
    return replace(state, root="running", shown=("submission", "accepted"))


def _request_stop(state, fault):
    if not state.permit:
        return replace(state, shown=("error", "denied"))
    if state.root in ("completed", "failed") and fault == "rewrite-completed-root":
        state = replace(state, root="cancelled", result="cancelled", root_stopped_here=True)
    updated = _settle(replace(state, cancel="pending", shown=()), fault)
    return replace(updated, first_cancel=updated.cancel, shown=_receipt(updated.cancel, updated.root))


def _repeat_stop(state, fault):
    if not state.permit and fault != "ignore-revoked-replay":
        return replace(state, shown=("error", "denied"))
    decision = state.first_cancel if fault == "replay-first-receipt" else state.cancel
    return replace(state, shown=_receipt(decision, state.root))


def _receipt(decision, root):
    if decision == "alreadyTerminal":
        return ("cancel", decision, root)
    return ("cancel", decision)


def _settle(state, fault):
    if state.cancel != "pending":
        return state
    if state.child in _UNSETTLED_CHILD and fault != "root-alone-is-enough":
        return state
    if state.root == "absent" or state.root_stopped_here:
        return replace(state, cancel="stopped")
    if state.root in _TERMINAL:
        return replace(state, cancel="alreadyTerminal")
    return state


def _root_events(state, fault):
    if state.root != "running":
        return
    for stage, outcome in _TERMINAL.items():
        stopped_here = stage == "cancelled" and state.cancel == "pending"
        updated = replace(state, root=stage, result=outcome, root_stopped_here=stopped_here, shown=())
        yield f"executor records {stage}", _settle(updated, fault)


def _child_events(state, fault):
    if state.child == "none" and state.root == "running" and not state.cancel:
        yield "send descendant offer", replace(state, child="offered", shown=())
    if state.child == "offered":
        if not state.cancel or fault == "release-late-descendant":
            yield "deliver descendant offer", replace(state, child="running", child_started=True, shown=())
        else:
            yield "deliver descendant offer", _settle(replace(state, child="settled", shown=()), fault)
    if state.child == "running":
        yield "verify descendant settlement", _settle(replace(state, child="settled", shown=()), fault)


def _read_root(state, view, fault):
    if not state.permit:
        return replace(state, shown=("error", "denied"))
    if fault == "mask-outcome-with-cancel" and state.cancel:
        return replace(state, shown=("error", "unknown"))
    value = state.root if view == "status" else state.result
    if state.root == "absent":
        return replace(state, shown=("error", "unknown"))
    return replace(state, shown=(view, value or "busy"))


def _violations(before, event, after):
    cancellation_final = after.cancel in ("stopped", "alreadyTerminal")
    if cancellation_final and (after.child in _UNSETTLED_CHILD or after.root == "running"):
        yield "WC-branch-settlement"
    if before.cancel in ("stopped", "alreadyTerminal") and after.cancel != before.cancel:
        yield "WC-final-cancellation"
    if after.cancel == "stopped" and after.root != "absent" and not after.root_stopped_here:
        yield "WC-stop-cause"
    if before.cancel and (
        (before.root == "absent" and after.root != "absent")
        or (not before.child_started and after.child_started)
    ):
        yield "WC-fence"
    if before.root in _TERMINAL and (before.root, before.result) != (after.root, after.result):
        yield "WC-original-outcome"
    if event == "replay same stop c1":
        if not before.permit and after.shown != ("error", "denied"):
            yield "WC-replay-authority"
        if before.permit and after.shown != _receipt(before.cancel, before.root):
            yield "WC-replay-latest"
    if event in ("read root status", "read root result") and before.permit and before.root in _TERMINAL:
        expected = ("status", before.root) if event.endswith("status") else ("result", before.result)
        if after.shown != expected:
            yield "WC-original-read"
    if after.shown[0:1] == ("cancel",) and (
        (after.shown[1] == "alreadyTerminal" and after.shown[2:] != (after.root,))
        or (after.shown[1] != "alreadyTerminal" and len(after.shown) != 2)
    ):
        yield "WC-terminal-field"
