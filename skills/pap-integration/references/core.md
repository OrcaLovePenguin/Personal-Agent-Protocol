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

## Negotiation

The accepting endpoint sends `hello` first in a duplex channel. It assigns a fresh `channel` and increases `epoch` for that pair and binding before admitting the channel. A new duplex epoch supersedes the old duplex channel for the same paired devices. HTTPS sessions have independent channel IDs and use generations from a separate namespace. The initiator echoes the received channel and epoch in its own `hello`. Each starts at sequence `"1"`.

```json
{"v":1,"channel":"c-7","epoch":"8","seq":"1","id":"h-1","type":"hello","body":{"role":"agent","offer":["work.status","work.cancel","monitor.read"],"want":[],"maxBytes":65536,"windowBytes":131072,"versions":{"artifact":2,"monitor":1,"storageTransfer":1,"vaultSync":1,"interactiveView":1,"lightScore":1}}}
```

`hello` requires `role`, `offer`, `want`, `maxBytes`, and `windowBytes`. `versions` is optional. The public role Host uses the literal `app`. The other role is `agent`. Reject a role that disagrees with authenticated identity. `offer` and `want` are arrays of unique exact operation names. `offer` names operations the sender serves and `want` names those it requests. An operation can run toward its serving peer only if it is offered there, wanted by the requester, supported by the selected binding, and allowed under current grants. Each receiver computes that intersection for its own direction. Offer alone grants no access.

The optional `versions` object maps `artifact`, `monitor`, `storageTransfer`, `vaultSync`, `interactiveView`, and `lightScore` to independent positive JSON integers. Each endpoint advertises one value per key. Both must advertise the exact value required by the operation. `monitor.read` requires `monitor:1`. Light Score requires `lightScore:1` independently of interactive views and artifacts. Omission or mismatch disables the dependent operation. Recognize no automatic fallback to another body, wire version, or binding. Unrecognized operation names in negotiation authorize nothing.

Advertise initiating operation names. For example, `work.status` and `work.cancel` are negotiated independently. Their `work.receipt` and `cancel.receipt` responses inherit the original operation's admission and require `replyTo`. A stream's events inherit its authorized subscription, which the receiver verifies using its subscription state. Sibling chapters name any separately initiated notification and the operation and scope that permit it. A capability may explicitly group request types under one name. `monitor.read` is the negotiated operation for the monitoring query, subscription, and recovery requests defined in [Monitoring](monitoring.md). Control messages `hello`, `sync`, `ready`, `ack`, `revoke`, and `error` are reserved and follow the control state machine without separate offers.

`maxBytes` is the largest inbound message in encoded UTF-8 bytes and `windowBytes` is the inbound budget for outstanding data bytes in that direction. Both are positive and `maxBytes` must fit within `windowBytes`. The binding sets a bootstrap limit before reading `hello` to bound pre-negotiation allocation. Both endpoints need the same binding profile for that limit. The receiver may impose smaller operation budgets. The advertised values above are synthetic. The limits apply per message and direction.

## Admission and sequencing

The duplex channel progresses from authenticated to negotiated to reconciling to ready. Closing a channel retires its epoch and discards pending channel-bound actions. Terminal business outcomes and durable request keys outlive the channel. Before ready, allow only handshake, acknowledgement, reconciliation, liveness, and authorized revocation, stop, and status traffic.

1. Validate the frame and verified channel context before using its contents. Reject a message for an old or mismatched channel. Compare `seq` with the next expected sequence. On a duplicate, out-of-order value, or gap, suspend application traffic and replace the channel after reauthentication. A stale `ready` cannot affect a new epoch.
2. Validate message direction, phase, and shape. Recheck the grant and required scope before target lookup, including access to cached replies. Verify the negotiated operation and version before execution. Use the chapter's rules for target and state validation.
3. For a mutation, reserve the business key atomically with the acceptance decision before invoking a side effect. Scope deduplication to the authenticated authority, operation, and business key. Match the validated immutable values by structural equality, ignoring object member order. A matching duplicate obtains the original decision or current status. A reused key with different intent yields `conflict`. Never carry the transport ID across epochs as the deduplication key.
4. Acknowledge reception independently of admission, durability, execution, and presentation. Only a domain receipt proves its stated transition. When the external system's commit cannot be verified, preserve the uncertain outcome and reconcile before allowing another effect.

