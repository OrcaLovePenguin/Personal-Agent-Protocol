"""Bounded reproductions of the oversized-result and presentation review cases."""

from collections.abc import Iterator
from dataclasses import dataclass, replace

from .contract import Model, Progress


def models() -> list[Model]:
    """Return models for paging, semantic targets, and native observation."""
    return [_paging(), _targets(), _observation()]


def _paging() -> Model:
    return Model(
        "interop-oversized-result", "input, work",
        "One terminal result, two equal-length three-octet projections, two page capacities and two epochs.",
        _Paging(), _paging_steps, _paging_violations,
        {
            "unpaged-size-notice": lambda s: s.notice and not s.complete,
            "exact-recovery-after-loss": lambda s: s.complete and s.retried,
            "new-source-revision-does-not-change-result": lambda s: s.complete and s.source_revision == 2,
            "projection-change-discards-prefix": lambda s: s.discarded == "projection",
            "fresh-epoch-rejects-nonzero-offset": lambda s: s.epoch == 2 and s.result == "uninitialized-gap",
            "reconnect-zero-restarts-equal-length-projection": lambda s: (
                s.epoch == 2 and s.discarded == "projection" and s.complete and s.prefix == _SECOND_PROJECTION
            ),
            "revocation-discards-prefix": lambda s: s.discarded == "revoked",
            "past-end-denied": lambda s: s.result == "invalid-offset",
            "exact-end-empty": lambda s: s.result == "exact-end",
            "minimum-page-cannot-fit": lambda s: s.result == "unsupported",
            "gapped-page-denied": lambda s: s.result == "gap",
        },
        {
            "unpaged-truncates": "PAGING_NO_TRUNCATION",
            "retry-executes-again": "PAGING_READ_ONLY",
            "read-latest-instead-of-terminal-reference": "PAGING_IMMUTABLE",
            "deliver-after-revocation": "PAGING_AUTHORITY",
            "continue-old-projection": "PAGING_AUTHORITY",
            "keep-incomplete-prefix-across-epoch": "PAGING_EPOCH",
            "accept-nonzero-first-offset": "PAGING_EPOCH",
            "assemble-out-of-order": "PAGING_CONTIGUOUS",
        },
        (
            Progress("finish-lost-page-under-current-authority",
                     lambda s: s.lost_offset >= 0 and s.grant and not s.retired,
                     lambda s: s.complete and s.retried),
        ),
    )


# The immutable total includes a synthetic multi-byte character.
_TERMINAL = (195, 169, 33)
_UPDATED_SOURCE = (195, 159, 63)
_SECOND_PROJECTION = (195, 169, 63)


@dataclass(frozen=True)
class _Page:
    offset: int
    octets: tuple[int, ...]
    epoch: int
    projection: int


@dataclass(frozen=True)
class _Paging:
    grant: bool = True
    projection: int = 1
    source_revision: int = 1
    online: bool = True
    epoch: int = 1
    retired: bool = False
    fits_minimum: bool = True
    notice: bool = False
    in_flight: _Page | None = None
    prefix: tuple[int, ...] = ()
    lost_offset: int = -1
    retried: bool = False
    complete: bool = False
    executions: int = 1
    discarded: str = ""
    result: str = ""


def _paging_steps(s: _Paging, fault: str) -> Iterator[tuple[str, _Paging]]:
    yield from _paging_environment(s, fault)
    if not s.online:
        return
    yield from _paging_read(s, fault)
    yield from _paging_consume(s, fault)


