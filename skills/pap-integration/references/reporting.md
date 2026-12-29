# User-controlled problem reporting

An authenticated current presenter can suggest a problem report. The Host gives the user an editable native draft and owns the recipient, confirmation, submission and delivery evidence. The user can open the same reporting surface directly, even when an Agent is unavailable.

## PAP draft proposal

Negotiate `report.propose` in the Agent-to-Host direction through hello. The proposal shape is defined for control envelope version 1. Use `replyTo` on the draft receipt. The Host checks the caller is the current presenter, has a live grant for this operation, and is using the active channel epoch. The Host sends `report.authority` when the negotiated reporting operation becomes usable for the current presenter. This notification works independently of any artifact or interactive view capability. Its fresh Host-issued ID is bound to the authenticated Agent, the channel epoch, and the active desktop epoch. The Agent echoes the ID in its proposal. The Host advances the desktop epoch and invalidates the old ID on any presenter or desktop switch, disconnection or relevant revocation. An earlier proposal carrying the old ID is denied even if the same Agent has since become presenter again on the same channel. Opening the proposed draft requires explicit local user action and a fresh check of the original binding.

| Type | Direction | Body |
| --- | --- | --- |
| `report.authority` | Host → Agent | `authorityId`, `desktopId` opaque strings, `desktopEpoch` decimal string. Independent notification authorized by the active negotiation and grant for `report.propose`. |
| `report.propose` | Agent → Host | `proposalId` opaque string, `authorityId` opaque string copied from the current notification, `category` one of `problem`, `suggestion`, `other`, `text` editable plain text string. |
| `report.draft.receipt` | Host → Agent | `proposalId` opaque string, `state` fixed to `proposed`. This acknowledges a pending draft proposal. |

The body is closed. Category and editable text are the only Agent-supplied report content. The IDs are protocol metadata. A recipient, URL target, attachment, credential, command, submission flag or other extra field causes `invalid`. Treat text as inert content. Scope `proposalId` to the authenticated Agent and Host pair across authority IDs and channel epochs. Within the current authority, an exact repeat resolves the original result without opening another draft. A different body or new authority ID with the same admitted proposal ID yields `conflict`. Check current authority first, so a replay under an invalidated authority yields `denied`. A pending or accepted proposal cannot overwrite an existing user draft. The Host can return `busy` when a draft is already open.

On desktop or presenter change, disconnect or revocation, retire the authority and discard its pending proposals. Retain the admitted IDs and their retirement state across restart so replay cannot recreate the discarded draft. Retirement metadata does not need to retain the discarded report text. An Agent using a fresh authority must choose a fresh proposal ID. An already accepted user draft may remain locally available to the user as a local draft, with any unconsumed confirmation from the old authority invalidated. The new presenter cannot adopt that draft or reuse its confirmation.

The Host sends this authority body, then the Agent uses its ID in a proposal. The receipt acknowledges the draft proposal.

```json
{"authorityId":"auth-a","desktopId":"desk-a","desktopEpoch":"6"}
```

```json
{"proposalId":"p-7","authorityId":"auth-a","category":"problem","text":"The progress view did not reopen."}
```

```json
{"proposalId":"p-7","state":"proposed"}
```

The following proposal is rejected as `invalid`. No draft is accepted and no transmission starts.

```json
{"proposalId":"p-8","authorityId":"auth-a","category":"problem","text":"The progress view did not reopen.","recipient":"r-2","send":true}
```

After switching from Agent A to Agent B and back to Agent A, the Host issues a new authority, such as `{"authorityId":"auth-a2","desktopId":"desk-a","desktopEpoch":"8"}`. A delayed `p-7` under `auth-a` is denied. Using `p-7` under `auth-a2` returns a correlated `error` with `{"code":"conflict"}`. This fresh proposal can be considered under the new authority, subject to the current grant and draft state.

```json
{"proposalId":"p-9","authorityId":"auth-a2","category":"problem","text":"The progress view did not reopen."}
```

## Host confirmation and delivery

PAP ends at the draft receipt. The Host's local workflow can move through the states below. These states and the recipient's delivery evidence are unavailable as Agent submission operations.

| State | Entry and transition |
| --- | --- |
| Draft | The user accepts a valid suggestion or creates a draft directly. The Host shows the chosen recipient and the exact category and text it would submit. Edits remain local. Closing the preview may keep the draft. Explicit cancellation discards it, without sending. |
| Confirmed | An explicit local action binds a one-use confirmation to the user's exact reviewed draft revision and actual recipient identity. A content, category or recipient change invalidates the confirmation. The Host rechecks the binding immediately before transmission. Ordinary Agent output and declarative presentation cannot produce this action. |
| Submitted | The Host consumes the confirmation and records one unique submission ID before any possible external delivery. A transport result indicating submission is evidence of the attempt only. If the Host can prove no data left, the draft remains unsent. Any later attempt requires a new explicit confirmation. |
| Outcome unknown | The Host cannot establish receipt after a possible submission. It preserves the same submission ID across restarts and uses authorized status reconciliation for that exact attempt. It does not submit again on timeout, re-open or reconnect. |
| Delivered | The Host verifies an acknowledgement from the designated recipient that proves acceptance into its authoritative intake and binds the original submission ID to the assigned case ID. Arrival alone, client-side queuing and transport success without that evidence never establish delivery. |

For example, the Host can receive the following delivery evidence through its trusted submission path. This is an illustration of the evidence binding, separate from PAP.

```json
{"submissionId":"submission-a","caseId":"case-a","receivedAt":"2030-01-01T00:00:00Z"}
```

A response naming another submission, lacking an authoritative case identity, or coming from another recipient does not resolve the original attempt. If the receipt is lost and later recovered, resolve that attempt only. A draft currently open in the editor remains a separate object.

## Compatibility checks

Give a built-in and external Agent the same grant and submit the same proposal shape. Verify no external submission occurs before local confirmation, during cancellation, or through ordinary Agent messages and view descriptions. Confirm that editing the draft invalidates the exact prior confirmation and that changing presenter prevents stale suggestions from opening. Delay a proposal while switching from Agent A to Agent B and back to Agent A on the same channel. Verify that the old authority is denied, that a fresh authority with the retired proposal ID conflicts even after restart, and that a fresh authority and proposal ID work without artifact support. Reopen the Host with no Agent, and verify the native draft remains separately available according to local draft policy. Simulate an offline send, a lost receipt after acceptance, and repeated confirmation input for one attempt. Expect an unsent draft when the Host can prove transmission never started, unknown when delivery is possible without receipt evidence, and delivered only after the same authoritative receipt is verified.
