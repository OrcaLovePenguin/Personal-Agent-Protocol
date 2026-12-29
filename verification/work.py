"""Finite work lifecycle, result delivery, and paired visibility models."""

from dataclasses import dataclass, replace

from .contract import Model, Progress


def models() -> list[Model]:
    """Return the work chapter's verification obligations."""
    return [_lifecycle(), _namespace(), _result_delivery(), _followup(), _visibility(), _inflight_visibility()]


@dataclass(frozen=True)
class _Order:
    order_id: str
    content: str
    stage: str = "accepted"
    revision: int = 1
    starts: int = 0
    cancel: str = ""


@dataclass(frozen=True)
class _Receipt:
    kind: str
    order_id: str = ""
    revision: int = 0
    stage: str = ""
    cancel: bool = False


@dataclass(frozen=True)
class _Life:
    order: _Order | None = None
    other: _Order | None = None
    tombstone: bool = False
    sent: bool = False
    online: bool = True
    lost: bool = False
    displayed: _Receipt | None = None
    reply: _Receipt | None = None
    history: tuple[_Receipt, ...] = ()


def _lifecycle():
    return Model(
        "work-lifecycle", "work",
        "One request ID shared by two authenticated origins, two input versions, one Host restart, "
        "one cancel ID, one local executor and at most one actual start per origin.",
        _Life(), _life_steps, _life_violations,
        {
            "lost-first-receipt-found-original": lambda s: (
                s.lost and s.displayed is not None and s.displayed.order_id == "main"
            ),
            "recovered-terminal-order": lambda s: (
                s.lost and s.displayed is not None and s.displayed.stage == "completed"
            ),
            "pre-acceptance-cancel-receipt": lambda s: (
                s.tombstone and s.sent and s.reply == _Receipt("cancel", stage="stopped")
            ),
            "late-stop-confirmed": lambda s: (
                s.order is not None and s.order.stage == "cancelled" and s.order.starts == 1
                and s.reply == _Receipt("cancel", stage="stopped")
            ),
            "completion-wins-while-stop-pending": lambda s: (
                s.order is not None and s.order.stage == "completed" and s.order.cancel == "stopped"
            ),
            "same-request-id-in-two-origins": lambda s: (
                s.order is not None and s.other is not None and s.order.order_id != s.other.order_id
            ),
            "changed-content-conflict": lambda s: s.reply == _Receipt("conflict"),
            "older-revision-ignored": lambda s: s.reply == _Receipt("ignored"),
            "same-revision-conflict": lambda s: s.reply == _Receipt("revision-conflict"),
        },
        {
            "reallocate-on-replay": "W-immutable-order",
            "ignore-origin": "W-origin",
            "ignore-tombstone": "W-stop-before-order",
            "dispatch-after-stop": "W-stop-before-dispatch",
            "stop-without-confirmation": "W-stop-confirmation",
            "reuse-uncertain-submission": "W-no-resubmission",
            "accept-older-snapshot": "W-snapshot-monotonic",
            "overwrite-same-revision": "W-snapshot-monotonic",
        },
        (
            Progress("original-receipt",
                     lambda s: s.lost and s.order is not None,
                     lambda s: s.displayed is not None and s.displayed.order_id == "main"),
            Progress("active-order-can-complete",
                     lambda s: s.lost and s.order is not None and not s.order.cancel
                     and s.order.stage in ("accepted", "running", "waiting", "unknown"),
                     lambda s: s.displayed is not None and s.displayed.stage == "completed"),
            Progress("cancel-resolution",
                     lambda s: s.order is not None and bool(s.order.cancel),
                     lambda s: s.order is not None and s.order.cancel == "stopped"
                     and s.reply == _Receipt("cancel", stage="stopped")),
        ),
    )


def _snapshot(order):
    return _Receipt("work", order.order_id, order.revision, order.stage, bool(order.cancel))


def _save_order(state, order, reply=None):
    snapshot = _snapshot(order)
    history = state.history if snapshot in state.history else (*state.history, snapshot)
    return replace(state, order=order, reply=reply, history=history)


def _life_steps(state, fault):
    if not state.sent:
        yield "host sends original", replace(state, sent=True)
    if state.sent:
        contents = ("original", "changed") if state.order is not None else ("original",)
        for content in contents:
            yield f"transport delivers {content}", _accept_order(state, content, fault)
    if state.other is None:
        if fault == "ignore-origin" and state.order is not None:
            yield "second origin submits same request ID", replace(state, other=_Order(state.order.order_id, "original"))
        else:
            yield "second origin submits same request ID", replace(state, other=_Order("other", "original"))
    if state.sent and state.online and not state.lost and state.displayed is None and state.order:
        yield "restart before first receipt", replace(state, online=False, lost=True, reply=None)
    if not state.online:
        yield "reconnect", replace(state, online=True)
        if fault == "reuse-uncertain-submission":
            yield "host resends unresolved request", _accept_order(state, "original", fault)
    if state.online:
        yield from _life_lookups(state, fault)
        yield "cancel or query same cancel ID", _cancel_order(state, fault)
    yield from _execute_order(state, fault)


def _accept_order(state, content, fault):
    if state.order is not None:
        if content != state.order.content:
            return replace(state, reply=_Receipt("conflict"))
        if (fault == "reallocate-on-replay" and state.order.order_id == "main"
                and state.order.stage == "accepted"):
            replacement = _Order("replacement", content)
            return _save_order(replace(state, history=()), replacement, _snapshot(replacement))
        return replace(state, reply=_snapshot(state.order))
    if state.tombstone and fault != "ignore-tombstone":
        return replace(state, reply=_Receipt("cancel", stage="stopped"))
    order = _Order("main", content)
    return _save_order(state, order, _snapshot(order))