def _paging_environment(s: _Paging, fault: str) -> Iterator[tuple[str, _Paging]]:
    if s.source_revision == 1:
        yield "publish-new-source-revision", replace(s, source_revision=2)
    if s.grant:
        yield "revoke-content-right", _discard_paging(s, revoke=True, fault=fault)
    if s.projection == 1:
        yield "change-visible-projection", _discard_paging(s, revoke=False, fault=fault)
    yield "choose-smaller-binding" if s.fits_minimum else "choose-compatible-binding", replace(
        s, fits_minimum=not s.fits_minimum,
    )
    if s.in_flight and s.in_flight.offset == len(s.prefix):
        yield "lose-page-within-current-channel", replace(s, in_flight=None, lost_offset=len(s.prefix))
    if s.online and s.epoch == 1 and not s.complete:
        prefix = s.prefix if fault == "keep-incomplete-prefix-across-epoch" else ()
        yield "disconnect-and-discard-incomplete-page", replace(
            s, online=False, in_flight=None, prefix=prefix, lost_offset=-1, notice=False,
        )
    if not s.online:
        yield "reauthenticate-binding", replace(s, online=True, epoch=2, retired=False, result="")


def _discard_paging(s: _Paging, *, revoke: bool, fault: str) -> _Paging:
    authority = replace(s, grant=False) if revoke else replace(s, projection=2, retired=True)
    if revoke and fault == "deliver-after-revocation":
        return authority
    if not revoke and fault == "continue-old-projection":
        return authority
    discarded = ("revoked" if revoke else "projection") if s.prefix and not s.complete else s.discarded
    return replace(
        authority, in_flight=None, prefix=s.prefix if s.complete else (),
        lost_offset=-1, discarded=discarded,
    )


def _paging_read(s: _Paging, fault: str) -> Iterator[tuple[str, _Paging]]:
    if not s.grant:
        yield "deny-paged-read", replace(s, result="denied")
        return
    if s.retired:
        yield "reject-retired-projection", replace(s, result="unknown")
        return
    if not s.fits_minimum:
        yield "reject-binding-that-cannot-fit-minimum-page", replace(s, result="unsupported")
        return
    if fault == "unpaged-truncates" and not s.complete:
        yield "unpaged-terminal-status", replace(s, complete=True, prefix=_TERMINAL[:1])
    else:
        executions = 2 if fault == "retry-executes-again" and s.lost_offset >= 0 else s.executions
        yield "unpaged-terminal-status", replace(s, notice=True, executions=executions)
    if not s.prefix and s.in_flight is None:
        attempted = _Page(1, _projected_bytes(s)[1:2], s.epoch, s.projection)
        if fault == "accept-nonzero-first-offset":
            yield "request-nonzero-offset-without-stream", replace(s, in_flight=attempted, result="ok")
        else:
            yield "request-nonzero-offset-without-stream", replace(s, result="uninitialized-gap")
    if not s.notice:
        return
    yield "read-beyond-exact-total", replace(s, result="invalid-offset")
    if s.complete:
        yield "read-at-exact-total", replace(s, result="exact-end")
    elif s.in_flight is None:
        yield from _queue_paging_read(s, fault)


def _queue_paging_read(s: _Paging, fault: str) -> Iterator[tuple[str, _Paging]]:
    offset = len(s.prefix)
    data = _projected_bytes(s)
    if fault == "read-latest-instead-of-terminal-reference" and s.source_revision == 2:
        data = _UPDATED_SOURCE
    for capacity in (1, 2):
        page = _Page(offset, data[offset:offset + capacity], s.epoch, s.projection)
        yield f"request-offset-{offset}-cap-{capacity}", replace(s, in_flight=page)
    if offset == 0:
        yield "receive-offset-one-before-zero", replace(s, in_flight=_Page(1, data[1:2], s.epoch, s.projection))


def _paging_consume(s: _Paging, fault: str) -> Iterator[tuple[str, _Paging]]:
    page = s.in_flight
    if page is None:
        return
    if not s.grant and fault != "deliver-after-revocation":
        return
    if s.retired and fault != "continue-old-projection":
        return
    if not s.fits_minimum:
        return
    if page.offset != len(s.prefix) and fault != "assemble-out-of-order":
        yield "reject-gapped-page", replace(s, in_flight=None, result="gap")
        return
    prefix = s.prefix + page.octets
    resolves_loss = page.offset == s.lost_offset
    yield "accept-page", replace(
        s, prefix=prefix, in_flight=None, complete=len(prefix) == len(_TERMINAL),
        retried=s.retried or resolves_loss, lost_offset=-1 if resolves_loss else s.lost_offset,
    )


