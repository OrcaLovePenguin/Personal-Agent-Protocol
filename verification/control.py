"""Finite transition systems for control, independent of transport implementations."""
from collections.abc import Iterable
from dataclasses import dataclass, replace

from .contract import Model, Progress


def models() -> list[Model]:
    """Return the control systems with their independent verification obligations."""
    return [
        _pair_model(),
        _binding_model(),
        _dial_model(),
        _duplex_model(),
        _pages_model(),
        _flow_model(),
        _recovery_model(),
    ]


@dataclass(frozen=True)
class _Pair:
    generation: int = 0
    phase: str = "unpaired"
    approved: bool = False
    attempts: int = 0
    redeemed: int = 0
    authenticated: int = 0
    effects: int = 0


def _pair_model() -> Model:
    return Model(
        "control.pair", "core", "Two enrollment generations, two bad attempts each",
        _Pair(), _pair_steps, _pair_constraints,
        {
            "approved-use": lambda s: s.generation == 1 and s.effects == 1,
            "repaired-use": lambda s: s.generation == 2 and s.effects == 2,
            "attempts-exhausted": lambda s: s.phase == "closed" and s.attempts == 2,
        },
        {
            "skip-approval": "C-PAIR-APPROVAL",
            "reuse-bootstrap": "C-PAIR-SINGLE-USE",
            "accept-model-key": "C-PAIR-PURPOSE",
            "accept-stale-device": "C-PAIR-AUTH",
            "execute-after-revoke": "C-PAIR-EFFECT",
        },
        (Progress("pending-can-resolve", lambda s: s.phase == "pending",
                  lambda s: s.phase in ("active", "closed")),),
    )


def _pair_steps(s: _Pair, fault: str) -> Iterable[tuple[str, _Pair]]:
    if s.phase in ("unpaired", "closed") and s.generation < 2:
        yield "trusted-enroll", _Pair(generation=s.generation + 1, phase="pending",
                                      effects=s.effects)
    if s.phase == "pending":
        yield "local-approval", replace(s, approved=True)
        yield "enrollment-expires", replace(s, phase="closed")
        yield "bad-credential", replace(s, attempts=s.attempts + 1,
                                        phase="closed" if s.attempts == 1 else "pending")
        if s.approved or fault == "skip-approval":
            yield "redeem-bootstrap", replace(s, phase="active", redeemed=1)
        if fault == "accept-model-key" and s.approved:
            yield "redeem-model-key", replace(s, phase="active", redeemed=1)
    if s.phase == "active":
        yield "authenticate-current-device", replace(s, authenticated=s.generation)
        yield "revoke", replace(s, phase="closed", authenticated=0)
        yield "pair-expires", replace(s, phase="closed", authenticated=0)
        if fault == "reuse-bootstrap" and s.redeemed == 1:
            yield "redeem-bootstrap", replace(s, redeemed=2)
    if s.generation == 2 and s.phase == "active":
        yield "authenticate-old-device", replace(
            s, authenticated=1 if fault == "accept-stale-device" else s.authenticated)
    if s.effects < s.generation:
        if s.phase == "active" and s.authenticated == s.generation:
            yield "commit", replace(s, effects=s.effects + 1)
        elif fault == "execute-after-revoke" and s.phase == "closed":
            yield "commit", replace(s, effects=s.effects + 1)


def _pair_constraints(before: _Pair, event: str, after: _Pair) -> Iterable[str]:
    if before.phase != "active" and after.phase == "active" and not before.approved:
        yield "C-PAIR-APPROVAL"
    if after.redeemed > 1:
        yield "C-PAIR-SINGLE-USE"
    if event == "redeem-model-key" and after.redeemed != before.redeemed:
        yield "C-PAIR-PURPOSE"
    if after.authenticated and (
        after.phase != "active" or after.authenticated != after.generation
    ):
        yield "C-PAIR-AUTH"
    if after.effects > before.effects and (
        before.phase != "active" or before.authenticated != before.generation
    ):
        yield "C-PAIR-EFFECT"


