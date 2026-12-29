# Submit and recover one work order

Build a Host and an Agent that can complete the same request even when the Host loses the first receipt. The Agent counts the words in the submitted text `red green blue` and records the local report “Word count: 3.” The Host reconnects, recovers the original order, and retrieves its formal result. Use the [control protocol](core.md), [input](input.md), and [work](work.md) for the message and state definitions.

## Set up both participants

Start with an empty Host journal and Agent ledger. The conformance fixture below pre-enrolls both synthetic endpoints. A real deployment supplies its own trusted enrollment and authorization.

### Conformance fixture

Run the [synthetic profile](core.md#optional-synthetic-conformance-profile) once over anonymous pipes between the two adapter programs and once over ordered in-process queues. The same JSON envelopes and expected outcomes apply. Configure the driver before either endpoint reads any PAP data.

| Input | Fixture |
| --- | --- |
| Verified principal, endpoint ID, device, and role | Host `desk-host`, `01-host`, `desk-device`, `app`. Agent `count-agent`, `02-agent`, `count-device`, `agent`. |
| Pair, grant, and scope | `pair-count`, grant `grant-count` version `"1"`, scope `count-text`, valid from test time `0` through the test (expiry at `10000` ms). |
| Direction and permissions | Host to Agent: `input.prepare`, `chat.send`, `work.submit`, `work.status`, `work.result.get`, and `work.read`. Submission permits only counting words in approved inline text. Content read permits the exact report of work in `count-text`. Agent to Host has no application grants. |
| Binding and endpoints | The driver starts the two participants, connects only those process pipes or queues, and hands out each side's verified context separately. `01-host` dials, `02-agent` owns the epoch, and their first connection uses `c1`, epoch `"1"`. The fresh recovery channel is `c2`, epoch `"2"`. |
| Version and timing | Wire `v:1`, no optional capability versions, limits from the profile. Run normal trace steps within the specified deadlines. Advance the fixture clock explicitly for expiry or timeout cases. |
| Negative authority fixtures | Substitute `03-unpaired` before authentication and require transport refusal with zero PAP bytes. For revocation, invalidate `grant-count` version `"1"` in the authoritative fixture ledger after `work.result` and before `work.read` can be admitted or delivered. The closed channel or a correlated refusal on a still-authorized channel must yield zero report bytes. The ledger retains the original outcome. |

The driver binds these facts to the selected adapter instances. Do not put fixture IDs in control bodies as proof of identity or grant. For the successful trace, establish and compare the Host journal, Agent ledger, the authorized result reference, and the content independently.

| Participant | Implement |
| --- | --- |
| Host | Connect the user's explicit submission to a small journal. Persist the original pair, `req-count`, the prepared input reference and version, and the unresolved send before handing over `chat.send`. Add the order ID after receiving a valid receipt. |
| Agent | Route the scoped `chat.send` to a durable ledger. Use only the verified pair, authenticated direction, and request ID as its unique key. Store kind and scope as immutable values in the shared slot. See the [request namespace](work.md#identify-one-request-and-work-item). Atomically bind `req-count` and the prepared input to `ord-count` before dispatch. Persist the report version and its relationship to this order before committing completion. |

Use a local, deterministic worker for this scenario. It reads only the submitted text and writes one local report associated with the order. It needs neither external data access nor connector authority.

## Wire both adapters

The following pseudocode names local functions. The exchange below supplies the wire messages.

```text
Host on explicit work submission:
    check destination, disclosure policy and negotiated capabilities
    journal the request and immutable input version
    send input.prepare with intent work and validate input.prepared
    mark the request unresolved in the journal
    send chat.send using the saved request and input IDs

Host on channel interruption:
    reconnect within the original authorized pairing
    put work.status in sync.queries using the saved request ID
    include the saved order ID if a valid receipt already supplied one
    receive the correlated receipt and persist the original work pair
    complete ready exchange
    query work.result.get with the verified pair and validate the outcome
    send work.read for the exact report version from the result
    verify the returned pair, kind and ref, and display the plain text

Agent on chat.send for prepared work:
    verify the binding, prepared input, both capabilities and current grant
    atomically reserve or recover the existing request-to-order binding
    dispatch only a newly accepted order, with execution owned by that order
    reply with the durable work receipt

Agent worker on the accepted order:
    recheck permission before performing the effect
    record running and produce the word-count report
    commit the report version and completed outcome to the order

Agent on status or result lookup:
    recheck access and resolve the original binding from the ledger
    return the current work receipt or the formal result

Agent on work.read:
    verify the pair, report version, and current disclosure permission
    return the exact report text as work.content
```

After a timeout or a refused lookup, retain the unresolved request in the Host journal. If the Agent itself crashes with an uncertain outcome, reconcile it against the execution and report records before permitting another effect.

## Run the exchange

Each JSON line is one envelope. IDs beginning with `a` and `h` identify envelopes from the Agent and Host respectively. The Agent accepts both duplex connections. Each direction starts at sequence `"1"` on the fresh channel.

```jsonl
{"v":1,"channel":"c1","epoch":"1","seq":"1","id":"a1","type":"hello","body":{"role":"agent","offer":["input.prepare","chat.send","work.submit","work.status","work.result.get","work.read"],"want":[],"maxBytes":4096,"windowBytes":8192}}
{"v":1,"channel":"c1","epoch":"1","seq":"1","id":"h1","type":"hello","body":{"role":"app","offer":[],"want":["input.prepare","chat.send","work.submit","work.status","work.result.get","work.read"],"maxBytes":4096,"windowBytes":8192}}
{"v":1,"channel":"c1","epoch":"1","seq":"2","id":"a2","type":"sync","body":{"syncId":"a-round1","page":"1","last":true,"revocations":[],"stops":[],"queries":[],"cursors":[]}}
{"v":1,"channel":"c1","epoch":"1","seq":"2","id":"h2","type":"sync","body":{"syncId":"h-round1","page":"1","last":true,"revocations":[],"stops":[],"queries":[],"cursors":[]}}
{"v":1,"channel":"c1","epoch":"1","seq":"3","id":"a3","type":"ready","replyTo":"h2","body":{"syncId":"h-round1"}}
{"v":1,"channel":"c1","epoch":"1","seq":"3","id":"h3","type":"ready","replyTo":"a2","body":{"syncId":"a-round1"}}
{"v":1,"channel":"c1","epoch":"1","seq":"4","id":"h4","type":"input.prepare","body":{"requestId":"req-count","inputRef":"text-count","inputVersion":"1","intent":"work","content":{"text":"red green blue"},"attachments":[]}}
{"v":1,"channel":"c1","epoch":"1","seq":"4","id":"a4","type":"ack","body":{"through":"4","creditBytes":8192}}
{"v":1,"channel":"c1","epoch":"1","seq":"5","id":"a5","type":"input.prepared","replyTo":"h4","body":{"requestId":"req-count","inputRef":"text-count","inputVersion":"1"}}
{"v":1,"channel":"c1","epoch":"1","seq":"5","id":"h5","type":"ack","body":{"through":"5","creditBytes":8192}}
{"v":1,"channel":"c1","epoch":"1","seq":"6","id":"h6","type":"chat.send","body":{"requestId":"req-count","inputRef":"text-count","inputVersion":"1"}}
{"v":1,"channel":"c1","epoch":"1","seq":"6","id":"a6","type":"ack","body":{"through":"6","creditBytes":8192}}
{"v":1,"channel":"c1","epoch":"1","seq":"7","id":"a7","type":"work.receipt","replyTo":"h6","body":{"requestId":"req-count","orderId":"ord-count","revision":"1","stage":"accepted","cancelRequested":false}}
{"v":1,"channel":"c2","epoch":"2","seq":"1","id":"a8","type":"hello","body":{"role":"agent","offer":["input.prepare","chat.send","work.submit","work.status","work.result.get","work.read"],"want":[],"maxBytes":4096,"windowBytes":8192}}
{"v":1,"channel":"c2","epoch":"2","seq":"1","id":"h7","type":"hello","body":{"role":"app","offer":[],"want":["input.prepare","chat.send","work.submit","work.status","work.result.get","work.read"],"maxBytes":4096,"windowBytes":8192}}
{"v":1,"channel":"c2","epoch":"2","seq":"2","id":"a9","type":"sync","body":{"syncId":"a-round2","page":"1","last":true,"revocations":[],"stops":[],"queries":[],"cursors":[]}}
{"v":1,"channel":"c2","epoch":"2","seq":"2","id":"h8","type":"sync","body":{"syncId":"h-round2","page":"1","last":true,"revocations":[],"stops":[],"queries":[{"type":"work.status","body":{"requestId":"req-count"}}],"cursors":[]}}
{"v":1,"channel":"c2","epoch":"2","seq":"3","id":"h9","type":"ready","replyTo":"a9","body":{"syncId":"a-round2"}}
{"v":1,"channel":"c2","epoch":"2","seq":"3","id":"a10","type":"work.receipt","replyTo":"h8","body":{"requestId":"req-count","orderId":"ord-count","revision":"3","stage":"completed","cancelRequested":false}}
{"v":1,"channel":"c2","epoch":"2","seq":"4","id":"a11","type":"ready","replyTo":"h8","body":{"syncId":"h-round2"}}
{"v":1,"channel":"c2","epoch":"2","seq":"4","id":"h10","type":"ack","body":{"through":"4","creditBytes":8192}}
{"v":1,"channel":"c2","epoch":"2","seq":"5","id":"h11","type":"work.result.get","body":{"requestId":"req-count","orderId":"ord-count"}}
{"v":1,"channel":"c2","epoch":"2","seq":"5","id":"a12","type":"ack","body":{"through":"5","creditBytes":8192}}
{"v":1,"channel":"c2","epoch":"2","seq":"6","id":"a13","type":"work.result","replyTo":"h11","body":{"requestId":"req-count","orderId":"ord-count","revision":"3","outcome":"success","basis":"withoutWeb","resultRef":"count-report-v1","evidenceRefs":[]}}
{"v":1,"channel":"c2","epoch":"2","seq":"6","id":"h12","type":"ack","body":{"through":"6","creditBytes":8192}}
{"v":1,"channel":"c2","epoch":"2","seq":"7","id":"h13","type":"work.read","body":{"target":{"requestId":"req-count","orderId":"ord-count"},"kind":"report","ref":"count-report-v1"}}
{"v":1,"channel":"c2","epoch":"2","seq":"7","id":"a14","type":"ack","body":{"through":"7","creditBytes":8192}}
{"v":1,"channel":"c2","epoch":"2","seq":"8","id":"a15","type":"work.content","replyTo":"h13","body":{"target":{"requestId":"req-count","orderId":"ord-count"},"kind":"report","ref":"count-report-v1","content":{"text":"Word count: 3."}}}
{"v":1,"channel":"c2","epoch":"2","seq":"8","id":"h14","type":"ack","body":{"through":"8","creditBytes":8192}}
```

Drop `a7` in the transport and close `c1`. The Agent finishes the order while the Host is disconnected. The ack at `a6` proves reception only. Since the Host never learned `ord-count`, the recovery query uses `req-count` alone. The Agent correlates its status receipt to the Host's sync page. The result lookup then uses both IDs. Read `count-report-v1` using `work.read` and compare its authorized content with the worker output.

## Check both ends

| Scenario | Expected result and evidence |
| --- | --- |
| Lose the receipt after acceptance | The Host journal links `req-count` to `ord-count`, and the recovered result resolves to “Word count: 3.” Check the Agent ledger for one order, one invocation, and one report. Check the Host's outgoing trace for lookup without a second submission. |
| Keep `chat.send` but remove `work.submit` from the effective capabilities | The Host blocks work submission. In a receiver-side negative test, inject the explicit work `chat.send` after authorized preparation. Expect a correlated `error` with `{"code":"unsupported"}` when the capability was not negotiated, or `{"code":"denied"}` when the current grant disallows it. Inspect the Agent ledger and worker for zero orders and zero invocations. |
| Query an inaccessible report with an otherwise authorized `work.read` | Expect the same correlated `{"code":"unknown"}` as for an absent report version. Compare both response bodies and confirm no report content was delivered. |
| Repeat in process | Use two ordered queues and trusted binding context for the same messages. Drop the first receipt at the queue boundary and repeat the assertions. Compare business identifiers, stages and report content across the local and external traces. |

## One-message credit check

Run both fixture bindings using a 256-byte post-hello limit and 256-byte data window in each direction. Keep the original 4,096-byte bootstrap cap. Exchange both hellos, both empty sync pages and both ready messages before the first data frame. None of these controls spends data credit. For this case, replace the input with `café` and use the exact UTF-8 JSON shown below. Its length is 213 bytes. Pad after its closing brace with 43 ASCII spaces to occupy the whole advertised window. Framing adds four bytes on the pipe and is outside the data calculation.

```json
{"v":1,"channel":"c1","epoch":"1","seq":"4","id":"h4","type":"input.prepare","body":{"requestId":"req-count","inputRef":"text-count","inputVersion":"1","intent":"work","content":{"text":"café"},"attachments":[]}}
```

Before the Agent services the data, have it accept the complete frame into ingress and return `ack` with `{"through":"4","creditBytes":0}`. The Host may send a bounded control through reserved capacity but cannot send another data frame. When the Agent frees the ingress entry, it sends a later sequenced ACK with `{"through":"4","creditBytes":256}`, even if no further Host sequence arrived. Verify that the latter ACK restores exactly 256 bytes. Then verify that the prepared result and later work exchange can finish within the limits when each receiver drains one envelope at a time. With a receiver whose reserved control capacity is exhausted, require the bounded failure from the profile and no new admission. Compare the actual byte count and sequences in both implementations. JSON code-point counts would undercount the `é` bytes.

## Additional connection and recovery cases

Use separate fixture runs so the original JSONL trace stays deterministic.

| Exercise | Steps and observable result |
| --- | --- |
| Crossing dials and late readiness | Ask both adapters to dial simultaneously. Reject the `02-agent` attempt before the hello or epoch allocation. Establish `c1` on the elected path, replace it with `c2`, and inject the delayed `c1` `ready`. It cannot open `c2`. Finish `c2` readiness and submit one authorized mutation. Inspect both channel logs for one epoch owner and the ledger for one admission. |
| Full windows, simultaneous stops, and paged recovery | For this case use two Agent endpoints and a synthetic bilateral grant to prepare, submit, query and stop in each direction. Preload one known request per direction. On a ready channel, pause application consumption and send two valid bounded data envelopes of exactly 4,096 UTF-8 bytes in each direction, padding with legal JSON whitespace as needed. Before granting more data credit, send an authorized `work.cancel` from each side. Check that both stop receipts can progress while data is blocked. Then release ingress and check that each ACK advertises the available bytes and permits further data. Reconnect and send two reconciliation pages per direction, placing an authorized stop on page 1 and an authorized status query on page 2. Check that each page can progress within reserved control capacity, that neither response is sent before the last page, and that responses correlate to their actual page IDs before ready. Withhold credit instead and advance the clock past the fixture deadline. The channel closes and both unresolved outcomes remain subject to lookup. Inject an ACK above the highest sent sequence in a separate run and require closure without authorizing another effect. |
| Quiet change stream | Seed an authorized projection whose last event and checkpoint are both `"7"`. Resume using `{"type":"change.subscribe","body":{"subscription":"changes-1","sourceRef":"feed-1","after":"7"}}`. Before ready, expect correlated `change.resumed` with `{"subscription":"changes-1","sourceRef":"feed-1","after":"7"}`. A separate catch-up query at that cursor yields an empty `change.page`. After the ready exchange, complete an unrelated authorized status lookup while the quiet stream still has no events. When the publisher later adds event `"8"`, apply it once. Queue any changes between cursor verification and readiness without releasing them early. If a snapshot replaced a lost cursor first, verify that no event was inferred from the installed snapshot. |
| Same run label after a source restart | Give two authorized sources the run `run-1`. If an old monitor mapping survives, a cursor for its subscription returns a fresh snapshot for exactly its verified source. Clear the mapping and repeat. Expect correlated `{"code":"gap"}` and no snapshot before fresh discovery and subscription. Verify zero cross-source updates and zero replayed events. |
| Request-key collision and an early stop | Give the sender two visible submission scopes and a separate verified cancellation context bound only to the first scope. Durably stop unused `req-stop` in that scope and lose the receipt. Submit matching work late, then try delegation with the same ID in the other scope. Inspect the original stop with the same request and cancel IDs. Expect blocked execution in the first scope and a conflict in the second. Repeat the conflicting lookup with the first binding invisible and require the same `unknown` shape as an absent target. Repeat with cancellation capability but no resolvable scope or namespace-wide grant. An absent or hidden slot yields `unknown` with no reservation or tombstone. Expect zero executions. |

Check the shared slot with a reply and a delegation that reuse an ID on one pair and direction. In the visible case the second admission conflicts; when the first binding is hidden, the response is indistinguishable from `unknown`. Verify one slot and no second dispatch. When a matching stop does exist, deliver late explicit `input.prepare` and check for the original stop receipt and zero manifest writes.

## Replay shared review vectors

The portable [shared review vectors](cases.json) provide canonical behavioral examples for replay and comparison. They describe expected decisions and effects. Use the chapters for wire grammar and deployment behavior. Each case points to its governing rule. The event names, observation names and numeric counters describe the test harness. For example, the `stale` observation means the current presenter cannot use the expired offer under the linked admission checks, and a numeric observed byte offset becomes a decimal string in a wire response.

In the handback fixtures, the Host keeps the accepted local draft and discards the old confirmation. The partial artifact case provides authoritative evidence that display was prevented before native commit. If the fixture instead loses evidence after a possible native commit, use the linked presentation chapter's unresolved status. The root-cancellation fixture with sibling proof starts with an additional authorized sibling recorded in the branch.


This is a worked example. Record which cases were run in controlled tests and which were verified with independently implemented Hosts and Agents.

For an HTTP role check, put the read-only client at a higher verified endpoint ID than the service. The client opens HTTPS query and recovers one existing visible receipt. Reuse that topology with only the lower ID able to listen on WSS; direct duplex setup fails before dialing and allocates no epoch.
