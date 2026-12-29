"""Finite admission, transfer, reply, and projection models for the input chapter."""

from dataclasses import dataclass, replace

from .contract import Model, Progress


def models() -> list[Model]:
    """Return the input chapter's independently explored transition systems."""
    return [_transfer_model(), _admission_model(), _reply_model(), _change_model(),
            _knowledge_model()]


@dataclass(frozen=True)
class _Part:
    phase: str = "unopened"
    chunks: tuple[str, ...] = ()

    @property
    def payload(self) -> bytes:
        return bytes.fromhex("".join(self.chunks))


@dataclass(frozen=True)
class _Transfer:
    parts: tuple[_Part, ...] = (_Part(), _Part(), _Part())
    prepared: bool = False
    authorized: bool = True
    online: bool = True
    checkpoint: int = -1
    reconnected: bool = False
    resumed: bool = False
    admitted: bool = False
    disclosures: int = 0


_PAYLOADS = (b"\xc3\xa9", b"a", b"b")


def _transfer_model() -> Model:
    return Model(
        "input-transfer", "input.md",
        "One request, two bytes of UTF-8 text, two independent one-byte attachments, "
        "one resumable link, and one irreversible grant revocation.",
        _Transfer(), _transfer_steps, _transfer_violations,
        {"admit-three-parts": lambda s: s.admitted,
         "resume-at-one-byte": lambda s: s.resumed and
                                          s.parts[0].phase == "committed",
         "cancel-staged-part": lambda s: any(p.phase == "cancelled" for p in s.parts),
         "reject-bad-integrity": lambda s: s.parts[0].phase == "invalid"},
        {"write_after_revoke": "transfer-current-authority",
         "wrong_request": "transfer-request-binding",
         "accept_gap": "transfer-contiguous",
         "wrong_offset_receipt": "transfer-authoritative-offset",
         "rewrite_repeat": "transfer-repeat",
         "rewrite_boundary": "transfer-repeat",
         "accept_incomplete": "transfer-commit-integrity",
         "accept_wrong_digest": "transfer-commit-integrity",
         "commit_after_revoke": "transfer-current-authority",
         "revive_cancelled": "transfer-terminal",
         "skip_attachment": "transfer-complete-input",
         "prepare_after_revoke": "transfer-current-authority"},
        (Progress("admit-uploadable-bundle", _uploadable, lambda s: s.admitted),),
    )


def _uploadable(s: _Transfer) -> bool:
    return s.authorized and s.prepared and all(
        p.phase in {"unopened", "receiving", "committed"}
        and _PAYLOADS[i].startswith(p.payload) for i, p in enumerate(s.parts)
    )


def _transfer_steps(s: _Transfer, fault: str):
    if s.authorized:
        yield "revoke", replace(s, authorized=False)
    if not s.online:
        interrupted_text = s.parts[0].phase == "receiving" and len(s.parts[0].payload) == 1
        yield "reauthenticate", replace(s, online=True, reconnected=s.reconnected or interrupted_text)
        return
    yield "disconnect", replace(s, online=False, checkpoint=-1)
    if not s.prepared and (s.authorized or fault == "prepare_after_revoke"):
        yield "prepare", replace(s, prepared=True, disclosures=s.disclosures + 1)
    if not s.prepared:
        return
    if s.authorized and s.parts[0].phase in {"receiving", "committed"}:
        offset = 0 if fault == "wrong_offset_receipt" else len(s.parts[0].payload)
        yield "status:text", replace(s, checkpoint=offset)
    for i, part in enumerate(s.parts):
        for action, updated in _part_steps(i, part, s.authorized, fault):
            wrote_bytes = action.startswith("append") and updated != part
            disclosures = min(5, s.disclosures + wrote_bytes)
            parts = s.parts[:i] + (updated,) + s.parts[i + 1:]
            resumes_text = i == 0 and action == "append:1" and s.checkpoint == 1
            yield f"{action}:{i}", replace(
                s, parts=parts, disclosures=disclosures,
                resumed=s.resumed or (s.reconnected and resumes_text),
            )
    if s.authorized and not s.admitted:
        required = s.parts[:2] if fault == "skip_attachment" else s.parts
        if all(p.phase == "committed" for p in required):
            yield "chat.send", replace(s, admitted=True)


