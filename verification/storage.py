"""Finite storage, revision, and custody models for the sync chapter."""

from collections.abc import Iterator
from dataclasses import dataclass, replace

from .contract import Model, Progress


def models() -> list[Model]:
    """List the independently explored storage and vault systems."""
    return [_manifest(), _copy(), _history(), _return(), _vault()]


def _manifest() -> Model:
    return Model(
        "storage-manifest", "sync", "One store, two pages, two snapshot identities.",
        _Manifest(), _manifest_steps, _manifest_violations,
        {
            "second-page-from-fixed-snapshot": lambda s: s.page == 2 and s.changed,
            "cross-pair-cursor-rejected": lambda s: s.outcome == "wrong-pair",
            "revoked-cursor-rejected": lambda s: s.outcome == "revoked",
            "expired-cursor-reopened": lambda s: s.opened == 2,
        },
        {
            "foreign-cursor": "MANIFEST_SCOPE",
            "reuse-revoked-cursor": "MANIFEST_SCOPE",
            "drifting-snapshot": "MANIFEST_STABILITY",
        },
        (Progress("manifest-next-page", lambda s: s.active and s.opened and s.valid,
                  lambda s: s.page == 2),),
    )


@dataclass(frozen=True)
class _Manifest:
    active: bool = True
    valid: bool = True
    changed: bool = False
    opened: int = 0
    page: int = 0
    snapshot_contents: int = 0
    result_contents: int = 0
    outcome: str = ""


def _manifest_steps(s: _Manifest, fault: str) -> Iterator[tuple[str, _Manifest]]:
    if s.active:
        yield "revoke-inventory-grant", replace(s, active=False)
    if not s.changed:
        yield "edit-source-inventory", replace(s, changed=True)
    if s.opened and s.valid:
        yield "expire-snapshot", replace(s, valid=False, page=0)
    if s.active and (s.opened == 0 or not s.valid and s.opened == 1):
        yield "open-inventory", replace(
            s, valid=True, page=1, opened=s.opened + 1,
            snapshot_contents=int(s.changed), result_contents=int(s.changed),
        )
    if s.opened:
        yield "try-foreign-cursor", replace(
            s, outcome="exposed-foreign" if fault == "foreign-cursor" else "wrong-pair",
        )
    if s.opened and s.valid:
        if s.active or fault == "reuse-revoked-cursor":
            contents = int(s.changed) if fault == "drifting-snapshot" else s.snapshot_contents
            yield "read-next-page", replace(s, page=2, result_contents=contents)
        else:
            yield "read-revoked-cursor", replace(s, outcome="revoked")


def _manifest_violations(s: _Manifest, event: str, t: _Manifest) -> Iterator[str]:
    if t.outcome == "exposed-foreign" or event == "read-next-page" and not s.active:
        yield "MANIFEST_SCOPE"
    if event == "read-next-page" and t.result_contents != s.snapshot_contents:
        yield "MANIFEST_STABILITY"


def _copy() -> Model:
    return Model(
        "storage-copy", "sync",
        "One immutable operation and two local versions, two chunks or inline.",
        _Copy(), _copy_steps, _copy_violations,
        {
            "inline-saved": lambda s: s.writes == 1 and s.mode == "inline",
            "chunked-saved": lambda s: s.writes == 1 and s.mode == "chunk",
            "gap-rejected": lambda s: s.probe == "gap",
            "bad-inline-rejected": lambda s: s.probe == "bad-inline",
            "bad-stage-rejected": lambda s: s.probe == "bad-stage",
            "foreign-source-rejected": lambda s: s.probe == "foreign",
            "read-without-current-grant-rejected": lambda s: s.probe == "read-denied",
            "wrong-version-rejected": lambda s: s.probe == "wrong-version",
            "commit-after-revocation-rejected": lambda s: s.probe == "save-denied",
            "stage-after-revocation-rejected": lambda s: s.probe == "stage-denied",
            "unknown-after-save-keeps-local": lambda s: s.outcome == "unknown" and s.writes == 1 and s.local,
            "lost-receipt-recovered": lambda s: s.recovered,
            "verified-loss-distinguished": lambda s: s.outcome == "missing",
            "release-after-readback": lambda s: not s.local and s.readback == 1,
            "new-local-version-kept": lambda s: s.readback == 1 and s.local_version == 2 and s.local,
        },
        {
            "ignore-integrity": "COPY_STAGE_EXACT",
            "accept-foreign-source": "COPY_STAGE_EXACT",
            "ignore-write-revocation": "COPY_WRITE_AUTH",
            "ignore-stage-revocation": "COPY_STAGE_AUTH",
            "stage-is-saved": "COPY_RECEIPT_DURABLE",
            "unknown-means-resubmit": "COPY_AT_MOST_ONCE",
            "public-metadata-is-read-grant": "COPY_READ_AUTH",
            "accept-wrong-readback": "COPY_READ_EXACT",
            "release-without-readback": "COPY_RELEASE_PROOF",
            "release-without-consent": "COPY_RELEASE_PROOF",
            "release-changed-version": "COPY_RELEASE_PROOF",
        },
        (
            Progress("recover-copy-receipt", _recoverable_copy, lambda s: s.outcome == "saved"),
            Progress("release-verified-copy", _releasable_copy, lambda s: not s.local),
        ),
    )


