# Read-only monitoring

An authorized reader can observe an Agent's execution topology and confirmed exchanges. A snapshot describes current state. A delta updates that state and may report actual events. The Agent remains responsible for the work when observation pauses or ends.

## Read authority and stream identity

Both participants advertise `versions.monitor = 1` in hello and negotiate the `monitor.read` operation in the reader-to-source direction. The source independently checks a current read grant bound to the authenticated reader, source, run and visible scope. The Host normally follows the current presenter. To project another source, it must separately authenticate that source and hold an explicit grant for its permitted view. Access to monitoring conveys no control over work or the desktop.

The source binds each subscription to the authorized projection and channel epoch. On each fresh transport, the reader discovers available source and run pairs through `monitor.discover` after authenticating and negotiating `monitor.read`. Discovery returns only pairs the authenticated reader may observe, including an empty list when a valid grant has no visible runs. A pair is an identifier for a subsequent read and confers no grant. Snapshot and subscription requests check current read scope again. Keep state keyed by source identity, run and subscription. Never merge views by display names or use an old connection's messages to update a new projection. A short disconnection may leave a clearly stale last-known projection of the same authorized source. A presenter switch detaches the old automatic projection, and revocation invalidates the affected projection and cursor immediately. A separately granted view keeps its independent identity and authorization.

## Messages

The table describes control envelope bodies. ID fields are opaque strings. `revision`, `base`, `after` and `ordinal` are decimal strings. Stream revisions belong to the specified source, run and projection. They are independent of the channel's `seq`.

| Type | Direction | Body |
| --- | --- | --- |
| `monitor.discover` | Reader → Source | Empty object. Usable as an independent read query. |
| `monitor.sources` | Source → Reader | `sources` array of distinct `{agent, run}` objects, correlated to the discovery request with `replyTo`. |
| `monitor.snapshot.get` | Reader → Source | `agent`, `run`. Returns a one-time snapshot independently of a streaming subscription. |
| `monitor.subscribe` | Reader → Source | `subscription`, `agent`, `run`, `after`. Use a fresh subscription ID and `after: "0"` to start from current state. |
| `monitor.resumed` | Source → Reader | `subscription`, `agent`, `run`, `after`. Correlated first response to a successful nonzero duplex resume. |
| `monitor.snapshot` | Source → Reader | `agent`, `run`, `revision`, `nodes`, `edges`, and `subscription` for a streaming response. |
| `monitor.delta` | Source → Reader | `subscription`, `agent`, `run`, `base`, `revision`, `upsert`, `remove`, `edges`, `events`. |
| `monitor.unsubscribe` | Reader → Source | `subscription`, `agent`, `run` identifying the reader’s subscription on the duplex channel. |
| `monitor.unsubscribed` | Source → Reader | `subscription`, `agent`, `run`, correlated with `replyTo`. |
| `monitor.gap` | Source → Reader | `subscription`, `agent`, `run`, `code` equal to `gap`. Terminates the incremental baseline. |

A node is `{id, parent?, kind, state}`. Omit `parent` for a root. Node `kind` is one of `agent`, `work`, `module`. Node `state` is one of `idle`, `running`, `waiting`, `completed`, `failed`, `cancelled`, `disabled`, `unknown`. These states describe the projected node and do not authorize work transitions. An edge is `{from, to, kind}` with endpoints that are node IDs and `kind` one of `delegates`, `uses`, `reportsTo`. Edges describe topology. They do not provide evidence of an exchange.

An event is `{id, from, to, kind, ordinal}`. The directional endpoints must exist in the resulting graph. Event kind is one of `received`, `executed`, `stored`, `presented`, `rolledBack`. The source emits a stage only when it has corresponding evidence. A rollback record describes a confirmed rollback and carries no implication of successful storage. Event ordinals are positive, increase across deltas for the projection, and order the events within a delta. Event IDs are stable in the projection so duplicate delivery does not repeat the visible event. Omit raw prompts, conversation, credentials, internal model reasoning and private payloads from all monitor messages.

`upsert` is an array of complete changed nodes and `remove` an array of removed node IDs. `edges` replaces the entire structural edge set in the new revision. Before committing a delta, apply its changes to a candidate graph and require unique IDs and edges, a valid acyclic parent forest, and existing parents and endpoints. Apply node removal and removal of all references to it together. A previously active node that now has no visible evidence may be removed or set to `unknown` according to what the source can establish. Invalid deltas leave the last verified projection untouched.