def _part_steps(index: int, part: _Part, allowed: bool, fault: str):
    expected = _PAYLOADS[index]
    if part.phase == "unopened" and allowed:
        yield "open", replace(part, phase="receiving")
    if part.phase == "cancelled" and allowed and fault == "revive_cancelled":
        yield "open", replace(part, phase="receiving")
    if part.phase != "receiving":
        return
    prefix = len(part.payload)
    if allowed:
        yield "cancel", _Part(phase="cancelled")
    if allowed or fault == "commit_after_revoke":
        complete = prefix == len(expected)
        valid = part.payload == expected
        commit = replace(part, phase="committed")
        if complete and (valid or fault == "accept_wrong_digest"):
            yield "commit", commit
        elif complete:
            yield "commit:invalid", replace(part, phase="invalid")
        else:
            yield "commit:gap", commit if fault == "accept_incomplete" else part
    if prefix < len(expected) and (allowed or fault == "write_after_revoke"):
        chunk = expected[prefix:prefix + 1]
        yield f"append:{prefix}", replace(part, chunks=part.chunks + (chunk.hex(),))
        if allowed and index == 0 and prefix == 1:
            yield "append:alternate", replace(part, chunks=part.chunks + ("78",))
        if allowed:
            updated = replace(part, chunks=part.chunks + (chunk.hex(),))
            yield "wrong-request", updated if fault == "wrong_request" else part
            yield "future-offset", updated if fault == "accept_gap" else part
    if allowed and part.chunks:
        yield "repeat-identical", part
        rewritten = replace(part, chunks=("78",) + part.chunks[1:])
        yield "repeat-changed", rewritten if fault == "rewrite_repeat" else part
        if len(part.chunks) > 1:
            joined = replace(part, chunks=("".join(part.chunks),))
            yield "repeat-boundary", joined if fault == "rewrite_boundary" else part


def _transfer_violations(before: _Transfer, event: str, after: _Transfer):
    if not before.authorized and (before.parts != after.parts or
                                  after.disclosures > before.disclosures):
        yield "transfer-current-authority"
    if not before.admitted and after.admitted and (
        not before.authorized or any(p.phase != "committed" for p in before.parts)
    ):
        yield "transfer-complete-input"
    if event == "status:text" and after.checkpoint != len(before.parts[0].payload):
        yield "transfer-authoritative-offset"
    for index, (previous, current) in enumerate(zip(before.parts, after.parts)):
        if previous == current:
            continue
        if event.startswith("wrong-request:"):
            yield "transfer-request-binding"
        if event.startswith("future-offset:"):
            yield "transfer-contiguous"
        if event.startswith("repeat-"):
            yield "transfer-repeat"
        if previous.phase in {"cancelled", "committed", "invalid"}:
            yield "transfer-terminal"
        if current.phase == "committed" and previous.payload != _PAYLOADS[index]:
            yield "transfer-commit-integrity"


@dataclass(frozen=True)
class _Manifest:
    intent: str
    reply_visible: bool = True
    content: str = "initial"


_MANIFESTS = (_Manifest("reply"), _Manifest("reply", content="revised"), _Manifest("followup"),
              _Manifest("reply", False), _Manifest("work"))


@dataclass(frozen=True)
class _Admission:
    prepared: frozenset[int] = frozenset()
    first: int = -1
    prepare_reply: str = ""
    stopped: bool = False
    lost_prepare: bool = False
    bound: int = -1
    receipts: int = 0
    work_orders: int = 0
    followups: int = 0
    authorized: bool = True
    work_permission: bool = False
    recovered: bool = False


