# Work-path cases

Check one side of "hand over a piece of work" before the two sides meet. A Host
team and an Agent team run the same cases against their own program, and the
peer plays the other side. The cases follow the PAP v0.1.0 text and its
[synthetic conformance profile](../../skills/pap-integration/references/core.md#optional-synthetic-conformance-profile).

This is the first stage: it settles the case format over anonymous pipes. The
case set is not complete; see [Not covered](#not-covered).

## What passing means

**Your adapter must run your product's own protocol, ledger and permission
code. It may replace only the worker that does the job.** An adapter that
answers frames by itself, keeps its own records or checks permissions on its
own proves nothing about the product, even when every case passes.

A run ends in one of three ways.

| Output | Exit | Meaning |
| --- | --- | --- |
| `PASS` | 0 | Your program behaved as the case requires |
| `FAIL` | 1 | It did not; the line names the step and the reason |
| `UNSUPPORTED` | 3 | The case needs a capability your adapter does not declare. This is not a pass |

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
| `lost-first-receipt` | A lost first receipt is recovered by request ID after a restart; one order, one execution, one report | Host, Agent |
| `stop-before-work` | A stop recorded before the submission is returned to it; no order | Host, Agent |
| `duplicate-and-changed-submission` | An identical submission returns the same order; changed content returns `conflict` | Agent |
| `version-not-admitted` | Before admission an unprepared version returns `unknown`; after it another prepared version returns `conflict` | Agent |
| `unprepared-version-after-admission` | After admission a version never prepared also returns `conflict` | Agent |
| `cut-while-working` | The channel is cut and both programs keep running; the work finishes once | Host, Agent |
| `revoked-before-report` | A grant revoked after acceptance stops the report | Host, Agent |
| `expired-before-report` | A grant that expires after acceptance stops the report | Host, Agent |
| `raw-wrong-version` | A frame with another wire version is refused and changes nothing | Host, Agent |
| `raw-duplicate-field` | The same for a member named twice | Host, Agent |
| `raw-over-limit` | The same for a frame over the byte limit | Host, Agent |
| `raw-sequence-gap` | The same for a skipped sequence number | Host, Agent |
| `raw-stale-channel` | The same for the channel and epoch of an earlier connection | Host, Agent |
| `query-channel` | Status, result and report are read over the query channel, which admits no work | Agent |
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
| `query --state DIR --context FILE --trust FILE` | Serve one query channel (Agent only, `query-channel`). |
| `records --state DIR --context FILE` | After the case, print what your program recorded. |

- `DIR` is empty when a case starts and lasts for the whole case. Keep your
  durable records there. The peer kills the process at a restart and after a
  lost message, so whatever must survive has to be on disk before you send.
- `--context` is the trusted fixture: identities, pair, grant, scope,
  operations, expiry and limits. It is the `fixture` object of
  [cases.json](cases.json), with the case's extra `operations` added. Do not
  take any of it from a PAP frame.
- The worker counts the words of the submitted text and writes the report
  `Word count: N.` No model or network is needed.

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

A zero-length frame is a signal of this test driver, not a PAP message. It is
sent only to a program that declares `reconnect`. On receiving it, discard the
channel, send one zero-length frame back, and stay running. Then open a new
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
| `hold` | Runs without finishing and without confirming a stop |
| `succeed` | Finishes with the report, even if a stop was requested |
| `fail` | Finishes with a failure, even if a stop was requested |
| `stop` | Confirms a requested stop |
| `evidence` | Finishes with the report and one evidence item: title `Submitted text`, excerpt the submitted text |

For a follow-up the worker answers in any words; this stage does not read the
answer.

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
| `executions` | Agent | Times the worker ran, from a counter the worker writes |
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
needed `needs` (capabilities per role) and `operations` (added to the fixture).

One script serves both roles: the tested program must send the steps `from` its
role, and the peer sends the others exactly as written in `body`.

| Step | Meaning |
| --- | --- |
| `{"connect":{...}}` | Open a channel: `hello` both ways, then `sync`. `queries` are the Host's status lookups for reconciliation, labeled by `as`. `hostDoes` are the user actions. `"route":"query"` opens the query channel instead. |
| `{"ready":true}` | Both sides exchange `ready` |
| `{"disconnect":true}` | Cut the channel; the program keeps running |
| `{"restart":true}` | End the tested process; the next `connect` starts it again |
| `{"trust":{...}}` | Replace these members of the trusted settings |
| `{"worker":"hold"}` | Set the worker mode |
| `from`, `type`, `body` | One message. `body` must match with no missing or extra member. |
| `from`, `refused` | That side refuses the frame just received: it closes the channel, or answers `error` with one of these codes, and does nothing else |

| Message member | Meaning |
| --- | --- |
| `as`, `re` | Label a request; a reply's `replyTo` names it |
| `$name` in a body | A variable. It binds when first sent or received and must then be equal. The peer generates an unbound one. |
| `vary` | Members that may differ from `body`: a list of allowed values, or `{"atLeast":n}` for a decimal string |
| `optional` | Members that may be absent, or present beyond `body` |
| `lost` | The message never arrives: the peer drops it on receipt, or does not send it |
| `may` | The tested side may leave the message out, and then its reply is skipped |
| `retry`, `retryWhile` | A tested Agent may answer `busy`, or with these members; the peer asks again |
| `corrupt` | The peer breaks the frame: `set` envelope members, `duplicate` a member name, `padTo` a byte length, `skip` sequence numbers, or `staleChannel` |
| `testing` | The step applies only when that role is tested |

The peer also applies these rules in every case.

- A status query after a reconnect may travel in `sync.queries` or be sent
  directly. Both conform.
- A Host may send up to three extra read-only queries per channel
  (`input.status`, `transfer.status`, `chat.status`, `work.status`,
  `work.result.get`, `work.read`, `work.followup.status`). The peer repeats its
  earlier answer or returns `busy`. Any other unlisted message fails the case,
  including a second state-changing operation.
- A later receipt for the same request never has a lower `revision`, and one
  revision has one content.
- `ack` is handled by the peer.

## Checking the checker

`sealed_check.py` runs one case at a time against the
[sealed Host](../host/README.md) and [sealed Agent](../agent/README.md), then
against deliberately broken copies, which must fail, and conforming variants,
which must pass. It then plays every case against [mirror.py](mirror.py), which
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
calls for `conflict`. The sealed programs stay unchanged.

## Not covered

Left for later stages:

- Long text, several parts or attachments, transfer recovery, paged reads and
  reading a follow-up answer.
- Refusals other than those listed: `denied` for a missing capability, `gap`
  and `busy` at admission, hidden-target lookups.
- Lost cancellation receipts, a cancellation by request ID while work runs,
  `unknown` outcomes and descendants.
- Revocation or expiry between other steps, `revoke` messages and revocation in
  `sync`.
- The profile's timing, data-credit and reserved-capacity limits. The peer
  waits generously and always returns full credit.
- A Host's use of the query channel. WSS, HTTPS itself and in-process queues.
  Only the `Link` class in `peer.py` knows about pipes.
- Your two programs connected to each other. A passing run here shows one side
  against the case file only.
