"""Finite models of Host authority, native delivery, and user's report workflow."""

from dataclasses import dataclass, replace
from enum import Enum, auto

from .contract import Model, Progress


def models() -> list[Model]:
    """Return the presentation and reporting verification obligations."""
    return [_desktop(), _artifacts(), _report_authority(), _report_delivery()]


def _desktop() -> Model:
    return Model(
        "host-desktop", "presentation",
        "Two agents, one marked work query, at most three desktop generations, "
        "one old offer, one reissued offer, and three native commits.",
        _Desktop(), _desktop_steps, _desktop_violations,
        {
            "shared-fallback": lambda s: not s.a_online and s.presenter == "B",
            "dedicated-offline": lambda s: s.dedicated and not s.a_online and not s.presenter,
            "explicit-handback": lambda s: s.reconnected and s.handoff == "explicit" and s.presenter == "A",
            "stale-same-agent": lambda s: s.answer == "stale" and s.presenter == "A",
            "landed": lambda s: s.answer == "landed:3",
            "partial-reconciled": lambda s: s.answer == "interrupted:1",
            "duplicate": lambda s: s.answer == "duplicate",
            "conflicting-offer-use": lambda s: s.answer == "conflict",
            "successor-denied": lambda s: s.answer == "receipt-denied" and s.consumed,
            "revoked-queued-receipt": lambda s: not s.receipt_grant and s.answer == "receipt-denied",
            "target-invalidated": lambda s: not s.target_current and s.answer == "interrupted:1",
            "work-after-switch": lambda s: s.answer == "work" and s.presenter == "B",
        },
        {
            "dedicated-fallback": "host.dedicated-offline",
            "reconnect-handback": "host.explicit-handback",
            "ignore-generation": "host.offer-generation",
            "skip-commit-check": "host.commit-authority",
            "consume-twice": "host.offer-once",
            "share-receipt": "host.receipt-scope",
            "send-queued-after-revoke": "host.receipt-scope",
            "skip-target-check": "host.commit-authority",
            "advertise-full-prefix": "host.receipt-prefix",
        },
        (Progress(
            "host-reconcile-interruption",
            lambda s: s.receipt_grant and s.consumed and s.completed == 1
            and (s.epoch != s.offer_epoch or not s.target_current),
            lambda s: s.answer == "interrupted:1",
        ),),
    )


@dataclass(frozen=True)
class _Desktop:
    dedicated: bool = False
    a_online: bool = True
    reconnected: bool = False
    presenter: str = "A"
    epoch: int = 0
    offer_epoch: int = -1
    consumed: bool = False
    completed: int = 0
    target_current: bool = True
    receipt_grant: bool = True
    handoff: str = ""
    answer: str = ""


def _desktop_steps(state, fault):
    yield from _presenter_steps(state, fault)
    yield from _offer_steps(state, fault)
    yield from _desktop_queries(state, fault)


def _presenter_steps(state, fault):
    if state.epoch == 0 and state.offer_epoch < 0 and not state.dedicated:
        yield "select-dedicated", replace(state, dedicated=True, epoch=1)
    if state.a_online and state.presenter == "A" and state.epoch < 3:
        fallback = "B" if not state.dedicated or fault == "dedicated-fallback" else ""
        yield "disconnect-a", replace(
            state, a_online=False, presenter=fallback, epoch=state.epoch + 1, answer="",
        )
    if not state.a_online:
        restore = state.presenter == "B" and fault == "reconnect-handback"
        presenter = "A" if restore else state.presenter
        yield "reconnect-a", replace(
            state, a_online=True, reconnected=True, presenter=presenter, answer="",
        )
    if state.a_online and state.presenter != "A" and state.epoch < 3:
        handback = state.presenter == "B"
        yield "handback" if handback else "select-a", replace(
            state, presenter="A", epoch=state.epoch + 1,
            handoff="explicit" if handback else "", answer="",
        )
    if state.presenter == "A" and not state.dedicated and state.epoch < 3:
        yield "select-b", replace(state, presenter="B", epoch=state.epoch + 1, answer="")
    if state.presenter == "A" and state.epoch < 3:
        yield "revoke-presentation", replace(
            state, presenter="", epoch=state.epoch + 1, answer="",
        )


