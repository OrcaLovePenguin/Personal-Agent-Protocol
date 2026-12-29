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
| `monitor.snapshot` | Source → Reader | `agent`, `run`, `revision`, `nodes`, `edges`, and `subscription` for a streaming response. |
| `monitor.delta` | Source → Reader | `subscription`, `agent`, `run`, `base`, `revision`, `upsert`, `remove`, `edges`, `events`. |
| `monitor.unsubscribe` | Reader → Source | `subscription`, `agent`, `run` identifying the reader’s subscription on the duplex channel. |
| `monitor.unsubscribed` | Source → Reader | `subscription`, `agent`, `run`, correlated with `replyTo`. |
| `monitor.gap` | Source → Reader | `subscription`, `agent`, `run`, `code` equal to `gap`. Terminates the incremental baseline. |

A node is `{id, parent?, kind, state}`. Omit `parent` for a root. Node `kind` is one of `agent`, `work`, `module`. Node `state` is one of `idle`, `running`, `waiting`, `completed`, `failed`, `cancelled`, `disabled`, `unknown`. These states describe the projected node and do not authorize work transitions. An edge is `{from, to, kind}` with endpoints that are node IDs and `kind` one of `delegates`, `uses`, `reportsTo`. Edges describe topology. They do not provide evidence of an exchange.

An event is `{id, from, to, kind, ordinal}`. The directional endpoints must exist in the resulting graph. Event kind is one of `received`, `executed`, `stored`, `presented`, `rolledBack`. The source emits a stage only when it has corresponding evidence. A rollback record describes a confirmed rollback and carries no implication of successful storage. Event ordinals are positive, increase across deltas for the projection, and order the events within a delta. Event IDs are stable in the projection so duplicate delivery does not repeat the visible event. Omit raw prompts, conversation, credentials, internal model reasoning and private payloads from all monitor messages.

`upsert` is an array of complete changed nodes and `remove` an array of removed node IDs. `edges` replaces the entire structural edge set in the new revision. Before committing a delta, apply its changes to a candidate graph and require unique IDs and edges, a valid acyclic parent forest, and existing parents and endpoints. Apply node removal and removal of all references to it together. A previously active node that now has no visible evidence may be removed or set to `unknown` according to what the source can establish. Invalid deltas leave the last verified projection untouched.

## Establish and recover state

A one-time snapshot is full state at its revision with no events. An initial subscription begins with the same kind of complete snapshot before deltas. Snapshot capture and stream registration must share a baseline so changes after that revision appear as a delta or a detectable gap. A direct snapshot or first subscription reply uses `replyTo`. Later stream messages inherit the authorized subscription. A delta must name the reader's exact current revision as `base` and advance it. Its payload and events are applied once, atomically. An exact duplicate at an already applied revision has no effect. If content differs at the same revision, treat it as `conflict` and establish a fresh snapshot.

A reader ending a duplex subscription discards that projection’s live cursor and sends `monitor.unsubscribe`. The source stops queuing events for the authorized subscription before acknowledging. A duplicate unsubscribe for the same closed subscription is harmless. Any late events for it are ignored by the reader. For SSE, the reader instead closes the response, which closes its dedicated read channel. A source releases the corresponding subscription when its stream ends, its grant is revoked or its liveness expires. Unsubscribing never changes the source’s work.

The monitor cursor is the last applied graph `revision`. On a still-live duplex channel, `monitor.subscribe.after` can carry that revision to continue the same authorized subscription. The reader preserves the matching graph and event deduplication state. The source validates retained continuity and continues with a delta based on that revision when a change is available. During duplex channel reconciliation, the cursor entry with type `monitor.read` carries `{subscription,run,revision}` from the old subscription. It identifies the prior view for reconciliation, and the source provides a fresh authorized snapshot on reconnect. Every SSE open or reopen uses a fresh subscription ID and `after: "0"`. The SSE event ID and any `Last-Event-ID` header never select a monitor revision. On either binding, a channel reconnect, run change, grant change or gap requires a fresh snapshot. An invalid cursor or missing base is `gap`. An unauthorized request is `denied`. A source may bound delivery queues and discard backlog for a slow reader. It signals a gap if it can still send or closes the stream so the reader can reacquire a snapshot. Work never waits for subscriber acknowledgement. Never animate an event inferred from a snapshot or replay an event from a replaced subscription. An adapter translating full topology updates into deltas may retain a projection only when it preserves the authenticated source and run, the exact graph-version succession, and continuity of confirmed event IDs and ordinals. If it cannot establish all three, it signals a gap and establishes a new snapshot. It does not synthesize events from graph differences or redeliver old operations.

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

## Compatibility checks

Run the same scenarios with two different Agent topology shapes. Compare a standalone snapshot with the first streaming snapshot at the same revision. Confirm that a structural edge never lights up on its own, receipt duplicates are applied once, rollback is distinct from storage, and removing a node removes its edges and reassigns or removes its children atomically. Reject cyclic parents, dangling edges and events arriving under the wrong source, run or epoch. Force a gap with a slow reader, reconnect from a fresh snapshot, and switch presenters while an old delta is in flight. Discover an authorized run on a fresh read channel, end the subscription on duplex and SSE, and confirm that switching topology adapters without continuity yields a new snapshot. The new projection must remain separate and the original work must progress with zero subscribers.