def _projected_bytes(state: _Paging) -> tuple[int, ...]:
    return _TERMINAL if state.projection == 1 else _SECOND_PROJECTION


def _paging_violations(s: _Paging, event: str, t: _Paging) -> Iterator[str]:
    if event in {"disconnect-and-discard-incomplete-page", "reauthenticate-binding"} and t.prefix and not t.complete:
        yield "PAGING_EPOCH"
    if event == "request-nonzero-offset-without-stream" and t.in_flight is not None:
        yield "PAGING_EPOCH"
    if t.executions != 1:
        yield "PAGING_READ_ONLY"
    if t.complete and t.prefix not in (_TERMINAL, _SECOND_PROJECTION):
        yield "PAGING_NO_TRUNCATION"
    if event == "accept-page" and s.in_flight:
        page = s.in_flight
        if not s.grant or s.retired or page.projection != s.projection:
            yield "PAGING_AUTHORITY"
        if page.epoch != s.epoch:
            yield "PAGING_EPOCH"
        if page.offset != len(s.prefix):
            yield "PAGING_CONTIGUOUS"
        if page.octets != _projected_bytes(s)[page.offset:page.offset + len(page.octets)]:
            yield "PAGING_IMMUTABLE"


def _targets() -> Model:
    return Model(
        "interop-semantic-target", "presentation",
        "Two pointable siblings, two views, one edit, one Host change and two offers.",
        _Targets(), _target_steps, _target_violations,
        {
            "second-node-selected-by-fresh-offer": lambda s: s.pointed == "record-2" and s.pointed_offer == 2,
            "superseded-alias-rejected": lambda s: s.result == "stale" and s.revision == 1,
            "revision-stale-alias-rejected": lambda s: s.result == "stale" and s.revision == 2,
            "foreign-host-rejected": lambda s: s.result == "foreign-host",
            "foreign-parent-rejected": lambda s: s.result == "foreign-parent",
            "scene-pointer-rejected": lambda s: s.result == "pointer",
            "revoked-target-rejected": lambda s: s.result == "revoked",
            "two-views-show-unavailable": lambda s: s.views == ("unavailable", "unavailable"),
            "focus-change-invalidates-old-instance": lambda s: s.result == "focus" and not s.pointed,
            "fresh-offer-selects-focused-instance": lambda s: (
                s.focus_rejected and s.pointed_instance == "secondary" and s.pointed_offer == 2
            ),
        },
        {
            "choose-first-node-of-type": "TARGET_SEMANTICS",
            "accept-expired-alias": "TARGET_SCOPE",
            "accept-cross-host-alias": "TARGET_SCOPE",
            "ignore-parent-binding": "TARGET_PARENT",
            "accept-scene-pointer": "TARGET_SCOPE",
            "commit-after-semantic-revocation": "TARGET_SCOPE",
            "invent-zero-for-missing-field": "TARGET_MISSING_DATA",
            "retain-stale-rendered-value": "TARGET_MISSING_DATA",
            "retarget-alias-on-focus-change": "TARGET_INSTANCE",
        },
        (
            Progress("select-second-record-on-current-host",
                     lambda s: s.offer is not None and s.offer.host == s.host
                     and s.offer.instance == s.focused_instance
                     and s.revision == 1 and s.authorized and not s.pointed,
                     lambda s: s.pointed == "record-2"),
        ),
    )


@dataclass(frozen=True)
class _Offer:
    identity: int
    host: int
    revision: int
    parent: str
    instance: str
    record_aliases: tuple[tuple[str, str], tuple[str, str]]


@dataclass(frozen=True)
class _Intent:
    offer: _Offer
    alias: str
    parent: str


