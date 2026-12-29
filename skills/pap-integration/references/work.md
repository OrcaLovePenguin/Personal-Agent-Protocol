# Work receipts, results, and follow-ups

Recover the work you submitted by looking up its original request. The Agent records acceptance before replying. The Host can then distinguish the work's current stage, its formal result, and any answer to a later question, even if the first receipt never arrived.

The [core](core.md) defines the envelope, capability negotiation, identity, and authority checks. [Input](input.md) defines how a Host commits input and sends it. An explicit work request submitted through `chat.send` can produce a `work.receipt` when the Host negotiates both `chat.send` and `work.submit` and has current authority for both. `work.submit` permits the `intent: "work"` branch of `chat.send` and has no separate message body. Ordinary conversation and message references do not create work. The sending Agent in a [delegation](delegation.md) uses the same receipts and lookup rules as a Host.

## Identify one work item

`requestId` is the submitting participant's opaque identifier for the intent. Scope it to the authenticated origin, including its original pairing and authorized conversation or work scope. `orderId` is the receiving Agent's opaque identifier for the durable record. A **work pair** is the object `{requestId, orderId}` containing both strings. Titles and envelope IDs are display and transport metadata respectively. Neither is a work identifier.

The submitter persists the request and immutable input reference and version before sending. The Agent atomically binds the original scope, request ID, operation kind, and immutable request content to at most one order before starting work or returning acceptance. The same ID with the same bound content returns the existing receipt under current authority. Changed content under a visible existing ID returns `conflict`. Perform the lookup and conflict checks before creating any new work.

## Operations and bodies

Fields are required unless marked optional. Negotiate each initiating operation separately. A response uses `replyTo` with the initiating envelope ID. IDs, references, and safe reason codes are opaque strings. `revision` and `inputVersion` are decimal strings. Use the [core error body](core.md) for the errors below and the core envelope for every operation.

| Request | Body | Response |
| --- | --- | --- |
| `chat.send` (explicit work) | `requestId`, `inputRef`, `inputVersion` | `work.receipt` or an existing `cancel.receipt` if stopped before acceptance |
| `work.status` | `requestId`, optional `orderId` | `work.receipt` for a visible order, or `cancel.receipt` for a visible pre-acceptance stop when the query omits `orderId`. Otherwise return the applicable error. |
| `work.cancel` | `requestId`, `cancelId`, optional `orderId` | `cancel.receipt` with the latest state for this cancellation. With no `orderId`, an authorized request can record a stop before the order exists. |
| `work.result.get` | Work pair | `work.result` |
| `work.read` | `target` (work pair), `kind` (`report`, `answer`, or `evidence`), `ref`, `followupRequestId` (required for `answer`, otherwise omitted) | `work.content` |
| `work.followup` | New `requestId`, `target` (work pair), `inputRef`, `inputVersion` | `work.followup.receipt` |
| `work.followup.status` | Follow-up `requestId`, `target` (work pair) | `work.followup.receipt` |

The submitter can cancel before learning the order ID. The Agent uses the original request scope for that stop, including when the request has not yet arrived. `cancel.receipt` carries `requestId`, `cancelId`, and `state` (`pending` or `stopped`). `pending` means the stop is durable and some execution or downstream state still needs confirmation. `stopped` means no further execution may start and all affected executors have confirmed the stop. A **tombstone** is a durable stop record that can exist before any work order. Once recorded, a delayed `chat.send` or `work.delegate` for that scoped request returns the current `cancel.receipt` with the tombstone's original `cancelId` and creates no order. A request-only status lookup can recover that same receipt. Supplying an `orderId` always requires a visible matching work pair, so a tombstone alone yields `unknown` for that lookup. Repeating the same authorized `work.cancel` with the original body and `cancelId` returns the latest state, including `stopped` after a previous `pending`, without creating a second cancellation. Cancel only the targeted request and its descendants. [Delegation](delegation.md) defines stop propagation and late evidence.

`work.receipt` carries the work pair, `revision`, `stage` (`accepted`, `running`, `waiting`, `unknown`, `completed`, `failed`, or `cancelled`), and Boolean `cancelRequested`. The first persisted receipt starts at revision `"1"`. Advance it for each changed snapshot. Accept an exact replay of a current snapshot, disregard older snapshots, and return `conflict` for different authorized content at the same revision. Before the first receipt, query with the request ID alone. Once the order ID is known, send the pair.

