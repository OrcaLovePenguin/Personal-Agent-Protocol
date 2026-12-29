# Work receipts, results, and follow-ups

Recover the work you submitted by looking up its original request. The Agent records acceptance before replying. The Host can then distinguish the work's current stage, its formal result, and any answer to a later question, even if the first receipt never arrived.

The [core](core.md) defines the envelope, capability negotiation, identity, and authority checks. [Input](input.md) defines how a Host commits input and sends it. An explicit work request submitted through `chat.send` can produce a `work.receipt` when the Host negotiates both `chat.send` and `work.submit` and has current authority for both. `work.submit` permits the `intent: "work"` branch of `chat.send` and has no separate message body. Ordinary conversation and message references do not create work. The sending Agent in a [delegation](delegation.md) uses the same receipts and lookup rules as a Host.

## Identify one request and work item

`requestId` is the submitting participant's opaque identifier for the intent. Use a single namespace keyed by authenticated pair, sending-to-receiving direction, and request ID across reply and explicit-work `chat.send`, `work.delegate`, and `work.followup`. Multiple work or conversation scopes on one pair share that namespace. A sender allocates a distinct ID for each new intent. The receiver's record binds the request's immutable admission kind and authorization scope. Resolve the scope from verified context and authority, never from an unverified claim. The key survives reconnect and grant updates on the same pair. `orderId` is the receiving Agent's opaque identifier for the durable record. A **work pair** is the object `{requestId, orderId}` containing both strings. Titles and envelope IDs are display and transport metadata respectively.

The submitter persists the request and immutable input reference and version before sending. Preparation reserves the slot for the applicable admission kind and scope. Direct delegation claims its slot without preparation. Serialize slot reservation, admission and cancellation in one durable ledger. Admission fixes the exact input or assignment and, for follow-up, the original target. Work admission creates at most one order. Identical authorized duplicates recover the stored decision. A visible mismatch in kind, scope, or bound content returns `conflict`. Return `unknown` when the existing binding is hidden and never allocate a second slot. Scope and operation authority are checked before probing existence. Apply current visibility and authority before returning a cached decision.

Channel, grant and payload expiry cannot make an old ID available again in that namespace. Keep a durable non-reuse marker for any slot whose details, including a cancelled request's tombstone, are no longer retained. Authorized late retries then return `unknown` without creating work. Loss of the ledger freezes admission in the affected namespace until the records are restored or the namespace is retired. Retirement requires a new authenticated pairing and supplies no authorization to repeat an unconfirmed effect.

## Operations and bodies

Fields are required unless marked optional. Negotiate each initiating operation separately. A response uses `replyTo` with the initiating envelope ID. IDs, references, and safe reason codes are opaque strings. `revision` and `inputVersion` are decimal strings. Use the [core error body](core.md) for the errors below and the core envelope for every operation.

| Request | Body | Response |
| --- | --- | --- |
| `chat.send` (explicit work) | `requestId`, `inputRef`, `inputVersion` | `work.receipt` or an existing `cancel.receipt` if stopped before acceptance |
| `work.status` | `requestId`, optional `orderId` | `work.receipt` for a visible order, or `cancel.receipt` for a visible pre-acceptance stop when the query omits `orderId`. Otherwise return the applicable error. |
| `work.cancel` | `requestId`, `cancelId`, optional `orderId` | `cancel.receipt` with the latest state for this cancellation. With no `orderId`, an authorized request can record a stop before the order exists. |
| `work.result.get` | Work pair | `work.result` |
| `work.read` | `target` (work pair), `kind` (`report`, `answer`, or `evidence`), `ref`, `followupRequestId` (required for `answer`, otherwise omitted), optional `page` | `work.content` |
| `work.followup` | New `requestId`, `target` (work pair), `inputRef`, `inputVersion` | `work.followup.receipt` |
| `work.followup.status` | Follow-up `requestId`, `target` (work pair) | `work.followup.receipt` |