def _life_lookups(state, fault):
    if state.order is not None:
        event = "query using work pair" if state.displayed else "query original request only"
        yield event, _receive_snapshot(state, _snapshot(state.order), fault)
        for snapshot in state.history:
            event = f"deliver queued {snapshot.order_id} revision {snapshot.revision} {snapshot.stage} {snapshot.cancel}"
            yield event, _receive_snapshot(
                state, snapshot, fault
            )
        if state.displayed:
            candidate = replace(state.displayed, cancel=not state.displayed.cancel)
            yield "deliver changed same revision", _receive_snapshot(state, candidate, fault)
    else:
        reply = _Receipt("cancel", stage="stopped") if state.tombstone else _Receipt("unknown")
        yield "query original request only", replace(state, reply=reply)
        yield "query with guessed order ID", replace(state, reply=_Receipt("unknown"))


def _receive_snapshot(state, receipt, fault):
    current = state.displayed
    if current and current.revision > receipt.revision and fault != "accept-older-snapshot":
        return replace(state, reply=_Receipt("ignored"))
    if current and current.revision == receipt.revision and current != receipt:
        if fault != "overwrite-same-revision":
            return replace(state, reply=_Receipt("revision-conflict"))
    return replace(state, displayed=receipt, reply=receipt)


def _cancel_order(state, fault):
    order = state.order
    if order is None:
        return replace(state, tombstone=True, reply=_Receipt("cancel", stage="stopped"))
    if not order.cancel:
        cancel = "pending" if order.stage in ("running", "waiting", "unknown") else "stopped"
        if fault == "stop-without-confirmation":
            cancel = "stopped"
        stage = "cancelled" if order.stage == "accepted" else order.stage
        order = replace(order, stage=stage, cancel=cancel, revision=order.revision + 1)
    return _save_order(state, order, _Receipt("cancel", stage=order.cancel))


def _execute_order(state, fault):
    order = state.order
    if order is None:
        return
    if order.stage == "accepted" or (
        order.stage == "cancelled" and order.starts == 0 and fault == "dispatch-after-stop"
    ):
        yield "executor starts order", _save_order(
            state, replace(order, stage="running", starts=1, revision=order.revision + 1)
        )
    if order.stage == "running" and not order.cancel:
        yield "executor waits", _save_order(state, replace(order, stage="waiting", revision=order.revision + 1))
    if order.stage in ("running", "waiting", "unknown"):
        for stage in ("completed", "failed"):
            yield f"executor reports {stage}", _save_order(
                state, replace(order, stage=stage, revision=order.revision + 1,
                               cancel="stopped" if order.cancel else "")
            )
        if order.cancel == "pending":
            yield "executor confirms stop", _save_order(
                state, replace(order, stage="cancelled", cancel="stopped", revision=order.revision + 1)
            )
        elif order.stage == "waiting":
            yield "execution observation lost", _save_order(
                state, replace(order, stage="unknown", revision=order.revision + 1)
            )


def _life_violations(before, event, after):
    old, new = before.order, after.order
    if old and new and (old.order_id, old.content) != (new.order_id, new.content):
        yield "W-immutable-order"
    if after.other is not None and after.other.order_id != "other":
        yield "W-origin"
    if before.tombstone and old is None and new is not None:
        yield "W-stop-before-order"
    if old and new and new.starts > old.starts and old.cancel:
        yield "W-stop-before-dispatch"
    if new and after.reply == _Receipt("cancel", stage="stopped") and new.stage in (
        "running", "waiting", "unknown"
    ):
        yield "W-stop-confirmation"
    if before.lost and event.startswith("host ") and "sends" in event:
        yield "W-no-resubmission"
    first, latest = before.displayed, after.displayed
    if first and latest and latest != first and latest.revision <= first.revision:
        yield "W-snapshot-monotonic"
    if old and new and old.stage in ("completed", "failed", "cancelled") and new.stage != old.stage:
        yield "W-terminal-stage"
    if old and new and old != new and new.revision != old.revision + 1:
        yield "W-revision-step"
    if event.startswith("query ") and (old, before.other) != (new, after.other):
        yield "W-read-only-status"


@dataclass(frozen=True)
class _Result:
    stage: str = "running"
    record: str = ""
    authority: bool = True
    evidence_visible: bool = True
    generation: int = 1
    pending: tuple[int, tuple[str, ...]] | None = None
    observed: tuple[str, ...] = ()


def _result_delivery():
    return Model(
        "work-formal-result", "work",
        "One order, one unrelated evidence reference, one report reference, one queued reply, two "
        "presenter generations, a Boolean read grant and a Boolean evidence grant.",
        _Result(), _result_steps, _result_violations,
        {
            "actual-web-result": lambda s: s.observed == ("success", "web", "report", "source"),
            "actual-local-result": lambda s: s.observed == ("success", "withoutWeb", "report"),
            "failure-without-invented-reason": lambda s: s.observed == ("failure",),
            "unknown-evidence-withheld": lambda s: (
                not s.evidence_visible and s.record == "web" and s.observed == ("unknown",)
            ),
            "cancelled-result": lambda s: s.observed == ("cancelled",),
            "formal-unknown-without-evidence": lambda s: s.observed == ("result-unknown",),
            "same-order-source-readable": lambda s: s.observed == ("content", "source"),
            "stale-result-discarded": lambda s: s.generation == 2 and s.observed == ("discarded",),
        },
        {
            "treat-stage-as-result": "W-formal-evidence",
            "use-other-order-source": "W-formal-evidence",
            "accept-unlisted-ref": "W-content-binding",
            "ignore-delivery-revocation": "W-delivery-authority",
            "ignore-presenter-generation": "W-delivery-authority",
        },
        (
            Progress("authorized-formal-retrieval",
                     lambda s: s.record == "web" and s.authority and s.evidence_visible,
                     lambda s: s.observed == ("success", "web", "report", "source")),
        ),
    )