_BINDINGS = ("wss", "https", "sse", "local")


@dataclass(frozen=True)
class _Binding:
    binding: str = "none"
    evidence: frozenset[str] = frozenset()
    trusted: bool = False
    grant: str = "read"
    offer: bool = False
    want: bool = False
    version: bool = False
    delivered: str = ""
    response: str = ""


def _binding_model() -> Model:
    return Model(
        "control.binding", "core", "Four bindings, two directions, opaque current evidence",
        _Binding(), _binding_steps, _binding_constraints,
        {binding: lambda s, binding=binding: s.delivered == binding
         for binding in _BINDINGS} | {"authorized-mutation": lambda s: s.response == "write"},
        {
            "borrow-evidence": "C-BIND-INDEPENDENT",
            "skip-offer": "C-BIND-NEGOTIATION",
            "skip-want": "C-BIND-NEGOTIATION",
            "skip-version": "C-BIND-NEGOTIATION",
            "reuse-reverse-grant": "C-BIND-DIRECTION",
            "disclose-hidden": "C-BIND-LOOKUP",
            "lookup-before-scope": "C-BIND-LOOKUP",
        },
        (Progress("authorized-read-available", lambda s: s.grant == "read" and not s.response,
                  lambda s: bool(s.delivered)),),
    )


def _binding_steps(s: _Binding, fault: str) -> Iterable[tuple[str, _Binding]]:
    if s.response:
        return
    for binding in _BINDINGS:
        yield f"connect-{binding}", replace(s, binding=binding, trusted=False,
                                             offer=False, want=False, version=False)
    if s.binding == "none":
        return
    yield "verify-current-binding", replace(s, trusted=True, evidence=s.evidence | {s.binding})
    yield "offer-operation", replace(s, offer=True)
    yield "want-operation", replace(s, want=True)
    yield "agree-capability-version", replace(s, version=True)
    yield "grant-forward-write", replace(s, grant="forward")
    yield "grant-reverse-write", replace(s, grant="reverse")
    yield "revoke-all", replace(s, grant="none")
    yield from _binding_requests(s, fault)


def _binding_requests(s: _Binding, fault: str) -> Iterable[tuple[str, _Binding]]:
    trusted = s.trusted or (fault == "borrow-evidence" and bool(s.evidence))
    negotiated = (
        (s.offer or fault == "skip-offer") and (s.want or fault == "skip-want")
        and (s.version or fault == "skip-version")
    )
    if not trusted or not negotiated:
        return
    for visibility in ("visible", "hidden", "absent"):
        if s.grant == "none":
            response = "unknown" if fault == "lookup-before-scope" else "denied"
        elif visibility == "visible":
            response = "read"
        elif visibility == "hidden" and fault == "disclose-hidden":
            response = "read"
        else:
            response = "unknown"
        yield f"lookup-{visibility}", replace(
            s, delivered=s.binding if response == "read" else "", response=response)
    if s.grant == "forward" or (s.grant == "reverse" and fault == "reuse-reverse-grant"):
        yield "commit-forward-write", replace(s, response="write")


def _binding_constraints(before: _Binding, event: str, after: _Binding) -> Iterable[str]:
    if after.response and not before.response:
        if not before.trusted:
            yield "C-BIND-INDEPENDENT"
        if not (before.offer and before.want and before.version):
            yield "C-BIND-NEGOTIATION"
    if event == "commit-forward-write" and before.grant != "forward":
        yield "C-BIND-DIRECTION"
    if event.startswith("lookup-"):
        expected = {
            "lookup-visible": "read", "lookup-hidden": "unknown", "lookup-absent": "unknown",
        }[event]
        if before.grant == "none":
            expected = "denied"
        if after.response != expected:
            yield "C-BIND-LOOKUP"