The submitter can cancel before learning the order ID. Operate on a visible existing slot under its bound scope. For a request-only cancel when the slot is absent, allow an early stop only if the verified cancellation context identifies one eligible scope or explicitly permits a namespace-wide early stop for that pair and direction. Check permission to use that cancellation context before target lookup. If the caller has cancellation capability but no trusted context can establish an eligible early scope, an absent or hidden slot yields the same `unknown` with no reservation or tombstone. A visible existing slot may establish its own scope if the caller can cancel there. If early stop is authorized and the lookup cannot distinguish a hidden slot from absence for that caller, use `unknown` for both and write nothing. Insert a tombstone only under authoritative absence and when its successful receipt would disclose no hidden binding. An earlier preparation can serve as the reservation for explicit work.

`cancel.receipt` carries `requestId`, `cancelId`, and `state` (`pending`, `stopped`, or `alreadyTerminal`). Include `terminalStage` only for `alreadyTerminal`, with the immutable order stage `completed`, `failed`, or `cancelled`. A cancellation state records a cancellation decision, independently of the work snapshot and result.

- `pending`: the stop is durable and the root or at least one affected descendant still lacks authoritative settlement or stop evidence. A completed root does not settle an unresolved child.
- `stopped`: the stop prevented admission, or this cancellation ended the order as `cancelled` and the entire affected branch is settled. No further execution may start on the branch. Preserve any effects that committed before the stop.
- `alreadyTerminal`: the order was terminal independently of this cancellation, or reached `completed` or `failed` while the stop was pending, and the affected branch is now settled. This response does not claim that the cancellation stopped execution that already finished. Keep the original stage and formal result.

Serialize the cancellation decision with the terminal work snapshot and the descendant stop checks. A repeated `cancelId` with the same immutable target returns the latest cancellation state after current authority checks. An incompatible visible binding for that ID returns `conflict`. Final cancellation states do not reopen. For a lost cancellation receipt, repeat the same authorized `work.cancel` for its receipt and read `work.status` and `work.result.get` for the original order. Display its terminal outcome separately from the cancellation observation.

A **tombstone** is a durable stop record that can exist before any work order. Reserve the shared slot and store its cancellation authority and eligibility for work kinds. While the stop has no concrete admission kind, a matching late `input.prepare` returns the stop without reserving a manifest, binding its absent content, or choosing an admission kind. A late `chat.send` can recover the stop only if a trusted exact manifest or durable equivalent still proves explicit-work intent for the supplied pair, direction, request ID, input reference, input version and scope. The body alone carries no intent. If that proof is missing, return correlated `{"code":"unknown"}` without the stop, identifiers or other metadata, and reserve and execute nothing. Apply operation-level authorization before lookup. A retained authoritative manifest for another intent cannot prove explicit work. When no proof remains, recover the stop separately through authorized request-only `work.status`, or through an authorized, scope-matching `input.prepare` whose explicit work intent is validated at preparation. A preparation blocked by a tombstone does not create proof for a later `chat.send`. A validated late delegation with full assignment context may pin its concrete kind and immutable intent to the tombstone without executing or allocating an order. Existing pinned kind and scope always remain immutable. Return the tombstone's original `cancelId`. Identical authorized duplicates return that receipt. An incompatible visible kind, scope or intent returns `conflict`. The tombstone blocks a different admission type from taking its slot. A request-only status lookup can recover the tombstone receipt. A supplied `orderId` must resolve to the visible matching work pair, so a tombstone alone yields `unknown`.

Repeating the same authorized `work.cancel` with the original body and `cancelId` returns the latest state, including `stopped` after a previous `pending`, without creating a second cancellation. A reply or follow-up slot is outside `work.cancel` and cannot be turned into an order. Cancel only the targeted request and its descendants. [Delegation](delegation.md) defines stop propagation and late evidence.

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

`work.content` repeats the accepted read's `target`, `kind`, `ref` and, for an answer, `followupRequestId`. Exactly one additional field selects the response shape.

| Field | Shape and meaning |
| --- | --- |
| `content` | Complete object for an unpaged read when the envelope fits. For `report` or `answer` it is `{text}`. For `evidence` it has `title` and `excerpt` strings and optional `address` for an authorized web source. |
| `pageRequired` | `{totalBytes}` for an unpaged read whose complete envelope exceeds the current receiver limit. |
| `page` | `{offset,nextOffset,totalBytes,bytes}` for a paged read. Offsets and total are unsigned decimal strings. `bytes` is standard padded Base64. |