def _result_steps(state, fault):
    if state.stage == "running":
        for stage in ("completed", "failed", "cancelled", "unknown"):
            yield f"observe stage {stage}", replace(state, stage=stage, observed=())
    if not state.record:
        options = {
            "completed": ("web", "withoutWeb"), "failed": ("failure",),
            "cancelled": ("cancelled",), "unknown": ("unknown",),
        }
        for record in options.get(state.stage, ()):
            yield f"commit formal {record}", replace(state, record=record)
    yield "toggle current work read grant", replace(state, authority=not state.authority, observed=())
    yield "toggle visibility of same-order evidence", replace(
        state, evidence_visible=not state.evidence_visible, observed=()
    )
    if state.generation == 1:
        yield "switch presenter", replace(state, generation=2, observed=())
    if state.pending is None:
        yield "queue formal result lookup", replace(
            state, pending=(state.generation, _result_body(state, fault))
        )
        for ref in ("source", "report", "other-source"):
            visible = (
                (ref == "source" and state.record == "web" and state.evidence_visible)
                or (ref == "report" and state.record in ("web", "withoutWeb"))
                or (ref == "other-source" and fault == "accept-unlisted-ref")
            )
            body = ("content", ref) if visible and state.authority else ("unknown",)
            yield f"queue work.read {ref}", replace(state, pending=(state.generation, body))
    else:
        generation, body = state.pending
        allowed = state.authority or fault == "ignore-delivery-revocation"
        same_presenter = generation == state.generation or fault == "ignore-presenter-generation"
        needs_evidence = body in (("success", "web", "report", "source"), ("content", "source"))
        if not (allowed and same_presenter and (state.evidence_visible or not needs_evidence)):
            body = ("discarded",)
        yield "deliver queued response", replace(state, pending=None, observed=body)


def _result_body(state, fault):
    if not state.authority:
        return ("denied",)
    if not state.record:
        if fault == "treat-stage-as-result" and state.stage == "completed":
            return ("success", "withoutWeb", "report")
        return ("busy",) if state.stage == "running" else ("unknown",)
    if state.record == "web":
        if not state.evidence_visible:
            return ("unknown",)
        source = "other-source" if fault == "use-other-order-source" else "source"
        return ("success", "web", "report", source)
    if state.record == "withoutWeb":
        return ("success", "withoutWeb", "report")
    return ("result-unknown",) if state.record == "unknown" else (state.record,)


def _result_violations(before, event, after):
    if event != "deliver queued response":
        return
    body = after.observed
    if body and body[0] in ("success", "failure", "cancelled", "content"):
        if not before.authority or before.pending[0] != before.generation:
            yield "W-delivery-authority"
    if body and body[0] == "success":
        basis = body[1]
        if (
            before.record != basis or body[2] != "report"
            or (basis == "web" and (body[3:] != ("source",) or not before.evidence_visible))
            or (basis == "withoutWeb" and body[3:])
        ):
            yield "W-formal-evidence"
    if body and body[0] == "content" and not (
        (body[1] == "report" and before.record in ("web", "withoutWeb"))
        or (body[1] == "source" and before.record == "web" and before.evidence_visible)
    ):
        yield "W-content-binding"
    if body and body[0] in ("failure", "cancelled") and (before.record != body[0] or len(body) != 1):
        yield "W-formal-evidence"
    if body and body[0] == "result-unknown" and (before.record != "unknown" or len(body) != 1):
        yield "W-formal-evidence"
    if before.record != after.record:
        yield "W-read-only-result"


@dataclass(frozen=True)
class _Question:
    target: str = ""
    input_version: int = 0
    stage: str = ""
    online: bool = True
    lost: bool = False
    submit: bool = True
    read: bool = True
    question_runs: int = 0
    root_runs: int = 1
    observed: tuple[str, ...] = ()


def _followup():
    return Model(
        "work-followup", "work",
        "Two visible original orders, one fresh follow-up ID, two immutable input versions, one "
        "request without current submit capability, and one interruption.",
        _Question(), _question_steps, _question_violations,
        {
            "lost-question-recovered": lambda s: (
                s.lost and s.observed == ("answered", s.target, "answer")
            ),
            "lookup-with-read-only-grant": lambda s: (
                s.lost and s.read and not s.submit and s.observed == ("answered", s.target, "answer")
            ),
            "visible-mismatch": lambda s: s.observed == ("conflict",),
            "unlisted-answer-refused": lambda s: s.observed == ("unknown",) and s.stage == "answered",
            "bound-answer-content": lambda s: s.observed == ("content", "answer"),
        },
        {
            "move-followup-to-other-order": "W-followup-immutable",
            "restart-root-on-question": "W-followup-preserves-root",
            "rerun-question-on-lookup": "W-followup-read-only",
            "skip-question-submit-grant": "W-followup-submit-authority",
        },
        (
            Progress("recover-question",
                     lambda s: s.lost and s.target != "" and s.read and s.stage in ("pending", "answered"),
                     lambda s: s.observed == ("answered", s.target, "answer")),
        ),
    )


def _question_steps(state, fault):
    yield "toggle follow-up submit grant", replace(state, submit=not state.submit, observed=())
    yield "toggle follow-up read grant", replace(state, read=not state.read, observed=())
    if state.target and not state.lost and state.online:
        yield "disconnect before receipt", replace(state, online=False, lost=True, observed=())
    if state.stage == "pending":
        for stage in ("answered", "failed", "stopped", "unknown"):
            yield f"finish follow-up as {stage}", replace(state, stage=stage, question_runs=1)
    if state.stage == "unknown":
        yield "reconcile question as answered", replace(state, stage="answered")
    if not state.online:
        yield "reconnect", replace(state, online=True)
        return
    for target in ("main", "same-title"):
        for version in (1, 2):
            yield f"deliver prepared question to {target} v{version}", _accept_question(
                state, target, version, fault
            )
        status = _question_status(state, target)
        yield f"query follow-up on {target}", replace(
            state, observed=status,
            question_runs=state.question_runs + 1
            if fault == "rerun-question-on-lookup" and status[0] == "answered" and state.question_runs < 2
            else state.question_runs
        )
        for ref in ("answer", "wrong-answer"):
            readable = status[0] == "answered" and ref == "answer"
            yield f"read {ref} on {target}", replace(
                state, observed=("content", "answer") if readable else ("unknown",)
            )


