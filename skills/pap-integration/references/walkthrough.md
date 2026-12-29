# Submit and recover one work order

Build a Host and an Agent that can complete the same request even when the Host loses the first receipt. The Agent counts the words in the submitted text `red green blue` and records the local report “Word count: 3.” The Host reconnects, recovers the original order, and retrieves its formal result. Use the [control protocol](core.md), [input](input.md), and [work](work.md) for the message and state definitions.

## Set up both participants

Start with an empty Host journal and Agent ledger. In a controlled environment, pair Host `desk-host` with Agent `count-agent` under `pair-count` using your chosen binding's trusted enrollment. Approve input preparation, conversation submission, word-count work submission, status lookup, result lookup, and report content read for this pair. Restrict content access to the approved report version and purpose. Treat these identities as verified binding context. They do not belong in the message body.

| Participant | Implement |
| --- | --- |
| Host | Connect the user's explicit submission to a small journal. Persist the original pair, `req-count`, the prepared input reference and version, and the unresolved send before handing over `chat.send`. Add the order ID after receiving a valid receipt. |
| Agent | Route the scoped `chat.send` to a durable ledger. Use the authenticated origin, operation and request ID as its unique key. Atomically bind `req-count` and the prepared input to `ord-count` before dispatch. Persist the report version and its relationship to this order before committing completion. |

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

This is a worked example. Record which cases were run in controlled tests and which were verified with independently implemented Hosts and Agents.