Both duplex peers send reconciliation as `sync` pages using the body `{syncId,page,last,revocations,stops,queries,cursors}`. `syncId` identifies the round, `page` starts at `"1"` and rises by one, and `last` is boolean. Each page has all four arrays, which may be empty. A page may batch revocations and may carry at most one entry across `stops`, `queries`, and `cursors` combined. Put each additional entry on its own page.

| Array | Entry |
|---|---|
| `revocations` | `{grantRef,grantVersion}` identifies the invalidated grant version. |
| `stops` | `{type,body}` carries the exact authorized stop type and original stop body. For `work.cancel`, carry `{requestId,cancelId,orderId?}`. |
| `queries` | `{type,body}` carries a domain status type and its exact lookup body. For `work.status`, carry `{requestId,orderId?}` from the original business references. |
| `cursors` | `{type,body}` carries the subscription's defined resume shape. With type `monitor.read`, use `{subscription,run,revision}` from the last contiguous applied monitor state. |

Bound page count and total buffered bytes locally before beginning reconciliation. A peer validates and applies authoritative revocations and authorized stops as their pages arrive. Notifications cannot revoke someone else's grant or create a stop that the sender lacks authority to request. Wait for the last contiguous page before sending any entry response, including a stop receipt or refusal. This gives a later page's revocation precedence over disclosure. Resolve queries through the domain status operations and resume each subscription or return a fresh snapshot under current authorization. Set `replyTo` on each entry response to the envelope ID of its containing page. The one-entry rule correlates a refusal without echoing a target identifier. For separate queries on pages with IDs `p-1` and `p-2`, return the first receipt with `replyTo: "p-1"` and the second refusal with `replyTo: "p-2"` and body `{"code":"unknown"}` if that second target is absent or hidden within an authorized lookup. Recheck current grants at delivery. An interrupted or incomplete round cannot open the affected channel. Reconnect and restart the round with fresh identifiers and the current durable facts.

Send `ready` with `{syncId}` matching the received round after completing reconciliation and sending the corresponding receipts or refusals. Use `replyTo` for the ID of the peer's final `sync` envelope. Admit fresh work or new assignments only once both peers have exchanged matching `ready` messages. Reconcile old submissions and assignments through their status and cancellation operations. Never silently replay them. Keep any unconfirmed old operation or assignment scope frozen until authoritative reconciliation confirms its available action. Unaffected authorized scope may proceed after readiness even if an optional capability was denied. Readiness leaves presentation control and grant decisions to their respective authorities.

## Flow control and recovery

In duplex traffic, each receiver sends `ack` with `{through,creditBytes}`. `through` is the highest contiguous sequence received from its peer, and `creditBytes` is the absolute byte budget available for data after that watermark, bounded by `windowBytes`. On a newer valid acknowledgement, retire sent data through that watermark. Subtract data already sent above it before sending more. Ignore stale watermarks and never add advertised credit to the previous value. A receiver may update credit at the same watermark through a later sequenced `ack`. An `ack` alone never elicits an `ack`.

Reserve separate bounded inbound capacity and processing time for handshake, acknowledgement, revocation, stop, and liveness traffic. Send these controls before interactive data, then schedule monitoring and attachment traffic fairly across work. Use discrete limited chunks with a scheduling decision between chunks. Bound queues because application traffic already written to a stream cannot be preempted. If a monitor consumer falls behind, signal a gap and offer a current authorized snapshot as described in [Monitoring](monitoring.md). Durable terminal facts remain available for authorized lookup. Use binding liveness mechanisms without turning heartbeats into work.