@dataclass(frozen=True)
class _Copy:
    stage_grant: bool = True
    write_grant: bool = True
    read_grant: bool = False
    online: bool = True
    mode: str = ""
    chunks: int = 0
    assembled: str = ""
    writes: int = 0
    remote: bool = False
    local: bool = True
    local_version: int = 1
    outcome: str = ""
    recovered: bool = False
    readback: int = 0
    consent: bool = False
    probe: str = ""


def _recoverable_copy(s: _Copy) -> bool:
    return s.writes > 0 and s.remote and s.read_grant and s.outcome in {"lost", "unknown"}


def _releasable_copy(s: _Copy) -> bool:
    return (
        s.outcome == "saved" and s.readback == 1 and s.local_version == 1
        and s.remote and s.read_grant and s.consent
    )


def _copy_steps(s: _Copy, fault: str) -> Iterator[tuple[str, _Copy]]:
    yield from _copy_environment(s)
    if not s.online:
        return
    yield from _copy_staging(s, fault)
    yield from _copy_application(s, fault)
    yield from _copy_readback(s, fault)


def _copy_environment(s: _Copy) -> Iterator[tuple[str, _Copy]]:
    yield "disconnect" if s.online else "reconnect", replace(s, online=not s.online)
    if s.stage_grant:
        yield "revoke-stage", replace(s, stage_grant=False)
    if s.write_grant:
        yield "revoke-write", replace(s, write_grant=False)
    yield "revoke-read" if s.read_grant else "grant-read", replace(
        s, read_grant=not s.read_grant, readback=0, consent=False,
    )
    if s.local and s.local_version == 1:
        yield "edit-local-after-selection", replace(s, local_version=2)
    if s.remote:
        yield "lose-stored-version", replace(s, remote=False, outcome="lost")


def _copy_staging(s: _Copy, fault: str) -> Iterator[tuple[str, _Copy]]:
    if s.assembled:
        return
    if not s.stage_grant and fault != "ignore-stage-revocation":
        yield "deny-stage-after-revocation", replace(s, probe="stage-denied")
        return
    if not s.mode:
        yield "stage-inline", replace(s, mode="inline", assembled="valid")
        yield "open-chunked", replace(s, mode="chunk")
        if fault == "ignore-integrity":
            yield "bad-inline-descriptor", replace(s, mode="inline", assembled="bad")
        else:
            yield "bad-inline-descriptor", replace(s, probe="bad-inline")
        if fault == "accept-foreign-source":
            yield "stage-foreign-source", replace(s, mode="inline", assembled="foreign")
        else:
            yield "stage-foreign-source", replace(s, probe="foreign")
    elif s.chunks < 2:
        yield f"append-chunk-{s.chunks}", replace(s, chunks=s.chunks + 1)
        yield "skip-offset", replace(s, probe="gap")
        if s.chunks:
            yield "retry-identical-first-chunk", s
    else:
        yield "validate-chunked", replace(s, assembled="valid")
        yield "commit-chunks-with-wrong-length", replace(s, probe="bad-stage")