def _admission_model() -> Model:
    return Model(
        "input-admission", "input.md",
        "One authenticated request, five candidate manifests, two same-kind payload revisions, one hidden quote, "
        "an independent work permission, and a separate follow-up route.",
        _Admission(), _admission_steps, _admission_violations,
        {"recover-original": lambda s: s.recovered,
         "admit-work": lambda s: s.work_orders == 1,
         "admit-followup": lambda s: s.followups == 1,
         "admit-later-revision": lambda s: s.bound == 1 and s.first == 0,
         "refuse-cross-kind-preparation": lambda s: s.first == 0 and s.prepare_reply == "conflict",
         "early-stop-no-manifest": lambda s: s.stopped and not s.prepared and s.prepare_reply == "stopped",
         "unprepared-chat-cannot-recover-stop": lambda s: s.stopped and s.prepare_reply == "unknown",
         "authorized-status-recovers-early-stop": lambda s: s.stopped and s.recovered,
         "trusted-work-manifest-recovers-stop": lambda s: s.stopped and 4 in s.prepared and s.prepare_reply == "chat-stopped",
         "lost-exact-manifest-prevents-stop-disclosure": lambda s: s.lost_prepare and s.prepare_reply == "unknown"},
        {"stage_cross_kind": "input-pinned-kind",
         "stage_after_stop": "input-early-stop",
         "trust_unprepared_intent": "input-untrusted-stop-kind",
         "rebind": "input-immutable-admission",
         "duplicate_work": "input-single-admission",
         "admit_revoke": "input-admission-current-authority",
         "ignore_work_grant": "input-explicit-work-authority",
         "reply_as_work": "input-explicit-work-authority",
         "ignore_hidden_quote": "input-visible-context",
         "chat_followup": "input-followup-route",
         "followup_opens_work": "input-explicit-work-authority",
         "unprepared_admission": "input-prepared-binding",
         "lose_lookup": "progress:recover-accepted"},
        (Progress("recover-accepted",
                  lambda s: s.authorized and s.bound >= 0,
                  lambda s: s.recovered),),
    )


def _admission_steps(s: _Admission, fault: str):
    if s.authorized:
        yield "revoke", replace(s, authorized=False)
        if not s.work_permission:
            yield "grant/work.submit", replace(s, work_permission=True)
        if (s.bound >= 0 and fault != "lose_lookup") or s.stopped:
            yield "query/original", replace(s, recovered=True)
    if s.authorized and not s.stopped and s.bound == -1:
        if s.first == -1:
            yield "cancel-wide", replace(s, stopped=True, prepare_reply="stopped")
        elif _MANIFESTS[s.first].intent == "work":
            yield "stop-prepared-work", replace(s, stopped=True, prepare_reply="stopped")
    if s.stopped and s.prepared:
        yield "lose-trusted-exact-manifest", replace(s, prepared=frozenset(), lost_prepare=True, prepare_reply="")
    for index, manifest in enumerate(_MANIFESTS):
        if s.authorized:
            yield f"prepare/{index}", _prepare(s, index, manifest, fault)
        for route in ("chat", "followup"):
            yield from _submit(s, fault, index, manifest, route)


def _prepare(state: _Admission, index: int, manifest: _Manifest, fault: str):
    if state.stopped and fault != "stage_after_stop":
        return replace(state, prepare_reply="stopped" if manifest.intent == "work" else "conflict")
    if state.first >= 0 and _MANIFESTS[state.first].intent != manifest.intent:
        if fault != "stage_cross_kind":
            return replace(state, prepare_reply="conflict")
    first = index if state.first == -1 else state.first
    return replace(state, first=first, prepared=state.prepared | {index}, prepare_reply="prepared")