## Establish and recover state

A one-time snapshot is full state at its revision with no events. An initial subscription begins with the same kind of complete snapshot before deltas. Snapshot capture and stream registration must share a baseline so changes after that revision appear as a delta or a detectable gap. A direct snapshot or first subscription reply, including `monitor.resumed`, uses `replyTo`. Later stream messages inherit the authorized subscription. A delta must name the reader's exact current revision as `base` and advance it. Its payload and events are applied once, atomically. An exact duplicate at an already applied revision has no effect. If content differs at the same revision, treat it as `conflict` and establish a fresh snapshot.

A reader ending a duplex subscription discards that projection’s live cursor and sends `monitor.unsubscribe`. The source stops queuing events for the authorized subscription before acknowledging. A duplicate unsubscribe for the same closed subscription is harmless. Any late events for it are ignored by the reader. For SSE, the reader instead closes the response, which closes its dedicated read channel. A source releases the corresponding subscription when its stream ends, its grant is revoked or its liveness expires. Unsubscribing never changes the source’s work.

The monitor cursor is the last applied graph `revision`. On a still-live duplex channel, `monitor.subscribe.after` can carry that revision to continue the same authorized subscription. When sending the resume, the reader pauses application of deltas for that subscription, keeping its graph and event deduplication state at `after`. Ignore older in-flight deltas before the correlated resume response. The source verifies the exact source, run, subscription, authority, and retained continuity at `after`, and serializes stream registration at that baseline. It puts a single `monitor.resumed` ahead of all replay or newly captured deltas for the resumed stream. The receipt echoes the request body, including `after`, and is sent even when no change exists. It neither advances the graph nor represents an event. After a matching receipt, apply the first eligible delta only if its `base` equals `after`. Continue in order or signal a gap if continuity is lost.

A run or grant change, invalid cursor, or missing base ends incremental recovery and requires a fresh snapshot. Return correlated `error` with code `gap` for a missing authorized baseline and `denied` for disallowed scope. A failed resume installs no baseline.

### Duplex reconciliation