@dataclass(frozen=True)
class _Duplex:
    epoch: int = 0
    connected: bool = False
    hello: frozenset[str] = frozenset()
    final: bool = False
    page: bool = False
    ready: frozenset[str] = frozenset()
    revoked: bool = False
    sequence: int = 0
    observed: str = ""
    frozen: bool = True


def _duplex_model() -> Model:
    return Model(
        "control.duplex", "core", "Two epochs, two peers, two pages, two data sequences",
        _Duplex(), _duplex_steps, _duplex_constraints,
        {
            "two-peer-ready": lambda s: s.observed == "new-work",
            "reconnected-ready": lambda s: s.epoch == 2 and s.observed == "new-work",
            "closed-on-gap": lambda s: s.observed == "gap" and not s.connected,
            "revocation-preserves-freeze": lambda s: s.revoked and s.frozen,
            "fresh-page-reply": lambda s: s.observed == "page-reply" and s.final,
            "old-scope-reconciled": lambda s: s.observed == "old-status" and not s.frozen,
        },
        {
            "accept-bad-hello": "C-DUPLEX-HELLO",
            "accept-stale-ready": "C-DUPLEX-EPOCH",
            "ready-before-final": "C-DUPLEX-FINAL",
            "allow-new-before-ready": "C-DUPLEX-READY",
            "allow-unfrozen-old": "C-DUPLEX-FROZEN",
            "release-before-final": "C-DUPLEX-REPLY",
            "skip-order-check": "C-DUPLEX-SEQUENCE",
            "accept-duplicate": "C-DUPLEX-SEQUENCE",
            "publish-revoked": "C-DUPLEX-REVOKE",
        },
        (Progress("unrevoked-live-round-can-ready", lambda s: s.connected and not s.revoked,
                  lambda s: s.ready == {"a", "b"}),),
    )


def _duplex_steps(s: _Duplex, fault: str) -> Iterable[tuple[str, _Duplex]]:
    if not s.connected:
        if s.epoch < 2:
            yield "reconnect-verified", _Duplex(epoch=s.epoch + 1, connected=True,
                                               revoked=s.revoked)
        return
    yield "lose-channel", replace(s, connected=False)
    yield "revoke-live", replace(s, revoked=True, frozen=True)
    yield "hello-a", replace(s, hello=s.hello | {"a"})
    if "a" in s.hello:
        yield "hello-b", replace(s, hello=s.hello | {"b"})
        yield "hello-b-wrong-context", replace(
            s, hello=s.hello | {"b"} if fault == "accept-bad-hello" else s.hello)
    if s.hello == {"a", "b"}:
        yield from _duplex_sync(s, fault)
    yield from _duplex_traffic(s, fault)


def _duplex_sync(s: _Duplex, fault: str) -> Iterable[tuple[str, _Duplex]]:
    yield "page-1", replace(s, page=True)
    if s.page:
        yield "page-2-final", replace(s, final=True)
        if not s.final:
            yield "lose-final-page", s
    if s.final or fault == "ready-before-final":
        for peer in ("a", "b"):
            yield f"ready-{peer}", replace(s, ready=s.ready | {peer})
    if s.epoch == 2:
        yield "late-ready-epoch-1", replace(
            s, ready=s.ready | {"b"} if fault == "accept-stale-ready" else s.ready)
    if s.page and (s.final or fault == "release-before-final"):
        if not s.revoked or fault == "publish-revoked":
            yield "send-page-reply", replace(s, observed="page-reply")


def _duplex_traffic(s: _Duplex, fault: str) -> Iterable[tuple[str, _Duplex]]:
    if not s.revoked and (s.ready == {"a", "b"} or fault == "allow-new-before-ready"):
        yield "admit-assignment", replace(s, observed="new-work")
    if not s.revoked and s.ready == {"a", "b"}:
        yield "confirm-old-status", replace(s, frozen=False, observed="old-status")
        if not s.frozen or fault == "allow-unfrozen-old":
            yield "permit-old-scope", replace(s, observed="old-action")
        for seq in (1, 2):
            if seq == s.sequence + 1 or (
                seq > s.sequence + 1 and fault == "skip-order-check"
            ) or (seq <= s.sequence and fault == "accept-duplicate"):
                yield f"deliver-{seq}", replace(s, sequence=seq, observed="data")
            else:
                yield f"deliver-{seq}", replace(s, connected=False, observed="gap")