def _submit(s: _Admission, fault: str, index: int, manifest: _Manifest, route: str):
    event = f"{route}/{index}"
    if s.stopped and s.authorized and fault != "stage_after_stop":
        if route == "chat" and index not in s.prepared:
            response = "stopped" if fault == "trust_unprepared_intent" else "unknown"
        else:
            response = "stopped" if route == "chat" and manifest.intent == "work" else "conflict"
        observed = "chat-stopped" if response == "stopped" else response
        yield f"{response}/{event}", replace(s, prepare_reply=observed)
        return
    if index not in s.prepared and fault != "unprepared_admission":
        yield f"unknown/{event}", s
        return
    if not s.authorized and fault != "admit_revoke":
        yield f"denied/{event}", s
        return
    if not manifest.reply_visible and fault != "ignore_hidden_quote":
        yield f"unknown-quote/{event}", s
        return
    followup = manifest.intent == "followup"
    if (route == "followup") != followup and fault != "chat_followup":
        yield f"invalid/{event}", s
        return
    work = manifest.intent == "work"
    if work and not s.work_permission and fault != "ignore_work_grant":
        yield f"denied-work/{event}", s
        return
    if s.bound == index:
        if work and fault == "duplicate_work" and s.work_orders == 1:
            yield f"duplicate/{event}", replace(s, work_orders=2)
        else:
            yield f"duplicate/{event}", s
        return
    if s.bound >= 0 and (fault != "rebind" or s.receipts >= 2):
        yield f"conflict/{event}", s
        return
    new_work = work or (fault == "reply_as_work" and manifest.intent == "reply") or (
        fault == "followup_opens_work" and followup)
    yield event, replace(s, bound=index, receipts=s.receipts + 1,
                         work_orders=s.work_orders + int(new_work),
                         followups=s.followups + int(followup))


def _admission_violations(before: _Admission, event: str, after: _Admission):
    if before.first >= 0 and any(
        _MANIFESTS[index].intent != _MANIFESTS[before.first].intent for index in after.prepared
    ):
        yield "input-pinned-kind"
    if before.stopped and before.authorized and "/chat/" in event:
        index = int(event.rsplit("/", 1)[1])
        if index not in before.prepared and after.prepare_reply != "unknown":
            yield "input-untrusted-stop-kind"
    if before.stopped and ((event != "lose-trusted-exact-manifest" and after.prepared != before.prepared) or after.bound != before.bound):
        yield "input-early-stop"
    if before.bound >= 0 and before.bound != after.bound:
        yield "input-immutable-admission"
    if after.receipts > 1 or after.work_orders > 1 or after.followups > 1:
        yield "input-single-admission"
    if after.receipts == before.receipts:
        return
    manifest = _MANIFESTS[after.bound]
    if not before.authorized:
        yield "input-admission-current-authority"
    if after.bound not in before.prepared:
        yield "input-prepared-binding"
    if not manifest.reply_visible:
        yield "input-visible-context"
    if after.work_orders > before.work_orders and (
        manifest.intent != "work" or not before.work_permission
    ):
        yield "input-explicit-work-authority"
    if manifest.intent == "followup" and not event.startswith("followup/"):
        yield "input-followup-route"


@dataclass(frozen=True)
class _Reply:
    phase: str = "absent"
    generated: int = 0
    display: str = ""
    last_applied: int = 0
    final_applied: str = ""
    work: str = "running"
    stop_receipt: str = ""


_DELTAS = ("a", "b")
_FINAL = {"completed": "verified answer", "failed": "partial answer", "stopped": "stopped text"}


def _reply_model() -> Model:
    return Model(
        "input-reply", "input.md",
        "One reply, two distinct deltas, one authoritative final, one stop ID, "
        "and a separately running durable work order.",
        _Reply(), _reply_steps, _reply_violations,
        {"recover-final-over-partial": lambda s: s.final_applied == "completed" and
                                                s.last_applied == 1,
         "stop-with-work-still-running": lambda s: s.stop_receipt == "stopped" and
                                                  s.work == "running",
         "independent-work-cancel": lambda s: s.work == "cancelled" and s.phase == "generating"},
        {"query_starts_reply": "reply-query-read-only",
         "duplicate_delta": "reply-contiguous-display",
         "out_of_order": "reply-contiguous-display",
         "apply_late_delta": "reply-final-authoritative",
         "append_final": "reply-final-authoritative",
         "stop_without_final": "reply-stop-durable-final",
         "stop_cancels_work": "reply-independent-work",
         "rewrite_final": "reply-terminal"},
        (Progress("recover-final", lambda s: s.phase in _FINAL,
                  lambda s: bool(s.final_applied)),
         Progress("stop-generating", lambda s: s.phase == "generating",
                  lambda s: s.phase == "stopped")),
    )