def _offer_steps(state, fault):
    if state.consumed and state.target_current and state.completed < 3:
        yield "invalidate-native-target", replace(state, target_current=False)
    if state.presenter == "A" and state.offer_epoch < 0:
        yield "issue-offer", replace(state, offer_epoch=state.epoch)
    if state.presenter == "A" and 0 <= state.offer_epoch < state.epoch and not state.consumed:
        yield "issue-fresh-offer", replace(state, offer_epoch=state.epoch)
    if state.offer_epoch < 0 or state.presenter != "A":
        return
    current = state.offer_epoch == state.epoch
    if state.consumed:
        yield "retry-identical", replace(state, answer="duplicate")
        if fault == "consume-twice":
            yield "competing-proposal", replace(state, completed=0, answer="accepted")
        else:
            yield "competing-proposal", replace(state, answer="conflict")
    else:
        accepted = current or fault == "ignore-generation"
        yield "deliver-queued", replace(
            state, consumed=accepted, answer="accepted" if accepted else "stale",
        )


def _desktop_queries(state, fault):
    if state.consumed and state.completed < 3:
        authorized = state.presenter == "A" and state.epoch == state.offer_epoch
        if (authorized or fault == "skip-commit-check") and (state.target_current or fault == "skip-target-check"):
            yield "commit-native", replace(state, completed=state.completed + 1, answer="")
    if state.consumed:
        if state.receipt_grant:
            yield "revoke-receipt-grant", replace(state, receipt_grant=False, answer="")
        if state.a_online:
            allowed = state.receipt_grant or fault == "send-queued-after-revoke"
            answer = _action_receipt(state, fault) if allowed else "receipt-denied"
            yield "query-original", replace(state, answer=answer)
        granted = fault == "share-receipt"
        yield "query-by-b", replace(state, answer=_action_receipt(state, fault) if granted else "receipt-denied")
    if state.a_online:
        yield "query-work-a", replace(state, answer="work")


def _action_receipt(state, fault):
    if state.completed == 3:
        return "landed:3"
    if state.epoch == state.offer_epoch and state.target_current:
        return "busy"
    if fault == "advertise-full-prefix":
        return "landed:3"
    return f"interrupted:{state.completed}"


def _desktop_violations(before, event, after):
    if event == "disconnect-a" and before.dedicated and after.presenter:
        yield "host.dedicated-offline"
    if event == "reconnect-a" and after.presenter != before.presenter:
        yield "host.explicit-handback"
    if event == "deliver-queued" and after.consumed and before.offer_epoch != before.epoch:
        yield "host.offer-generation"
    if after.completed > before.completed:
        if (
            event != "commit-native" or before.presenter != "A"
            or before.offer_epoch != before.epoch or not before.target_current
        ):
            yield "host.commit-authority"
    if before.consumed and (
        not after.consumed or after.completed < before.completed
        or event == "competing-proposal" and after.answer != "conflict"
    ):
        yield "host.offer-once"
    if event == "query-by-b" or (event == "query-original" and not before.receipt_grant):
        if after.answer != "receipt-denied":
            yield "host.receipt-scope"
    if event == "query-original" and ":" in after.answer:
        result, count = after.answer.split(":")
        if int(count) != before.completed or (result == "landed") != (before.completed == 3):
            yield "host.receipt-prefix"


class _ArtifactForm(Enum):
    CREATE = auto()
    REFERENCE = auto()
    INTERACTIVE = auto()
    MIXED = auto()
    CROSS_STORE = auto()
    EXECUTABLE = auto()
    WRONG_VERSION = auto()


@dataclass(frozen=True)
class _Artifact:
    form: _ArtifactForm | None = None
    module_revision: int = 0
    view_revision: int = 0
    earlier_view: bool = False
    observed_revision: int = 0
    interactive_grant: bool = False
    authority: bool = True
    staged_revision: int = 0
    module_saved: bool = False
    view_saved: bool = False
    native_commit: bool = False
    stored_receipt: bool = False
    presented_receipt: bool = False
    last: str = ""