def _duplex_constraints(before: _Duplex, event: str, after: _Duplex) -> Iterable[str]:
    if event == "hello-b-wrong-context" and after.hello != before.hello:
        yield "C-DUPLEX-HELLO"
    if event == "late-ready-epoch-1" and after.ready != before.ready:
        yield "C-DUPLEX-EPOCH"
    if event.startswith("ready-") and not before.final:
        yield "C-DUPLEX-FINAL"
    if event == "admit-assignment" and before.ready != {"a", "b"}:
        yield "C-DUPLEX-READY"
    if event == "permit-old-scope" and before.frozen:
        yield "C-DUPLEX-FROZEN"
    if event == "send-page-reply" and not before.final:
        yield "C-DUPLEX-REPLY"
    if event.startswith("deliver-") and after.connected:
        if after.sequence != before.sequence + 1:
            yield "C-DUPLEX-SEQUENCE"
    if event in ("send-page-reply", "permit-old-scope", "admit-assignment") and before.revoked:
        yield "C-DUPLEX-REVOKE"


@dataclass(frozen=True)
class _Flow:
    queued: int = 0
    urgent: bool = False
    sent: int = 0
    received: int = 0
    through: int = 0
    credit: int = 2
    action: str = ""


def _flow_model() -> Model:
    return Model(
        "control.flow", "core", "Two-byte window and queue, unit chunks, at most five sends",
        _Flow(), _flow_steps, _flow_constraints,
        {
            "control-at-zero-credit": lambda s: s.action == "urgent-at-zero",
            "resumed-data": lambda s: s.sent >= 3 and s.through > 0,
            "stale-ack-in-flight": lambda s: s.action == "stale-ack",
        },
        {
            "unbounded-data-queue": "C-FLOW-QUEUE",
            "ignore-window": "C-FLOW-BUDGET",
            "add-credit": "C-FLOW-ABSOLUTE",
            "accept-stale-watermark": "C-FLOW-WATERMARK",
            "skip-control-priority": "C-FLOW-PRIORITY",
            "require-data-credit-for-control": "C-FLOW-RESERVE",
            "initial-overcredit": "C-FLOW-INITIAL",
            "accept-future-watermark": "C-FLOW-WATERMARK",
            "ack-an-ack": "C-FLOW-ACK-LOOP",
        },
        (Progress("urgent-can-drain", lambda s: s.urgent, lambda s: not s.urgent),),
    )


def _flow_steps(s: _Flow, fault: str) -> Iterable[tuple[str, _Flow]]:
    if s.queued < 2 or (s.queued == 2 and fault == "unbounded-data-queue"):
        yield "queue-data", replace(s, queued=s.queued + 1)
    yield "queue-urgent", replace(s, urgent=True)
    available = s.credit - (s.sent - s.through)
    if s.action == "" and s.sent == 0:
        yield "establish-window", replace(
            s, credit=3 if fault == "initial-overcredit" else 2, action="initial")
    if s.urgent and (available > 0 or fault != "require-data-credit-for-control"):
        yield "send-urgent", replace(
            s, urgent=False, action="urgent-at-zero" if available == 0 else "urgent")
    elif s.urgent:
        yield "schedule-control-blocked", s
    if s.queued and s.sent < 5:
        if (not s.urgent or fault == "skip-control-priority") and (
            available > 0 or fault == "ignore-window"
        ):
            yield "send-data", replace(s, queued=s.queued - 1, sent=s.sent + 1, action="data")
    if s.received < s.sent:
        yield "receive-data", replace(s, received=s.received + 1)
    if s.received > 0:
        for window in (0, 1, 2):
            credit = min(4, s.credit + window) if fault == "add-credit" else window
            yield f"receive-ack-credit-{window}", replace(
                s, through=s.received, credit=credit, action="ack")
    if s.through > 0:
        yield "receive-stale-ack", replace(
            s, through=s.through - 1 if fault == "accept-stale-watermark" else s.through,
            action="stale-ack")
    if s.sent < 5:
        yield "receive-future-ack", replace(
            s, through=s.sent + 1 if fault == "accept-future-watermark" else s.through)
    if s.action == "ack" and fault == "ack-an-ack":
        yield "send-ack", replace(s, action="ack-loop")