def _accept_question(state, target, version, fault):
    if not state.read or (not state.submit and fault != "skip-question-submit-grant"):
        return replace(state, observed=("denied",))
    if state.target:
        if state.target == target and state.input_version == version:
            return replace(state, observed=_question_status(state, target))
        if fault != "move-followup-to-other-order" or state.target == target:
            return replace(state, observed=("conflict",))
    return replace(
        state, target=target, input_version=version, stage="pending",
        root_runs=state.root_runs + int(fault == "restart-root-on-question"),
        observed=("pending", target),
    )


def _question_status(state, target):
    if not state.target or not state.read:
        return ("unknown",)
    if state.target != target:
        return ("conflict",)
    return (state.stage, target, "answer") if state.stage == "answered" else (state.stage, target)


def _question_violations(before, event, after):
    const_binding = (before.target, before.input_version) == (after.target, after.input_version)
    if before.target and not const_binding:
        yield "W-followup-immutable"
    if after.root_runs != before.root_runs:
        yield "W-followup-preserves-root"
    if event.startswith(("query ", "read ")) and (
        before.question_runs != after.question_runs or not const_binding or before.stage != after.stage
    ):
        yield "W-followup-read-only"
    if not before.target and after.target and not (before.submit and before.read):
        yield "W-followup-submit-authority"
    if before.stage in ("answered", "failed", "stopped") and before.stage != after.stage:
        yield "W-followup-terminal"


@dataclass(frozen=True)
class _Visibility:
    scenario: str = ""
    see_a: bool = True
    see_b: bool = True
    see_answer: bool = True
    scope: bool = True
    response: tuple[tuple[str, ...], tuple[str, ...]] | None = None


def _visibility():
    return Model(
        "work-hidden-versus-absent", "work",
        "Paired ledgers have A in common. Their difference is B and its question, or only the "
        "question answer on visible B. Grants and probes advance in lockstep.",
        _Visibility(), _visibility_steps, _visibility_violations,
        {
            "visible-mismatch-both-worlds": lambda s: s.response == (("conflict",), ("conflict",)),
            "visible-record-changes-projection": lambda s: (
                s.scenario == "missing-work" and s.response == (("receipt", "B"), ("unknown",))
            ),
            "hidden-work-indistinguishable": lambda s: (
                s.scenario == "missing-work" and not s.see_b and s.response == (("unknown",), ("unknown",))
            ),
            "hidden-answer-indistinguishable": lambda s: (
                s.scenario == "missing-answer" and not s.see_answer
                and s.response == (("unknown",), ("unknown",))
            ),
            "operation-scope-denied": lambda s: s.response == (("denied",), ("denied",)),
        },
        {
            "disclose-hidden-pair": "W-hidden-work-noninterference",
            "disclose-actual-followup-target": "W-hidden-work-noninterference",
            "disclose-hidden-answer": "W-hidden-answer-noninterference",
            "check-only-request-visibility": "W-visible-mismatch-only",
            "check-only-order-visibility": "W-visible-mismatch-only",
            "lookup-before-scope-check": "W-scope-before-lookup",
        },
        (
            Progress("visible-work-after-withdrawal",
                     lambda s: s.scenario == "missing-work" and not s.see_b,
                     lambda s: s.response == (("receipt", "B"), ("unknown",))),
        ),
    )


def _visibility_steps(state, fault):
    if not state.scenario:
        for scenario in ("missing-work", "missing-answer"):
            yield f"initialize paired worlds for {scenario}", replace(state, scenario=scenario)
        return
    for grant in ("see_a", "see_b", "see_answer", "scope"):
        yield f"toggle {grant}", replace(state, response=None, **{grant: not getattr(state, grant)})
    for operation in ("status", "result", "followup", "answer"):
        for request in ("A", "B"):
            for order in ("A", "B", "-") if operation == "status" else ("A", "B"):
                probe = (operation, request, order)
                yield " ".join(probe), replace(
                    state, response=tuple(
                        _observe(state, probe, full, fault) for full in (True, False)
                    )
                )


def _observe(state, probe, full, fault):
    operation, request, order = probe
    if not state.scope and fault != "lookup-before-scope-check":
        return ("denied",)
    present_b = full or state.scenario != "missing-work"
    present = {"A": True, "B": present_b}
    visible = {"A": state.see_a, "B": state.see_b and present_b}
    if order != "-" and request != order:
        if operation == "answer":
            return ("unknown",)
        left = visible[request] or fault in ("disclose-hidden-pair", "check-only-order-visibility")
        right = visible[order] or fault in ("disclose-hidden-pair", "check-only-request-visibility")
        return ("conflict",) if left and right and present[request] and present[order] else ("unknown",)
    if not visible[request]:
        if fault == "disclose-hidden-pair" and present[request]:
            return ("unknown", request)
        return ("unknown",)
    if operation in ("status", "result"):
        return ("receipt", request) if operation == "status" else ("result", request)
    # The one follow-up ID is bound to B in both ledgers that contain B.
    if not present_b:
        return ("unknown",)
    if not visible["B"] and fault != "disclose-actual-followup-target":
        return ("unknown",)
    if request != "B":
        return ("unknown",) if operation == "answer" else ("conflict",)
    answer_exists = full or state.scenario != "missing-answer"
    if not answer_exists or (not state.see_answer and fault != "disclose-hidden-answer"):
        return ("unknown",)
    return ("answered", "B", "answer") if operation == "followup" else ("content", "answer")


