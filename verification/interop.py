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
        "One terminal result, three raw octets, two page capacities and one projection change.",
        _Paging(), _paging_steps, _paging_violations,
        {
            "unpaged-size-notice": lambda s: s.notice and not s.complete,
            "exact-recovery-after-loss": lambda s: s.complete and s.retried,
            "new-source-revision-does-not-change-result": lambda s: s.complete and s.source_revision == 2,
            "projection-change-discards-prefix": lambda s: s.discarded == "projection",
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
            "assemble-out-of-order": "PAGING_CONTIGUOUS",
        },
        (
            Progress("finish-lost-page-under-current-authority",
                     lambda s: s.lost_offset >= 0 and s.grant and s.projection == 1,
                     lambda s: s.complete and s.retried),
        ),
    )


# The immutable total includes a synthetic multi-byte character.
_TERMINAL = (195, 169, 33)
_UPDATED_SOURCE = (195, 159, 63)


@dataclass(frozen=True)
class _Page:
    offset: int
    octets: tuple[int, ...]


@dataclass(frozen=True)
class _Paging:
    grant: bool = True
    projection: int = 1
    source_revision: int = 1
    online: bool = True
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
    if s.online:
        pending = s.in_flight and s.in_flight.offset == len(s.prefix)
        yield "disconnect-and-lose-page", replace(
            s, online=False, in_flight=None, lost_offset=len(s.prefix) if pending else s.lost_offset,
        )
    else:
        yield "reauthenticate-binding", replace(s, online=True)


def _discard_paging(s: _Paging, *, revoke: bool, fault: str) -> _Paging:
    authority = replace(s, grant=False) if revoke else replace(s, projection=2)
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
    if not s.grant or s.projection != 1:
        return
    if not s.fits_minimum:
        yield "reject-binding-that-cannot-fit-minimum-page", replace(s, result="unsupported")
        return
    if fault == "unpaged-truncates" and not s.complete:
        yield "unpaged-terminal-status", replace(s, complete=True, prefix=_TERMINAL[:1])
    else:
        executions = 2 if fault == "retry-executes-again" and s.lost_offset >= 0 else s.executions
        yield "unpaged-terminal-status", replace(s, notice=True, executions=executions)
    if not s.notice:
        return
    yield "read-beyond-exact-total", replace(s, result="invalid-offset")
    if s.complete:
        yield "read-at-exact-total", replace(s, result="exact-end")
    elif s.in_flight is None:
        yield from _queue_paging_read(s, fault)


def _queue_paging_read(s: _Paging, fault: str) -> Iterator[tuple[str, _Paging]]:
    offset = len(s.prefix)
    data = _TERMINAL
    if fault == "read-latest-instead-of-terminal-reference" and s.source_revision == 2:
        data = _UPDATED_SOURCE
    for capacity in (1, 2):
        page = _Page(offset, data[offset:offset + capacity])
        yield f"request-offset-{offset}-cap-{capacity}", replace(s, in_flight=page)
    if offset == 0:
        yield "receive-offset-one-before-zero", replace(s, in_flight=_Page(1, _TERMINAL[1:2]))


def _paging_consume(s: _Paging, fault: str) -> Iterator[tuple[str, _Paging]]:
    page = s.in_flight
    if page is None:
        return
    if not s.grant and fault != "deliver-after-revocation":
        return
    if s.projection != 1 and fault != "continue-old-projection":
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


