# Work-path cases

Check one side of "hand over a piece of work" before the two sides meet. A Host
team and an Agent team run the same cases against their own program, and the
peer plays the other side. The cases follow the PAP v0.1.0 text and its
[synthetic conformance profile](../../skills/pap-integration/references/core.md#optional-synthetic-conformance-profile).

This is the first stage: three cases over anonymous pipes.

| Case | What it proves | Roles |
| --- | --- | --- |
| `lost-first-receipt` | A lost first receipt is recovered by request ID during reconciliation; one order, one execution, one report | Host, Agent |
| `stop-before-work` | A stop recorded before the submission is returned to it; no order | Host, Agent |
| `duplicate-and-changed-submission` | An identical duplicate returns the same order; changed content returns `conflict` | Agent |

## Run it against your program

You need Python 3.10 or newer on macOS or Linux, and a small adapter.

```sh
git clone https://github.com/OrcaLovePenguin/Personal-Agent-Protocol
cd Personal-Agent-Protocol/interop/work_path
python3 -B peer.py lost-first-receipt --testing agent --program "/path/to/your-adapter"
```

Use `--testing host` for a Host. The peer prints `PASS` or `FAIL` with the step
and reason, and exits 0 or 1. To see it work first, run `python3 -B sealed_check.py`.
It runs the cases against the [sealed Host](../host/README.md) and
[sealed Agent](../agent/README.md), then against one deliberately broken copy
per case and role.

## Your adapter

The adapter is any executable, in any language. The peer appends one of two
commands to it.

| Command | What the adapter does |
| --- | --- |
| `run --state DIR --context FILE [--actions FILE]` | Start your program for one connection. Standard input and output carry only PAP frames: a four-byte unsigned big-endian length, then that many bytes of UTF-8 JSON. |
| `records --state DIR --context FILE` | After the case, print what your program recorded, as JSON on standard output. |

- `DIR` is empty when a case starts and lasts for the whole case. Keep your
  durable records there. The peer kills the process after a lost message, so
  whatever must survive has to be on disk before you send.
- `--context` is the trusted fixture: identities, pair, grant, scope,
  operations, expiry and limits. It is the `fixture` object of
  [cases.json](cases.json). Do not take any of it from a PAP frame.
- The Agent counts the words of the submitted text and writes the report
  `Word count: N.` No model or network is needed.
- `--actions` is given to a Host only. It is a JSON array of what the user does
  on this connection, to be carried out after `ready`, in order. Exit when done.

| Action | Meaning |
| --- | --- |
| `{"do":"submit","request":"r","text":"..."}` | The user hands over this text as work. `request` is a handle for later actions; choose any request ID. |
| `{"do":"status","request":"r"}` | Look up the work. |
| `{"do":"result","request":"r"}` | Look up its formal result. |
| `{"do":"read","request":"r"}` | Read the report and show it to the user. |

`records` prints one entry for each request your program has on record.

```json
{"requests":[{"requestId":"req-r","orders":["w-1"],"executions":1}]}
```

| Role | Members besides `requestId` | Take them from |
| --- | --- | --- |
| Agent | `orders`: order IDs. `executions`: times the worker ran for the request. | Your durable ledger, and a counter the worker itself writes |
| Host | `orders`: order IDs held. `stopped`: whether the request is recorded as stopped before acceptance. `reports`: report texts delivered to the user. | Your journal and what your program showed |

The peer never writes these records or derives them from the wire. It compares
them with the case, including that the order ID matches the one sent on the
wire. It cannot detect an adapter that makes records up, so read them from the
same storage your program uses. [sealed_agent.py](sealed_agent.py) and
[sealed_host.py](sealed_host.py) are two complete adapters.

## The case file

[cases.json](cases.json) holds every expectation. A test in any language can
load it without the peer. Each case has `id`, `roles`, `anchors` (files under
`skills/pap-integration/references/`), `start`, `forbidden`, `defaults`, `steps`
and `records` for each role.

One script serves both roles: the tested program must send the steps `from` its
role, and the peer sends the others exactly as written in `body`.

| Step member | Meaning |
| --- | --- |
| `connect` | Open a fresh channel: `hello` both ways, then `sync`. `queries` are the Host's reconciliation entries, labeled by `as`. `hostDoes` are the user actions for this connection. |
| `ready` | Both sides exchange `ready`. |
| `disconnect` | Close the channel and end the tested process. |
| `from`, `type`, `body` | One message. `body` must match with no missing or extra member. |
| `as`, `re` | Label a request; a reply's `replyTo` names it. |
| `$name` in a body | A variable. It binds when first sent or received and must then be equal. The peer generates an unbound one, unless `defaults` gives it. |
| `vary` | Members that may differ from `body`: a list of allowed values, or `{"atLeast":n}` for a decimal string. |
| `optional` | Extra members the tested side may add. |
| `lost` | The message never arrives: the peer drops it on receipt, or does not send it. |
| `retry` | A tested Agent may answer `busy`; the peer then asks again. |
| `testing` | The step applies only when that role is tested. |

The script is strict. Any other message from the tested side fails the case,
including a second submission or a query the case does not list. `ack` is
handled by the peer. A conforming program that sends extra read-only queries
fails too; report that as a case defect.

## Not covered

- Attachments and long text, follow-ups, evidence reads, paged reads.
- Revocation, expiry and every refusal other than `conflict`.
- Running, late or lost-receipt cancellation; failed and unknown outcomes.
- Wrong version, duplicate fields, over-limit input, sequence gaps, old channels.
- The profile's timing, data-credit and reserved-capacity limits. The peer
  waits generously and always returns full credit.
- `stop-before-work` for a Host checks how it receives a stop. It does not check
  a Host that issues the stop itself.
- WSS, HTTPS query and in-process queues. Only the pipe class in `peer.py`
  knows about pipes.
- Your two programs connected to each other. A passing run here shows one side
  against the case file only.
