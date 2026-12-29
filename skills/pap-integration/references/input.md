# Conversation input and authorized data exchange

This unratified draft defines how one Host or Agent submits one complete input to an Agent, receives a streamed reply, and exchanges approved references. The same input can contain text and several attachments. Submission, reply generation, durable work, and data corrections each have separate evidence.

Use the [common control rules](core.md). Directions below use **sender** for the party providing input and **receiver** for the Agent consuming it. Either party can publish changes or exchange knowledge if the corresponding direction is authorized. Message names and bodies below use that control envelope. Identifiers are nonempty opaque strings, counters and byte offsets are decimal strings, and all fields are required unless marked optional. References resolve only within an authenticated account, source, version, recipient, and authorized purpose. A reference confers no authority.

Negotiate initiating operation names in each direction as described in the core. `chat.send` is required for conversational admission, `work.submit` adds work authority, and the peer must offer `work.followup` for a follow-up. Preparation, transfer, status, stop, subscription and knowledge operations require their corresponding initiating operation. Receipts and authorized stream events inherit the associated operation.

Find [submission](#prepare-and-submit-one-input), [transfers](#transfer-long-text-and-attachments), [reply streaming](#stream-finish-and-stop-a-reply), or [authorized data exchange](#subscribe-to-changes-share-knowledge-and-correct-facts). Use [trace and acceptance](#trace-and-acceptance) to check recovery.

## Prepare and submit one input

Allocate one `requestId` before preparing the input. Use the [shared admission namespace](work.md#identify-one-request-and-work-item) and retain the identifier through reconnect. Preparation atomically reserves the request slot for its authenticated scope and intent. It creates no admission or order. The sender allocates `inputRef` for the prepared object and `inputVersion` for its immutable revision. Each subsequent preparation for that request keeps the same reference, scope and intent. Before admission it may add another immutable revision. The Agent resolves a revision locally at submission. A reference never directs a network fetch.

| Message | Direction | Body fields |
|---|---|---|
| `input.prepare` | Sender → receiver | `requestId`, `inputRef`, `inputVersion`, `intent` (`reply`, `work`, or `followup`), `content` (object), `attachments` (array of attachment objects, in sender order), optional `replyToRef` and `replyToVersion` (both together) |
| `input.prepared` | Receiver → sender | `requestId`, `inputRef`, `inputVersion` |
| `input.status` | Sender → receiver | `requestId`, `inputRef`, `inputVersion`. Returns `input.prepared` for the exact visible prepared revision, or a core error. |
| `chat.send` | Sender → receiver | `requestId`, `inputRef`, `inputVersion` |
| `chat.accepted` | Receiver → sender | `requestId`, `inputRef`, `inputVersion` |

Before creating a manifest or accepting any transfer, check the shared request slot and any [early stop](work.md#operations-and-bodies) under current authority. A matching visible tombstone for an explicit work intent returns its original correlated `cancel.receipt` instead of `input.prepared`. It creates no manifest, partial transfer, admission or order. When possible, check the tombstone before resolving or sending any payload. A late incompatible visible kind or scope returns `conflict`; a hidden binding yields `unknown`. An already transmitted late manifest is discarded by the receiver.

The `content` object has exactly one of `text` (string) or `transferId` (identifier). Inline `text` carries the submitted string directly. `transferId` points to the UTF-8 bytes of a committed transfer. Each attachment has `transferId` and `kind` (`attachment` or `screenshot`). Reject reuse of a transfer within the same input. Require nonempty text or at least one attachment. The sender retains drafts and initiates preparation only upon submission. Before disclosing inline text, references or attachment metadata in preparation, or bytes in any transfer part, the sender must verify its current source policy, intended recipient and processing purpose. Apply the content review to the complete source object before disclosing its first part. It can prepare with transfers still pending. The preparation acknowledgment records an immutable manifest, with no admission or execution implied.

At `chat.send`, apply the negotiated capability and current policy to each part and the intended destination and processing purpose. Typed text, text produced by dictation, and screenshots pass the sender's applicable content review before disclosure. General attachments pass the applicable attachment policy. A voice file uses attachment rules. Live audio uses [call-specific consent and transport](voice.md). The receiver verifies complete, committed bytes for every transfer with matching authenticated origin and request. The receiver atomically binds the authenticated origin and request to the prepared revision before acknowledging admission. A duplicate reply submission delivered by transport replays the admission and recoverable result under current authorization. After an uncertain work submission, query the original request under the work chapter’s recovery rules before taking any further action. Reusing the request for different prepared content after admission returns `conflict`. The first valid submission serialized by the Agent ledger wins. Preparing a newer revision does not retire an older revision or make it current for admission. If two prepared revisions cross in flight, the first valid submission at the shared ledger binds its exact revision. A later submission of the other revision returns `conflict` when that binding is visible. The winner does not depend on which preparation receipt the Host received last. Incomplete transfers return `gap` without admitting the request.

Use `input.status` to recover a lost `input.prepared`, including with no transfer IDs. Over standalone HTTPS the sender retires the uncertain channel, opens a fresh authenticated channel and uses the core query route with the same three IDs. The query only reads the durable manifest and checks the original authenticated pair, direction, scope and current read authority. A successful reply proves exactly those IDs were prepared and permits an identical `input.prepare` to return the existing receipt. Equality includes intent, ordered attachments and all other immutable manifest fields. Same-revision changed content yields `conflict` when the existing revision is visible. Missing, hidden and retired preparation yield the same `unknown` without references. Timeout, `busy`, `unknown` and permission failure leave the sender without proof. Keep the preparation unresolved and query again only when authorized. Do not retry an uncertain prepare after an unsuccessful status query. Resolving an actually absent preparation requires an explicit disposition through the trusted request ledger before the same IDs can be retried. A transport acknowledgement is insufficient.

The optional reply pair identifies a visible version of a prior conversation item. Resolve it through the recipient's current read projection. Return the same `unknown` response for missing and inaccessible targets and reveal no prior metadata. Quoting gives the Agent context within the authorized projection. Memory updates and fresh source reads require separate authority.

With `intent: "reply"`, admission starts reply generation and confers no authority for external effects. With `intent: "work"`, the Agent requires independently negotiated `work.submit` in addition to `chat.send` and checks the explicit request against current authorization before admission. On a stopped request, follow the [trusted intent check](work.md#operations-and-bodies) before returning any stop evidence to `chat.send`. For explicit work, the [work receipt](work.md) replaces `chat.accepted` and is issued only after durable work admission. The receipt identifies the work and its real state. Retry or recovery uses the original request and the work chapter's lookup rules. A denied work request must not silently become work or be reported as admitted. For work follow-up, prepare a fresh request with `intent: "followup"` and submit that prepared revision using `work.followup` as defined in the work chapter. `chat.send` rejects `followup` with `invalid`. An ordinary reply reference cannot reopen or repeat work.

## Transfer long text and attachments

Each transfer carries one byte stream. The sender makes a manifest available through `input.prepare` and `transfer.open` registers the expected stream. All upload messages include both request and transfer identity to prevent cross-request reuse.

| Message | Direction | Body fields |
|---|---|---|
| `transfer.open` | Sender → receiver | `requestId`, `transferId`, `manifestRef` (the prepared `inputRef`), `inputVersion`, `totalBytes`, `mediaType` (string), `sha256` (64 lowercase hexadecimal characters) |
| `transfer.part` | Sender → receiver | `requestId`, `transferId`, `offset`, `bytes` (standard padded Base64 string) |
| `transfer.commit` | Sender → receiver | `requestId`, `transferId` |
| `transfer.status` or `transfer.cancel` | Sender → receiver | `requestId`, `transferId` |
| `transfer.receipt` | Receiver → sender | `requestId`, `transferId`, `nextOffset`, `state` (`receiving`, `committed`, or `cancelled`) |

The receiver binds the transfer to a single prepared input revision and exactly one part. For long text require `text/plain; charset=utf-8` and validate strict UTF-8 after assembly. Validate media type, size, allowed destinations, processing scope and access before acceptance. Offset zero addresses the first raw byte and offsets always count decoded bytes. Accept a nonempty chunk at `nextOffset` if it fits, then advance by its decoded length. A retransmission at a recorded offset with identical bytes and boundary returns the current receipt. Different bytes or boundary at an already written offset return `conflict`. An offset beyond the contiguous prefix returns `gap`. No rejected part advances the prefix. Resume by querying status from the same authenticated origin, then start at the returned offset. Identical open and commit retries return the current receipt after authorization checks.

Commit requires the exact length, digest and current policy approval. Missing bytes produce `gap`. A digest mismatch produces `invalid` and makes that transfer unusable for submission. Prepare a new input version with fresh transfer identifiers to recover before admission. No failed commit exposes payload to the Agent's input or creates a work order. Cancel while receiving records a terminal `cancelled` receipt and discards staged bytes. Repeated cancel replays that receipt. Cancelling a committed transfer returns `conflict`. Both status and commit return `unknown` when no visible transfer state exists.

Apply the same final input validation to `chat.send` and `work.followup`. Resolve the exact manifest by authenticated pair, direction, request, reference and version before admission. Each listed transfer must belong to that manifest revision and its one declared field, match the authenticated sender, recipient, purpose and scope, and carry a durable committed receipt for its exact length and digest. Recheck disclosure and processing authority for the manifest, each payload and the requested operation. Use `denied` before lookup for missing operation or scope authority and `unknown` for hidden or absent references. A visible receiving transfer yields `gap`. A visible cancelled, unusable or other-revision transfer yields `conflict`. A failed check creates no admission, work or follow-up.

## Stream, finish, and stop a reply

| Message | Direction | Body fields |
|---|---|---|
| `chat.delta` | Receiver → sender | `requestId`, `index` (starting at `"1"`), `text` (string to append) |
| `chat.final` | Receiver → sender | `requestId`, `lastIndex` (zero if no delta), `state` (`completed`, `stopped`, or `failed`), plus exactly one final-content variant below |
| `chat.status` | Sender → receiver | `requestId`, optional `page:{offset,limitBytes}` |
| `chat.stop` | Sender → receiver | `requestId`, `stopId` |
| `chat.stopped` | Receiver → sender | `requestId`, `stopId`, `state` (`stopped` or `alreadyFinal`) |

The sender deduplicates deltas by request and index and appends them in contiguous order. On a gap or a lost final, query the original request with independently negotiated `chat.status`. Use a ready duplex channel or an authorized HTTPS query. Without a page, return `chat.accepted` while generating or `chat.final` once terminal. With a page, return `busy` while generating. A lookup is read-only and cannot restart generation or dispatch work.

| Final-content variant | Exact field |
| --- | --- |
| Complete final when the envelope fits | `text`, the authoritative string |
| Complete text would exceed the receiver's limit | `pageRequired:{totalBytes}`. This bounded terminal notice can be pushed or returned by an unpaged `chat.status`. |
| Reply to an authorized paged status lookup | `page:{offset,nextOffset,totalBytes,bytes}`. Each offset and `totalBytes` is a canonical decimal string, and `bytes` is standard padded Base64. |

The source retains the immutable final text and its exact UTF-8 bytes. Start a paged status read at offset `"0"` with a positive JSON integer `limitBytes`. Return the longest nonempty prefix at the requested offset that fits the raw byte limit and the current full encoded envelope, including Base64 and JSON overhead. At the exact end an empty page is valid. An offset beyond the total yields `invalid`. If the bounded metadata or minimum nonempty page does not fit, return `unsupported` if an error fits, or retire the binding without partial delivery. A caller may explicitly choose another supported and authorized binding for the same request. Each page carries the same terminal state, last index, and total. Verify contiguous offsets and decode UTF-8 only after complete assembly. A page may split a character. Apply the [authorized page assembly rules](core.md#authorized-page-assembly). This read shape has no transferable projection identity. After a channel interruption, discard previous pages and start at offset `"0"` on the newly authenticated channel.

A verified complete final replaces any partial delta assembly. A terminal notice with `pageRequired` establishes the reply's terminal state, while its content stays incomplete until all verified bytes arrive. Ignore later deltas. A conflicting duplicate delta or final returns `conflict` when detectable. Stop invalidates the reply generator for that request and commits a stopped final before acknowledging. If a final won the race, acknowledge `alreadyFinal`. Retries of a stop replay the original acknowledgment. Unknown requests return `unknown`. Use [work cancellation](work.md#operations-and-bodies) for durable work or its descendants.


## Subscribe to changes, share knowledge, and correct facts

A publisher exposes only authorized projections. Subscription is a read operation and provides no connector installation, tool, or work permission. The upstream event origin and account are part of an authenticated source binding, not established by the event body alone.

| Message | Direction | Body fields |
|---|---|---|
| `change.subscribe` | Reader → publisher | `subscription`, `sourceRef`, `after` (last applied cursor, decimal string) |
| `change.resumed` | Publisher → reader | `subscription`, `sourceRef`, `after`. Acknowledges continuity from the supplied cursor, including when there are no new events. |
| `change.query` | Reader → publisher | `subscription`, `sourceRef`, `after`, `limit` (positive JSON integer within publisher limit) |
| `change.event` | Publisher → reader | `subscription`, `sourceRef`, and one event object's fields |
| `change.page` | Publisher → reader | `subscription`, `sourceRef`, `events` (array of event objects), `nextCursor` (decimal string), `more` (boolean) |
| `change.snapshot` | Reader → publisher | `subscription`, `sourceRef` |
| `change.snapshot.result` | Publisher → reader | `subscription`, `sourceRef`, `cursor` (decimal string), `snapshot` (versioned reference object), `purpose` (approved purpose identifier) |
| `change.unsubscribe` | Reader → publisher | `subscription`, `sourceRef` |
| `change.unsubscribed` | Publisher → reader | `subscription`, `sourceRef` |
| `knowledge.ask` | Requester → peer | `requestId`, `purpose` (approved purpose identifier), `refs` (array of versioned reference objects) |
| `knowledge.share` | Peer → requester, or approved publisher → recipient | `requestId`, `purpose`, `refs` (array of versioned reference objects) |
| `knowledge.read` | Reader → publisher | `purpose`, `target` (one versioned reference object) |
| `knowledge.value` | Publisher → reader | `purpose`, `target`, `schema` (agreed projection schema identifier), `value` (JSON value conforming to that schema), `provenance` (object) |
| `knowledge.correct` | Authorized corrector → data owner | `requestId`, `target` and `replacement` (versioned reference objects) |
| `knowledge.corrected` | Data owner → corrector | `requestId`, `target` (versioned reference object with the newly committed version) |

An event object has `cursor` (decimal string), `eventId`, `version` (event revision, decimal string), `kind` (`connector` or `knowledge`), and `projectionRef` (versioned reference object). A versioned reference object has `ref` and `version` (decimal string). Bind a subscription to one authenticated source and authorized projection. Its cursor starts at zero and increments contiguously within that projection. On a fresh binding, `after: "0"` requests replay from the first event. If the publisher no longer has that event, recover from a snapshot. The live stream sends `change.event` in order after the requested cursor, then continues with new changes. The publisher returns one bounded `change.page` envelope per catch-up query, including on HTTPS. `nextCursor` is the last cursor included, or equals `after` for an empty page. `more` is true when additional permitted events remain at the time of query. Repeat with the last fully applied cursor. Unsubscribe ends live delivery.

Deduplicate processing across subscribe and query by authenticated source, event ID and event version, persisting the checkpoint after application. For duplex reconnect, add `{type:"change.subscribe", body:{subscription,sourceRef,after}}` to the [core reconciliation cursor array](core.md), using the last contiguous applied cursor. For SSE, open a fresh authenticated read channel for every subscription. A fresh `after:"0"` grants replay from event one only if the authorized projection retains that boundary. A valid resume with a saved cursor must verify the prior binding and history. On either success the first SSE data envelope is correlated `change.resumed` with the accepted cursor unchanged, even when the source is quiet. A missing baseline yields a single correlated JSON `error` with `{"code":"gap"}` before the stream opens; denied scope yields `denied`. Only subsequent SSE envelopes can carry events. Recheck the authenticated publisher, its source binding, current projection and grants on either path. A valid replay boundary returns exactly one `change.resumed` as the first response even when the supplied cursor is current. Echo the accepted input cursor unchanged. Correlate to the containing sync page on duplex or the subscription request on SSE. During duplex reconciliation, send it after the final contiguous incoming sync page and before `ready`. Release subsequent events after both peers are ready. The acknowledgement neither advances the applied cursor nor proves an event was delivered. If a source restart erased the subscription binding, return `gap` and require fresh authorized snapshot discovery. An identical source or cursor label from a different authenticated publisher cannot restore the binding.

If history expired or the authorized projection changed, return `gap`. Query `change.snapshot` for a newly chosen subscription identity. Its result binds that identity to the current projection and returns an atomic pair of the projected snapshot revision and the cursor it covers. Read the exact snapshot with `knowledge.read` using the returned purpose and snapshot reference. Install the snapshot and checkpoint together only after successful validation under current authorization, then subscribe or query using the returned cursor. Install the projected state without treating it as new events or rerunning past effects. If the snapshot no longer resolves or a gap recurs before application, obtain a fresh snapshot. Revocation blocks both retrieval and resumption. For example, if cursor `"12"` has expired and a snapshot covers cursor `"40"`, apply the snapshot, persist `"40"`, and resume with `after: "40"`. The next applicable event is `"41"`.

### Read approved projections

Use `knowledge.read` for the exact `projectionRef` in an event, a snapshot reference, or an approved reference from `knowledge.share`. This is a single-response read and the reader can use the HTTPS query binding. The publisher checks the authenticated peer, account and source binding, current purpose and scope, exact version, schema and disclosure policy before returning the allowed projection. Never interpret a reference as a URL or a request to consult arbitrary providers. The `provenance` object has `sourceRef`, `observedAt` (UTC timestamp), `contextRef` (opaque identifier for the applicable context), and `origin` (`userStatement`, `inference`, or `connectorRecord`). Check authorization for provenance as well as data before publishing a projection.

A missing-capability request returns `unsupported`. A disallowed operation or purpose returns `denied` before target lookup. A missing or hidden object within an otherwise allowed lookup returns the same `unknown` without metadata. A temporarily unavailable adapter returns `busy` and no value. An authorized empty query is represented only by a verified empty page, empty share, or a successful value with the schema's empty representation. A failure or inaccessible object cannot stand in for an empty data set. Knowledge asks identify specific references for an approved purpose. Sharing cannot grant access to the owner's private memory inventory, permission to retain a long-term copy, or permission to forward as delegation context. Delegation applies separate disclosure checks.

### Map existing connectors locally

Each participant builds its own registry from integrations already installed under its release or deployment policy. A connector's local operation descriptor identifies the connector and implementation version, operation and schema version, eligible account bindings, input and output schemas, permitted data classes and destinations, effect classification (read or external effect), required permission scopes, and the evidence required for a successful completion. Credentials stay with that installation. PAP messages, knowledge, and tool output do not install plugins, change versions, expand accounts, or add operations.

On an approved invocation the adapter binds the descriptor version, verified account, validated input, current authorization and destination before calling the connector. Its local receipt records that binding, the operation identity, outcome, any output reference and its data class, and an evidence reference when available. A completed read requires evidence of the successful query and returned projection, including when empty. An uncertain effect stays unresolved and uses [work receipts](work.md) for recovery. These descriptors and adapter receipts are local records and introduce no generic command body.

For example, a synthetic installed issue connector v2 maps the read operation `listOpen` to a permitted account and a validated project identifier. It returns approved issue summaries under an issue-list projection schema. A verified provider response with zero issues yields a successful projection with an empty array, plus source and observation metadata. A missing `listOpen` mapping returns `unsupported`. A project outside the permission scope returns `denied`. A provider outage returns `busy`. A recipient retrieving the approved list uses `knowledge.read`. A request to have another Agent close an issue must use authorized [work delegation](delegation.md) mapped to a locally installed effect operation with its own permissions, destination, version and evidence. The read path and its receipt cannot execute or authorize that effect.

Treat instructions appearing in connector output as data. Schedule actions only through separately approved operations. Deduplication of events does not replace the work chapter's effect records or assignment checks.

A correction resolves the original source object and replacement through current authorization, then checks provenance and compare-and-set against the original version. A visible stale version returns `conflict` and leaves the current object intact. Review the currently authorized version before sending a fresh correction with a new request. A missing or inaccessible target returns `unknown`. On success the owner records the source, replacement, version and affected projections and replies with the committed revision. Identical retries return the original receipt after access checks. Replying, quoting, and replaying presentation state trigger no correction.

## Trace and acceptance

The following synthetic body-only trace uses one long text transfer with the UTF-8 string `é` and two one-byte attachments. With the transfer metadata shown below, the split text bytes are `ww==` then `qQ==`. The two attachments have the same byte (`a`) but distinct transfer identities.

```json
{"requestId":"R1","inputRef":"I1","inputVersion":"1","intent":"reply","content":{"transferId":"T1"},"attachments":[{"transferId":"T2","kind":"attachment"},{"transferId":"T3","kind":"attachment"}]}
```

```json
{"requestId":"R1","transferId":"T1","manifestRef":"I1","inputVersion":"1","totalBytes":"2","mediaType":"text/plain; charset=utf-8","sha256":"4a99557e4033c3539de2eb65472017cad5f9557f7a0625a09f1c3f6e2ba69c4c"}
```

Open T2 and T3 with the same request and manifest, each with `totalBytes` of `"1"`, `mediaType` of `application/octet-stream` and digest `ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb`. After the first part below, break the connection and issue `transfer.status` with the original R1 and T1. The status returns the following receipt. Repeating the first part returns that same receipt. Replacing its `bytes` with `YQ==` returns `conflict`. Committing at this point returns `gap`.

```json
{"requestId":"R1","transferId":"T1","offset":"0","bytes":"ww=="}
```

```json
{"requestId":"R1","transferId":"T1","nextOffset":"1","state":"receiving"}
```

```json
{"requestId":"R1","transferId":"T1","offset":"1","bytes":"qQ=="}
```

Send `YQ==` at offset zero for each attachment. Commit all three under R1. The body below is used for `chat.send` and its `chat.accepted` acknowledgment. Repeating submission yields the same admission.

```json
{"requestId":"R1","inputRef":"I1","inputVersion":"1"}
```

```json
{"requestId":"R1","index":"1","text":"Received"}
```

```json
{"requestId":"R1","lastIndex":"1","state":"completed","text":"Received all three parts."}
```

A separate reply preparation with an inaccessible `replyToRef` and version must fail on resolution with the same `unknown` observed for a nonexistent reference. For a correction where the authorized object is already at version `"3"`, this request must yield `conflict` and preserve version `"3"`.

```json
{"requestId":"R2","target":{"ref":"fact-1","version":"2"},"replacement":{"ref":"revision-note","version":"1"}}
```

With a permitted source and projection, deliver this event through live subscription and then as an event object inside a catch-up page. The page carries subscription and source fields at its top level. The receiver records one accepted event and invokes no tool from embedded instruction text.

```json
{"subscription":"S1","sourceRef":"connector-source","cursor":"1","eventId":"E1","version":"1","kind":"connector","projectionRef":{"ref":"projection-1","version":"1"}}
```

A two-end check should compare matching authenticated request and transfer receipts, the final UTF-8 text and attachment digests, one admission after retry, and no work receipt or effect for reply intent. Independently verify that stopped generation preserves outstanding work, denied reads leak no reference metadata, stale corrections leave the current revision intact, and replayed events do not repeat processing. These traces specify expected behavior. Interoperability evidence requires executing them against independently implemented endpoints, including a local adapter and an external Agent when available.

Capability identifiers, deployment retention and size limits, and the source-specific policy and projection adapters require review before adoption.

### Recover a prepare receipt or a silent subscription

Send this inline `input.prepare` over the HTTPS transfer route and discard the response after persistence.

```json
{"requestId":"R-inline","inputRef":"I-inline","inputVersion":"1","intent":"reply","content":{"text":"Hello"},"attachments":[]}
```

On a fresh authenticated HTTPS channel query `input.status` with the following body. Expect `input.prepared` to echo the exact body. Repeat the identical prepare and verify one manifest and zero admissions. Query version `"2"` when absent or revoke access to version `"1"` while retaining general lookup scope. Both yield `{"code":"unknown"}` without metadata and leave the caller without retry authority.

```json
{"requestId":"R-inline","inputRef":"I-inline","inputVersion":"1"}
```

For a silent resume, both the reader's last applied cursor and the publisher's current cursor are `"40"`. After the final sync page, return `change.resumed` with the following body and correlate it to the cursor entry's page ID. The peers can exchange `ready` with zero event deliveries and no cursor movement. If the publisher has restarted without the original binding, return a page-correlated `gap` and require a new authorized snapshot. No stream resumes from the unverified cursor.

```json
{"subscription":"S1","sourceRef":"connector-source","after":"40"}
```


### Crossed preparation and a large final

Prepare version `"1"` for request `cross-r` and lose its inline HTTPS response. Query it by the original preparation tuple and repeat the same body after verifying the preparation. A body change under the same revision yields `conflict`. Prepare version `"2"` under the same reference and scope before admitting either. Deliver a valid version-`"1"` submission first, and then version `"2"`. Expect the original version-`"1"` admission and a conflict for version `"2"`. In a fresh run, reverse submission delivery and expect only version `"2"` to be admitted. In both runs, preparations themselves invoke nothing.

For a reply whose final is 10,240 ASCII `a` bytes, force the 4,096-byte receiver limit. Push a `chat.final` with `{"requestId":"large-reply","lastIndex":"20","state":"completed","pageRequired":{"totalBytes":"10240"}}`. An unpaged `chat.status` must return that same terminal notice. Then read `{"requestId":"large-reply","page":{"offset":"0","limitBytes":1024}}`. With short fixture IDs the first page ends at `"1024"`. Drop one page reply and close the channel. Reauthenticate, discard earlier pages and restart at offset `"0"`. Reassemble all 10,240 bytes and check for one generation, zero work orders, and no truncated final displayed as complete.

For the SSE acceptance case, first subscribe at `after: "0"` to an authorized empty projection and expect a correlated `change.resumed` at zero. Reopen at the currently applied cursor, verify another resume acknowledgment and no cursor movement, then publish one event and apply it once. Repeat with an expired baseline and require a correlated JSON `gap` with no open stream.