@dataclass(frozen=True)
class _Targets:
    host: int = 1
    revision: int = 1
    authorized: bool = True
    offers: int = 0
    offer: _Offer | None = None
    focused_instance: str = "primary"
    intent: _Intent | None = None
    pointed: str = ""
    pointed_offer: int = 0
    pointed_instance: str = ""
    focus_rejected: bool = False
    views: tuple[str, str] = ("live-7", "live-7")
    result: str = ""


def _target_steps(s: _Targets, fault: str) -> Iterator[tuple[str, _Targets]]:
    yield from _target_environment(s, fault)
    if s.authorized and s.offer and (
        s.offer.host, s.offer.revision, s.offer.instance
    ) == (s.host, s.revision, s.focused_instance):
        yield from _queue_target(s, fault)
    if s.intent and not s.pointed:
        yield from _commit_target(s, fault)


def _queue_target(s: _Targets, fault: str) -> Iterator[tuple[str, _Targets]]:
    offer = s.offer
    if offer is None:
        return
    destination = "record-1" if fault == "choose-first-node-of-type" else "record-2"
    alias = dict(offer.record_aliases)[destination]
    yield "queue-point-for-second-record", replace(s, intent=_Intent(offer, alias, offer.parent))
    yield "queue-point-with-foreign-parent", replace(s, intent=_Intent(offer, alias, "foreign"))
    yield "queue-raw-scene-pointer", replace(s, intent=_Intent(offer, "record-2", offer.parent))


def _target_environment(s: _Targets, fault: str) -> Iterator[tuple[str, _Targets]]:
    if s.authorized:
        yield "revoke-semantic-target-authority", replace(s, authorized=False)
    if s.host == 1:
        yield "switch-to-other-host", replace(s, host=2)
    if s.focused_instance == "primary":
        yield "focus-second-instance-of-same-view", replace(s, focused_instance="secondary")
    if s.revision == 1:
        view = "unavailable"
        if fault == "invent-zero-for-missing-field":
            view = "fabricated-zero"
        if fault == "retain-stale-rendered-value":
            view = "live-7"
        yield "remove-bound-field-and-refresh-both-views", replace(s, revision=2, views=(view, view))
    if s.authorized and s.revision == 1 and s.offers < 2:
        identity = s.offers + 1
        aliases = (("record-1", f"alias-{identity}-1"), ("record-2", f"alias-{identity}-2"))
        offer = _Offer(identity, s.host, s.revision, f"parent-{identity}", s.focused_instance, aliases)
        yield "issue-current-host-offer", replace(s, offers=identity, offer=offer)


def _commit_target(s: _Targets, fault: str) -> Iterator[tuple[str, _Targets]]:
    attempt = s.intent
    if attempt is None:
        return
    rejection = _target_rejection(s, attempt, fault)
    if rejection:
        yield f"reject-target-{rejection}", replace(
            s, result=rejection, focus_rejected=s.focus_rejected or rejection == "focus",
        )
        return
    records = {alias: record for record, alias in attempt.offer.record_aliases}
    # The pointer mutant treats a raw record reference as though it were an alias.
    node = records.get(attempt.alias, attempt.alias)
    instance = s.focused_instance if fault == "retarget-alias-on-focus-change" else attempt.offer.instance
    yield "commit-offered-point", replace(
        s, pointed=node, pointed_offer=attempt.offer.identity, pointed_instance=instance,
    )


def _target_rejection(s: _Targets, attempt: _Intent, fault: str) -> str:
    if not s.authorized and fault != "commit-after-semantic-revocation":
        return "revoked"
    if attempt.offer.host != s.host and fault != "accept-cross-host-alias":
        return "foreign-host"
    if attempt.offer.instance != s.focused_instance and fault != "retarget-alias-on-focus-change":
        return "focus"
    stale = attempt.offer.revision != s.revision or attempt.offer != s.offer
    if stale and fault != "accept-expired-alias":
        return "stale"
    if attempt.parent != attempt.offer.parent and fault != "ignore-parent-binding":
        return "foreign-parent"
    aliases = {alias for _, alias in attempt.offer.record_aliases}
    if attempt.alias not in aliases and fault != "accept-scene-pointer":
        return "pointer"
    return ""