Use [core reconciliation](core.md#reconciliation) with cursor type `monitor.read` and body `{subscription,run,revision}`. Check current authorization for the read operation before looking up any target. Resolve that tuple against the previous authenticated reader's subscription mapping. The mapping must uniquely identify the source Agent, run, projection, reader and prior channel epoch, and let the source verify the requested revision. The run label alone cannot select a source. Verify the resolved scope and recheck its grant before disclosure.

Each cursor gets one bounded correlated response before `ready`, including when the old revision is still current. With verified mapping and current scope, send a complete event-free `monitor.snapshot` with the resolved Agent, run and subscription, and `replyTo` set to the cursor page envelope ID. Register the subscription on the replacement epoch at that snapshot baseline. Retire the old live cursor and deduplication state and install the new snapshot as one operation. Hold deltas until both peers are ready. Capture changes after the new baseline for ordered delivery or signal a gap after ready if continuity cannot be kept.

If the mapping was lost during a restart, is ambiguous, cannot verify the requested cursor, or its exact source no longer exists within an authorized observation scope, return correlated `error` with `{"code":"gap"}` and omit target identifiers. Retire the old live cursor. After ready, discover again and subscribe to an explicitly selected authorized source and run with a fresh subscription ID and `after: "0"`. Use `denied` when current scope disallows the operation. If the complete snapshot cannot fit the negotiated envelope size, return a bounded correlated `busy` refusal without installing a partial baseline. Recover after ready only when a complete authorized snapshot can be obtained within the negotiated limits. An interrupted round cannot open the channel.

Every SSE open or reopen uses a fresh subscription ID and `after: "0"`. The SSE event ID and any `Last-Event-ID` header never select a monitor revision. A source may bound delivery queues and discard backlog for a slow reader. It signals a gap if it can still send or closes the stream so the reader can reacquire a snapshot. Work never waits for subscriber acknowledgement. Never animate an event inferred from a snapshot or replay an event from a replaced subscription. An adapter translating full topology updates into deltas may retain a projection only when it preserves the authenticated source and run, the exact graph-version succession, and continuity of confirmed event IDs and ordinals. If it cannot establish all three, it signals a gap and establishes a new snapshot. It does not synthesize events from graph differences or redeliver old operations.

## Examples

After authentication, a reader sends `{}` in `monitor.discover` and can receive this `monitor.sources` body.

```json
{"sources":[{"agent":"a","run":"r-a"}]}
```

The reader selects that pair and opens a stream from the current state.

```json
{"subscription":"s-a","agent":"a","run":"r-a","after":"0"}
```

The source returns a complete `monitor.snapshot` body. The same shape without `subscription` serves the one-time read.

```json
{"subscription":"s-a","agent":"a","run":"r-a","revision":"12","nodes":[{"id":"a","kind":"agent","state":"running"},{"id":"w","parent":"a","kind":"work","state":"waiting"}],"edges":[{"from":"a","to":"w","kind":"delegates"}]}
```

The next `monitor.delta` records an observed delivery and a state change.

```json
{"subscription":"s-a","agent":"a","run":"r-a","base":"12","revision":"13","upsert":[{"id":"w","parent":"a","kind":"work","state":"running"}],"remove":[],"edges":[{"from":"a","to":"w","kind":"delegates"}],"events":[{"id":"e-a","from":"a","to":"w","kind":"received","ordinal":"25"}]}
```

A reader still at revision 13 cannot apply this well-formed delta. It discards the delta, marks the view stale and requests a new snapshot.

```json
{"subscription":"s-a","agent":"a","run":"r-a","base":"15","revision":"16","upsert":[],"remove":["w"],"edges":[],"events":[]}
```

On a live duplex channel, assume both sides are at revision `"12"` and no change is queued. Send `monitor.subscribe` with envelope ID `resume-a` and the body below. Before any resumed delta, expect `monitor.resumed` with `replyTo: "resume-a"` and the same body. The reader still has revision `"12"` and displays zero new events. Verify an unrelated status request can complete before a change occurs. When the source records the next change, apply its delta with `base: "12"` once. An older in-flight delta arriving before the receipt cannot advance the baseline.

```json
{"subscription":"s-a","agent":"a","run":"r-a","after":"12"}
```

Two authorized Agents can have the same run label. For example, discovery returns these two pairs and the reader opens `s-a` for Agent `a`.

```json
{"sources":[{"agent":"a","run":"run-1"},{"agent":"b","run":"run-1"}]}
```

On reconnect, a `sync` envelope with ID `sync-p1` carries this page body.

```json
{"syncId":"reconnect-a","page":"1","last":true,"revocations":[],"stops":[],"queries":[],"cursors":[{"type":"monitor.read","body":{"subscription":"s-a","run":"run-1","revision":"12"}}]}
```

With the exact mapping retained and no new events, reply with `monitor.snapshot`, `replyTo: "sync-p1"`, and this body before `ready`.

```json
{"subscription":"s-a","agent":"a","run":"run-1","revision":"12","nodes":[],"edges":[]}
```

If the source restarted without the mapping, reply with `error`, `replyTo: "sync-p1"`, and this body before `ready`. The reader rediscovers after ready and can explicitly select Agent `b` with a new subscription. No delta from `s-a` can update that view.

```json
{"code":"gap"}
```

## Compatibility checks

Run the same scenarios with two different Agent topology shapes. Compare a standalone snapshot with the first streaming snapshot at the same revision. Confirm that a structural edge never lights up on its own, receipt duplicates are applied once, rollback is distinct from storage, and removing a node removes its edges and reassigns or removes its children atomically. Reject cyclic parents, dangling edges and events arriving under the wrong source, run or epoch. Force a gap with a slow reader, reconnect from a fresh snapshot, and switch presenters while an old delta is in flight. Discover an authorized run on a fresh read channel, end the subscription on duplex and SSE, and confirm that switching topology adapters without continuity yields a new snapshot. The new projection must remain separate and the original work must progress with zero subscribers.


For a removed-source variant, retain the old `s-a` mapping, remove Agent `a` while leaving Agent `b` with the same run label, and reconnect at revision `"12"`. With a valid observation scope and no remaining source, expect the same correlated `gap` and a new discovery. If the scope itself was revoked, expect `denied`. Neither response lets the reader substitute Agent `b` or infer an event. A subsequent explicitly authorized subscription to Agent `b` starts from its own event-free snapshot.
