# Work-path cases

Check one side of "hand over a piece of work" before the two sides meet. A Host
team and an Agent team run the same cases against their own program, and the
peer plays the other side. The cases follow the PAP v0.1.0 text and its
[synthetic conformance profile](../../skills/pap-integration/references/core.md#optional-synthetic-conformance-profile).

The cases use anonymous pipes. For the limits of this evidence, see
[Not covered](#not-covered).

## What passing means

**Your adapter must run your product's own protocol, ledger and permission
code.** It may substitute only these three:

1. the worker that does the job;
2. the transport loop that moves frames over the pipe, including the
   [channel cut](#channel-cut) signal;
3. the source of trusted settings: your permission code reads the authority and
   clock of `--trust` instead of your deployment's grant store.

An adapter that answers frames by itself, keeps its own records or checks
permissions on its own proves nothing about the product, even when every case
passes. The peer cannot enforce this; review the adapter with the result.

### Which side has been exercised?

| Evidence | What a pass establishes |
| --- | --- |
| Independently built programs | The [sealed Host and Agent](#checking-the-checker) each play the roles they support against the script, not against each other. The table below lists missing roles and one known disagreement. |
| Fixed messages | The peer supplies the opposite side's scripted frames, including controlled faults. A pass covers the specified exchanges and records only, not another implementation of the sending side. |
| Test doubles only | The [mirror](mirror.py) plays all roles, including those the sealed programs lack. For example, the query-channel Agent and both attachment roles have only this self-test here. It checks the script and checker, not a product. |

In a malformed-frame case the peer observes the write, the channel ending
or a permitted error, and no resulting order or execution in the records.
It cannot tell why a silent peer closed. A grant change instead requires
that the Host did not show the report. A query-channel write requires an
explicit, correlated error; closure alone fails.

A run ends in one of four ways.

| Output | Exit | Meaning |
| --- | --- | --- |
| `PASS` | 0 | Your program behaved as the case requires |
| `FAIL` | 1 | It did not; the line names the step and the reason |
| `UNSUPPORTED` | 3 | The case needs a capability your adapter does not declare. This is not a pass |
| `INCONCLUSIVE` | 4 | Nothing arrived within the peer's own time limit, or the program closed the channel before it was tested. Neither a pass nor a failure |

### Time limits and a busy machine

The peer's own limits are how long it waits for a message, a process start or
an adapter command (5 s), for a case as a whole (60 s), for silence (0.2 s) and
for an optional message or a finishing Host (1 s). Running out of one of the
first two is `INCONCLUSIVE: timing`. The synthetic profile gives hello and
reconciliation **500 ms each**. Exceeding either fails the case, including
when intermediate traffic arrives. The bundled Agent adapters signal setup
completion on a separate pipe before opening the session. Database setup
uses the 5 s startup budget, not the hello budget. Other adapters must be
ready at launch: their hello clock starts as the peer opens the pipe channel.
The peer also checks for outstanding data
at settlement; this is not a measurement of the profile's 50 ms ACK latency.

Before sending a broken frame or changing trusted settings for a Host, the
peer first runs the same actions in fresh storage. It waits through the same
200 ms silence plus 60 ms of margin, sends the intact receipt or authorized
report, and checks that the Host recorded it. This covers a Host deadline
roughly 50 ms **before or after** the test write. The actual test starts
again from empty storage and checks that the channel is open at the write.
A Host that closes too early or misses the intact control was not tested:
`INCONCLUSIVE: not tested`, never `PASS`. A missed protocol deadline still
fails the case.

**A busy machine can still produce a `FAIL`.** A `sealed Host pipe deadline`
means the sealed Host logged a timeout. That closure is not evidence of
refusal. An observed wrong record or a missed protocol deadline still fails.
Other adapters may show only a closed channel. Retry on an idle machine;
repeated inconclusive runs there point to the tested program. Two separate
runs cannot rule out scheduling differences or prove the cause of closure.

## Run it against your program

You need Python 3.10 or newer on macOS or Linux, and a small adapter.

```sh
git clone https://github.com/OrcaLovePenguin/Personal-Agent-Protocol
cd Personal-Agent-Protocol/interop/work_path
python3 -B peer.py lost-first-receipt --testing agent --program "/path/to/your-adapter"
```

Use `--testing host` for a Host. To see it work first, run
`python3 -B sealed_check.py`.

## Cases

| Case | What it proves | Roles |
| --- | --- | --- |
| `durable-first-receipt` | Interrupt immediately on the first receipt, before ACK; recover the same order by request ID after restart | Agent |
| `lost-first-receipt` | A lost first receipt is recovered by request ID after a restart; one order, one execution, one report | Host, Agent |
| `stop-before-work` | A stop recorded before the submission is returned to it; no order | Host, Agent |
| `duplicate-and-changed-submission` | An identical submission returns the same order; changed content returns `conflict` | Agent |
| `version-not-admitted` | Before admission an unprepared version returns `unknown`; after it another prepared version returns `conflict` | Agent |
| `unprepared-version-after-admission` | After admission a version never prepared also returns `conflict` | Agent |
| `cut-while-working` | The channel is cut and both programs keep running; the work finishes once | Host, Agent |
| `revoked-before-report` | A grant revoked after acceptance stops the report | Host, Agent |
| `expired-before-report` | A grant that expires after acceptance stops the report | Host, Agent |
| `raw-wrong-version` | A frame with another wire version is refused and changes nothing | Host, Agent |
| `raw-duplicate-field` | The same for an envelope member named twice | Host, Agent |
| `raw-duplicate-body-field` | The same for a body member named twice | Host, Agent |
| `raw-over-limit` | The same for a frame over the byte limit | Host, Agent |
| `raw-sequence-gap` | A skipped sequence number retires the channel; an `error` alone does not pass (`INCONCLUSIVE` while the channel merely stays open) | Host, Agent |
| `raw-stale-channel` | A frame with the channel and epoch of an earlier connection is refused and changes nothing | Host, Agent |
| `query-channel` | Read status, result and report. On three fresh query channels require an `error` for submission, preparation and cancellation respectively | Agent |
| `attachment` | Work with one attachment is admitted after the transfer is committed | Host, Agent |
| `cancel-completed-first` | Completion before the stop took effect stays completed: `alreadyTerminal` with `terminalStage` | Host, Agent |
| `cancel-failed-first` | A failure before the stop stays failed: `alreadyTerminal` with `terminalStage` | Host, Agent |
| `cancel-verified-stop` | A verified stop ends the work cancelled | Host, Agent |
| `cancel-repeated` | Repeating a cancel returns the latest state | Host, Agent |
| `cancel-before-sent` | The user cancels before anything was sent; nothing is submitted | Host, Agent |
| `read-evidence` | An evidence item listed by the result is read | Host, Agent |
| `follow-up` | A question about finished work is submitted once and its status queried | Host, Agent |

## Your adapter

The adapter is any executable, in any language. The peer appends one of these
commands to it.

| Command | What the adapter does |
| --- | --- |
| `describe` | Print `{"supports":[...]}`. Asked only when a case needs a capability. |
| `run --state DIR --context FILE --trust FILE` plus `--actions FILE` (Host) or `--worker FILE` (Agent) | Start your program. Standard input and output carry only PAP frames: a four-byte unsigned big-endian length, then that many bytes of UTF-8 JSON. |
| `query --state DIR --context FILE --trust FILE` | Serve one query channel (Agent only, `query-channel`). Its `hello` need offer only the read operations of the case. |
| `records --state DIR --context FILE` | After the case, print what your program recorded. |

- `DIR` is empty when a case starts and lasts for the whole case. Keep your
  durable records there. A restart kills the process without closing its input
  first, so whatever must survive has to be on disk before you send, not at
  exit.
- `--context` is the trusted fixture: identities, pair, grant, scope,
  operations, expiry and limits. It is the `fixture` object of
  [cases.json](cases.json), with the case's extra `operations` added. Do not
  take any of it from a PAP frame. `grantAuthority` names the principal that
  may revoke the grant: the Host.
- The worker counts the words of the submitted text, and of an attachment when
  there is one, and writes the report `Word count: N.` No model or network is
  needed.

### Capabilities

| Name | Declare it when your adapter can |
| --- | --- |
| `reconnect` | Keep the program running when the channel is cut, as below |
| `trust` | Re-read `--trust` at every authority check |
| `worker` | Make its worker follow `--worker` (Agent) |
| `evidence` | Record and read one evidence item |
| `attachment` | Transfer and accept one attachment |
| `followup` | Submit or answer a follow-up |
| `query-channel` | Serve the read-only query channel (Agent) |

### Channel cut

A zero-length frame is a signal of this test driver, not a PAP message. PAP
requires a zero length to be rejected, so **your adapter's transport loop must
intercept the signal**, and your product's own framing code must still reject
zero. It is sent only to a program that declares `reconnect`. On receiving it,
discard the channel, send one zero-length frame back, and stay running. A
program that stays running can retire a channel the same way, by sending a
zero-length frame; ending the stream does the same. Then open a new
channel: the Agent sends `hello` with a higher epoch, and the Host waits for it.
A Host reads `--actions` again for each channel, after the `hello` arrives.

### Trusted settings

`--trust` names a file the peer replaces atomically:

```json
{"nowMs":0,"revoked":[]}
```

`nowMs` is the clock for every expiry. `revoked` lists
`{"grantRef":...,"grantVersion":...}` entries. Read the file again at each
authority check; a value read at startup is stale. It stands for your trusted
grant authority, so map it to the place your permission code already reads.

### Worker

`--worker` names a file the peer replaces atomically, `{"mode":"..."}`. Your
replacement worker reads it whenever it would make progress. It reports what
happened; your own ledger code records it.

| Mode | The worker |
| --- | --- |
| `normal` | Finishes by itself shortly; confirms a stop if one was requested first |
| `hold` | Starts, reports `running`, and neither finishes nor confirms a stop |
| `succeed` | Finishes with the report, even if a stop was requested |
| `fail` | Finishes with a failure, even if a stop was requested |
| `stop` | Confirms a requested stop |
| `evidence` | Finishes with the report and one evidence item: title `Submitted text`, excerpt the submitted text |

Modes other than `evidence` record no evidence item. For a follow-up the worker
answers in any words; this stage does not read the answer. The `executions`
counter covers work orders only: answering a follow-up does not add to it. Add
one each time the worker starts an order, so that a second run shows.

### Host actions

`--actions` is a JSON array of what the user does on this channel, to be
carried out after `ready`, in order. Then end, or if the program declares
`reconnect`, wait until the channel is cut or the input closes.

| Action | Meaning |
| --- | --- |
| `{"do":"submit","request":"r","text":"..."}` | Hand over this text as work. `request` is a handle for later actions; choose any request ID. |
| `submit` with `"attachment":"..."` | The same with one `text/plain` attachment holding these characters, sent in one part |
| `{"do":"cancel","request":"r"}` | Cancel the request. The same `request` again repeats the same cancellation with its `cancelId`. It may come before `submit`. |
| `{"do":"status","request":"r"}` | Look up the work |
| `{"do":"result","request":"r"}` | Look up its formal result |
| `{"do":"read","request":"r"}` | Read the report and show it |
| `{"do":"readEvidence","request":"r","ref":"..."}` | Read this evidence item and show it |
| `{"do":"followup","request":"f","target":"r","text":"..."}` | Ask one question about the work |
| `{"do":"followupStatus","request":"f"}` | Look up the question |

### Records

```json
{"requests":[{"requestId":"req-r","orders":["w-1"],"executions":1}]}
```

Print one entry for each request on record. The case lists the members it
checks; others are ignored, and a missing member means empty. Requests other
than the submitted work, such as a follow-up, must hold no order, execution or
report.

| Member | Role | Meaning |
| --- | --- | --- |
| `orders` | Both | Order IDs held |
| `executions` | Agent | Times the worker ran a work order, from a counter the worker writes |
| `stopped` | Host | Recorded as stopped before acceptance |
| `reports`, `evidence` | Host | Report texts and evidence excerpts shown to the user |
| `cancel` | Host | Latest cancellation state recorded, or `null` |
| `outcome` | Host | Formal outcome recorded, or `null` |

The peer never writes these records or derives them from the wire. It cannot
detect an adapter that makes records up, so read them from the same storage
your program uses. [sealed_agent.py](sealed_agent.py) and
[sealed_host.py](sealed_host.py) are two complete adapters.

## The case file

[cases.json](cases.json) starts with `format` (the version of this file layout)
and `spec` (the PAP version the expectations come from), then the `fixture` and
the `cases`. A test in any language can load it without the peer. Each case has
`id`, `roles`, `anchors` (files under `skills/pap-integration/references/`),
`start`, `forbidden`, `defaults`, `steps` and `records` for each role, and where
needed `needs` (capabilities per role), `operations` (added to the fixture),
`recordsIfSent` (records checked only when the `may` message of that label was
sent) and `open` (what the case does not decide).

One script serves both roles: the tested program must send the steps `from` its
role, and the peer sends the others exactly as written in `body`.

| Step | Meaning |
| --- | --- |
| `{"connect":{...}}` | Open a channel: `hello` both ways, then `sync`. `queries` are the Host's status lookups for reconciliation, labeled by `as`. `hostDoes` are the user actions. `"route":"query"` opens the query channel instead. |
| `{"ready":true}` | Both sides exchange `ready` |
| `{"disconnect":true}` | Cut the channel; the program keeps running |
| `{"restart":true}` | Kill the tested process without closing its input; the next `connect` starts it again |
| `{"trust":{...}}` | Replace these members of the trusted settings |
| `{"worker":"hold"}` | Set the worker mode |
| `from`, `type`, `body` | One message. `body` must match with no missing or extra member. |
| `from`, `refused` | That side refuses the frame just received: it closes the channel, or answers `error` with one of these codes, and does nothing else. With `re`, the `error` names that message in `replyTo`. With `"retires":true`, the channel must close after the `error` too. |

| Message member | Meaning |
| --- | --- |
| `as`, `re` | Label a request; a reply's `replyTo` names it |
| `$name` in a body | A variable. It binds when first sent or received and must then be equal. The peer generates an unbound one. |
| `vary` | Members that may differ from `body`: a list of allowed values, `{"atLeast":n}` for a decimal string, or `{"any":true}` |
| `optional` | Members that may be absent, or present beyond `body` |
| `lost` | The message never arrives: the peer drops it on receipt, or does not send it |
| `interrupt` | Kill the Agent immediately upon receiving the work receipt, before sending an ACK, then restart it |
| `may` | The tested side may leave the message out, and then its reply is skipped. A read-only query before it does not count as leaving it out. |
| `ifSent`, `ifSkipped` | The step applies only if the `may` message of that label was sent, or left out |
| `retry`, `retryWhile` | A tested Agent may answer `busy`, or with these members; the peer asks again |
| `corrupt` | The peer breaks the frame: `set` envelope members, `duplicate` a member name (`type`, or `body.requestId`), `padTo` a byte length, `skip` sequence numbers, or `staleChannel` |
| `testing` | The step applies only when that role is tested |

The peer also applies these rules in every case.

- A status query after a reconnect may travel in `sync.queries` or be sent
  directly, even before the Host sends its first sync page.
- [Read-only queries](#read-only-queries) from a Host follow their own rule.
  Any other unlisted message fails the case, including a second state-changing
  operation.
- A later receipt for the same request never has a lower `revision`, and one
  revision has one content. A state that a `retryWhile` poll waits through is
  checked the same way, with its identifiers and `replyTo`.
- Before the peer sends a broken frame to a Host it waits for a short silence,
  so that a query already on its way arrives first.
- A case that reaches no verdict in 60 seconds is `INCONCLUSIVE`.
- **Your program must send `ack`.** After settling, the peer waits up to
  500 ms for an `ack` covering its last message that consumed data credit.
  The peer acknowledges yours. A Host that closes the channel itself has to
  send that `ack` before it closes.
- A repeated `work.cancel` with the same `cancelId` carries the same body.
- A `work.followup.receipt` has `answerRef` when, and only when, its stage is
  `answered`.
- After the grant is revoked, the Host may announce it with `revoke`.

### Read-only queries

The read-only queries are `input.status`, `transfer.status`, `chat.status`,
`work.status`, `work.result.get`, `work.read` and `work.followup.status`. The
peer requires negotiated operations and closed lookup bodies. Only status
types belong in `sync.queries` or before ready. An extra `work.status` with
an order ID must match the known order. For each eligible lookup:

1. **Scripted.** Its type and its body both match the query the peer is waiting
   for. It is that step.
2. **Tolerated extra.** Otherwise, if the channel is live and it is among the
   first three extra queries on that channel. The peer repeats its earlier
   answer or returns `busy` (`work.status` for admitted work gets a
   `work.receipt`, also after a cancellation) and keeps waiting. When the
   next step asks for a result, a poll sees the terminal stage and revision
   of that result, as it does after the result has been sent.
3. **Failure.** Otherwise. A channel is not live after a sequence gap, or after
   a `trust` step ended the authority.

While the peer waits for a Host to refuse a broken frame it counts an extra
query but does not answer it. A Host that never sends the scripted query does not pass,
however many others it sends.

## Checking the checker

`sealed_check.py` runs one case at a time against the
[sealed Host](../host/README.md) and [sealed Agent](../agent/README.md), then
against deliberately broken copies, which must fail, and conforming variants,
which must pass. A broken copy must fail for the expected reason. After a gap
error the peer probes for continued use; silence remains inconclusive. Before
repeating a cancel it verifies the work has reached `cancelled`. Separate
early-closing Hosts must be reported as not tested. The checker then plays
every case against [mirror.py](mirror.py), which
only repeats the case file. That shows each case can be completed and that a
changed answer is caught for capabilities the sealed programs lack. **It is not
evidence that any program conforms.**

| Sealed program | Declares | Cases reported `UNSUPPORTED` |
| --- | --- | --- |
| Agent | `reconnect`, `trust`, `worker` | `query-channel`, `attachment`, `read-evidence`, `follow-up` |
| Host | `trust`, `evidence` | `cut-while-working`, `attachment`, `follow-up` |

One departure is reported as `DEVIATION`: in
`unprepared-version-after-admission` the sealed Agent answers `unknown` where
[the work chapter](../../skills/pap-integration/references/work.md#identify-one-request-and-work-item)
calls for `conflict`: admission fixes the exact input, and a visible mismatch in
bound content conflicts. The
[input chapter](../../skills/pap-integration/references/input.md#transfer-long-text-and-attachments)
also says to use `unknown` for absent references during submission checks. That
sentence concerns the checks before admission, so it does not govern a request
that is already admitted. The sealed programs stay unchanged.

## What the cases do not decide

The text does not settle these, so no case requires one answer.

- Whether a Host may still prepare a request the user cancelled before anything
  was sent (`cancel-before-sent`). The case accepts it. A submission of that
  request does fail the case.
- How a Host records a cancel it never told the Agent about.
- Whether the instant `expiresMs` itself is still valid. The case sets the clock
  one past it.
- Which authorized evidence, if any, a failed or cancelled result lists.
- Which scope an early stop takes when the context does not name one. The
  fixture context names one scope, so `cancel-before-sent` expects `stopped`.

## Not covered

Left for later stages:

- Long text, several parts or attachments, transfer recovery, paged reads and
  reading a follow-up answer.
- A transfer digest that does not match.
- Proving the exact instant of a durable commit. The interruption catches a
  delayed save only if the process is killed before that save completes.
- Recovery of an in-progress worker beyond the admission record.
- Unknown members, invalid UTF-8, and a stale channel or a stale epoch alone
  (`raw-stale-channel` changes both).
- An Agent that only works while a channel is open passes `cut-while-working`.
- Authority is checked when a read arrives, not again between that and delivery.
- Refusals other than those listed: `denied` for a missing capability, `gap`
  and `busy` at admission, hidden-target lookups.
- Lost cancellation receipts, a cancellation by request ID while work runs,
  `unknown` outcomes and descendants.
- Revocation or expiry between other steps, `revoke` sent to the Agent and
  revocation in `sync`.
- The rest of the profile's timing, data-credit and reserved-capacity limits.
  The peer always returns full credit.
- A Host's use of the query channel. WSS, HTTPS itself and in-process queues.
  Only the `Link` class in `peer.py` knows about pipes.
- Your two programs connected to each other. A passing run here shows one side
  against the case file only.