def _copy_application(s: _Copy, fault: str) -> Iterator[tuple[str, _Copy]]:
    if s.assembled and s.writes == 0:
        if fault == "stage-is-saved":
            yield "stage-ack-as-save", replace(s, outcome="saved")
        if s.write_grant or fault == "ignore-write-revocation":
            yield "save-and-lose-receipt", replace(s, writes=1, remote=True, outcome="lost")
            yield "save-and-deliver-receipt", replace(s, writes=1, remote=True, outcome="saved")
        else:
            yield "deny-save-after-revocation", replace(s, probe="save-denied")
    if s.read_grant and s.outcome in {"lost", "unknown"}:
        yield "original-status-cannot-supply-record", replace(s, outcome="unknown")
        if s.remote and s.writes:
            yield "original-status-recovers-save", replace(s, outcome="saved", recovered=True)
        elif s.writes:
            yield "original-status-verifies-loss", replace(s, outcome="missing")
    if (
        s.outcome == "unknown" and s.writes == 1 and s.write_grant
        and s.remote and fault == "unknown-means-resubmit"
    ):
        yield "resubmit-after-unknown", replace(s, writes=2, outcome="saved")
    if s.outcome == "saved" and s.writes:
        yield "same-operation-returns-same-receipt", s


def _copy_readback(s: _Copy, fault: str) -> Iterator[tuple[str, _Copy]]:
    if s.outcome != "saved" or not s.remote:
        return
    if s.read_grant or fault == "public-metadata-is-read-grant":
        yield "retrieve-original-version", replace(s, readback=1)
        if fault == "accept-wrong-readback":
            yield "accept-newer-version-as-proof", replace(s, readback=2)
        else:
            yield "reject-newer-version-as-proof", replace(s, probe="wrong-version")
    else:
        yield "deny-read-without-read-grant", replace(s, probe="read-denied")
    if s.local and s.read_grant and not s.consent:
        yield "confirm-specific-local-release", replace(s, consent=True)
    if not s.local or not s.read_grant:
        return
    version = s.local_version == 1 or fault == "release-changed-version"
    readback = s.readback == 1 or fault == "release-without-readback"
    consent = s.consent or fault == "release-without-consent"
    if version and readback and consent:
        yield "release-local-copy", replace(s, local=False)


def _copy_violations(s: _Copy, event: str, t: _Copy) -> Iterator[str]:
    if t.assembled and t.assembled != "valid":
        yield "COPY_STAGE_EXACT"
    staging_changed = (s.mode, s.chunks, s.assembled) != (t.mode, t.chunks, t.assembled)
    if staging_changed and not s.stage_grant:
        yield "COPY_STAGE_AUTH"
    if t.writes > s.writes and not s.write_grant:
        yield "COPY_WRITE_AUTH"
    if t.writes > 1 or s.outcome == "unknown" and t.writes != s.writes:
        yield "COPY_AT_MOST_ONCE"
    if t.outcome == "saved" and (not t.remote or t.writes != 1):
        yield "COPY_RECEIPT_DURABLE"
    if event == "retrieve-original-version" and not s.read_grant:
        yield "COPY_READ_AUTH"
    if t.readback == 2:
        yield "COPY_READ_EXACT"
    if s.local and not t.local:
        if not _releasable_copy(s):
            yield "COPY_RELEASE_PROOF"
        if s.remote != t.remote:
            yield "COPY_RELEASE_LOCAL"


def _history() -> Model:
    return Model(
        "storage-and-vault-history", "sync",
        "Two writers sharing one base, one local branch each and one resolution.",
        _History(), _history_steps, _history_violations,
        {
            "offline-update-conflict": lambda s: s.conflict and set(s.heads) == {"put-A", "put-B"},
            "offline-delete-conflict": lambda s: s.conflict and set(s.heads) == {"put-A", "delete-B"},
            "reverse-conflict-detected": lambda s: s.conflict_direction == "B→A",
            "explicit-delete-accepted": lambda s: s.heads == ("delete-B", "delete-B"),
            "unconfirmed-delete-denied": lambda s: s.denial == "delete",
            "excluded-branch-denied": lambda s: s.denial == "excluded",
            "confirmed-resolution": lambda s: s.heads == ("resolved", "resolved"),
        },
        {
            "last-arrival-wins": "SYNC_DIVERGENCE",
            "delete-without-confirmation": "SYNC_DELETE_CONSENT",
            "exclude-deletes": "SYNC_EXCLUSION",
            "resolve-without-confirmation": "SYNC_RESOLUTION",
        },
        (
            Progress("resolve-divergence", lambda s: s.conflict and s.heads[0] != s.heads[1],
                     lambda s: s.heads == ("resolved", "resolved")),
        ),
    )