After a transport timeout or lost receipt, mark the outcome unresolved. Reauthenticate and query by original business key, using another supported binding only through an explicit authorized choice. A late receipt may confirm the original fact and cannot create new work. Retry a mutation only when the domain procedure permits it and its deduplication record remains authoritative. Use the same immutable intent and business key. Retain deduplication records through the supported recovery horizon. Outside that horizon, require explicit reconciliation and never treat missing history as permission to execute again.

## Bindings

The binding supplies authentication, verified context, transport limits, and liveness. It passes the same logical envelopes into the same validators and operation handlers. Choose bindings explicitly. Assess each independently against the same positive, missing-capability, revocation, and interruption cases.

| Binding | Candidate mapping |
|---|---|
| In process | Inject verified principal, device, pair, role, and grant context from a trusted host adapter. Use two ordered message queues per active channel and apply the duplex state machine and limits. Exercise the same validation on structured inputs, including the encoded size calculation and closed body rules. Built-in code calls the same operation handlers through this boundary. |
| WSS | Use one ordered duplex connection per paired device combination and accept the `pap.v1` subprotocol only when supported. Authenticate the connection before sending `hello`. Map each envelope to one complete text message regardless of WebSocket fragmentation. Use native ping/pong and terminate on an unrepairable framing or sequencing failure. |
| HTTPS query | Establish an independently authenticated read channel using the session exchange below. Send one query envelope per POST and return its reply as the sole response envelope. No WSS session is required. |
| HTTPS transfer | Establish an independently authenticated channel using the same exchange. Send one negotiated transfer envelope per POST. Authorize each request separately. No WSS session is required. |
| HTTPS with SSE | Establish an independently authenticated read channel using the session exchange below. Send an authorized subscription envelope to open a one-way SSE response. Each event contains one complete envelope. No WSS session is required. |

For illustration the HTTPS bootstrap uses `POST /protocol/session` with the `hello` body as its JSON request and an accepting endpoint's `hello` envelope as the JSON response. The request body is the initiator's logical sequence `"1"` in the fresh channel. The server response is its own sequence `"1"`. Bootstrap selects this candidate through the media type parameter `application/json; pap=1`. Apply the bootstrap cap in both directions. Subsequent `POST /protocol/query` calls each carry an envelope starting at sequence `"2"`. Allow one outstanding query per read channel. Authenticate each request, bind it to the issued channel and epoch, enforce expiry, and compare the actual authenticated context with the bound context. A query may return an authorized domain receipt or `error` with `replyTo`. Use HTTP 200 for a valid PAP response, including an operation refusal. Use a transport failure for authentication, media type, or framing failure before a PAP exchange can be formed. A lost response can be queried again on a new authenticated read channel. These read channels can locate existing facts without the duplex ready exchange. They cannot create work or bypass its recovery rules.

Use `POST /protocol/transfer` for `input.prepare` when supported on the binding, `transfer.open`, `transfer.part`, `transfer.commit`, and `transfer.cancel` as defined in [Input](input.md). `transfer.status` travels on the query route. Explicitly negotiate each supported operation. Service the transfer direction only after bootstrap and current scope checks and allow one outstanding request per HTTPS channel. Use the same envelope sequence and HTTP response rules as query. Carry bounded encoded chunks in their defined bodies. A streaming upload or a separate authorization to store, synchronize, or use the bytes is outside this staging route.

Before opening or writing, bind the durable transfer record to the authenticated sender, pair, grant version, request and transfer IDs, and the original manifest and destination scope. Validate the current grant at acceptance and at each persistence or commit point. Reserve the open and commit decisions against their durable keys. Deduplicate parts by transfer ID and offset, compare the bytes before accepting a repeat, and return the authoritative next offset. Cancel prevents any later commit if its durable decision wins before commit. Revocation closes the affected channel, invalidates permission to resume the transfer, and prevents any subsequent part or commit under that authority. Preserve the durable outcome for a later authorized query. A commit already recorded before revocation remains the actual staging outcome. Its receipt does not authorize subsequent use.