def _target_violations(s: _Targets, event: str, t: _Targets) -> Iterator[str]:
    if t.pointed != s.pointed:
        if t.pointed != "record-2":
            yield "TARGET_SEMANTICS"
        attempt = s.intent
        if attempt is None:
            yield "TARGET_SCOPE"
        else:
            aliases = {alias for _, alias in attempt.offer.record_aliases}
            if (
                not s.authorized or attempt.offer != s.offer or attempt.offer.host != s.host
                or attempt.offer.revision != s.revision or attempt.alias not in aliases
            ):
                yield "TARGET_SCOPE"
            if attempt.parent != attempt.offer.parent:
                yield "TARGET_PARENT"
            if attempt.offer.instance != s.focused_instance or t.pointed_instance != attempt.offer.instance:
                yield "TARGET_INSTANCE"
    if t.revision == 2 and t.views != ("unavailable", "unavailable"):
        yield "TARGET_MISSING_DATA"


def _observation() -> Model:
    return Model(
        "interop-stored-native-observation", "presentation",
        "One accepted artifact, one independently authorized local storage read and one native attempt.",
        _Observation(), _observation_steps, _observation_violations,
        {
            "busy-before-observation-deadline": lambda s: s.status == "busy",
            "native-commit-lost-callback-remains-unknown": lambda s: s.native_count == 1 and s.status == "stored-presentation-unknown",
            "stored-recovered-with-presentation-unknown": lambda s: s.recovered and s.status == "stored-presentation-unknown",
            "stored-but-unprovable-yields-unknown-error": lambda s: s.stored and not s.store_verifiable and s.status == "unknown",
            "revoke-after-recovery-read-before-restore": lambda s: s.restore_status == "denied",
            "separate-authorized-restore": lambda s: s.restore_status == "shown",
            "restore-denied-with-storage-read-but-no-presentation": lambda s: (
                s.storage_read and not s.restore_presentation and s.restore_status == "denied"
            ),
            "handback-status-read-without-proposal-authority": lambda s: (
                not s.proposer_current and s.wire is not None and s.wire.reply_to == "query"
                and s.wire.type in {"artifact.receipt", "artifact.status"}
            ),
            "handback-retry-denied-with-status-read": lambda s: (
                not s.proposer_current and s.original_read and s.status == "retry-denied"
            ),
            "identical-retry-without-redisplay": lambda s: s.retold and s.status == "stored-presentation-unknown" and s.native_count == 1,
            "authoritative-evidence-refines-original-receipt": lambda s: s.status == "stored-presented",
            "invalidated-native-attempt-known-not-presented": lambda s: s.status == "stored-not-presented",
            "successor-does-not-inherit-receipt": lambda s: s.status == "successor-denied",
            "storage-readable-without-receipt-access": lambda s: s.status == "original-denied" and s.recovered,
        },
        {
            "infer-negative-from-missing-callback": "DISPLAY_EVIDENCE",
            "busy-without-evidence-source": "DISPLAY_EVIDENCE",
            "redisplay-on-identical-retry": "DISPLAY_ONCE",
            "restart-native-attempt-on-status": "DISPLAY_ONCE",
            "discard-stored-fact-on-observation-loss": "DISPLAY_STORAGE_INDEPENDENT",
            "successor-inherits-receipt": "DISPLAY_ACCESS",
            "drop-stored-bit-in-wire-status": "DISPLAY_PARTIAL_WIRE",
            "restore-from-cached-grant": "DISPLAY_RESTORE_AUTHORITY",
            "restore-with-storage-read-only": "DISPLAY_RESTORE_AUTHORITY",
            "retry-with-status-read-only": "DISPLAY_RETRY_AUTHORITY",
        },
        (
            Progress("recover-stored-while-native-outcome-unknown",
                     lambda s: s.store_verifiable and s.expired and s.evidence == ""
                     and s.original_read and s.storage_read and s.native_count == 1,
                     lambda s: s.recovered and s.status == "stored-presentation-unknown"),
            Progress("read-original-receipt-after-evidence",
                     lambda s: s.store_verifiable and s.evidence == "presented" and s.original_read,
                     lambda s: s.status == "stored-presented"),
        ),
    )