For paging, send `page:{offset,limitBytes}` with an initial offset of `"0"` and a positive JSON integer byte limit. The source retains a single exact UTF-8 JSON serialization of the authorized immutable `content` object for the reference and projection. Page offsets count bytes of that serialization before Base64. Return the longest nonempty prefix at the requested offset that fits the requested raw byte limit and the current full encoded envelope limit. Set `nextOffset` to the offset plus decoded length. At `offset == totalBytes` an empty page is valid. A larger offset yields `invalid`. If a metadata response or the minimum nonempty page cannot fit, return `unsupported` when the error envelope fits, or fail the binding without emitting partial content. A requester can choose a compatible binding explicitly and read the same reference subject to policy. Pin the exact serialization under the [authorized page assembly rules](core.md#authorized-page-assembly). This read shape has no transferable projection identity, so a new channel always starts at offset `"0"`.

Verify the exact reference, channel and epoch, total and contiguous offsets. On the same still-authorized stream a retry can read the last unresolved offset. After reconnect discard the old pages and reauthorize a new read at offset `"0"`. Decode bytes to JSON only after reaching the exact total. A single page can split a UTF-8 character. Reject conflicting or discontinuous pages. Treat all content as inert text. No page truncates the result, allocates work, opens a source, fetches extra content, or executes instructions. A completed stage, monitoring event, ordinary chat answer, and presentation receipt each describe a different observation. See [monitoring](monitoring.md) and [presentation](presentation.md).

### Result descriptor size

A `work.result` carries its complete currently authorized descriptor. The Agent applies disclosure policy to the individual evidence references, then encodes the exact full envelope and checks the receiver cap. If this would exceed the cap, return a correlated `error` with `{"code":"unsupported"}` and omit `ref`. Do not trim an otherwise authorized evidence list to make it fit or change the recorded basis. If even the error cannot fit, fail the binding without partial content. Preserve the immutable result and evidence. The Host may query the same work pair through a separately supported and authorized binding with a larger cap. Recheck access on every lookup and content page. If all indispensable evidence for a web success or the report itself becomes inaccessible, return `unknown` even if the smaller reply could fit. An unresolved descriptor cannot be shown as a formal success or turned into an unsourced report. The original completed work stage remains a separate observation.

For a short report with many authorized evidence references, force the descriptor over the receiver limit and check for the bounded refusal, one existing order and zero new execution. Restore a sufficient cap and verify all currently authorized evidence appears. Repeat with some references revoked, then with the last authorized web evidence revoked. The first recovery can disclose only the permitted references. The last returns `unknown` without changing the result or exposing removed references.

## Ask a follow-up

The Host selects a particular work pair and persists a new request ID tied to that pair. Prepare the question with that ID and `intent: "followup"` per [Input](input.md). Send it exclusively through `work.followup` with the original work pair. Negotiate both follow-up submission and follow-up status before submitting. A Host with lookup alone can recover a previously accepted question if it still has read authority.

The Agent verifies the target against the original binding and checks current rights to read the work and submit the question. Before accepting it, enforce the exact manifest and committed-transfer checks in [Input](input.md#transfer-long-text-and-attachments) and bind the new request to the original target in the shared ledger. A missing or hidden transfer yields `unknown`. A visible incomplete transfer yields `gap` and creates no question or receipt. A transfer committed for another manifest or revision cannot satisfy the checks. The question can produce an answer associated with the original order. Original side effects remain closed. A different target or input under the same follow-up ID conflicts when both bindings are visible.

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

### Interleaved admissions and bounded reads

- In the A → B direction, give the caller two visible scopes, research and operations. Reserve `r4` for explicit work in research with `input.prepare`. Before admission send `work.cancel` with `{"requestId":"r4","cancelId":"c4"}`. Then deliver the original valid `chat.send` under research and a late `work.delegate` under operations also using `r4`. The first late submission returns `{"requestId":"r4","cancelId":"c4","state":"stopped"}`. The delegation gets `conflict` when both bindings are visible and `unknown` when the original binding is hidden. Inspect for zero orders and effects. Retire the tombstone detail while retaining non-reuse evidence. An authorized delayed duplicate then yields `unknown` without admitting work. B → A has its own namespace.
- In a fresh pair with verifiable single-scope cancellation authority and no request slot, send `work.cancel` for `{"requestId":"early","cancelId":"c-early"}` before any preparation or delegation. A request-only status returns the resulting `stopped` receipt. Deliver a valid late `work.delegate` twice. Both return the original stop and create no order. A valid but different late delegation payload under `early` returns `conflict` within the same visible scope. A supplied `orderId` yields `unknown` because no order exists.
- Submit a follow-up with a visible receiving transfer. Expect `gap` and no question. Commit that exact manifest's transfer and submit the original question. Expect one follow-up. A transfer committed under another revision yields `conflict` when visible or `unknown` when hidden.

For a large result, let `report-big` name a report serialized as the literal UTF-8 bytes `{"text":"`, followed by 6144 ASCII `a` bytes, then `"}`. Its total is `"6155"`. Under a 4096-byte inbound cap, an unpaged read returns the following body.

```json
{"target":{"requestId":"r1","orderId":"w1"},"kind":"report","ref":"report-big","pageRequired":{"totalBytes":"6155"}}
```

Send the same read with `"page":{"offset":"0","limitBytes":1024}` added. With short fixture envelope IDs, expect `nextOffset` of `"1024"`. Repeat from each returned offset until `"6155"`. If a later reply disappears and the channel is lost, discard the earlier pages and restart at offset `"0"` on a fresh authenticated binding. An offset of `"6156"` returns `invalid`. A revoked grant yields no additional bytes. Check for one original order, zero extra execution and no partial result displayed as complete.


### Terminal work and late stops

| Scenario | Expected receipt and evidence |
| --- | --- |
| Order `w1` completed with a committed result and no unresolved descendants before cancellation `c1`. Drop that cancellation receipt and repeat with the same ID. | Both receipts carry `{"requestId":"r1","cancelId":"c1","state":"alreadyTerminal","terminalStage":"completed"}`. The result stays readable with current authority. Check zero new invocations and zero changes to the committed result. |
| The root is completed but one affected child is unreachable. | The stop receipt stays `pending`. The Host continues to show the root as completed, separately from the pending cancellation. Once the child is independently terminal or its stop is verified, repeat the same cancel and recover `alreadyTerminal` with `terminalStage:"completed"`. Preserve real child effects and charges. No new child can start in the fenced branch. |
| A valid cancel arrives before an order exists, then the original work arrives and cancel is repeated. | The authorized tombstone yields `stopped`. Recover the same stop receipt by repeat cancel or request-only status. Verify zero allocated orders and zero execution. |


### Late submission with and without retained intent

Reserve an explicit-work manifest with tuple `{"requestId":"late-r","inputRef":"late-i","inputVersion":"1"}` and verified scope `scope-a`, then record early cancellation `late-stop`. A subsequent `chat.send` carrying those exact identifiers returns `{"requestId":"late-r","cancelId":"late-stop","state":"stopped"}` under current authority. In a separate run retain the tombstone but erase trusted intent proof for the exact manifest. The byte-identical `chat.send` returns only `{"code":"unknown"}`. An authorized request-only `work.status` can recover the same stop receipt, as can the authorized matching explicit-work preparation. Neither recovers manifest content or authorizes the next send. Test that both runs create zero orders and dispatches, and that the intent-missing submit also exposes zero stop metadata or new records.

### Equal-length projections

Use one immutable evidence reference whose two permitted projections serialize as `{"title":"a","excerpt":"X"}` and `{"title":"b","excerpt":"Y"}`. Read a prefix from the first projection. Change the reader's projection without changing the byte length. A continuation on the old channel must yield `unknown` without bytes, or `denied` if read authority was revoked. A nonzero first offset on the replacement channel yields `gap` if the read is otherwise authorized. Restart at offset `"0"` on that channel and verify a complete second projection only. As the positive control, keep the same authority and channel and verify that ordered pages reconstruct the first projection exactly. Neither run starts another work order.