@dataclass(frozen=True)
class _History:
    heads: tuple[str, str] = ("base", "base")
    retained: frozenset[str] = frozenset({"base"})
    excluded: bool = False
    connected: bool = False
    delete_confirmation: bool = False
    resolution_confirmation: bool = False
    conflict: bool = False
    conflict_direction: str = ""
    denial: str = ""


def _history_steps(s: _History, fault: str) -> Iterator[tuple[str, _History]]:
    yield from _history_environment(s, fault)
    if s.connected:
        yield from _history_exchange(s, fault)


def _history_environment(s: _History, fault: str) -> Iterator[tuple[str, _History]]:
    yield "reconnect-writers" if not s.connected else "partition-writers", replace(
        s, connected=not s.connected,
    )
    if s.excluded:
        yield "reenable-object", replace(s, excluded=False)
    elif fault == "exclude-deletes":
        yield "exclude-object", replace(s, excluded=True, heads=("delete-B", "delete-B"))
    else:
        yield "exclude-object", replace(s, excluded=True)
    if not s.delete_confirmation:
        yield "confirm-exact-deletion", replace(s, delete_confirmation=True)
    if not s.connected:
        if s.heads[0] == "base":
            yield "edit-A-offline", _history_edit(s, 0, "put-A")
        if s.heads[1] == "base":
            yield "edit-B-offline", _history_edit(s, 1, "put-B")
            if s.delete_confirmation or fault == "delete-without-confirmation":
                yield "stage-delete-B-offline", _history_edit(s, 1, "delete-B")
            else:
                yield "deny-unconfirmed-delete", replace(s, denial="delete")


def _history_edit(s: _History, index: int, revision: str) -> _History:
    first, second = s.heads
    heads = (revision, second) if index == 0 else (first, revision)
    return replace(s, heads=heads, retained=s.retained | {revision}, resolution_confirmation=False)


def _history_exchange(s: _History, fault: str) -> Iterator[tuple[str, _History]]:
    first, second = s.heads
    if s.excluded:
        yield "deny-excluded-exchange", replace(s, denial="excluded")
        return
    if first == second:
        return
    for direction, source, target, index in (("A→B", first, second, 1), ("B→A", second, first, 0)):
        if source == "base":
            continue
        if target == "base" or fault == "last-arrival-wins":
            yield f"advance-{direction}", _history_edit(s, index, source)
        else:
            yield f"record-conflict-{direction}", replace(s, conflict=True, conflict_direction=direction)
    if s.conflict:
        if not s.resolution_confirmation:
            yield "confirm-both-competing-heads", replace(s, resolution_confirmation=True)
        if s.resolution_confirmation or fault == "resolve-without-confirmation":
            yield "resolve-conflicting-heads", replace(
                s, heads=("resolved", "resolved"), retained=s.retained | {"resolved"},
            )


def _history_violations(s: _History, event: str, t: _History) -> Iterator[str]:
    if not s.retained <= t.retained:
        yield "SYNC_RETAIN"
    if event.startswith("advance-"):
        receiver = 1 if event == "advance-A→B" else 0
        if s.heads[receiver] != "base":
            yield "SYNC_DIVERGENCE"
    if "delete-B" in t.retained - s.retained and not s.delete_confirmation:
        yield "SYNC_DELETE_CONSENT"
    if event == "exclude-object" and (s.heads != t.heads or s.retained != t.retained):
        yield "SYNC_EXCLUSION"
    if event == "resolve-conflicting-heads" and not s.resolution_confirmation:
        yield "SYNC_RESOLUTION"