@dataclass(frozen=True)
class _ArtifactWire:
    type: str
    reply_to: str
    offer_id: str = ""
    proposal_id: str = ""
    stored: bool | None = None
    presentation: str = ""
    presented: bool | None = None
    code: str = ""


@dataclass(frozen=True)
class _Observation:
    stored: bool = False
    store_verifiable: bool = False
    native_count: int = 0
    native_invalidated: bool = False
    outstanding_evidence: bool = True
    expired: bool = False
    evidence: str = ""
    original_read: bool = True
    storage_read: bool = True
    proposer_current: bool = True
    restore_presentation: bool = True
    successor: bool = False
    recovered: bool = False
    retold: bool = False
    status: str = ""
    wire: _ArtifactWire | None = None
    restore_queued: bool = False
    restore_status: str = ""


def _observation_steps(s: _Observation, fault: str) -> Iterator[tuple[str, _Observation]]:
    yield from _observation_environment(s, fault)
    if s.stored and s.storage_read:
        yield "read-stored-artifact-through-authorized-local-path", replace(s, recovered=True)
    if s.stored and not s.original_read:
        yield "deny-original-presentation-status", replace(s, status="original-denied")
    if s.stored and s.original_read:
        yield "query-original-presentation-status", _lookup_observation(s, fault, "query")
    if s.stored:
        if s.original_read and (s.proposer_current or fault == "retry-with-status-read-only"):
            duplicate = _lookup_observation(s, fault, "retry")
            if fault == "redisplay-on-identical-retry" and s.native_count == 1:
                duplicate = replace(duplicate, native_count=2)
            yield "retry-identical-proposal", replace(duplicate, retold=True)
        else:
            yield "retry-identical-proposal", replace(
                s, status="retry-denied", wire=_ArtifactWire("error", "retry", code="denied"),
            )
    if s.stored and s.successor:
        disclosure = "stored-presented" if fault == "successor-inherits-receipt" else "successor-denied"
        yield "successor-queries-original-proposal", replace(s, status=disclosure)
    if s.recovered and s.storage_read and s.restore_presentation and not s.restore_queued:
        yield "request-separate-local-restore", replace(s, restore_queued=True, restore_status="")
    if s.restore_queued and not s.restore_status:
        permitted = ((s.storage_read and s.restore_presentation)
                     or (s.storage_read and fault == "restore-with-storage-read-only")
                     or fault == "restore-from-cached-grant")
        yield "try-local-native-restore", replace(s, restore_status="shown" if permitted else "denied")


def _observation_environment(s: _Observation, fault: str) -> Iterator[tuple[str, _Observation]]:
    if not s.stored and not s.expired:
        yield "store-complete-artifact", replace(s, stored=True, store_verifiable=True)
    if s.stored and s.native_count == 0 and not s.native_invalidated and not s.expired:
        yield "native-commit-without-observation", replace(s, native_count=1)
    if s.native_count == 1 and not s.evidence:
        action = "recover-authoritative-native-evidence" if s.expired else "observe-native-commit"
        yield action, replace(s, evidence="presented", outstanding_evidence=False)
    if s.stored and s.store_verifiable:
        yield "lose-storage-verification", replace(s, store_verifiable=False)
    if s.stored and not s.expired:
        stored = s.stored and fault != "discard-stored-fact-on-observation-loss"
        yield "observation-bound-ends", replace(s, expired=True, stored=stored, outstanding_evidence=False)
    if not s.successor:
        if s.native_count == 0:
            yield "hand-over-and-prove-native-commit-prevented", replace(
                s, successor=True, proposer_current=False, native_invalidated=True, evidence="not-presented",
                outstanding_evidence=False,
            )
        else:
            yield "hand-over-after-native-commit", replace(s, successor=True, proposer_current=False)
    if s.restore_presentation:
        yield "revoke-local-restore-presentation", replace(s, restore_presentation=False)
    if s.original_read:
        yield "revoke-original-receipt-access", replace(s, original_read=False)
    if s.storage_read:
        yield "revoke-local-storage-access", replace(s, storage_read=False)