On timeout or lost response, retire the affected HTTP channel and authenticate a fresh channel. Query the original `requestId` and `transferId` with `transfer.status` before any retry. A receiving receipt permits resume at its `nextOffset` only while the original authority and manifest still match. A committed or cancelled receipt completes recovery. A `denied` or indeterminate outcome blocks further writes. Retry an uncertain open only if the receiver can establish from its durable ledger that the original open did not take effect and its grant remains valid. If that proof is unavailable, keep the original outcome unresolved. An HTTPS session itself grants no other mutation rights.

An integration may also expose `storage.copy` and `storage.change` on the transfer route under a negotiated `storageTransfer:1` and the current storage grant for the specific direction, object version, and destination. These operations follow the durable acceptance and receipt rules in [Synchronization](sync.md). Put `storage.status` and `storage.read` on the query route where supported and authorized. If the storage reply is lost, query the original operation before retrying. The upload receipt cannot stand in for `storage.outcome`. Vault payloads require the separately authorized delivery mechanism in the synchronization chapter.

To subscribe, use `POST /protocol/subscribe` with the negotiated subscription request envelope and accept `text/event-stream`. The authorized response starts with the operation's first event or snapshot, then streams further envelopes. An authenticated, valid subscription refusal is a single JSON `error` envelope. The client reads the SSE response using a streaming HTTP client. Each event has one `data` line with UTF-8 JSON and terminates with a blank line. Envelope order follows the stream. An optional SSE event ID is transport-only. Recover using a fresh channel and the durable cursor defined by the subscription chapter. An attached subscription uses its own read channel and closes that channel on EOF or revocation. HTTPS and SSE have no PAP `ack` exchange. Apply independent in-flight and queue bounds, and close a stalled subscription if it cannot receive a gap notice. Check authorization before every private event. The synthetic paths illustrate message placement. Endpoint discovery, authentication, and deployed paths are supplied by the integration.

Media uses a separate transport with its own protection, admission, and liveness. [Voice](voice.md) describes its relation to call control. A working media connection cannot supply proof for control traffic or an authorization to run work.

## Refusals

`error` has a required `code` and optional non-sensitive `ref`. For a correlated error include `replyTo`. Omit `ref` if echoing it would disclose untrusted input, a protected target, or private diagnostics. Failure to authenticate or decode framing requires transport rejection or closure when no trusted envelope can be formed.

| Code | Meaning | Next step |
|---|---|---|
| `invalid` | Malformed encoding, invalid field, or operation in the wrong phase. | Correct the request or phase before sending anything new. |
| `unsupported` | Wire version, operation, capability version, or format unavailable. | Disable the operation pending explicit compatible negotiation. |
| `denied` | Current permissions, trust, or scope do not permit the request. | Stop and wait for a verified authorization change. Check scope before existence. |
| `conflict` | Immutable intent or state conflicts with the supplied key or precondition. | Query and resolve current state without rewriting the original intent. |
| `unknown` | Authorized lookup cannot find a visible target or outcome. | Reconcile by the original key. Hidden and absent targets yield the same response. |
| `busy` | Receiver temporarily lacks capacity for this attempt. | Back off. Query before another attempt if acceptance is uncertain. |
| `gap` | A missing message, page, or durable update makes a continuation unsafe. | Replace the broken channel or enumerate from an authorized snapshot, as applicable. |

A monitor reader with no cancellation scope receives the following response to a validly encoded cancellation attempt. The receiver checks scope first and produces the same refusal whether or not the target exists.

```json
{"v":1,"channel":"c-7","epoch":"8","seq":"8","id":"e-4","type":"error","replyTo":"m-5","body":{"code":"denied"}}
```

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