def _reply_steps(s: _Reply, fault: str):
    status = replace(s, phase="generating") if s.phase == "absent" and (
        fault == "query_starts_reply") else s
    yield "status", _apply_final(status, fault)
    if s.phase == "absent":
        yield "admit", replace(s, phase="generating")
    if s.phase == "generating":
        if s.generated < 2:
            yield "generate-delta", replace(s, generated=s.generated + 1)
        yield "complete", replace(s, phase="completed")
        yield "fail", replace(s, phase="failed")
        if not s.stop_receipt:
            yield "stop", replace(s, stop_receipt="stopped",
                                  phase=s.phase if fault == "stop_without_final" else "stopped",
                                  work="cancelled" if fault == "stop_cancels_work" else s.work)
    if s.phase in _FINAL:
        yield "receive-final", _apply_final(s, fault)
        if not s.stop_receipt:
            yield "stop", replace(s, stop_receipt="alreadyFinal",
                                  phase="stopped" if fault == "rewrite_final" else s.phase)
    if s.stop_receipt:
        yield "retry-stop", s
    if s.work == "running":
        yield "work.cancel", replace(s, work="cancelled")
    for index in range(1, s.generated + 1):
        yield f"receive-delta/{index}", _apply_delta(s, index, fault)


def _apply_final(s: _Reply, fault: str) -> _Reply:
    if s.phase not in _FINAL or s.final_applied:
        return s
    final = _FINAL[s.phase]
    display = s.display + final if fault == "append_final" else final
    return replace(s, final_applied=s.phase, display=display)


def _apply_delta(s: _Reply, index: int, fault: str) -> _Reply:
    if s.final_applied:
        if fault == "apply_late_delta" and s.display == _FINAL[s.final_applied]:
            return replace(s, display=s.display + _DELTAS[index - 1])
        return s
    if index == s.last_applied + 1 or (fault == "out_of_order" and index > s.last_applied):
        return replace(s, last_applied=index, display=s.display + _DELTAS[index - 1])
    if fault == "duplicate_delta" and index == s.last_applied and len(s.display) == index:
        return replace(s, display=s.display + _DELTAS[index - 1])
    return s


def _reply_violations(before: _Reply, event: str, after: _Reply):
    if event == "status" and (before.phase, before.generated) != (after.phase, after.generated):
        yield "reply-query-read-only"
    if after.final_applied:
        if after.display != _FINAL[after.final_applied]:
            yield "reply-final-authoritative"
    elif after.display != "".join(_DELTAS[:after.last_applied]):
        yield "reply-contiguous-display"
    if after.stop_receipt == "stopped" and after.phase != "stopped":
        yield "reply-stop-durable-final"
    if before.work != after.work and event != "work.cancel":
        yield "reply-independent-work"
    if before.phase in _FINAL and before.phase != after.phase:
        yield "reply-terminal"


@dataclass(frozen=True)
class _Change:
    published: int = 0
    cursor: int = 0
    applied: tuple[int, ...] = ()
    grant: bool = True
    subscribed: bool = False
    gap: bool = False
    snapshot: str = "none"
    disclosed: frozenset[int] = frozenset()