def _artifacts() -> Model:
    return Model(
        "host-artifacts", "presentation",
        "One module, one retained prior view, one active proposal at a time, "
        "two revisions. Grant and authority can change independently.",
        _Artifact(), _artifact_steps, _artifact_violations,
        {
            "create-and-present": lambda s: s.form is _ArtifactForm.CREATE and s.stored_receipt and s.presented_receipt,
            "reference-update": lambda s: s.earlier_view and s.view_saved and s.observed_revision == 2,
            "saved-without-presentation": lambda s: s.stored_receipt and not s.presented_receipt,
            "memory-only-presentation": lambda s: not s.stored_receipt and s.presented_receipt,
            "interactive-admitted": lambda s: s.form is _ArtifactForm.INTERACTIVE,
            "mixed-rejected": lambda s: s.last == "denied-mixed",
            "cross-store-rejected": lambda s: s.last == "denied-cross_store",
            "interactive-rejected": lambda s: s.last == "denied-interactive",
            "executable-rejected": lambda s: s.last == "denied-executable",
            "version-rejected": lambda s: s.last == "denied-wrong_version",
            "revision-conflict": lambda s: s.last == "stale",
        },
        {
            "accept-mixed": "host.artifact-form",
            "ignore-original-store": "host.artifact-source",
            "ignore-interactive-grant": "host.artifact-interactive",
            "accept-executable": "host.artifact-declarative",
            "ignore-format-version": "host.artifact-format",
            "write-through-reference": "host.artifact-no-copy",
            "commit-old-revision": "host.artifact-revision",
            "assume-stored": "host.artifact-stored-evidence",
            "assume-presented": "host.artifact-presented-evidence",
        },
        (Progress(
            "host-recover-stored",
            lambda s: s.view_saved and not s.authority and not s.stored_receipt,
            lambda s: s.stored_receipt,
        ),),
    )


def _artifact_steps(state, fault):
    if state.authority:
        yield "lose-authority", replace(state, authority=False)
    else:
        yield "restore-authority", replace(state, authority=True)
    if not state.form and state.authority:
        yield from _stage_artifacts(state, fault)
    if state.form:
        yield from _materialize_artifact(state, fault)
    if state.module_revision == 1 and state.module_saved:
        yield "edit-original", replace(state, module_revision=2)
    if state.earlier_view and state.view_saved and state.authority:
        yield "refresh-both-views", replace(state, observed_revision=state.module_revision)


def _stage_artifacts(state, fault):
    if not state.interactive_grant:
        yield "grant-interactive", replace(state, interactive_grant=True)
    for form in _ArtifactForm:
        accepted = _allows_artifact(state, form, fault)
        name = form.name.lower()
        if accepted:
            yield f"offer-{name}", replace(
                state, form=form, staged_revision=state.module_revision, last="",
            )
        else:
            yield f"offer-{name}", replace(state, last=f"denied-{name}")


def _allows_artifact(state, form, fault):
    if form is _ArtifactForm.CREATE:
        return state.module_revision == 0
    if form is _ArtifactForm.REFERENCE:
        return state.module_saved
    if form is _ArtifactForm.INTERACTIVE:
        return state.module_saved and (state.interactive_grant or fault == "ignore-interactive-grant")
    if form is _ArtifactForm.MIXED:
        return fault == "accept-mixed"
    if form is _ArtifactForm.CROSS_STORE:
        return fault == "ignore-original-store"
    if form is _ArtifactForm.EXECUTABLE:
        return fault == "accept-executable"
    return fault == "ignore-format-version"


def _materialize_artifact(state, fault):
    current = state.staged_revision == state.module_revision
    if state.authority and state.form is _ArtifactForm.CREATE and not state.module_saved:
        yield "persist-module", replace(state, module_saved=True, module_revision=1, staged_revision=1)
    if state.authority and not state.view_saved:
        if state.form is _ArtifactForm.CREATE or current or fault == "commit-old-revision":
            yield "persist-view", replace(state, view_saved=True, view_revision=state.staged_revision)
            if not state.native_commit:
                yield "show-native", replace(state, native_commit=True)
        else:
            yield "report-stale-reference", replace(state, last="stale")
        if state.form in (_ArtifactForm.REFERENCE, _ArtifactForm.INTERACTIVE) and fault == "write-through-reference":
            yield "persist-reference-copy", replace(state, module_revision=2)
    if state.authority and state.view_saved and not state.native_commit:
        if state.view_revision == state.module_revision:
            yield "show-saved-view", replace(state, native_commit=True)
        else:
            yield "revalidate-saved-view", replace(state, view_revision=state.module_revision)
    yield "reconcile-receipt", replace(
        state,
        stored_receipt=(state.view_saved and state.module_saved) or fault == "assume-stored",
        presented_receipt=state.native_commit or fault == "assume-presented",
    )
    if state.form is _ArtifactForm.CREATE and state.module_saved and state.view_saved:
        yield "offer-next-view", _Artifact(
            module_revision=state.module_revision,
            earlier_view=True,
            interactive_grant=state.interactive_grant,
            authority=state.authority,
            module_saved=True,
        )