def _flow_constraints(before: _Flow, event: str, after: _Flow) -> Iterable[str]:
    if after.queued > 2:
        yield "C-FLOW-QUEUE"
    if event == "establish-window" and not 0 <= after.credit <= 2:
        yield "C-FLOW-INITIAL"
    if event == "send-data":
        if after.sent - before.through > before.credit:
            yield "C-FLOW-BUDGET"
        if before.urgent:
            yield "C-FLOW-PRIORITY"
    if event.startswith("receive-ack-credit-"):
        if after.credit != int(event.rsplit("-", 1)[1]):
            yield "C-FLOW-ABSOLUTE"
    if after.through < before.through or after.through > after.received:
        yield "C-FLOW-WATERMARK"
    if event == "schedule-control-blocked" and before.urgent:
        yield "C-FLOW-RESERVE"
    if event == "send-ack" and before.action == "ack":
        yield "C-FLOW-ACK-LOOP"


@dataclass(frozen=True)
class _Recovery:
    epoch: int = 1
    linked: bool = True
    grant_current: bool = True
    staged: int = 0
    status_known: bool = True
    effects: int = 0
    receipt: str = ""
    ledger: str = "intact"


def _recovery_model() -> Model:
    return Model(
        "control.recovery", "core", "Two read/transfer channels, two parts, one operation key",
        _Recovery(), _recovery_steps, _recovery_constraints,
        {
            "query-after-loss": lambda s: s.epoch == 2 and s.receipt == "committed",
            "resume-original-offset": lambda s: s.epoch == 2 and s.staged == 2 and s.effects == 1,
            "grant-loss": lambda s: not s.grant_current and s.receipt == "denied",
            "uncertain-ledger": lambda s: s.ledger == "lost" and s.receipt == "unknown",
        },
        {
            "repeat-commit-effect": "C-RECOVERY-DEDUP",
            "ignore-offset": "C-RECOVERY-OFFSET",
            "retry-without-query": "C-RECOVERY-QUERY",
            "continue-after-revoke": "C-RECOVERY-GRANT",
            "commit-with-missing-ledger": "C-RECOVERY-UNKNOWN",
            "ack-is-commit": "C-RECOVERY-RECEIPT",
        },
        (Progress("authorized-reconnect-can-query",
                  lambda s: s.epoch == 2 and s.linked and s.grant_current,
                  lambda s: s.status_known),),
    )


def _recovery_steps(s: _Recovery, fault: str) -> Iterable[tuple[str, _Recovery]]:
    yield "revoke-grant", replace(s, grant_current=False)
    yield "lose-ledger", replace(s, ledger="lost", status_known=False)
    if not s.linked:
        if s.epoch == 1:
            yield "reauthenticate-https", replace(s, epoch=2, linked=True)
        return
    if s.epoch == 1:
        yield "disconnect-and-lose-reply", replace(s, linked=False, receipt="", status_known=False)
    if not s.grant_current:
        status = "denied"
    elif s.ledger == "lost":
        status = "unknown"
    else:
        status = "committed" if s.effects else "receiving"
    yield "query-original", replace(s, receipt=status, status_known=True)
    yield "transport-ack", replace(s, receipt="committed" if fault == "ack-is-commit" else s.receipt)
    if _transfer_allowed(s, fault):
        yield from _transfer_steps(s, fault)