`accepted` can become `running` or `waiting`, and work can move between `running` and `waiting`. Any active stage can enter `unknown` when execution cannot be established, or reach one of the three terminal stages with evidence. Reconcile `unknown` to the observed stage without starting work again. Terminal stages do not reopen. A cancellation request sets `cancelRequested` independently of the stage. Record `cancelled` only when the stop wins the race with completion and is confirmed. If completion wins, preserve the actual terminal outcome.

## Read a formal result

Negotiate result lookup separately from status and submission. `work.result.get` reads the original order without scheduling work. Return `busy` while the order is known to be in progress and its formal outcome is still pending. A `work.result` carries the work pair, the `revision` at which its formal outcome was recorded, `outcome` (`success`, `failure`, `unknown`, or `cancelled`), and `evidenceRefs` (array of strings).

| Outcome | Additional fields | Evidence rule |
| --- | --- | --- |
| `success` | `resultRef` and `basis` (`web` or `withoutWeb`) | A report produced by this order. For `web`, include at least one authorized same-order web evidence reference. For `withoutWeb`, there are no web citations, and any evidence references identify authorized same-order non-web evidence. |
| `failure` | Optional `reasonCode` | Include a reason only when verified for this order and safe to disclose. The evidence array may be empty. |
| `unknown` | None | Evidence array is empty. Execution or its outcome could not be established. |
| `cancelled` | None | Include only authorized evidence of this order's stop, if available. |

Negotiate `work.read` independently. It resolves exact immutable content references from an authorized result or follow-up receipt. The Agent verifies the requested kind and ref against the original record, the exact work pair, and for an answer the follow-up's request ID and target. Check read and disclosure authority for the operation, the actual record, and the requested object version at resolve and delivery. Unknown, unlisted, or inaccessible objects return the same `{"code":"unknown"}` body. If required content cannot be disclosed, return `unknown` for the result or answer lookup. Filter optional evidence using the same checks.

`work.content` repeats every field in the accepted `work.read` body and adds a `content` object. For `report` or `answer`, `content` is `{text}`, with `text` a plain text string. For `evidence`, `content` has `title` and `excerpt` strings, and an optional `address` string for an authorized web source. Treat every field as inert text. Opening a source, fetching it, or running an action requires separate intent and authority. When no failure reason is available, show that it was not provided. A completed stage, monitoring event, ordinary chat answer, and presentation receipt each describe a different observation. See [monitoring](monitoring.md) and [presentation](presentation.md).

## Ask a follow-up

The Host selects a particular work pair and persists a new request ID tied to that pair. Prepare the question with that ID and `intent: "followup"` per [Input](input.md). Send it exclusively through `work.followup` with the original work pair. Negotiate both follow-up submission and follow-up status before submitting. A Host with lookup alone can recover a previously accepted question if it still has read authority.

The Agent verifies the target against the original binding and checks current rights to read the work and submit the question. It stores the new request and its target before accepting it. The question can produce an answer associated with the original order. It cannot reopen the original side effects. A different target or input under the same follow-up ID conflicts when both bindings are visible.

`work.followup.receipt` carries the follow-up `requestId`, `target`, `revision` (decimal string, starting at `"1"`), and `stage` (`pending`, `answered`, `failed`, `stopped`, or `unknown`). Include required `answerRef` only for `answered` and optional `reasonCode` only for `failed`, with the same visibility and safe reason rules as for a work result. The receiver releases answer content only through `work.read`. `pending` can become any other stage. `unknown` can reconcile to the observed stage without resubmitting. The remaining stages are terminal. Follow-up status is read-only.

## Visibility and recovery

The Agent checks authority when accepting, reading, and delivering. The Host verifies the reply's original origin, request, exact work pair when known, and current authorized presenter before displaying or storing content. A Host switch does not transfer authority. Process reconnection and revocation in the order specified by [core reconciliation](core.md).

If either side of a proposed binding is missing or currently invisible, return the same `unknown` error with the same observable shape for both cases. Apply this to the work named by each identifier and to a stored follow-up's actual target as well as its proposed target. Disclose a binding mismatch with `conflict` only when both work bindings are independently visible for the relevant operation. Do not expose a hidden pair in the error. `denied` applies to a capability or operation that the caller is never authorized to use, independently of whether an object exists.

If the connection drops after submission, first recover the original request with `work.status` or recover a question with `work.followup.status`. Keep a request locally unresolved on timeout, capability loss, or unknown lookup. Do not resend an uncertain submission, issue another request ID, or substitute a chat message. A duplicate delivered by transport can only recover an existing binding. A late reply gets the same present-time checks as any other reply.

## Synthetic exchanges

Each row below gives one message type and its JSON body. Wrap each body in the [core envelope](core.md). Start with a fresh authorized origin. The input objects have already been prepared with their matching request IDs and intents, and any transfers have committed.