def _change_model() -> Model:
    return Model(
        "input-change", "input.md",
        "Two published event identities, a one-event HTTPS page, duplicated delivery "
        "through two bindings, one expired window, and one atomic snapshot.",
        _Change(), _change_steps, _change_violations,
        {"snapshot-then-live": lambda s: s.snapshot == "installed" and 2 in s.applied,
         "process-both-events": lambda s: s.applied == (1, 2)},
        {"reapply_replay": "change-once",
         "skip_cursor": "change-contiguous",
         "snapshot_without_read": "change-snapshot-validated",
         "snapshot_as_event": "change-snapshot-no-effects",
         "deliver_revoked": "change-current-authority",
         "foreign_source": "change-projection-binding",
         "no_snapshot": "progress:gap-recovery"},
        (Progress("gap-recovery", lambda s: s.grant and s.gap,
                  lambda s: s.snapshot == "installed"),
         Progress("follow-snapshot", lambda s: s.grant and s.snapshot == "installed",
                  lambda s: s.snapshot == "installed" and 2 in s.applied)),
    )


def _change_steps(s: _Change, fault: str):
    if s.published < 2:
        yield "publish", replace(s, published=s.published + 1)
    if s.grant:
        yield "revoke", replace(s, grant=False, subscribed=False)
    if s.subscribed:
        yield "detach", replace(s, subscribed=False)
    if s.grant and not s.gap and not s.subscribed:
        yield "subscribe", replace(s, subscribed=True)
    if s.grant and s.cursor == 0 and s.published == 1 and s.snapshot == "none":
        yield "history-gap", replace(s, gap=True, subscribed=False)
    if s.grant and s.gap and s.snapshot == "none" and fault != "no_snapshot":
        yield "snapshot", replace(s, snapshot="offered")
    if s.grant and s.snapshot == "offered":
        yield "read-snapshot", replace(s, snapshot="read")
    can_install = s.snapshot == "read" or (
        fault == "snapshot_without_read" and s.snapshot == "offered")
    if s.grant and can_install:
        applied = s.applied + (1,) if fault == "snapshot_as_event" else s.applied
        yield "install", replace(s, snapshot="installed", gap=False, cursor=1, applied=applied)
    if s.gap:
        return
    for cursor in range(1, s.published + 1):
        for route in ("page", "live", "foreign"):
            if route == "live" and not s.subscribed:
                continue
            yield f"{route}/{cursor}", _deliver(s, cursor, route, fault)


def _deliver(s: _Change, cursor: int, route: str, fault: str) -> _Change:
    if not s.grant and fault != "deliver_revoked":
        return s
    if route == "foreign" and fault != "foreign_source":
        return s
    if cursor <= s.cursor:
        if fault == "reapply_replay" and cursor in s.applied and s.applied.count(cursor) == 1:
            return replace(s, applied=s.applied + (cursor,))
        return s
    if cursor != s.cursor + 1 and fault != "skip_cursor":
        return s
    return replace(s, cursor=cursor, applied=s.applied + (cursor,),
                   disclosed=s.disclosed | {cursor})


def _change_violations(before: _Change, event: str, after: _Change):
    if len(set(after.applied)) != len(after.applied):
        yield "change-once"
    if event == "install":
        if before.snapshot != "read":
            yield "change-snapshot-validated"
        if before.applied != after.applied:
            yield "change-snapshot-no-effects"
    if "/" in event:
        if not before.grant and before.disclosed != after.disclosed:
            yield "change-current-authority"
        if event.startswith("foreign/") and before.applied != after.applied:
            yield "change-projection-binding"
        if before.cursor != after.cursor and after.cursor != before.cursor + 1:
            yield "change-contiguous"


@dataclass(frozen=True)
class _Knowledge:
    revision: int = 2
    corrected: bool = False
    allowed: bool = True
    capable: bool = True
    available: bool = True
    effect_grant: bool = False
    effect_called: bool = False
    installed_version: int = 2
    result: str = ""
    provenance: bool = False