def _visibility_violations(before, event, after):
    if after.response is None:
        return
    first, second = after.response
    operation, request, order = event.split()
    work_difference_hidden = before.scenario == "missing-work" and not before.see_b
    answer_difference_hidden = before.scenario == "missing-answer" and (
        not before.see_answer or not before.see_b
    )
    if first != second and work_difference_hidden:
        yield "W-hidden-work-noninterference"
    if first != second and answer_difference_hidden:
        yield "W-hidden-answer-noninterference"
    if not before.scope and after.response != (("denied",), ("denied",)):
        yield "W-scope-before-lookup"
    if request != order and order != "-" and first == ("conflict",) and not (
        before.see_a and before.see_b
    ):
        yield "W-visible-mismatch-only"
    if not before.see_b and first == ("conflict",) and operation in ("followup", "answer"):
        yield "W-visible-mismatch-only"


@dataclass(frozen=True)
class _Slot:
    scope: str
    kind: str
    stage: str


@dataclass(frozen=True)
class _Namespace:
    slots: tuple[_Slot | None, ...] = (None, None, None)
    show_a: bool = True
    show_b: bool = True
    reply: str = ""
    absent_reply: str = ""
    absent_written: bool = False
    absence_verified: bool = True
    cancel_probe: str = ""
    untyped_late_chat: bool = False
    work_submit_allowed: bool = True
    lost_work_manifest: bool = False
    returned_cancel_id: str = ""
    wide_prepare_seen: bool = False
    late_admission_refused: bool = False


_WORK_KINDS = ("work", "delegate")
_ADMISSION_KINDS = ("reply", "work", "delegate", "followup")


def _namespace():
    return Model(
        "work-request-namespace", "work",
        "One authenticated pair and request ID, two forward scopes and one reverse scope, "
        "four admission kinds, and independent visibility of the forward scopes.",
        _Namespace(), _namespace_steps, _namespace_violations,
        {
            "visible-scope-conflict": lambda s: s.reply == "conflict:scope",
            "hidden-scope-unknown": lambda s: (
                s.slots[0] == _Slot("a", "delegate", "admitted")
                and not s.show_a and s.reply == "unknown"
            ),
            "cross-kind-refused": lambda s: s.reply == "conflict:kind",
            "same-id-coexists-across-direction": lambda s: (
                s.slots[0] == _Slot("a", "delegate", "admitted")
                and s.slots[1] == _Slot("a", "delegate", "admitted")
            ),
            "early-stop-binds-late-work": lambda s: (
                s.slots[0] == _Slot("a", "delegate", "stopped") and s.reply == "stopped"
            ),
            "early-stop-protects-shared-key": lambda s: (
                s.slots[0] == _Slot("a", "", "stopped") and s.reply == "conflict:scope"
            ),
            "narrow-hidden-and-absent-match": lambda s: _same_unknown_cancel(s, "cancel"),
            "wide-hidden-and-absent-match": lambda s: _same_unknown_cancel(s, "cancel-wide"),
            "narrow-authoritatively-absent-stop": lambda s: (
                s.cancel_probe == "cancel" and s.absence_verified
                and s.absent_written and s.reply == s.absent_reply == "stopped"
            ),
            "wide-authoritatively-absent-stop": lambda s: (
                s.cancel_probe == "cancel-wide" and s.absence_verified
                and s.absent_written and s.reply == s.absent_reply == "stopped"
            ),
            "visible-but-unverified-absence-is-unknown": lambda s: (
                s.cancel_probe in {"cancel", "cancel-wide"} and s.show_a and s.show_b
                and not s.absence_verified and s.slots[0] is None and s.reply == "unknown"
            ),
            "late-unprepared-chat-unknown": lambda s: (
                s.slots[0] == _Slot("*", "", "stopped") and s.untyped_late_chat and s.reply == "unknown"
            ),
            "authorized-stop-status": lambda s: s.reply == "stopped" and s.cancel_probe == "status",
            "retained-work-manifest-recovers-stop": lambda s: (
                s.slots[0] == _Slot("a", "work", "stopped") and s.cancel_probe == "work-chat"
                and not s.lost_work_manifest and s.reply == "stopped"
            ),
            "lost-work-manifest-hides-stop": lambda s: (
                s.slots[0] == _Slot("a", "work", "stopped") and s.lost_work_manifest
                and s.untyped_late_chat and s.reply == "unknown"
            ),
            "ambiguous-absent-unknown": lambda s: (
                s.slots[0] is None and s.reply == s.absent_reply == "unknown"
            ),
            "ambiguous-hidden-matches-absent": lambda s: (
                s.slots[0] is not None and s.slots[0].scope == "a" and not s.show_a
                and s.reply == s.absent_reply == "unknown"
            ),
            "no-cancel-capability-denied": lambda s: s.reply == s.absent_reply == "denied",
            "wide-tombstone-preparation-returns-original-stop": lambda s: (
                s.slots[0] == _Slot("*", "", "stopped") and s.reply == "prepare-stopped"
                and s.returned_cancel_id == "c1"
            ),
            "wide-tombstone-refuses-incompatible-admission": lambda s: (
                s.late_admission_refused and s.slots[0] == _Slot("*", "", "stopped")
            ),
            "wide-early-stop-keeps-reverse-available": lambda s: (
                s.slots[0] == _Slot("*", "", "stopped")
                and s.slots[1] == _Slot("a", "delegate", "admitted")
            ),
        },
        {
            "namespace-by-operation-kind": "W-unified-request-key",
            "namespace-by-channel": "W-namespace-isolation",
            "namespace-by-scope": "W-shared-scope-key",
            "allow-ambiguous-early-stop": "W-early-cancel-authority",
            "deny-ambiguous-absence": "W-early-cancel-authority",
            "write-stop-without-absence-proof": "W-early-cancel-nondisclosure",
            "ignore-hidden-absence-risk": "W-early-cancel-nondisclosure",
            "recover-stop-from-untyped-chat": "W-early-cancel-trusted-kind",
            "check-stopped-binding-before-work-proof": "W-early-cancel-trusted-kind",
            "ignore-work-submit-permission": "W-work-operation-authority",
            "stage-tombstoned-preparation": "W-no-late-manifest",
            "admit-incompatible-after-stop": "W-tombstone-scope",
            "ignore-tombstone-bound-scope": "W-early-cancel-scope",
            "disclose-hidden-scope-binding": "W-hidden-scope-binding",
        },
        (
            Progress("independent-reverse-direction",
                     lambda s: s.slots[0] is not None and s.slots[0].stage == "stopped"
                     and s.slots[1] is None,
                     lambda s: s.slots[0] is not None and s.slots[0].stage == "stopped"
                     and s.slots[1] == _Slot("a", "delegate", "admitted")),
        ),
    )