def _artifact_violations(before, event, after):
    if before.form is None and after.form is not None:
        if after.form is _ArtifactForm.MIXED:
            yield "host.artifact-form"
        if after.form is _ArtifactForm.CROSS_STORE:
            yield "host.artifact-source"
        if after.form is _ArtifactForm.INTERACTIVE and not before.interactive_grant:
            yield "host.artifact-interactive"
        if after.form is _ArtifactForm.EXECUTABLE:
            yield "host.artifact-declarative"
        if after.form is _ArtifactForm.WRONG_VERSION:
            yield "host.artifact-format"
    if before.form in (_ArtifactForm.REFERENCE, _ArtifactForm.INTERACTIVE):
        if after.module_revision != before.module_revision and event != "edit-original":
            yield "host.artifact-no-copy"
        if event in ("persist-view", "show-native") and before.staged_revision != before.module_revision:
            yield "host.artifact-revision"
    if after.stored_receipt and not (after.module_saved and after.view_saved):
        yield "host.artifact-stored-evidence"
    if after.presented_receipt and not after.native_commit:
        yield "host.artifact-presented-evidence"


def _report_authority() -> Model:
    return Model(
        "host-report-authority", "reporting",
        "Two presenters, a fixed authenticated channel, three epochs, "
        "one attempt ID per fresh reporting authority, and one native draft.",
        _ReportAuthority(), _report_authority_steps, _report_authority_violations,
        {
            "reject-delayed-a": lambda s: s.via_b and s.epoch == 2 and s.presenter == "A" and s.answer == "denied",
            "accept-fresh-a": lambda s: s.epoch == 2 and s.presenter == "A" and s.draft_epoch == 2,
            "reject-pending-after-revoke": lambda s: not s.presenter and s.answer == "denied",
            "draft-independent": lambda s: not s.presenter and s.draft_epoch == -2,
            "prevent-overwrite": lambda s: s.answer == "busy",
            "proposal-conflict": lambda s: s.answer == "conflict",
        },
        {
            "reuse-old-authority": "report.authority-epoch",
            "keep-revoked-proposal": "report.revoked-pending",
            "overwrite-draft": "report.draft-preserved",
            "ignore-proposal-conflict": "report.proposal-id",
        },
        (Progress(
            "report-local-draft-after-revocation",
            lambda s: not s.presenter and s.draft_epoch == -1,
            lambda s: s.draft_epoch == -2,
        ),),
    )


@dataclass(frozen=True)
class _ReportAuthority:
    presenter: str = "A"
    via_b: bool = False
    epoch: int = 0
    old_authority: int = -1
    current_authority: int = -1
    pending_epoch: int = -1
    draft_epoch: int = -1
    answer: str = ""


def _report_authority_steps(state, fault):
    yield from _report_presenter_changes(state, fault)
    yield from _report_proposal_admission(state, fault)
    if state.draft_epoch == -1:
        yield "open-local-draft", replace(state, draft_epoch=-2, answer="")
        if state.pending_epoch >= 0:
            yield "accept-suggestion", replace(state, draft_epoch=state.pending_epoch, answer="")
    else:
        yield "cancel-draft", replace(state, draft_epoch=-1, answer="")