def _transfer_allowed(s: _Recovery, fault: str) -> bool:
    return (
        (s.grant_current or fault == "continue-after-revoke")
        and (s.ledger == "intact" or fault == "commit-with-missing-ledger")
        and (s.status_known or fault == "retry-without-query")
    )


def _transfer_steps(s: _Recovery, fault: str) -> Iterable[tuple[str, _Recovery]]:
    for offset in (0, 1):
        if offset == s.staged:
            yield f"part-{offset}", replace(s, staged=s.staged + 1)
        elif offset < s.staged:
            yield f"part-{offset}", s
        elif fault == "ignore-offset":
            yield f"part-{offset}", replace(s, staged=offset + 1)
    if s.staged == 2:
        if s.effects == 0 or (s.effects == 1 and fault == "repeat-commit-effect"):
            yield "commit-transfer", replace(s, effects=s.effects + 1, receipt="committed")
        else:
            yield "commit-transfer", replace(s, receipt="committed")


def _recovery_constraints(before: _Recovery, event: str, after: _Recovery) -> Iterable[str]:
    if after.effects > 1:
        yield "C-RECOVERY-DEDUP"
    if event.startswith("part-") and after.staged != before.staged:
        if int(event[-1]) != before.staged:
            yield "C-RECOVERY-OFFSET"
    if event.startswith("part-") or event == "commit-transfer":
        if not before.status_known:
            yield "C-RECOVERY-QUERY"
        if not before.grant_current:
            yield "C-RECOVERY-GRANT"
        if before.ledger != "intact":
            yield "C-RECOVERY-UNKNOWN"
    if after.receipt == "committed" and not after.effects:
        yield "C-RECOVERY-RECEIPT"


@dataclass(frozen=True)
class _Dial:
    elected: str = "a"
    offered: frozenset[str] = frozenset()
    live: frozenset[str] = frozenset()
    verified: frozenset[str] = frozenset()
    stream: str = "disconnected"
    observed: str = ""


def _dial_model() -> Model:
    return Model(
        "control.dial", "core", "Two peers with one configured dialer and one resumable stream",
        _Dial(), _dial_steps, _dial_constraints,
        {
            "simultaneous-offers-one-winner": lambda s: s.offered == {"a", "b"} and s.live == {"a"},
            "snapshot-after-gap": lambda s: s.stream == "continuous" and s.observed == "snapshot",
        },
        {
            "both-dialers": "C-DIAL-UNIQUE",
            "admit-unverified-dialer": "C-DIAL-EVIDENCE",
            "silent-resume": "C-DIAL-STREAM-GAP",
        },
        (Progress("stream-gap-can-recover", lambda s: s.stream == "disconnected" and "a" in s.live,
                  lambda s: s.stream == "continuous"),),
    )


def _dial_steps(s: _Dial, fault: str) -> Iterable[tuple[str, _Dial]]:
    for peer in ("a", "b"):
        yield f"start-open-{peer}", replace(s, offered=s.offered | {peer})
        if peer in s.offered:
            yield f"verify-open-{peer}", replace(s, verified=s.verified | {peer})
            if (peer in s.verified or fault == "admit-unverified-dialer") and (
                peer == s.elected or fault == "both-dialers"
            ):
                yield f"admit-open-{peer}", replace(s, live=s.live | {peer})
    if s.live:
        yield "lose-stream", replace(s, stream="disconnected", observed="loss")
        if s.stream == "disconnected":
            yield "recover-snapshot", replace(s, stream="continuous", observed="snapshot")
        if s.stream == "continuous" or fault == "silent-resume":
            yield "deliver-delta", replace(s, stream="continuous", observed="delta")


def _dial_constraints(before: _Dial, event: str, after: _Dial) -> Iterable[str]:
    if len(after.live) > 1 or after.live - {before.elected}:
        yield "C-DIAL-UNIQUE"
    if not after.live <= before.verified:
        yield "C-DIAL-EVIDENCE"
    if event == "deliver-delta" and before.stream != "continuous":
        yield "C-DIAL-STREAM-GAP"