def _same_unknown_cancel(state, action):
    slot = state.slots[0]
    return (state.cancel_probe == action and slot is not None and slot.scope in {"a", "b"}
            and not {"a": state.show_a, "b": state.show_b}[slot.scope]
            and state.reply == state.absent_reply == "unknown" and not state.absent_written)


def _namespace_steps(state, fault):
    yield "toggle work submission permission", replace(
        state, work_submit_allowed=not state.work_submit_allowed, reply="", cancel_probe="",
        returned_cancel_id="", untyped_late_chat=False,
    )
    if state.slots[0] is not None and state.slots[0].kind == "work" and state.slots[0].stage == "stopped":
        if not state.lost_work_manifest:
            yield "lose exact work intent proof", replace(
                state, lost_work_manifest=True, reply="", cancel_probe="",
                returned_cancel_id="", untyped_late_chat=False,
            )
    yield "toggle authoritative proof of absence", replace(
        state, absence_verified=not state.absence_verified, reply="", absent_reply="",
        absent_written=False, cancel_probe="",
    )
    yield "hide or restore scope a", replace(state, show_a=not state.show_a, reply="", absent_reply="", returned_cancel_id="", absent_written=False, cancel_probe="", untyped_late_chat=False)
    yield "hide or restore scope b", replace(state, show_b=not state.show_b, reply="", absent_reply="", returned_cancel_id="", absent_written=False, cancel_probe="", untyped_late_chat=False)
    for direction, scope in (("forward", "a"), ("forward", "b"), ("reverse", "a")):
        actions = [("reserve", kind) for kind in _ADMISSION_KINDS if kind != "delegate"]
        actions += [("admit", kind) for kind in _ADMISSION_KINDS]
        actions += [("cancel", "-"), ("status", "-")]
        if direction == "reverse":
            actions = [("admit", "delegate"), ("status", "-"), ("cancel", "-")]
        if direction == "forward" and scope == "a":
            actions += [("cancel-wide", "-"), ("cancel-ambiguous", "-"), ("cancel-no-capability", "-")]
        for action, kind in actions:
            index = _slot_index(state, direction, scope, action, kind, fault)
            slot = state.slots[index]
            updated, reply = _namespace_decision(state, slot, direction, scope, action, kind, fault)
            slots = (*state.slots[:index], updated, *state.slots[index + 1:])
            absent_reply = ""
            absent_written = False
            if action.startswith("cancel"):
                absent, absent_reply = _namespace_decision(state, None, direction, scope, action, kind, fault)
                absent_written = absent is not None
            cancel_id = "c1" if reply in ("stopped", "prepare-stopped") else ""
            wide_prepare = slot == _Slot("*", "", "stopped") and reply == "prepare-stopped"
            late_refusal = (state.wide_prepare_seen and slot == _Slot("*", "", "stopped")
                            and action == "admit" and reply == "conflict:kind")
            probe = action if direction == "forward" and (action.startswith("cancel") or action == "status") else ""
            if direction == "forward" and action == "admit" and kind == "work":
                probe = "work-chat"
            yield f"{direction} {scope} {action} {kind}", replace(
                state, slots=slots, reply="unknown" if reply == "unconfirmed-kind" else reply,
                absent_reply=absent_reply, absent_written=absent_written,
                cancel_probe=probe,
                returned_cancel_id=cancel_id, untyped_late_chat=reply == "unconfirmed-kind",
                wide_prepare_seen=state.wide_prepare_seen or wide_prepare,
                late_admission_refused=late_refusal
            )


def _slot_index(state, direction, scope, action, kind, fault):
    if direction == "reverse":
        return 0 if fault == "namespace-by-channel" else 1
    shared = state.slots[0]
    if (fault == "namespace-by-scope" and scope == "b" and action == "admit"
            and kind == "delegate" and shared is not None and shared.scope == "a"):
        return 2
    return 0


def _trusted_stopped_work(state, slot, scope):
    # Work slots are pinned only by successful preparation. A blocked
    # preparation and a delegate binding carry no trusted chat intent.
    return slot.kind == "work" and slot.scope == scope and not state.lost_work_manifest


def _stopped_chat_gate(allowed, stopped, trusted):
    """Check operation authority and exact intent before accessing stop metadata."""
    if not allowed:
        return "denied"
    if stopped and not trusted:
        return "unconfirmed-kind"
    return None