def _report_presenter_changes(state, fault):
    if state.epoch == 2:
        return
    if state.presenter:
        pending = state.pending_epoch if fault == "keep-revoked-proposal" else -1
        yield "revoke-reporting", replace(
            state, presenter="", epoch=state.epoch + 1, pending_epoch=pending, answer="denied",
        )
    presenter = "B" if state.presenter == "A" else "A"
    yield "switch-presenter", replace(
        state, presenter=presenter, via_b=state.via_b or presenter == "B",
        epoch=state.epoch + 1, pending_epoch=-1, answer="",
    )


def _report_proposal_admission(state, fault):
    if state.presenter == "A":
        if state.old_authority < 0:
            yield "issue-first-authority", replace(state, old_authority=state.epoch)
        if state.current_authority != state.epoch:
            yield "issue-current-authority", replace(state, current_authority=state.epoch)
    for name, epoch in (("first-authority", state.old_authority), ("latest-authority", state.current_authority)):
        if epoch < 0:
            continue
        matches = epoch == state.epoch or fault == "reuse-old-authority"
        if state.presenter != "A" or not matches:
            yield f"deliver-{name}", replace(state, answer="denied")
        elif state.pending_epoch == epoch:
            yield f"deliver-{name}", replace(state, answer="duplicate")
        elif state.draft_epoch != -1 and fault != "overwrite-draft":
            yield f"deliver-{name}", replace(state, answer="busy")
        else:
            yield f"deliver-{name}", replace(
                state, pending_epoch=epoch, draft_epoch=-1, answer="proposed",
            )
    if state.presenter == "A" and state.pending_epoch >= 0:
        answer = "proposed" if fault == "ignore-proposal-conflict" else "conflict"
        yield "mutate-original-proposal", replace(state, answer=answer)


def _report_authority_violations(before, event, after):
    if after.answer == "proposed" and event.startswith("deliver-"):
        if before.presenter != "A" or after.pending_epoch != before.epoch:
            yield "report.authority-epoch"
        if before.draft_epoch != -1 and after.draft_epoch != before.draft_epoch:
            yield "report.draft-preserved"
    if event in ("switch-presenter", "revoke-reporting") and after.pending_epoch >= 0:
        yield "report.revoked-pending"
    if event == "accept-suggestion" and (not before.presenter or before.pending_epoch != before.epoch):
        yield "report.authority-epoch"
    if event == "mutate-original-proposal" and after.answer != "conflict":
        yield "report.proposal-id"


@dataclass(frozen=True)
class _ReviewedDraft:
    revision: int = 0
    recipient: str = "inbox"
    authority_epoch: int = 0


@dataclass(frozen=True)
class _Submission:
    identity: int
    reviewed: _ReviewedDraft
    sent: bool = False
    received: bool = False
    unknown: bool = False
    delivered: bool = False


@dataclass(frozen=True)
class _ReportDelivery:
    draft: _ReviewedDraft | None = None
    confirmation: _ReviewedDraft | None = None
    attempt: _Submission | None = None
    attempt_count: int = 0
    effects: int = 0
    rejected: bool = False


def _report_delivery() -> Model:
    return Model(
        "host-report-delivery", "reporting",
        "Two draft revisions, two local recipients, two authority epochs, "
        "two attempt IDs (the second only after proved-unsent), one external effect.",
        _ReportDelivery(), _report_delivery_steps, _report_delivery_violations,
        {
            "local-confirmed": lambda s: s.confirmation is not None and s.attempt is None,
            "edited-confirmation-denied": lambda s: s.rejected and s.draft.revision == 1,
            "recipient-change-denied": lambda s: s.rejected and s.draft.recipient == "alternate",
            "revoked-before-send": lambda s: s.rejected and s.attempt is not None
            and not s.attempt.sent and s.attempt.reviewed != s.draft,
            "uncertain": lambda s: s.attempt is not None and s.attempt.unknown,
            "resolved-after-loss": lambda s: s.attempt is not None and s.attempt.unknown and s.attempt.delivered,
            "retry-after-proved-unsent": lambda s: s.attempt_count == 2 and s.effects == 1,
            "receipt-rejected": lambda s: s.rejected and s.attempt is not None and s.attempt.unknown,
        },
        {
            "agent-confirms": "report.local-confirmation",
            "reuse-edited-confirmation": "report.confirmation-binding",
            "reuse-old-recipient": "report.confirmation-binding",
            "reuse-revoked-confirmation": "report.confirmation-binding",
            "retry-maybe-sent": "report.no-replay",
            "trust-wrong-receipt": "report.authoritative-receipt",
        },
        (Progress(
            "report-reconcile-possible-delivery",
            lambda s: s.attempt is not None and s.attempt.unknown,
            lambda s: s.attempt is not None and s.attempt.delivered,
        ),),
    )


