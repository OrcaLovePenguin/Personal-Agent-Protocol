# Control protocol

This draft defines how a Host or Agent establishes a channel, discovers permitted operations, and recovers the outcome of an interrupted exchange. The Host owns local interaction and presentation. The executing Agent owns its work records and results. Two Agents can cooperate over their own pairing while the Host is offline. Connectivity, model availability, active presentation authority, data access, and execution authority each require separate checks.

The encodings, binding rules, and limits below are proposed for interoperability review. The examples show expected behavior. They provide no implementation or deployment evidence.

Use [message format and identity](#message-format) to build the boundary, [negotiation and sequencing](#negotiation) to open a channel, [recovery and bindings](#flow-control-and-recovery) to reconnect, and [interoperability checks](#interoperability-checks) to verify the adapter.

## Message format

Each control message is one complete UTF-8 JSON object with exactly these members.

| Member | Value |
|---|---|
| `v` | JSON integer `1` for this wire candidate. The document version uses SemVer separately. |
| `channel` | Opaque ID issued by the accepting endpoint for this connection or HTTP session. |
| `epoch` | Accepting endpoint's persistent generation for this pair and binding. |
| `seq` | Contiguous sequence starting at `"1"` independently in each direction and generation. |
| `id` | Unique message ID within the channel and sender direction. |
| `type` | Exact control or operation message name. |
| `replyTo` | Original message ID for a direct reply on this channel. Omit for unsolicited messages. |
| `body` | Closed JSON object defined by the message type. |

IDs are nonempty opaque strings. Generations, sequence numbers, other counters, byte offsets, and the transfer manifest's `totalBytes` are unsigned decimal strings with no leading zeros except `"0"`. Compare them numerically without rounding. Other sizes and nonnegative quantities are JSON integers within the interoperable safe integer range unless the operation explicitly declares a decimal string. Times use UTC RFC 3339 with a trailing `Z`. Omit absent optional fields. Reject duplicate object keys, unknown fields in a known shape, invalid UTF-8, and input beyond the receiver's byte limit. Each message type selects a closed body for the negotiated version. Variants require an explicit discriminator or mutually exclusive required field sets with unambiguous presence. No message may act on a partially decoded body.

`id` and `replyTo` correlate transport messages. For [Work](work.md), `requestId` identifies the initiating request and `orderId` identifies the executing Agent's durable work record. Those business IDs survive channel changes. Each operation chapter defines its own durable keys and receipts.

## Identity and authority

Before exposing PAP operations, the binding authenticates both endpoints and resolves the active pairing. The verified context includes both principals, devices and roles, pair ID, grant version, and expiry. Use the binding's trusted context as the identity source. Keep credentials out of URLs, control bodies, and diagnostics. An Agent-to-Agent pair has its own principals, grants, and lifecycle.

1. Start in the unpaired state. Through an already trusted enrollment route, create a pending enrollment bound to the intended principals, devices, roles, maximum scopes, and short expiry. Use a single-use bootstrap credential or a pairing credential restricted to that enrollment. Limit pending enrollments and failed attempts. Reuse established platform or transport authentication and protected credential storage. Model API keys never serve as pairing credentials.
2. Verify both endpoint identities and obtain local approval of the displayed identities, roles, scopes, and expiry through the trusted enrollment interface. Atomically consume the enrollment credential and record the approved pair and grant version. Only that commit moves the enrollment to active. Expiry, rejection, or exhausted attempts invalidate the pending enrollment and leave PAP unavailable. Concurrent redemption cannot create a second pair.
3. Expiry or revocation disables the affected authority. Reconnect with existing credentials only while the pairing and its current grant remain valid. To repair a lost credential or replace a device or role, invalidate the affected old authority and repeat trusted enrollment. Issue a new credential and advance the stored grant version or create a new pair as appropriate. Retain access to old work only where the new grant explicitly permits it. Old channels and credentials stay invalid. The enrollment and approval interface is deployment-defined.

Recheck expiry, revocation, and current scope on each operation and immediately before a side effect or private delivery. Serialize revocation and acceptance against the same grant state. On revocation, stop dispatch and delivery in the affected scope, end affected subscriptions, discard queued deliveries and uncommitted effects in that scope, and invalidate affected credentials or channel contexts. Preserve durable decisions for later authorized reconciliation. Work that already crossed an external commit point retains its actual outcome and remains subject to its cancellation rules. An expiry is enforced even when no revocation notification arrives.

The grant authority records invalidation durably before notifying peers. While a duplex channel is live it sends the reserved `revoke` message with `{grantRef,grantVersion}`, identifying the invalidated grant version. A receiver accepts this only from the verified grant authority for that bound scope, applies the invalidation idempotently, and acknowledges reception if the channel is still usable. Apply live revocation during negotiation, reconciliation, and ready. Closing a revoked channel or subscription takes precedence over sending a notice on it. HTTP and SSE handlers enforce revocation against the same grant state and close affected streams without delivering further private data. On reconnect, the grant authority includes applicable invalidations in reconciliation under whatever authority remains.

An optional strict cross-device deployment profile requires verified peer identity, TLS 1.3, and evidence that the current HTTPS or WSS connection actually negotiated `X25519MLKEM768` before exchanging private content. Evaluate each connection independently, including reconnect and session resumption. A prior pairing, a support list, a private network, or another connection's evidence cannot satisfy this check. If any requirement is unknown or unsatisfied, block private exchange on that connection. This is a scoped deployment requirement. Media and other bindings have independent trust policies.

### Offline delegated work

A delegated executor that cannot reach the current authority may perform only local computation explicitly authorized for offline use, within its reserved budget and before the offline grant expires. Stop at the first exhausted bound. Hold local outputs until their release is authorized. Every delegated external send, charge, or disclosure requires an online check of current authority at the effect boundary. Order that check and the effect commitment against all ancestor stops, revocation and assignment fencing as one authoritative decision. See [ancestor stop ordering](delegation.md#commit-effects-against-ancestor-stops). Cached permission, a prior online check, an unexpired offline grant, and Host connectivity cannot substitute for that decision. If it is unavailable or denied, withhold the effect.

A parent records cancellation as pending until the affected peer confirms the stop. A partition can prevent the executor from seeing a revocation while valid offline computation is still allowed. Reconcile the actual effects, local computation and budget residue when contact returns. An executor acting under independent authority uses its own grant and records. It cannot treat that authority as permission to continue a stopped or unverified delegated operation.

## Negotiation

For duplex bindings only, after authenticating both endpoints, compare the distinct stable endpoint IDs from the verified pairing as unsigned UTF-8 byte strings in lexicographic order, with a shorter prefix sorting first. The lower ID dials and the higher ID accepts, regardless of the application roles. Reject equal IDs and reverse-direction attempts before allocating an epoch or sending PAP bytes. Endpoint IDs come from the trusted device binding. Envelope fields and display names cannot elect either peer.

When selecting a direct duplex binding, enrollment must verify that the elected dialer can initiate and the elected acceptor can accept on that binding. A configured relay is usable only if it preserves that logical ordering and the verified endpoint identities. If the topology fails this check, report setup as unsupported before dialing or allocating an epoch. Roles such as Host and Agent do not imply that either can listen.

The accepting endpoint owns the durable duplex epoch for the pairing, its ordered endpoint IDs, and the selected binding. Serialize acceptance within that scope. Allocate a fresh `channel` and increment the epoch atomically, retiring the previous channel before sending the first `hello`. Check the active epoch at admission and before applying channel-bound actions. A superseded connection cannot admit new work. Preserve work already accepted under durable business keys. HTTPS read and transfer sessions have independent channels and a separate epoch namespace. The dialer echoes the received channel and epoch in its own `hello`. Each direction starts at sequence `"1"`.

```json
{"v":1,"channel":"c-7","epoch":"8","seq":"1","id":"h-1","type":"hello","body":{"role":"agent","offer":["work.status","work.cancel","monitor.read"],"want":[],"maxBytes":65536,"windowBytes":131072,"versions":{"artifact":2,"monitor":1,"storageTransfer":1,"storageSync":1,"storageRevision":1,"vaultSync":1,"interactiveView":1,"lightScore":1}}}
```

`hello` requires `role`, `offer`, `want`, `maxBytes`, and `windowBytes`. `versions` is optional. The public role Host uses the literal `app`. The other role is `agent`. Reject a role that disagrees with authenticated identity. `offer` and `want` are arrays of unique exact operation names. `offer` names operations the sender serves and `want` names those it requests. An operation can run toward its serving peer only if it is offered there, wanted by the requester, supported by the selected binding, and allowed under current grants. Each receiver computes that intersection for its own direction. Offer alone grants no access.

The optional `versions` object maps `artifact`, `monitor`, `storageTransfer`, `storageSync`, `storageRevision`, `vaultSync`, `interactiveView`, and `lightScore` to independent positive JSON integers. Each endpoint advertises one value per key. Both must advertise the exact value required by the operation. `monitor.read` requires `monitor:1`. Light Score requires `lightScore:1` independently of interactive views and artifacts. Ordinary storage requires `storageTransfer:1`; ongoing changes also require `storageSync:1`, and edited returns additionally require `storageRevision:1`. See the [storage version matrix](sync.md#negotiation-and-common-body-types) for the body fields and independent readback rules. Omission or mismatch disables the dependent operation. Recognize no automatic fallback to another body, wire version, or binding. Unrecognized operation names in negotiation authorize nothing.

Advertise initiating operation names. For example, `work.status` and `work.cancel` are negotiated independently. Their `work.receipt` and `cancel.receipt` responses inherit the original operation's admission and require `replyTo`. A stream's events inherit its authorized subscription, which the receiver verifies using its subscription state. Sibling chapters name any separately initiated notification and the operation and scope that permit it. A capability may explicitly group request types under one name. `monitor.read` is the negotiated operation for the monitoring query, subscription, and recovery requests defined in [Monitoring](monitoring.md). Control messages `hello`, `sync`, `ready`, `ack`, `revoke`, and `error` are reserved and follow the control state machine without separate offers.

`maxBytes` is the largest inbound message in encoded UTF-8 bytes and `windowBytes` is the inbound budget for outstanding data bytes in that direction. Both are positive and `maxBytes` must fit within `windowBytes`. The binding sets a bootstrap limit before reading `hello` to bound pre-negotiation allocation. Both endpoints need the same binding profile for that limit. The receiver may impose smaller operation budgets. The advertised values above are synthetic. The limits apply per message and direction.

## Admission and sequencing

The duplex channel progresses from authenticated to negotiated to reconciling to ready. Closing a channel retires its epoch and discards pending channel-bound actions. Terminal business outcomes and durable request keys outlive the channel. Before ready, allow only handshake, acknowledgement, reconciliation, liveness, and authorized revocation, stop, and status traffic.

1. Validate the frame and verified channel context before using its contents. Reject a message for an old or mismatched channel. Compare `seq` with the next expected sequence. On a duplicate, out-of-order value, or gap, suspend application traffic and replace the channel after reauthentication. A stale `ready` cannot affect a new epoch.
2. Validate message direction, phase, and shape. Recheck the grant and required scope before target lookup, including access to cached replies. Verify the negotiated operation and version before execution. Use the chapter's rules for target and state validation.
3. For a mutation, reserve the business key atomically with the acceptance decision before invoking a side effect. Use the operation chapter’s business key under the authenticated authority. For the [shared request namespace](#request-namespace), deduplicate by verified pair, authenticated direction, and request ID across kinds. Operation kind and scope are immutable bindings in that slot. Other operations use their own documented key. Match the validated immutable values by structural equality, ignoring object member order. A matching duplicate obtains the original decision or current status. A reused key with different intent yields `conflict` when the existing binding is visible under that operation’s rules. Never carry the transport ID across epochs as the deduplication key.
4. Acknowledge reception independently of admission, durability, execution, and presentation. Only a domain receipt proves its stated transition. When the external system's commit cannot be verified, preserve the uncertain outcome and reconcile before allowing another effect.

### Request namespace

For conversation, work, delegation and follow-up admission, use the [shared request namespace and slot lifecycle](work.md#identify-one-request-and-work-item). It defines the durable request key, immutable bindings, conflicts, tombstones, and non-reuse rules. Apply those rules before the generic operation deduplication described above.

### Reconciliation

Both duplex peers send reconciliation as `sync` pages using the body `{syncId,page,last,revocations,stops,queries,cursors}`. `syncId` identifies the round, `page` starts at `"1"` and rises by one, and `last` is boolean. Each page has all four arrays, which may be empty. A page may batch revocations and may carry at most one entry across `stops`, `queries`, and `cursors` combined. Put each additional entry on its own page.

| Array | Entry |
|---|---|
| `revocations` | `{grantRef,grantVersion}` identifies the invalidated grant version. |
| `stops` | `{type,body}` carries the exact authorized stop type and original stop body. For `work.cancel`, carry `{requestId,cancelId,orderId?}`. |
| `queries` | `{type,body}` carries a domain status type and its exact lookup body. For `work.status`, carry `{requestId,orderId?}` from the original business references. |
| `cursors` | `{type,body}` carries the subscription's defined resume shape. With type `monitor.read`, use `{subscription,run,revision}` from the last contiguous applied monitor state. |

Bound page count and total buffered bytes locally before beginning reconciliation. A peer validates and applies authoritative revocations and authorized stops as their pages arrive. Notifications cannot revoke someone else's grant or create a stop that the sender lacks authority to request. Wait for the last contiguous page before sending any entry response, including a stop receipt or refusal. This gives a later page's revocation precedence over disclosure. Resolve queries through the domain status operations and resume each subscription or return a fresh snapshot under current authorization. Set `replyTo` on each entry response to the envelope ID of its containing page. The one-entry rule correlates a refusal without echoing a target identifier. For separate queries on pages with IDs `p-1` and `p-2`, return the first receipt with `replyTo: "p-1"` and the second refusal with `replyTo: "p-2"` and body `{"code":"unknown"}` if that second target is absent or hidden within an authorized lookup. Recheck current grants at delivery. An interrupted or incomplete round cannot open the affected channel. Reconnect and restart the round with fresh identifiers and the current durable facts.

A subscription cursor always completes its page with one bounded correlated baseline or refusal before `ready`, even when the stream has nothing new.

- For a [change stream](input.md#subscribe-to-changes-share-knowledge-and-correct-facts), a `change.subscribe` cursor gets `change.resumed` with the exact accepted `{subscription,sourceRef,after}`, even if no events follow. Ordinary `change.query` instead returns a bounded `change.page`, which can be empty. Register the subscription while verifying continuity, and release events after both peers are ready. A missing binding or replay baseline returns correlated `gap`; invalid authority returns `denied`.
- For a [monitor stream](monitoring.md#duplex-reconciliation), a verified old mapping gets one fresh correlated `monitor.snapshot` before ready. A mapping that cannot establish the source and prior revision yields `gap` and requires fresh discovery. An oversized snapshot yields bounded `busy` without installing a partial baseline.

Send `ready` with `{syncId}` matching the received round after completing reconciliation and sending the corresponding receipts or refusals. Use `replyTo` for the ID of the peer's final `sync` envelope. Admit fresh work or new assignments only once both peers have exchanged matching `ready` messages. Reconcile old submissions and assignments through their status and cancellation operations. Never silently replay them. Keep any unconfirmed old operation or assignment scope frozen until authoritative reconciliation confirms its available action. Unaffected authorized scope may proceed after readiness even if an optional capability was denied. Readiness leaves presentation control and grant decisions to their respective authorities.

## Flow control and recovery

After both valid hellos, each sender begins with its peer's advertised `windowBytes` as data credit and watermark zero. No first ACK is required. Count the complete encoded UTF-8 JSON envelope as data bytes, including whitespace, metadata and encoded payload. Exclude transport framing. Every envelope must fit the peer's `maxBytes` after hello, even if exempt from data credit. Only `hello`, `sync`, `ready`, `ack`, `revoke`, and the bounded stop and terminal control messages are exempt. For this candidate, the additional exemptions are `work.cancel`, `cancel.receipt`, `chat.stop`, `chat.stopped`, `call.interrupt`, `call.interrupted`, `call.end`, `call.ended`, and `error`. Any other message consumes data credit, including query responses and subscription baselines.

In duplex traffic, each receiver sends `ack` with `{through,creditBytes}`. The watermark `through` is the highest contiguous sequence received, including exempt envelopes. The receiver advertises the absolute free capacity of its bounded data-ingress queue after admitting that prefix, at most `windowBytes`. It may advertise less when imposing backpressure. For each send, the sender subtracts the encoded data bytes already sent above the accepted watermark from the advertised credit, floors the available amount at zero, and checks that the next full envelope fits. Retire acknowledged data through that watermark. A larger valid watermark replaces the previous one. A later sequenced ACK at the same watermark may update credit. Ignore an older watermark and never add ACK grants together. A watermark above the highest sequence sent, or credit above the negotiated window, is `invalid` and retires the channel without authorizing further effects.

Acknowledge consumed data within the binding's ACK deadline. Advertise restored credit even if the watermark has stayed the same. An ACK by itself never elicits an ACK. Control reception and bounded operations such as applying a stop must make progress without waiting for application queues or data credit. Reserve finite control memory and processing time separately from data, including enough space to read or reject one exempt envelope at the limit. Process bounded control traffic before data awaiting sequence allocation. Send one complete frame at a time, allocating its sequence in actual send order. Ordered transport bytes already written cannot be preempted. If control capacity, an ACK deadline, a credit stall deadline, or a reconciliation limit is exceeded, close the channel. Neither peer may infer successful delivery from a failure. Use discrete data chunks with a scheduling decision between chunks. If a monitor consumer falls behind, signal a gap when possible and recover a fresh authorized snapshot.

After a transport timeout or lost receipt, mark the outcome unresolved. Reauthenticate and query by original business key, using another supported binding only through an explicit authorized choice. A late receipt may confirm the original fact and cannot create new work. Retry a mutation only when the domain procedure permits it and its deduplication record remains authoritative. Use the same immutable intent and business key. Retain deduplication records through the supported recovery horizon. Outside that horizon, require explicit reconciliation and never treat missing history as permission to execute again.

## Authorized page assembly

A projected read binds one exact immutable byte sequence to its authenticated reader, requested content, purpose, destination, authorized projection, channel and epoch. In `work.read` and paged `chat.status`, offset `"0"` establishes this binding. Each later page rechecks current authority and proves it is slicing that same retained sequence before any bytes are sent. If the scope is denied, return `denied`; if the permitted projection changes or its pinned sequence becomes inaccessible, retire that page stream and return `unknown`. Do not replace its bytes in place. A nonzero offset with no initialized stream on an otherwise authorized new channel returns `gap`.

Those two page formats carry no transferable projection identifier. On any channel or epoch change, the reader discards all incomplete bytes and restarts at offset `"0"` after authorization. On a local authorization change, discard incomplete bytes immediately. A read retired by a projection change likewise needs a fresh authorized channel. Within the same active stream, accept only correlated pages of the original request and contiguous offsets. A shared content reference, total length, or offset does not establish equal projected bytes. A separate chapter can define an authenticated immutable stream identity and its reauthorization rules for resuming across channels, as in [storage readback](sync.md#stage-and-read-ordinary-data-bytes).

## Bindings

The binding supplies authentication, verified context, transport limits, and liveness. It passes the same logical envelopes into the same validators and operation handlers. Choose bindings explicitly. Assess each independently against the same positive, missing-capability, revocation, and interruption cases.

| Binding | Candidate mapping |
|---|---|
| In process | Inject verified principal, device, pair, role, and grant context from a trusted host adapter. Use two ordered message queues per active channel and apply the duplex state machine and limits. Exercise the same validation on structured inputs, including the encoded size calculation and closed body rules. Built-in code calls the same operation handlers through this boundary. |
| WSS | Use one ordered duplex connection per paired device combination and accept the `pap.v1` subprotocol only when supported. Authenticate the connection before sending `hello`. Map each envelope to one complete text message regardless of WebSocket fragmentation. Use native ping/pong and terminate on an unrepairable framing or sequencing failure. |
| HTTPS query | Establish an independently authenticated read channel using the session exchange below. Send one query envelope per POST and return its reply as the sole response envelope. No WSS session is required. |
| HTTPS transfer | Establish an independently authenticated channel using the same exchange. Send one negotiated transfer envelope per POST. Authorize each request separately. No WSS session is required. |
| HTTPS with SSE | Establish an independently authenticated read channel using the session exchange below. Send an authorized subscription envelope to open a one-way SSE response. Each event contains one complete envelope. No WSS session is required. |

For HTTPS query, transfer and SSE, the authorized reader, uploader or subscriber is the HTTP client. The authorized serving endpoint accepts the request regardless of endpoint ID ordering. Select a listener for that operation before connecting. A higher-ID reader can bootstrap against a lower-ID service.

For illustration the HTTPS bootstrap uses `POST /protocol/session` with the `hello` body as its JSON request and an accepting endpoint's `hello` envelope as the JSON response. The request body is the initiator's logical sequence `"1"` in the fresh channel. The server response is its own sequence `"1"`. Bootstrap selects this candidate through the media type parameter `application/json; pap=1`. Apply the bootstrap cap in both directions. Subsequent `POST /protocol/query` calls each carry an envelope starting at sequence `"2"`. Allow one outstanding query per read channel. Authenticate each request, bind it to the issued channel and epoch, enforce expiry, and compare the actual authenticated context with the bound context. A query may return an authorized domain receipt or `error` with `replyTo`. Use HTTP 200 for a valid PAP response, including an operation refusal. Use a transport failure for authentication, media type, or framing failure before a PAP exchange can be formed. A lost response can be queried again on a new authenticated read channel. These read channels can locate existing facts without the duplex ready exchange. They cannot create work or bypass its recovery rules.

| Operation family | Placement |
| --- | --- |
| Input preparation and staged input bytes | Ready duplex, or negotiated HTTPS transfer for `input.prepare`, `transfer.open`, `transfer.part`, `transfer.commit`, and `transfer.cancel`. Read `input.status` and `transfer.status` through duplex status or HTTPS query. |
| Conversation, work submission, and follow-up | Ready duplex for `chat.send`, `work.followup`, and new delegation or assignment. Authorized status lookups may run on duplex during reconciliation. `chat.status`, `work.status`, `work.followup.status`, `work.result.get`, and `work.read` (including pages requested through `chat.status` and `work.read`) can also use HTTPS query with a separately authorized read capability. |
| Assignment status | Negotiate `work.assign.status` independently of assignment and submission. Use duplex status, a typed reconciliation `queries` entry, or an authorized HTTPS query with the [original assignment lookup body](delegation.md#reconnect-without-repeating-an-effect). |
| Delegated effect or cost evidence | `work.evidence.get` is a read-only lookup on duplex or authorized HTTPS query. It uses the original operation, assignment and attempt keys and the requested evidence kind, distinct from report evidence retrieved through `work.read`. |
| Storage stages and application | See the [storage routes](sync.md#control-bindings). Ordinary `storage.stage.inline`, `storage.stage.open`, `storage.stage.part`, `storage.stage.commit`, `storage.copy`, and `storage.change` can use ready duplex or explicitly negotiated HTTPS transfer. `storage.stage.status` reads the staging phase; `storage.status` reads the application phase. Both can use duplex status or HTTPS query. `storage.manifest.open`, `storage.manifest.next`, `storage.read`, and `storage.read.part` use ready duplex or HTTPS query with bounded replies. |
| Protected-value metadata and payload | `vault.use` and `vault.change` are ready-duplex controls. `vault.status` uses duplex status or HTTPS query and requires `kind` (`use` or `change`). `vault.verify` uses ready duplex or HTTPS query. Protected payloads use a separately approved custodian binding. |

Use `POST /protocol/transfer` for `input.prepare` when supported on the binding, `transfer.open`, `transfer.part`, `transfer.commit`, and `transfer.cancel` as defined in [Input](input.md). `transfer.status` travels on the query route. Explicitly negotiate each supported operation. Service the transfer direction only after bootstrap and current scope checks and allow one outstanding request per HTTPS channel. Use the same envelope sequence and HTTP response rules as query. Carry bounded encoded chunks in their defined bodies. A streaming upload or a separate authorization to store, synchronize, or use the bytes is outside this staging route.

Before opening or writing, bind the durable transfer record to the authenticated sender, pair, grant version, request and transfer IDs, and the original manifest and destination scope. Validate the current grant at acceptance and at each persistence or commit point. Reserve the open and commit decisions against their durable keys. Deduplicate parts by transfer ID and offset, compare the bytes before accepting a repeat, and return the authoritative next offset. Cancel prevents any later commit if its durable decision wins before commit. Revocation closes the affected channel, invalidates permission to resume the transfer, and prevents any subsequent part or commit under that authority. Preserve the durable outcome for a later authorized query. A commit already recorded before revocation remains the actual staging outcome. Its receipt does not authorize subsequent use.

On timeout or lost response, retire the affected HTTP channel and authenticate a fresh channel. For a missing `input.prepared`, use `input.status` with the original `requestId`, `inputRef`, and `inputVersion`, even when there is no transfer. An unsuccessful lookup leaves preparation unresolved. For a missing transfer response, query the original `requestId` and `transferId` with `transfer.status` before any retry. A receiving receipt permits resume at its `nextOffset` only while the original authority and manifest still match. A committed or cancelled receipt completes recovery. A `denied` or indeterminate outcome blocks further writes. Retry an uncertain open only if the receiver can establish from its durable ledger that the original open did not take effect and its grant remains valid. If that proof is unavailable, keep the original outcome unresolved. An HTTPS session itself grants no other mutation rights.

Ordinary storage staging and application require the negotiated versions for that operation and a current grant for the direction, object version, and destination. After a lost reply, recover the original phase with its lookup before retrying. A staging receipt establishes staged bytes only. Follow the [synchronization chapter](sync.md) for the application outcome and protected-value rules.

To subscribe, use `POST /protocol/subscribe` with the negotiated subscription request envelope and accept `text/event-stream`. The subscription chapter defines the first correlated envelope. For [change streams](input.md#subscribe-to-changes-share-knowledge-and-correct-facts) it is `change.resumed`; for [monitoring](monitoring.md#duplex-reconciliation) it is a complete `monitor.snapshot`. An authenticated refusal before opening the stream is a single JSON `error` envelope. The client reads the SSE response using a streaming HTTP client. Each event has one `data` line with UTF-8 JSON and terminates with a blank line. Envelope order follows the stream. An optional SSE event ID is transport-only. Recover using a fresh channel and the durable cursor defined by the subscription chapter. An attached subscription uses its own read channel and closes that channel on EOF or revocation. HTTPS and SSE have no PAP `ack` exchange. Apply independent in-flight and queue bounds, and close a stalled subscription if it cannot receive a gap notice. Check authorization before every private event. The synthetic paths illustrate message placement. Endpoint discovery, authentication, and deployed paths are supplied by the integration.

Media uses a separate transport with its own protection, admission, and liveness. [Voice](voice.md) describes its relation to call control. A working media connection cannot supply proof for control traffic or an authorization to run work.

## Refusals

`error` has a required `code` and optional non-sensitive `ref`. For a correlated error include `replyTo`. Omit `ref` if echoing it would disclose untrusted input, a protected target, or private diagnostics. Failure to authenticate or decode framing requires transport rejection or closure when no trusted envelope can be formed.

| Code | Meaning | Next step |
|---|---|---|
| `invalid` | Malformed encoding, invalid field, or operation in the wrong phase. | Correct the request or phase before sending anything new. |
| `unsupported` | Wire version, operation, capability version, or format unavailable, or a complete [work result descriptor](work.md#result-descriptor-size) exceeds the receiver cap. | Disable the operation pending explicit compatible negotiation. For a size refusal, recover the same result through a compatible authorized binding. |
| `denied` | Current permissions, trust, or scope do not permit the request. | Stop and wait for a verified authorization change. Check scope before existence. |
| `conflict` | Immutable intent or state conflicts with the supplied key or precondition. | Query and resolve current state without rewriting the original intent. |
| `unknown` | Authorized lookup cannot find a visible target or outcome. | Reconcile by the original key. Hidden and absent targets yield the same response. |
| `busy` | Receiver temporarily lacks capacity for this attempt. | Back off. Query before another attempt if acceptance is uncertain. |
| `gap` | A missing message, page, or durable update makes a continuation unsafe. | Replace the broken channel or enumerate from an authorized snapshot, as applicable. |

A monitor reader with no cancellation scope receives the following response to a validly encoded cancellation attempt. The receiver checks scope first and produces the same refusal whether or not the target exists.

```json
{"v":1,"channel":"c-7","epoch":"8","seq":"8","id":"e-4","type":"error","replyTo":"m-5","body":{"code":"denied"}}
```

## Optional synthetic conformance profile

Use the [word-count fixture](walkthrough.md#conformance-fixture) to join two independently built adapters without opening a network listener. A test driver launches the selected participant processes and forwards frames over dedicated anonymous pipes, or forwards the same frames over two ordered in-process queues. The driver fixes the peer identity, pair, grant, binding, and clock before opening either data path. Pass the trusted fixture context separately through the launcher. A string received through a PAP frame cannot supply trusted context. The pipe profile is only for authorized conformance tests with synthetic data.

Both variants use one frame per UTF-8 JSON envelope. For pipes, prefix the bytes with a four-byte unsigned big-endian length, excluding the prefix. The in-process variant passes the same envelope bytes with their length. Reject zero or excessive lengths before allocating the body. Version is fixed to wire `v:1`. Use a 4,096-byte bootstrap cap and reject the wrong version or role before sending further application traffic. The driver supplies one named binding per run. It neither discovers nor dials other targets.

| Bound | Fixture value |
| --- | --- |
| Per envelope, both directions | 4,096 bytes before and after hello |
| Data ingress per direction | 8,192 bytes, initially available after hello |
| Reserved control ingress | 16 complete envelopes, 65,536 bytes in total per direction, independent of data credit |
| Reconciliation | At most 8 pages and 16,384 bytes of sync envelopes per sender per round |
| Send ACK after data arrives or advertise released credit after space frees | Within 50 ms of fixture time while the channel is usable |
| No ACK or no usable credit while data is queued | Retire after 500 ms without a progressing watermark or usable additional credit |
| Complete hello, then complete reconciliation | 500 ms per phase after authentication or previous phase completion |
| Receive a complete started frame | 250 ms after the first byte |
| Automated recovery budget for the interruption case | One fresh authenticated connection, then leave any still-unknown work unresolved |

A transport refusal before authentication emits no PAP bytes. Malformed sequences, deadline failures, and exceeded queue limits retire the channel. Emit a safe correlated `error` only if the failure admits a trusted, writable envelope, then close. The test driver may pause or drop frames to exercise these limits. It keeps fixture counters and does not retry work on a participant's behalf.

## Deployment choices

Each integration specifies its trusted enrollment and authentication, supported bindings and endpoint paths, account and grant policy, bootstrap and operation limits, and the retention horizon for recovery records. Agree on the applicable profile with your peer before connecting. Media protection and protected-value delivery have their own channel requirements. The wire shapes and example values in this draft do not establish production defaults.

## Interoperability checks

- Submit a [work request](work.md) over duplex control. Drop the reply and look up the same `requestId` over an independently authorized HTTPS session. Expect the original `orderId` and no second order. Repeat through the in-process adapter. Collect the Agent's durable request binding and each caller's observed receipt.
- Give a peer `monitor.read` with version 1 and no cancellation scope. Expect an authorized [snapshot](monitoring.md) and a correlated `denied` for cancellation. With no read scope, existing and absent targets both yield `denied`. Within a valid lookup scope, compare hidden and absent targets and expect `unknown` for both.
- Interrupt duplex reconciliation after a nonfinal page. Reject a late `ready` from the previous generation. Include an authorized revocation and verify affected queries and events emit no private content even if the resume and revocation were queued together.
- Drop a standalone HTTPS transfer response after a part is staged. Recover the original transfer's durable offset with `transfer.status` and resume from that offset. Revoke the grant before a subsequent commit and verify that the old transfer cannot commit or release private bytes.
- Reject wrong versions, duplicate fields, and over-limit input. Introduce a sequence gap and ensure later mutations cannot cross the gap. Stall an SSE reader and ensure unrelated operation receipts remain available and recovery starts from an authorized cursor or snapshot.
- Measure latency, recovery time, queued bytes, and cancellation delay separately for each binding under equivalent load. For a strict cross-device profile, gather per-connection evidence on each applicable initiation, reconnect, and resumption. Expected examples and controlled local checks cannot substitute for independent endpoint interoperability evidence.

See [Input](input.md), [Delegation](delegation.md), [Presentation](presentation.md), and [Reporting](reporting.md) for further operations and receipts.