def _namespace_decision(state, slot, direction, scope, action, kind, fault):
    if action == "admit" and kind == "work":
        allowed = state.work_submit_allowed or fault == "ignore-work-submit-permission"
        stopped = slot is not None and slot.stage == "stopped"
        trusted = stopped and _trusted_stopped_work(state, slot, scope)
        gate = _stopped_chat_gate(allowed, stopped, trusted)
        if gate == "denied":
            return slot, gate
        if gate is not None and fault != "check-stopped-binding-before-work-proof":
            return slot, "stopped" if fault == "recover-stop-from-untyped-chat" else gate
    if action == "cancel-no-capability":
        return slot, "denied"
    if slot is None and action == "cancel-ambiguous" and fault != "allow-ambiguous-early-stop":
        return None, "denied" if fault == "deny-ambiguous-absence" else "unknown"
    if not slot:
        if action in ("cancel", "cancel-wide"):
            proof = state.absence_verified or fault == "write-stop-without-absence-proof"
            safe = direction == "reverse" or state.show_a and state.show_b or fault == "ignore-hidden-absence-risk"
            if not (proof and safe):
                return None, "unknown"
        return _empty_slot_decision(scope, action, kind)
    visible = direction == "reverse" or {"a": state.show_a, "b": state.show_b, "*": True}[slot.scope]
    if not visible and fault != "disclose-hidden-scope-binding":
        return slot, "unknown"
    if action == "cancel-ambiguous":
        scope = slot.scope
    if slot.scope not in (scope, "*") and action != "cancel-wide":
        if not (slot.stage == "stopped" and fault == "ignore-tombstone-bound-scope"):
            return slot, "conflict:scope"
    if action == "status":
        return slot, {"stopped": "stopped", "admitted": "receipt", "reserved": "unknown"}[slot.stage]
    if action.startswith("cancel"):
        if slot.kind and slot.kind not in _WORK_KINDS:
            return slot, "conflict:kind"
        if slot.stage == "admitted":
            return slot, "pending"
        return replace(slot, stage="stopped"), "stopped"
    if slot.stage == "stopped":
        if kind not in _WORK_KINDS or (slot.kind and slot.kind != kind):
            if action == "admit" and fault == "admit-incompatible-after-stop":
                return _Slot(scope, kind, "admitted"), "accepted"
            return slot, "conflict:kind"
        if action == "reserve":
            if fault == "stage-tombstoned-preparation":
                return _Slot(scope, kind, "reserved"), "reserved"
            return slot, "prepare-stopped"
        if kind == "delegate":
            return _Slot(scope, kind, "stopped"), "stopped"
        return slot, "stopped"
    if slot.kind != kind:
        if fault == "namespace-by-operation-kind" and action == "admit":
            return _Slot(scope, kind, "admitted"), "accepted"
        return slot, "conflict:kind"
    if action == "reserve" or slot.stage == "admitted":
        return slot, "reserved" if slot.stage == "reserved" else "receipt"
    return replace(slot, stage="admitted"), "accepted"


def _empty_slot_decision(scope, action, kind):
    if action.startswith("cancel"):
        return _Slot("*" if action == "cancel-wide" else scope, "", "stopped"), "stopped"
    if action == "reserve":
        return _Slot(scope, kind, "reserved"), "reserved"
    if action == "admit" and kind == "delegate":
        return _Slot(scope, kind, "admitted"), "accepted"
    return None, "unknown"


def _namespace_violations(before, event, after):
    if event.startswith(("hide ", "toggle ", "lose exact")):
        return
    direction, scope, action, kind = event.split()
    index = 0 if direction == "forward" else 1
    current = before.slots[index]
    if direction == "forward" and after.slots[2] is not None:
        yield "W-shared-scope-key"
    if before.slots[1 - index] != after.slots[1 - index]:
        yield "W-namespace-isolation"
    if action == "cancel-no-capability":
        if after.reply != "denied" or after.absent_reply != "denied" or after.slots != before.slots:
            yield "W-early-cancel-authority"
        return
    if action == "admit" and kind == "work":
        unchanged = after.slots == before.slots and not after.returned_cancel_id
        if not before.work_submit_allowed:
            if after.reply != "denied" or not unchanged:
                yield "W-work-operation-authority"
            return
        if current is not None and current.stage == "stopped" and not (
            current.kind == "work" and current.scope == scope and not before.lost_work_manifest
        ):
            if after.reply != "unknown" or not unchanged:
                yield "W-early-cancel-trusted-kind"
            return
    hidden = current is not None and not {"a": before.show_a, "b": before.show_b, "*": True}[current.scope]
    if action == "cancel-ambiguous" and (not current or hidden):
        if after.reply != "unknown" or after.absent_reply != "unknown" or after.slots != before.slots:
            yield "W-early-cancel-authority"
        return
    if action in ("cancel", "cancel-wide") and direction == "forward":
        safe_absence = before.absence_verified and before.show_a and before.show_b
        if (not safe_absence and (after.absent_reply != "unknown" or after.absent_written)
            or (hidden or (not current and not safe_absence))
            and (after.reply != "unknown" or after.slots != before.slots)):
            yield "W-early-cancel-nondisclosure"
    if not current:
        return
    visible = direction == "reverse" or {"a": before.show_a, "b": before.show_b, "*": True}[current.scope]
    if not visible and (after.reply != "unknown" or after.slots != before.slots):
        yield "W-hidden-scope-binding"
    if not visible:
        return
    wrong_scope = current.scope not in (scope, "*") and action not in ("cancel-wide", "cancel-ambiguous")
    if wrong_scope:
        if after.reply != "conflict:scope" or after.slots != before.slots:
            yield "W-early-cancel-scope" if current.stage == "stopped" else "W-shared-scope-key"
    elif action in ("admit", "reserve") and current.kind and current.kind != kind and (
        after.reply != "conflict:kind" or after.slots != before.slots
    ):
        yield "W-unified-request-key"
    if current.stage == "stopped" and action == "reserve" and (
        after.slots != before.slots or (after.reply == "prepare-stopped" and after.returned_cancel_id != "c1")
    ):
        yield "W-no-late-manifest"
    if current.stage == "stopped" and after.slots[index].stage != "stopped":
        yield "W-tombstone-scope"
    if action == "status" and after.slots != before.slots:
        yield "W-read-only-status"