def _report_delivery_steps(state, fault):
    if state.draft is None:
        yield "open-draft", replace(state, draft=_ReviewedDraft())
        return
    if state.attempt is None:
        yield from _user_review(state, fault)
    else:
        yield from _recipient_delivery(state, fault)


def _user_review(state, fault):
    draft = state.draft
    if draft.revision == 0:
        yield "edit-text", replace(state, draft=replace(draft, revision=1), rejected=False)
    if draft.recipient == "inbox":
        yield "change-recipient", replace(state, draft=replace(draft, recipient="alternate"), rejected=False)
    if draft.authority_epoch == 0:
        yield "invalidate-authority", replace(state, draft=replace(draft, authority_epoch=1), rejected=False)
    yield "user-confirm", replace(state, confirmation=draft, rejected=False)
    if fault == "agent-confirms":
        yield "agent-confirm", replace(state, confirmation=draft)
    if state.confirmation is not None and state.attempt_count < 2:
        if _allows_transmission(draft, state.confirmation, fault):
            attempt = _Submission(state.attempt_count + 1, draft)
            yield "reserve-submission", replace(
                state, attempt=attempt, attempt_count=attempt.identity, confirmation=None,
                rejected=False,
            )
        else:
            yield "reserve-submission", replace(state, rejected=True)


def _allows_transmission(draft, reviewed, fault):
    return (
        (draft.revision == reviewed.revision or fault == "reuse-edited-confirmation")
        and (draft.recipient == reviewed.recipient or fault == "reuse-old-recipient")
        and (draft.authority_epoch == reviewed.authority_epoch or fault == "reuse-revoked-confirmation")
    )


def _recipient_delivery(state, fault):
    attempt = state.attempt
    if not attempt.sent:
        yield "prove-unsent", replace(state, attempt=None, rejected=False)
        if state.draft.authority_epoch == 0:
            yield "revoke-before-send", replace(
                state, draft=replace(state.draft, authority_epoch=1),
            )
        if _allows_transmission(state.draft, attempt.reviewed, fault):
            yield "send", replace(state, attempt=replace(attempt, sent=True), effects=state.effects + 1)
        else:
            yield "send-denied", replace(state, rejected=True)
        return
    if not attempt.received:
        yield "intake-accepts", replace(state, attempt=replace(attempt, received=True))
    if not attempt.delivered:
        yield "lose-reply", replace(state, attempt=replace(attempt, unknown=True), rejected=False)
        if attempt.received:
            yield "reconcile-original-receipt", replace(state, attempt=replace(attempt, delivered=True))
        if attempt.unknown:
            yield "wrong-receipt", replace(
                state, attempt=replace(attempt, delivered=fault == "trust-wrong-receipt"), rejected=True,
            )
            if fault == "retry-maybe-sent" and state.effects < 2:
                yield "automatic-retry", replace(state, effects=state.effects + 1)
    yield "reopen-host", state


def _report_delivery_violations(before, event, after):
    if after.confirmation != before.confirmation and after.confirmation and event != "user-confirm":
        yield "report.local-confirmation"
    if event == "reserve-submission" and after.attempt is not None:
        if before.confirmation != before.draft or after.confirmation is not None:
            yield "report.confirmation-binding"
    if event == "send" and before.attempt.reviewed != before.draft:
        yield "report.confirmation-binding"
    if after.effects > 1 or (
        before.attempt is not None and before.attempt.sent
        and (after.attempt is None or after.attempt.identity != before.attempt.identity)
    ):
        yield "report.no-replay"
    if after.attempt is not None and after.attempt.delivered:
        new_receipt = before.attempt is None or not before.attempt.delivered
        if new_receipt and (
            event != "reconcile-original-receipt" or before.attempt is None or not before.attempt.received
        ):
            yield "report.authoritative-receipt"