| Direction and type | JSON body |
| --- | --- |
| Host → Agent, `chat.send` | `{"requestId":"r1","inputRef":"question","inputVersion":"1"}` |
| Agent → Host, lost `work.receipt` | `{"requestId":"r1","orderId":"w1","revision":"1","stage":"accepted","cancelRequested":false}` |
| Host → Agent, `work.status` after reconnect | `{"requestId":"r1"}` |
| Agent → Host, `work.receipt` | `{"requestId":"r1","orderId":"w1","revision":"3","stage":"completed","cancelRequested":false}` |
| Host → Agent, `work.result.get` | `{"requestId":"r1","orderId":"w1"}` |
| Agent → Host, `work.result` | `{"requestId":"r1","orderId":"w1","revision":"3","outcome":"success","basis":"web","resultRef":"report-v1","evidenceRefs":["source-v1"]}` |
| Host → Agent, `work.read` | `{"target":{"requestId":"r1","orderId":"w1"},"kind":"report","ref":"report-v1"}` |
| Agent → Host, `work.content` | `{"target":{"requestId":"r1","orderId":"w1"},"kind":"report","ref":"report-v1","content":{"text":"The meeting moved to Friday."}}` |
| Host → Agent, `work.read` | `{"target":{"requestId":"r1","orderId":"w1"},"kind":"evidence","ref":"source-v1"}` |
| Agent → Host, `work.content` | `{"target":{"requestId":"r1","orderId":"w1"},"kind":"evidence","ref":"source-v1","content":{"title":"Meeting notice","excerpt":"Moved to Friday.","address":"https://example.org/notice"}}` |
| Host → Agent, `work.followup` | `{"requestId":"f1","target":{"requestId":"r1","orderId":"w1"},"inputRef":"question-2","inputVersion":"1"}` |
| Agent → Host, lost `work.followup.receipt` | `{"requestId":"f1","target":{"requestId":"r1","orderId":"w1"},"revision":"1","stage":"pending"}` |
| Host → Agent, `work.followup.status` | `{"requestId":"f1","target":{"requestId":"r1","orderId":"w1"}}` |
| Agent → Host, `work.followup.receipt` | `{"requestId":"f1","target":{"requestId":"r1","orderId":"w1"},"revision":"2","stage":"answered","answerRef":"answer-v1"}` |

| Variant | Expected behavior and evidence |
| --- | --- |
| Repeat the trace in process and across a connection. | Both expose the same binding `r1` / `w1` and one `f1` record. Check the Agent ledger for one order and one invocation for each explicitly requested step. Inspect the Host trace for lookup as the only post-disconnect operation until the user sends the follow-up. |
| A same-titled order has pair `r2` / `w2`. Query `work.result.get` with `{"requestId":"r1","orderId":"w2"}`. | Both visible returns `error` with `{"code":"conflict"}`. Hide either order, or use a missing order, and the response is `error` with `{"code":"unknown"}` with identical shape and no additional identifiers. Neither probe returns evidence or creates a record. |
| Look up `{"requestId":"f1","target":{"requestId":"r2","orderId":"w2"}}` with `work.followup.status`. | Both visible gives `conflict`. With the original target hidden, the result is identical to querying a missing follow-up ID. The new target receives zero questions. |
| A known failure produced no usable evidence or safe reason. | `work.result` can carry `{"requestId":"r2","orderId":"w2","revision":"2","outcome":"failure","evidenceRefs":[]}`. Show failure with reason unavailable. No report, evidence lookup, or inferred cause is produced. |
| An order succeeds without web use. | `work.result` can carry `{"requestId":"r2","orderId":"w2","revision":"2","outcome":"success","basis":"withoutWeb","resultRef":"local-report-v1","evidenceRefs":[]}`. There are zero web citations and no source fetch. |
| The result or answer arrives after revocation or a presenter switch. | Reject the stale delivery. Inspect the new presenter and outbound channels for zero displays, stores, or resolver calls under the old authority. |

After the recovered answer, resolve it with `work.read` and body `{"target":{"requestId":"r1","orderId":"w1"},"kind":"answer","ref":"answer-v1","followupRequestId":"f1"}`. A valid `work.content` body is `{"target":{"requestId":"r1","orderId":"w1"},"kind":"answer","ref":"answer-v1","followupRequestId":"f1","content":{"text":"The meeting organizer confirmed it."}}`. A stale or guessed reference returns `error` with `{"code":"unknown"}` and no content. Verify the Host performs zero source opens during display.