def _paging_violations(s: _Paging, event: str, t: _Paging) -> Iterator[str]:
    if t.executions != 1:
        yield "PAGING_READ_ONLY"
    if t.complete and t.prefix != _TERMINAL:
        yield "PAGING_NO_TRUNCATION"
    if event == "accept-page" and s.in_flight:
        page = s.in_flight
        if not s.grant or s.projection != 1:
            yield "PAGING_AUTHORITY"
        if page.offset != len(s.prefix):
            yield "PAGING_CONTIGUOUS"
        if page.octets != _TERMINAL[page.offset:page.offset + len(page.octets)]:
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
        },
        (
            Progress("select-second-record-on-current-host",
                     lambda s: s.offer is not None and s.offer.host == s.host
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
    intent: _Intent | None = None
    pointed: str = ""
    pointed_offer: int = 0
    views: tuple[str, str] = ("live-7", "live-7")
    result: str = ""


def _target_steps(s: _Targets, fault: str) -> Iterator[tuple[str, _Targets]]:
    yield from _target_environment(s, fault)
    if s.authorized and s.offer and s.offer.host == s.host and s.offer.revision == s.revision:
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
        offer = _Offer(identity, s.host, s.revision, f"parent-{identity}", aliases)
        yield "issue-current-host-offer", replace(s, offers=identity, offer=offer)


def _commit_target(s: _Targets, fault: str) -> Iterator[tuple[str, _Targets]]:
    attempt = s.intent
    if attempt is None:
        return
    rejection = _target_rejection(s, attempt, fault)
    if rejection:
        yield f"reject-target-{rejection}", replace(s, result=rejection)
        return
    records = {alias: record for record, alias in attempt.offer.record_aliases}
    # The pointer mutant treats a raw record reference as though it were an alias.
    node = records.get(attempt.alias, attempt.alias)
    yield "commit-offered-point", replace(s, pointed=node, pointed_offer=attempt.offer.identity)


def _target_rejection(s: _Targets, attempt: _Intent, fault: str) -> str:
    if not s.authorized and fault != "commit-after-semantic-revocation":
        return "revoked"
    if attempt.offer.host != s.host and fault != "accept-cross-host-alias":
        return "foreign-host"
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
    if t.revision == 2 and t.views != ("unavailable", "unavailable"):
        yield "TARGET_MISSING_DATA"


def _observation() -> Model:
    return Model(
        "interop-stored-native-observation", "presentation",
        "One accepted artifact, one independently authorized local storage read and one native attempt.",
        _Observation(), _observation_steps, _observation_violations,
        {
            "busy-before-observation-deadline": lambda s: s.status == "busy",
            "native-commit-lost-callback-remains-unknown": lambda s: s.native_count == 1 and s.status == "unknown",
            "stored-recovered-with-presentation-unknown": lambda s: s.recovered and s.status == "unknown",
            "identical-retry-without-redisplay": lambda s: s.retold and s.status == "unknown" and s.native_count == 1,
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
        },
        (
            Progress("recover-stored-while-native-outcome-unknown",
                     lambda s: s.stored and s.expired and s.evidence == ""
                     and s.original_read and s.storage_read and s.native_count == 1,
                     lambda s: s.recovered and s.status == "unknown"),
            Progress("read-original-receipt-after-evidence",
                     lambda s: s.stored and s.evidence == "presented" and s.original_read,
                     lambda s: s.status == "stored-presented"),
        ),
    )


@dataclass(frozen=True)
class _Observation:
    stored: bool = False
    native_count: int = 0
    native_invalidated: bool = False
    outstanding_evidence: bool = True
    expired: bool = False
    evidence: str = ""
    original_read: bool = True
    storage_read: bool = True
    successor: bool = False
    recovered: bool = False
    retold: bool = False
    status: str = ""


def _observation_steps(s: _Observation, fault: str) -> Iterator[tuple[str, _Observation]]:
    yield from _observation_environment(s, fault)
    if s.stored and s.storage_read:
        yield "read-stored-artifact-through-authorized-local-path", replace(s, recovered=True)
    if s.stored and not s.original_read:
        yield "deny-original-presentation-status", replace(s, status="original-denied")
    if s.stored and s.original_read:
        yield "query-original-presentation-status", _lookup_observation(s, fault)
        duplicate = _lookup_observation(s, fault)
        if fault == "redisplay-on-identical-retry" and s.native_count == 1:
            duplicate = replace(duplicate, native_count=2)
        yield "retry-identical-proposal", replace(duplicate, retold=True)
    if s.stored and s.successor:
        disclosure = "stored-presented" if fault == "successor-inherits-receipt" else "successor-denied"
        yield "successor-queries-original-proposal", replace(s, status=disclosure)


def _observation_environment(s: _Observation, fault: str) -> Iterator[tuple[str, _Observation]]:
    if not s.stored and not s.expired:
        yield "store-complete-artifact", replace(s, stored=True)
    if s.stored and s.native_count == 0 and not s.native_invalidated and not s.expired:
        yield "native-commit-without-observation", replace(s, native_count=1)
    if s.native_count == 1 and not s.evidence:
        action = "recover-authoritative-native-evidence" if s.expired else "observe-native-commit"
        yield action, replace(s, evidence="presented")
    if s.stored and not s.expired:
        stored = s.stored and fault != "discard-stored-fact-on-observation-loss"
        yield "observation-bound-ends", replace(s, expired=True, stored=stored, outstanding_evidence=False)
    if not s.successor:
        if s.native_count == 0:
            yield "hand-over-and-prove-native-commit-prevented", replace(
                s, successor=True, native_invalidated=True, evidence="not-presented",
                outstanding_evidence=False,
            )
        else:
            yield "hand-over-after-native-commit", replace(s, successor=True)
    if s.original_read:
        yield "revoke-original-receipt-access", replace(s, original_read=False)
    if s.storage_read:
        yield "revoke-local-storage-access", replace(s, storage_read=False)


def _lookup_observation(s: _Observation, fault: str) -> _Observation:
    observed = s.evidence
    if observed == "presented":
        return replace(s, status="stored-presented")
    if observed == "not-presented" or fault == "infer-negative-from-missing-callback":
        return replace(s, status="stored-not-presented")
    if (not s.expired and s.outstanding_evidence) or fault == "busy-without-evidence-source":
        return replace(s, status="busy")
    count = 2 if fault == "restart-native-attempt-on-status" and s.native_count == 1 else s.native_count
    return replace(s, status="unknown", native_count=count)


def _observation_violations(s: _Observation, event: str, t: _Observation) -> Iterator[str]:
    if s.stored and not t.stored:
        yield "DISPLAY_STORAGE_INDEPENDENT"
    if t.native_count > s.native_count and event != "native-commit-without-observation":
        yield "DISPLAY_ONCE"
    if event == "successor-queries-original-proposal":
        if t.status != "successor-denied":
            yield "DISPLAY_ACCESS"
        return
    if event in {"query-original-presentation-status", "retry-identical-proposal"}:
        if t.status == "stored-not-presented" and (s.native_count or s.evidence != "not-presented"):
            yield "DISPLAY_EVIDENCE"
        if t.status == "busy" and (s.expired or not s.outstanding_evidence):
            yield "DISPLAY_EVIDENCE"
        if t.status == "stored-presented" and s.evidence != "presented":
            yield "DISPLAY_EVIDENCE"