@dataclass(frozen=True)
class _QueuedQuestion:
    operation: str
    target: str
    presenter: int
    replies: tuple[tuple[str, ...], tuple[str, ...]]


@dataclass(frozen=True)
class _Inflight:
    binding_visible: bool = True
    answer_visible: bool = True
    presenter: int = 1
    lookup_only: bool = False
    restored: bool = False
    discarded_private: bool = False
    queued: _QueuedQuestion | None = None
    replies: tuple[tuple[str, ...], tuple[str, ...]] | None = None
    question_runs: int = 1
    root_runs: int = 2


_QUESTION_RECEIPT = ("work.followup.receipt", "f1", "rB", "wB", "2", "answered", "answer-v1")
_ANSWER_CONTENT = ("work.content", "f1", "rB", "wB", "answer", "answer-v1", "Meeting changed.")
_NO_VISIBLE_QUESTION = ("error", "unknown")
_SUPPRESSED = (("discarded",), ("discarded",))


def _inflight_visibility():
    return Model(
        "work-followup-inflight-visibility", "work",
        "Two synchronized worlds, one with a completed follow-up f1 on B and one without f1. "
        "A remains readable, B's binding and answer can be withdrawn separately, one response "
        "can be in flight, and one presenter switch is possible.",
        _Inflight(), _inflight_steps, _inflight_violations,
        {
            "hidden-original-matches-absent": lambda s: not s.binding_visible
            and s.replies == (_NO_VISIBLE_QUESTION, _NO_VISIBLE_QUESTION),
            "hidden-answer-matches-absent": lambda s: s.binding_visible and not s.answer_visible
            and s.replies == (_NO_VISIBLE_QUESTION, _NO_VISIBLE_QUESTION),
            "visible-bindings-allow-mismatch": lambda s: s.replies == (
                ("error", "conflict"), _NO_VISIBLE_QUESTION
            ),
            "switch-drops-inflight-response": lambda s: s.presenter == 2 and s.discarded_private and s.replies == _SUPPRESSED,
            "lookup-only-recovers-original-answer": lambda s: s.lookup_only and s.restored
            and s.replies == (_ANSWER_CONTENT, _NO_VISIBLE_QUESTION),
        },
        {
            "conflict-with-hidden-original": "W-inflight-binding-privacy",
            "read-hidden-answer": "W-inflight-answer-privacy",
            "reuse-queued-question-authority": "W-inflight-delivery-visibility",
            "deliver-on-replaced-presenter": "W-inflight-presenter",
            "execute-during-question-recovery": "W-inflight-lookup-read-only",
        },
        (
            Progress("recover-f1-with-lookup-only-authority",
                     lambda s: s.lookup_only and s.binding_visible and s.answer_visible,
                     lambda s: s.replies == (_ANSWER_CONTENT, _NO_VISIBLE_QUESTION)),
        ),
    )


def _inflight_steps(state, fault):
    yield "toggle B binding visibility", replace(
        state, binding_visible=not state.binding_visible, restored=state.restored or not state.binding_visible,
        replies=None
    )
    yield "toggle B answer visibility", replace(
        state, answer_visible=not state.answer_visible, restored=state.restored or not state.answer_visible,
        replies=None
    )
    if state.presenter == 1:
        yield "switch presenter", replace(state, presenter=2, replies=None)
    if not state.lookup_only:
        yield "retain lookup-only authority", replace(state, lookup_only=True, replies=None)
    if state.queued is None:
        for operation, target in (("status", "A"), ("status", "B"), ("read", "B")):
            bodies = _followup_projections(state, operation, target, fault)
            queued = _QueuedQuestion(operation, target, state.presenter, bodies)
            yield f"queue {operation} f1 on {target}", replace(state, queued=queued, replies=None)
        return
    queued = state.queued
    if state.presenter != queued.presenter:
        bodies = queued.replies if fault == "deliver-on-replaced-presenter" else _SUPPRESSED
    elif fault == "reuse-queued-question-authority":
        bodies = queued.replies
    else:
        bodies = _followup_projections(state, queued.operation, queued.target, fault)
    runs = state.question_runs
    if fault == "execute-during-question-recovery" and state.lookup_only and bodies[0] == _ANSWER_CONTENT:
        runs = 2
    discarded_private = bodies == _SUPPRESSED and queued.replies[0] in (_QUESTION_RECEIPT, _ANSWER_CONTENT)
    yield "deliver authorized follow-up response", replace(
        state, queued=None, replies=bodies, question_runs=runs, discarded_private=discarded_private
    )


def _followup_projections(state, operation, target, fault):
    present = _NO_VISIBLE_QUESTION
    if not state.binding_visible and fault == "conflict-with-hidden-original" and target == "A":
        present = ("error", "conflict")
    if state.binding_visible:
        if target == "A":
            present = ("error", "conflict")
        elif state.answer_visible or fault == "read-hidden-answer":
            present = _QUESTION_RECEIPT if operation == "status" else _ANSWER_CONTENT
    return present, _NO_VISIBLE_QUESTION


def _inflight_violations(before, event, after):
    if (before.question_runs, before.root_runs) != (after.question_runs, after.root_runs):
        yield "W-inflight-lookup-read-only"
    if event != "deliver authorized follow-up response":
        return
    queued = before.queued
    first, absent = after.replies
    if queued.presenter != before.presenter:
        if after.replies != _SUPPRESSED:
            yield "W-inflight-presenter"
        return
    if not before.binding_visible and first != absent:
        yield "W-inflight-binding-privacy"
    if queued.target == "B" and not before.answer_visible and first != absent:
        yield "W-inflight-answer-privacy"
    if first in (_QUESTION_RECEIPT, _ANSWER_CONTENT) and (
        not before.answer_visible or not before.binding_visible
    ):
        yield "W-inflight-delivery-visibility"