def _return() -> Model:
    return Model(
        "storage-return", "sync",
        "One imported predecessor, one competing origin revision, one sibling object.",
        _Return(), _return_steps, _return_violations,
        {
            "valid-return-read-both-versions": lambda s: s.read == frozenset({"base", "new"}),
            "sibling-updated-independently": lambda s: s.applied and s.sibling == 2,
            "read-did-not-start-return": lambda s: s.local_view and not s.applied,
            "base-conflict-rejected": lambda s: s.denial == "conflict",
            "authority-revoked-after-queue": lambda s: s.denial == "denied" and s.queued,
            "wrong-pair-rejected": lambda s: s.denial == "wrong-pair",
            "incomplete-snapshot-rejected": lambda s: s.denial == "partial",
            "no-edit-rejected": lambda s: s.denial == "unchanged",
            "outcome-lost-then-reconciled": lambda s: s.outcome == "reconciled",
        },
        {
            "no-return-capability": "RETURN_SCOPE",
            "wrong-original-pair": "RETURN_SCOPE",
            "return-after-revocation": "RETURN_SCOPE",
            "allow-unapproved-edit": "RETURN_EDIT",
            "allow-partial-snapshot": "RETURN_EDIT",
            "ignore-stale-base": "RETURN_BASE",
            "discard-base-on-return": "RETURN_RETENTION",
            "omit-retention-proof": "RETURN_RETENTION",
        },
        (
            Progress("query-return-and-read-versions",
                     lambda s: s.applied and s.grant and s.outcome == "lost",
                     lambda s: s.outcome == "reconciled" and s.read == frozenset({"base", "new"})),
        ),
    )


@dataclass(frozen=True)
class _Return:
    imported: bool = False
    edit: bool = False
    local_view: bool = False
    queued: bool = False
    grant: bool = True
    head: str = "base"
    base_in_custody: bool = True
    retention_proof: bool = False
    applied: bool = False
    outcome: str = ""
    denial: str = ""
    sibling: int = 1
    read: frozenset[str] = frozenset()


def _return_steps(s: _Return, fault: str) -> Iterator[tuple[str, _Return]]:
    if not s.imported:
        yield "receive-original-version-and-receipt", replace(s, imported=True)
    if s.imported and not s.edit:
        yield "approve-actual-edit", replace(s, edit=True)
    if s.imported and not s.local_view:
        yield "open-imported-local-view", replace(s, local_view=True)
    if s.imported and not s.queued:
        yield "queue-return-request", replace(s, queued=True)
    if s.grant:
        yield "revoke-original-pair-grant", replace(s, grant=False)
    if s.head == "base":
        yield "competing-update-at-origin", replace(s, head="competing")
    if s.sibling == 1:
        yield "advance-sibling-object", replace(s, sibling=2)
    if s.queued and not s.applied:
        yield from _return_receive(s, fault)
    if s.applied and s.grant:
        if s.outcome == "lost":
            yield "query-original-return", replace(s, outcome="reconciled")
        if s.outcome == "reconciled":
            yield "retrieve-returned-version", replace(s, read=s.read | {"new"})
            if s.base_in_custody and s.retention_proof:
                yield "retrieve-retained-base", replace(s, read=s.read | {"base"})


def _return_receive(s: _Return, fault: str) -> Iterator[tuple[str, _Return]]:
    denial = _return_denial(s, fault)
    if denial:
        yield f"reject-return-{denial}", replace(s, denial=denial)
        return
    result = replace(
        s, applied=True, head="new", outcome="lost",
        base_in_custody=fault != "discard-base-on-return",
        retention_proof=fault != "omit-retention-proof",
    )
    yield "apply-return", result
    for action, ignored_guard, rejection in (
        ("wrong-pair", "wrong-original-pair", "wrong-pair"),
        ("unnegotiated", "no-return-capability", "unsupported"),
        ("partial", "allow-partial-snapshot", "partial"),
    ):
        if fault == ignored_guard:
            yield f"apply-return-{action}", result
        else:
            yield f"reject-return-{action}", replace(s, denial=rejection)


def _return_denial(s: _Return, fault: str) -> str:
    if not s.grant and fault != "return-after-revocation":
        return "denied"
    if s.head != "base" and fault != "ignore-stale-base":
        return "conflict"
    if not s.edit and fault != "allow-unapproved-edit":
        return "unchanged"
    return ""