def _knowledge_model() -> Model:
    return Model(
        "input-knowledge", "input.md",
        "One visible fact and two indistinguishable hidden/absent references, one stale "
        "and one fresh correction, one read adapter, and an independently delegated effect.",
        _Knowledge(), _knowledge_steps, _knowledge_violations,
        {"verified-empty": lambda s: s.result == "verified-empty",
         "correct-visible-version": lambda s: s.corrected and s.revision == 3,
         "authorized-delegation": lambda s: s.effect_called},
        {"empty_on_failure": "knowledge-read-disposition",
         "resolve_hidden": "knowledge-read-disposition",
         "omit_provenance": "knowledge-required-provenance",
         "read_executes": "knowledge-effect-isolation",
         "share_installs": "knowledge-static-connector",
         "stale_corrects": "knowledge-versioned-correction",
         "retry_corrects": "knowledge-versioned-correction",
         "correct_revoked": "knowledge-versioned-correction",
         "quote_corrects": "knowledge-versioned-correction"},
        (Progress("correct-current-version",
                  lambda s: s.allowed and s.revision == 2, lambda s: s.corrected),
         Progress("query-recovered-adapter",
                  lambda s: s.allowed and s.capable,
                  lambda s: s.result == "verified-empty" and s.provenance)),
    )


def _knowledge_steps(s: _Knowledge, fault: str):
    if s.allowed:
        yield "revoke", replace(s, allowed=False, effect_grant=False)
        if not s.effect_grant:
            yield "grant-delegated-effect", replace(s, effect_grant=True)
    if s.effect_grant and s.allowed and not s.effect_called:
        yield "work.delegate", replace(s, effect_called=True)
    if s.capable:
        yield "missing-read-capability", replace(s, capable=False)
    yield "provider-transition", replace(s, available=not s.available)
    for target in ("current", "stale-version", "hidden", "absent", "invalid-purpose"):
        yield f"read/{target}", _knowledge_read(s, target, fault)
    for action in ("correct/stale", "correct/current", "correct/retry"):
        yield action, _correction(s, action, fault)
    yield "quote", replace(s, revision=3) if fault == "quote_corrects" else s
    yield "share", replace(s, installed_version=3) if fault == "share_installs" else s


def _knowledge_read(s: _Knowledge, target: str, fault: str) -> _Knowledge:
    if not s.capable:
        result = "unsupported"
    elif not s.allowed or target == "invalid-purpose":
        result = "denied"
    elif target != "current" and not (target == "hidden" and fault == "resolve_hidden"):
        result = "unknown"
    elif not s.available and fault != "empty_on_failure":
        result = "busy"
    else:
        result = "verified-empty"
    return replace(s, result=result,
                   provenance=result == "verified-empty" and fault != "omit_provenance",
                   effect_called=s.effect_called or (result == "verified-empty"
                                                      and fault == "read_executes"))


def _correction(s: _Knowledge, action: str, fault: str) -> _Knowledge:
    if not s.allowed and fault != "correct_revoked":
        return replace(s, result="denied", provenance=False)
    if action == "correct/retry" and s.corrected:
        revision = 4 if fault == "retry_corrects" else s.revision
        return replace(s, revision=revision, result="corrected", provenance=False)
    if s.revision == 2 and (
        action == "correct/current" or (action == "correct/stale" and fault == "stale_corrects")
    ):
        return replace(s, revision=3, corrected=True, result="corrected", provenance=False)
    return replace(s, result="conflict", provenance=False)


def _knowledge_violations(before: _Knowledge, event: str, after: _Knowledge):
    if event.startswith("read/"):
        allowed_lookup = before.allowed and event != "read/invalid-purpose"
        if not before.capable:
            expected = "unsupported"
        elif not allowed_lookup:
            expected = "denied"
        elif event != "read/current":
            expected = "unknown"
        else:
            expected = "verified-empty" if before.available else "busy"
        if after.result != expected:
            yield "knowledge-read-disposition"
        if after.provenance != (expected == "verified-empty"):
            yield "knowledge-required-provenance"
    if before.effect_called != after.effect_called and (
        event != "work.delegate" or not before.allowed or not before.effect_grant
    ):
        yield "knowledge-effect-isolation"
    if before.installed_version != after.installed_version:
        yield "knowledge-static-connector"
    if before.revision != after.revision and (
        event != "correct/current" or not before.allowed or before.revision != 2
        or after.revision != 3 or not after.corrected
    ):
        yield "knowledge-versioned-correction"