def _lookup_observation(s: _Observation, fault: str, request: str) -> _Observation:
    observed = s.evidence
    if observed and s.store_verifiable:
        wire = _ArtifactWire(
            "artifact.receipt", request, "offer-a", "proposal-a", True,
            presented=observed == "presented",
        )
        return replace(s, status=f"stored-{observed}", wire=wire)
    if fault == "infer-negative-from-missing-callback":
        wire = _ArtifactWire("artifact.receipt", request, "offer-a", "proposal-a", True, presented=False)
        return replace(s, status="stored-not-presented", wire=wire)
    can_resolve = not s.expired and s.outstanding_evidence
    if can_resolve or fault == "busy-without-evidence-source":
        return replace(s, status="busy", wire=_ArtifactWire("error", request, code="busy"))
    count = 2 if fault == "restart-native-attempt-on-status" and s.native_count == 1 else s.native_count
    if s.store_verifiable:
        stored = None if fault == "drop-stored-bit-in-wire-status" else True
        wire = _ArtifactWire("artifact.status", request, "offer-a", "proposal-a", stored, "unknown")
        return replace(s, status="stored-presentation-unknown", native_count=count, wire=wire)
    return replace(s, status="unknown", native_count=count, wire=_ArtifactWire("error", request, code="unknown"))


def _observation_violations(s: _Observation, event: str, t: _Observation) -> Iterator[str]:
    if s.stored and not t.stored:
        yield "DISPLAY_STORAGE_INDEPENDENT"
    if event == "try-local-native-restore" and t.restore_status == "shown" and not (s.storage_read and s.restore_presentation):
        yield "DISPLAY_RESTORE_AUTHORITY"
    if t.native_count > s.native_count and event != "native-commit-without-observation":
        yield "DISPLAY_ONCE"
    if event == "successor-queries-original-proposal":
        if t.status != "successor-denied":
            yield "DISPLAY_ACCESS"
        return
    if event == "retry-identical-proposal" and not (s.proposer_current and s.original_read):
        if t.wire != _ArtifactWire("error", "retry", code="denied") or t.native_count != s.native_count:
            yield "DISPLAY_RETRY_AUTHORITY"
        return
    if event in {"query-original-presentation-status", "retry-identical-proposal"}:
        yield from _wire_violations(s, event, t)
        if t.status == "stored-not-presented" and (s.native_count or s.evidence != "not-presented"):
            yield "DISPLAY_EVIDENCE"
        if t.status == "busy" and (s.expired or not s.outstanding_evidence):
            yield "DISPLAY_EVIDENCE"
        if t.status == "stored-presented" and s.evidence != "presented":
            yield "DISPLAY_EVIDENCE"


def _wire_violations(s: _Observation, event: str, t: _Observation) -> Iterator[str]:
    request = "query" if event == "query-original-presentation-status" else "retry"
    wire = t.wire
    if wire is None or wire.reply_to != request:
        yield "DISPLAY_PARTIAL_WIRE"
        return
    unresolved = not s.evidence or not s.store_verifiable
    bounded_evidence = not s.expired and s.outstanding_evidence
    if unresolved and not bounded_evidence:
        if s.store_verifiable:
            if wire != _ArtifactWire("artifact.status", request, "offer-a", "proposal-a", True, "unknown"):
                yield "DISPLAY_PARTIAL_WIRE"
        elif wire != _ArtifactWire("error", request, code="unknown"):
            yield "DISPLAY_PARTIAL_WIRE"