def _return_violations(s: _Return, event: str, t: _Return) -> Iterator[str]:
    if event == "open-imported-local-view" and (s.queued != t.queued or s.applied != t.applied):
        yield "RETURN_VIEW_LOCAL"
    if not s.applied and t.applied:
        if not s.grant or event in {"apply-return-unnegotiated", "apply-return-wrong-pair"}:
            yield "RETURN_SCOPE"
        if not s.edit or event == "apply-return-partial":
            yield "RETURN_EDIT"
        if s.head != "base":
            yield "RETURN_BASE"
        if not t.base_in_custody or not t.retention_proof:
            yield "RETURN_RETENTION"
        if s.sibling != t.sibling:
            yield "RETURN_OBJECT_BOUNDARY"


def _vault() -> Model:
    return Model(
        "vault-custody", "sync",
        "One proxy action, one copy direction, two credential revisions, one delivery.",
        _Vault(), _vault_steps, _vault_violations,
        {
            "use-with-proxy-only": lambda s: s.effects == 1 and s.policy == "proxy",
            "proxy-copy-denied": lambda s: s.denial == "copy-policy" and s.policy == "proxy",
            "reverse-delivery-denied": lambda s: s.denial == "direction",
            "unprotected-delivery-denied": lambda s: s.denial == "channel",
            "changed-credential-denied": lambda s: s.denial == "stale-version",
            "revoked-after-stage-denied": lambda s: s.staged and s.denial == "copy-policy",
            "protected-copy-and-verify": lambda s: s.verified and s.copied_version > 0,
            "query-uncertain-use": lambda s: s.use_result == "uncertain",
            "verified-not-a-use-grant": lambda s: s.verified and s.denial == "use-policy",
            "wrong-proxy-action-denied": lambda s: s.denial == "action",
            "ordinary-event-is-opaque": lambda s: s.public_event == "operation-id",
        },
        {
            "proxy-implies-copy": "VAULT_COPY_AUTH",
            "copy-in-reverse-direction": "VAULT_COPY_AUTH",
            "allow-unprotected-delivery": "VAULT_CHANNEL",
            "commit-after-revocation": "VAULT_COPY_AUTH",
            "commit-stale-delivery": "VAULT_EXACT_VERSION",
            "copy-implies-use": "VAULT_USE_AUTH",
            "use-outside-action-scope": "VAULT_USE_AUTH",
            "retry-uncertain-use": "VAULT_USE_ONCE",
            "publish-secret-marker": "VAULT_PUBLIC_METADATA",
            "expose-value-on-custody-verification": "VAULT_PUBLIC_METADATA",
            "status-without-disclosure": "VAULT_STATUS_AUTH",
            "verify-implies-use": "VAULT_USE_AUTH",
        },
        (
            Progress("vault-verify-saved-copy",
                     lambda s: s.copied_version and s.policy in {"copy", "both"} and not s.excluded,
                     lambda s: s.verified),
            Progress("vault-query-uncertain-use",
                     lambda s: s.use_result == "lost" and _can_query_use(s),
                     lambda s: s.use_result == "uncertain"),
        ),
    )


@dataclass(frozen=True)
class _Vault:
    policy: str = "proxy"
    excluded: bool = False
    online: bool = True
    credential_version: int = 1
    staged: int = 0
    copied_version: int = 0
    use_intent_version: int = 0
    effects: int = 0
    use_result: str = ""
    verified: bool = False
    public_event: str = ""
    denial: str = ""


def _vault_steps(s: _Vault, fault: str) -> Iterator[tuple[str, _Vault]]:
    yield from _vault_policy(s)
    if not s.online:
        return
    yield from _vault_delivery(s, fault)
    yield from _vault_proxy(s, fault)
    marker = "protected-data" if fault == "publish-secret-marker" else "operation-id"
    yield "notify-without-performing-operation", replace(s, public_event=marker)


def _vault_policy(s: _Vault) -> Iterator[tuple[str, _Vault]]:
    yield "disconnect-custodians" if s.online else "reconnect-custodians", replace(
        s, online=not s.online,
    )
    if s.policy == "proxy":
        yield "approve-copy-without-proxy", replace(s, policy="copy")
        yield "approve-copy-alongside-proxy", replace(s, policy="both")
    if s.policy != "revoked":
        yield "revoke-vault-consent", replace(s, policy="revoked")
    if not s.excluded:
        yield "exclude-item", replace(s, excluded=True)
    if s.credential_version == 1:
        yield "rotate-credential", replace(s, credential_version=2)