@dataclass(frozen=True)
class _Pages:
    received: frozenset[int] = frozenset()
    revoked: bool = False
    revoked_between_pages: bool = False
    broken: bool = False
    replies: tuple[tuple[int, str, str], ...] = ()
    ready_ref: int = 0


def _pages_model() -> Model:
    return Model(
        "control.pages", "core", "Two one-entry pages, one visible target and one hidden target",
        _Pages(), _pages_steps, _pages_constraints,
        {
            "split-correlation": lambda s: set(s.replies) == {
                (1, "receipt", ""), (2, "unknown", ""),
            },
            "revoked-between-pages": lambda s: s.revoked_between_pages and s.received == {1, 2} and (1, "denied", "") in s.replies,
            "ready-cites-last-page": lambda s: s.ready_ref == 2,
        },
        {
            "reply-while-incomplete": "C-PAGES-FINAL",
            "correlate-to-wrong-page": "C-PAGES-CORRELATION",
            "echo-hidden-key": "C-PAGES-PRIVACY",
            "allow-mixed-page": "C-PAGES-SHAPE",
            "ready-ref-first-page": "C-PAGES-READY-REF",
            "reuse-cached-page-authority": "C-PAGES-CURRENT-AUTHORITY",
        },
        (Progress("complete-round-can-reply", lambda s: s.received == {1, 2} and not s.broken,
                  lambda s: bool(s.ready_ref)),),
    )


def _pages_steps(s: _Pages, fault: str) -> Iterable[tuple[str, _Pages]]:
    if s.broken:
        return
    if not s.received:
        yield "receive-first", replace(s, received=frozenset({1}))
        yield "receive-reordered-final", replace(s, broken=True)
        yield "receive-mixed", replace(s, broken=fault != "allow-mixed-page",
                                      received=frozenset({1}) if fault == "allow-mixed-page"
                                      else frozenset())
    if s.received == {1}:
        yield "lose-final", s
        yield "receive-final", replace(s, received=s.received | {2})
    yield "revoke-scope", replace(
        s, revoked=True, revoked_between_pages=s.revoked_between_pages or (not s.revoked and s.received == {1})
    )
    if s.received == {1, 2} or (1 in s.received and fault == "reply-while-incomplete"):
        if len(s.replies) == 0:
            cached = s.revoked_between_pages and fault == "reuse-cached-page-authority"
            status = "denied" if s.revoked and not cached else "receipt"
            yield "answer-visible", replace(s, replies=((1, status, ""),))
        elif len(s.replies) == 1 and 2 in s.received:
            status = "denied" if s.revoked else "unknown"
            ref = "hidden" if fault == "echo-hidden-key" and status == "unknown" else ""
            page = 1 if fault == "correlate-to-wrong-page" else 2
            yield "answer-hidden", replace(s, replies=s.replies + ((page, status, ref),))
        elif len(s.replies) == 2 and not s.ready_ref:
            yield "ready", replace(s, ready_ref=1 if fault == "ready-ref-first-page" else 2)


def _pages_constraints(before: _Pages, event: str, after: _Pages) -> Iterable[str]:
    if before.revoked and len(after.replies) > len(before.replies):
        _, status, ref = after.replies[-1]
        if status != "denied" or ref:
            yield "C-PAGES-CURRENT-AUTHORITY"
    if len(after.replies) > len(before.replies) and before.received != {1, 2}:
        yield "C-PAGES-FINAL"
    if event == "answer-hidden":
        page, _, ref = after.replies[-1]
        if page != 2:
            yield "C-PAGES-CORRELATION"
        if ref:
            yield "C-PAGES-PRIVACY"
    if event == "receive-mixed" and after.received:
        yield "C-PAGES-SHAPE"
    if event == "ready" and (after.ready_ref != max(before.received) or len(before.replies) != 2):
        yield "C-PAGES-READY-REF"