def _vault_delivery(s: _Vault, fault: str) -> Iterator[tuple[str, _Vault]]:
    allowed = s.policy in {"copy", "both"} and not s.excluded
    if not s.staged:
        staged = replace(s, staged=s.credential_version)
        if allowed or (fault == "proxy-implies-copy" and s.policy == "proxy"):
            yield "stage-forward-protected-delivery", staged
        else:
            yield "deny-stage-without-copy-consent", replace(s, denial="copy-policy")
        if allowed:
            if fault == "copy-in-reverse-direction":
                yield "stage-reverse-delivery", staged
            else:
                yield "deny-reverse-delivery", replace(s, denial="direction")
            if fault == "allow-unprotected-delivery":
                yield "stage-unprotected-delivery", staged
            else:
                yield "deny-unprotected-delivery", replace(s, denial="channel")
    elif not s.copied_version:
        if not allowed and fault != "commit-after-revocation":
            yield "deny-commit-after-policy-change", replace(s, denial="copy-policy")
        elif s.staged != s.credential_version and fault != "commit-stale-delivery":
            yield "deny-stale-delivery", replace(s, denial="stale-version")
        else:
            yield "verify-and-commit-protected-copy", replace(s, copied_version=s.staged)
    if s.copied_version and allowed:
        marker = "protected-data" if fault == "expose-value-on-custody-verification" else "operation-id"
        yield "verify-custody-by-exact-receipt", replace(s, verified=True, public_event=marker)


def _vault_proxy(s: _Vault, fault: str) -> Iterator[tuple[str, _Vault]]:
    allowed = _can_query_use(s)
    if fault == "copy-implies-use" and s.policy == "copy":
        allowed = True
    if fault == "verify-implies-use" and s.verified:
        allowed = True
    if not s.use_intent_version and allowed:
        yield "queue-scoped-action", replace(s, use_intent_version=s.credential_version)
    if allowed and not s.effects:
        if fault == "use-outside-action-scope":
            yield "perform-unapproved-action", replace(s, effects=1, use_result="lost")
        else:
            yield "deny-unapproved-action", replace(s, denial="action")
    if s.use_intent_version and not s.effects and allowed:
        if s.use_intent_version == s.credential_version:
            yield "perform-use-and-lose-outcome", replace(s, effects=1, use_result="lost")
        else:
            yield "deny-use-stale-credential", replace(s, denial="stale-version")
    if not allowed:
        yield "deny-use-without-proxy-consent", replace(s, denial="use-policy")
    if s.use_result == "lost" and (_can_query_use(s) or fault == "status-without-disclosure"):
        yield "query-use-outcome", replace(s, use_result="uncertain")
    if s.use_result == "uncertain" and fault == "retry-uncertain-use":
        yield "perform-use-again", replace(s, effects=2)


def _can_query_use(s: _Vault) -> bool:
    return s.policy in {"proxy", "both"} and not s.excluded


def _vault_violations(s: _Vault, event: str, t: _Vault) -> Iterator[str]:
    if t.staged != s.staged or t.copied_version != s.copied_version:
        if s.excluded or s.policy not in {"copy", "both"} or event == "stage-reverse-delivery":
            yield "VAULT_COPY_AUTH"
        if event == "stage-unprotected-delivery":
            yield "VAULT_CHANNEL"
        if t.copied_version and t.copied_version != s.credential_version:
            yield "VAULT_EXACT_VERSION"
    if t.effects > s.effects and event != "perform-use-again":
        if (
            not _can_query_use(s) or s.use_intent_version != s.credential_version
            or event == "perform-unapproved-action"
        ):
            yield "VAULT_USE_AUTH"
    if t.effects > 1 or event == "query-use-outcome" and s.effects != t.effects:
        yield "VAULT_USE_ONCE"
    if event == "query-use-outcome" and not _can_query_use(s):
        yield "VAULT_STATUS_AUTH"
    if t.public_event not in {"", "operation-id"}:
        yield "VAULT_PUBLIC_METADATA"
    if event == "exclude-item" and t.copied_version != s.copied_version:
        yield "VAULT_EXCLUSION"
