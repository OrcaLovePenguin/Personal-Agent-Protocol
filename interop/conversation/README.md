# Conversation cases

Check one side of an ordinary conversation before the two sides meet: send a
sentence, receive the answer in pieces, stop it, repeat a request, lose the
connection and look the answer up, fail after acceptance, send long text and
attachments. A Host team and an Agent team run the same cases against their own
program, and the peer plays the other side. The cases follow the PAP v0.1.0
text, mainly [input](../../skills/pap-integration/references/input.md).

This is the first stage: only what the published text settles. See
[What the cases do not decide](#what-the-cases-do-not-decide).

## Run it

The file format, the adapter commands, the framing over anonymous pipes, the
`--trust` and `--worker` files, the four results (`PASS`, `FAIL`,
`UNSUPPORTED`, `INCONCLUSIVE`) with their exit statuses and the rule that **your adapter runs your product's own protocol,
ledger and permission code** are those of the
[work-path cases](../work_path/README.md). Read that first. Only what differs is
listed here.

```sh
cd Personal-Agent-Protocol/interop/conversation
python3 -B chat_peer.py lost-acceptance --testing agent --program "/path/to/your-adapter"
```

`python3 -B check.py` checks the cases themselves. It runs one program at a
time and takes from a few minutes to over twenty, depending on the host; most of
it is waiting. It exits 1 on an unexpected result, else 4 if any run was
inconclusive, else 0.

## Silence, closure and time limits

The peer's own limits are those of the work-path cases, and its 10 seconds of
listening after `busy`. Running out of one is `INCONCLUSIVE` (the one limit the
text does set for the same waits is under [Owed](#owed)), with one exception:
if your program's records already show something the case never allows, such as
a shortened answer or pieces joined over a gap, it is `FAIL`.

The text sets no time for a Host to look a reply up. **A Host with one of these
faults is therefore not failed**; its run is `INCONCLUSIVE`:

- `missing-delta-recovered`: it sees a gap and never looks the reply up.
- `lost-acceptance` and `lost-final`: after a restart it never looks the reply
  up.

A channel that ends before the tested program has acknowledged the peer's last
message never passes: at the end of a Host's case, and where an Agent refuses
by closing, nothing would show the message was read. It is `INCONCLUSIVE`, or
`FAIL` where an `ack` was due. `busy` and `chat.stopped` need no `ack` by the
text, so a program that closes right after one of them without sending one is
not passed either.

## What a pass proves today

No case here has met a second, independently written implementation of
conversation as a whole. Read a result by how far the case has been tried.

| Trust | Cases and steps | Why |
| --- | --- | --- |
| Met by an independently built program | The 12 Agent cases the sealed Agent passes: `sentence-taken-in`, `prepared-is-not-admitted`, `conversation-not-granted`, `reply-intent-starts-no-work`, `identical-prepare`, `changed-content-same-id`, `new-revision-after-admission`, `crossed-revisions-first-wins`, `reply-id-reused-as-work`, `lost-acceptance`, `lost-final`, `quote-unavailable` | The generation count is not evidence there |
| Fixed messages whose answers the text states directly, not run by any independent program | The Agent steps of `send-before-commit`, `digest-mismatch`, `send-after-transfer-cancel`, `stop-unknown-request` and `upload-interrupted` | |
| Only as good as the test double | Every Host case, and Agent streaming, stopping, failure, `busy` and paging | One author wrote both the case and the program |

Use the last group to find faults. **Check a `FAIL` there against the text before
anyone changes a product.**

## Cases

| Case | What it proves | Roles |
| --- | --- | --- |
| `sentence-taken-in` | A sentence is prepared, submitted, accepted and answered once | Host, Agent |
| `prepared-is-not-admitted` | A preparation and its lookup admit and generate nothing | Agent |
| `conversation-not-granted` | Without `chat.send` a submission is refused | Agent |
| `reply-intent-starts-no-work` | A `reply` input starts no order or execution, whatever it asks | Agent |
| `deltas-then-final` | Pushed pieces are numbered without a gap and the final matches them | Host, Agent |
| `final-without-deltas` | A final with `lastIndex` 0 is a whole answer | Host |
| `duplicate-delta-applied-once` | A repeated piece is shown once | Host |
| `missing-delta-recovered` | A gap is looked up, never submitted again | Host |
| `large-final-paged` | An answer over the envelope limit is read in pages | Host, Agent |
| `stop-after-final` | A late stop gets `alreadyFinal` and changes nothing | Host, Agent |
| `stop-repeated` | A repeated stop gets the first acknowledgment | Agent |
| `stop-unknown-request` | A stop for an unknown request gets `unknown` | Agent |
| `stop-leaves-work` | Stopping a reply leaves a running work order alone | Host, Agent |
| `identical-prepare` | The same preparation again is confirmed again | Agent |
| `duplicate-send-while-answering` | The same submission again starts no second generation | Agent |
| `changed-content-same-id` | Other content under an admitted revision gets `conflict` | Agent |
| `new-revision-after-admission` | A newer revision is not admitted after the first | Agent |
| `crossed-revisions-first-wins` | Of two prepared revisions the first submitted is admitted, in either order | Agent |
| `reply-id-reused-as-work` | A reply's request ID cannot take work | Agent |
| `lost-acceptance` | A lost `chat.accepted` is recovered after a restart | Host, Agent |
| `lost-final` | A final the Host never got is read again, not generated again | Host, Agent |
| `status-while-answering` | While generating, lookup says accepted and a paged lookup says `busy` | Agent |
| `paged-read-interrupted` | After a lost channel a paged read starts again at offset 0 | Host, Agent |
| `quote-unavailable` | A quote that cannot be resolved gets `unknown` and admits nothing | Agent |
| `answer-fails-after-acceptance` | A failure after acceptance is a `failed` final | Host, Agent |
| `failure-recovered` | The same failed final is read again and the model is not retried | Host, Agent |
| `busy-before-acceptance` | `busy` admits nothing and is not shown as taken in | Host, Agent |
| `long-text` | A long sentence is sent as a transfer and admitted after the commit | Host, Agent |
| `sentence-with-two-attachments` | One sentence and two attachments are one admission | Host, Agent |
| `upload-interrupted` | An upload resumes at the stored offset after a restart | Host, Agent |
| `send-before-commit` | Submission before the commit gets `gap` | Agent |
| `digest-mismatch` | Bytes that do not match the digest are never admitted | Agent |
| `send-after-transfer-cancel` | A cancelled transfer cannot be submitted | Agent |

Each case in [cases.json](cases.json) names what must never happen
(`forbidden`).

## The case file

[cases.json](cases.json) has its own `format`, `pap-conversation-cases/1`: the
work-path peer cannot play it. It is laid out like the
[work-path case file](../work_path/README.md#the-case-file).

These steps and members are shared with that format and mean the same:
`connect`, `ready`, `restart`, `worker`, `from`/`type`/`body`,
`from`/`refused`, `as`, `re`, `vary`, `optional`, `lost`, `retryWhile`,
`ifSent` and `testing`. The work-path `disconnect`, `trust`, `corrupt`, `may`,
`retry` and `ifSkipped` are not used here.

These are added.

| Step or member | Meaning |
| --- | --- |
| `{"stream":{...},"from":"agent"}` | One whole reply of `request` ending in `state` with `text`. A tested Host is sent `parts` as deltas, leaving out the numbers in `omit`, sending those in `repeat` twice, ending without a final under `noFinal`, with a `pageRequired` notice under `paged`, and followed by one more delta of `late` text, which it has to ignore. A tested Agent may cut the answer as it likes; the step waits for its final. |
| `{"pages":{...},"from":"agent"}` | Paged reads of `text` from offset 0 in pages of `limit` bytes. `count` stops after that many pages, and with `dropNext` the next request gets no answer. |
| `{"upload":{...},"from":"host"}` | Each of `items` sent as a transfer until committed. `loseFirstReceipt` drops the first part's receipt; `resume` requires `transfer.status` before further bytes. |
| `{"oneOf":[...],"skips":"x"}` | Either reply is accepted. The second one skips the steps marked `"ifSent":"x"`. |
| `{"seal":"$request","from":"agent"}` | After a short silence, no delta the Agent has not yet sent may appear |
| `retryOn` | A tested Agent may first answer with this type, about the same sentence; the peer asks again |
| `abandon` | The next restart does not expect the program to have finished or acknowledged |
| `without` | Operations of the fixture that this case does not grant |
| `others` | Records of further requests, by role and then by variable |

In records, `{"prefixesOf":"..."}` requires every listed text to be the start of
this one, and `{"oneOf":[...]}` allows any listed value.

## Your adapter

The answer to a sentence is `Word count: N.`, counted over its text and every
attachment. It stands for the model; your own code records and sends it. A case
that fixes the pieces produces `Word `, `count: ` and `N.`; your Agent may join
them.

`{"repeated":"a","times":10240}` in the case file stands for that text written
out.

### Worker

| Mode | The worker |
| --- | --- |
| `normal` | Answers shortly, piece by piece; finishes work |
| `hold` | Produces at most the first piece and neither finishes the reply nor work |
| `fail` | Fails the reply after acceptance |
| `busy` | Has no capacity for a new sentence |
| `long` | Answers with 10,240 letters `a` |

### Host actions

| Action | Meaning |
| --- | --- |
| `{"do":"say","request":"r","text":"..."}` | Send this as ordinary conversation (`reply` intent), with optional `attachments`, a list of `text/plain` contents. Text that does not fit an envelope goes as a transfer. |
| `{"do":"resume","request":"r"}` | Go on with the upload that was interrupted, then submit |
| `{"do":"show","request":"r"}` | Show the whole answer, reading whatever is still missing |
| `{"do":"stop","request":"r"}` | The user stops the reply before its answer arrived |
| `{"do":"submit","request":"j","text":"..."}` | Hand over work, as in the work-path cases |

Actions run in order. `say` is over when the sentence is accepted or refused; it
does not wait for the answer.

### Records

Print `{"requests":[...]}` with one entry per request; a missing member means
empty.

| Member | Role | Meaning |
| --- | --- | --- |
| `admissions` | Agent | Sentences admitted as a reply under this request |
| `generations` | Agent | Times generation was started |
| `orders`, `executions` | Agent (`orders` also Host) | As in the work-path cases |
| `accepted` | Host | Shown to the user as taken in |
| `answers` | Host | Texts shown to the user as complete answers |
| `partials` | Host | Every unfinished text shown; each must be the start of the answer. Showing none is allowed. |
| `state` | Host | `completed`, `stopped`, `failed`, or `null` |
| `cancel` | Host | Work cancellation recorded, or `null` |

### Capabilities

| Name | Role | Declare it when your adapter can |
| --- | --- | --- |
| `conversation` | Host | Carry out `say` and keep the records above; every Host case needs it |
| `push` | Agent | Send reply output without being asked |
| `hold`, `fail`, `busy` | Agent | Follow these worker modes for a reply |
| `long-answer` | Agent | Follow worker mode `long` |
| `stop` | Both | Stop a reply |
| `long-text`, `attachment` | Both | Transfer a long sentence, or attachments |
| `work` | Both | Hand over or run work |

An Agent that answers only when asked is not judged on `push`; it can still pass
the cases that look the answer up.

## The reference programs and the test doubles

**The sealed reference programs do not implement conversation as a whole.** The
[sealed Agent](../agent/README.md) admits a reply and answers a later lookup.
It pushes no reply output, stops no reply, takes no transfer and cannot be made
to pause or fail. 12 Agent cases run against it and pass; every other case is
`UNSUPPORTED`. The [sealed Host](../host/README.md) only hands over work, so
every Host case is `UNSUPPORTED`. `UNSUPPORTED` is not a pass. The sealed
Agent's ledger keeps one reply per request, so it cannot show a second
generation.

[agent_double.py](agent_double.py) and [host_double.py](host_double.py) are
**test doubles**, small programs written for these cases. `--fault` breaks one
rule and `--variant` changes something the text allows. `check.py` requires
every case and role to be caught by at least one fault and every variant to
pass. [chat_mirror.py](chat_mirror.py) only repeats the case file. **None of
these is evidence that any product conforms**, and no case for streaming,
stopping, failure or transfers has met an independently built program.

## Peer rules added for conversation

These apply in every case, on top of the work-path rules. The additions are in
[chat_peer.py](chat_peer.py); the work-path files are unchanged.

- A tested Agent may push pieces and finals whenever the sentence has been
  submitted. They may arrive before or after `chat.accepted`.
- Piece numbers start at 1 without a gap; a number sent twice carries the same
  text.
- Queued pieces may still arrive after a final, for example one that a lookup
  returned first. A piece numbered beyond the final's `lastIndex` fails.
- Once a `stopped` acknowledgment or final has been sent, numbering is not
  judged, except at a `seal` step.
- A pushed final's `lastIndex` equals the number of pieces sent. After a stop it
  is not judged.
- All finals of one request agree in `state`, `lastIndex` and text.
- A page served to a tested Host is the longest prefix that fits its
  `limitBytes` and, as a whole envelope, `maxBytes`.
- A tested Host may split an upload into any parts, and repeats a part only with
  the same boundaries. An early `chat.send` is answered `gap` and the Host may
  go on.
- A tested Host that looks a reply up outside the script gets its current state:
  `chat.accepted`, or the final once there is one. A `stopped` final carries an
  empty text here, since its content is not settled.
- After `busy`, the same `chat.send` again is answered `busy` for 10 seconds;
  later repeats are ignored. The text sets no number of attempts.
- A tested Host is pushed reply output without `replyTo`. Whether it carries one
  is open, so a Host that needs it has to set `PAP_PUSH_REPLY_TO=1`. A Host's
  result line says which setting it ran with.

## What the cases do not decide

No case requires an answer to these. The numbers are the open clarifications;
19 cases wait for them.

| # | Open question | Cases that wait for it |
| --- | --- | --- |
| 1 | What a Host may show before `chat.accepted` | `nothing-shown-as-received-early` |
| 2 | Whether pushed output carries `replyTo`; who reports a conflicting piece | `conflicting-delta` |
| 3 | The content of a `stopped` final, its order with `chat.stopped`, whether a delta may follow `chat.stopped`, reuse of `stopId` | `stop-while-answering`, `lost-stop-reply` |
| 4 | What a repeated `chat.send` returns after the final | `duplicate-send-after-final` |
| 5 | The lookup of a sentence not admitted or never received, and whether it may be sent again | `send-never-arrived`, `status-of-unadmitted` |
| 6 | Pushing after a reconnect; the end of a generation the Agent lost | `answer-resumes-on-new-channel`, `agent-restarts-mid-answer` |
| 7 | Reading earlier conversation | `history-first-page`, `history-continues`, `history-second-host`, `history-after-revocation` |
| 8 | Where a quotable reference and version come from | `quote-earlier-answer` |
| 9 | Correcting or withdrawing something said | `correct-something-said` |
| 10 | A reason for a failure, and whether a refusal is `completed` or `failed` | `model-refuses`, `over-limit` |
| 11 | An attachment without a sentence; the refusal for an oversized transfer | `attachment-without-sentence`, `too-large` |
| 12 | Who decides that a sentence is work | none written; `say` always means `reply` |
| 13 | Withdrawing a sentence not yet accepted | none written |

Also left open:

- Whether the pieces joined together must equal the final's text. The final is
  authoritative and replaces them; only a Host's unfinished display is checked.
- Whether an Agent must push at all (`push` is a capability for that reason).
- Whether `chat.accepted` must precede the first piece on the wire.
- Whether generation must have started when a stop arrives, so `stop-repeated`
  and `stop-leaves-work` accept 0 or 1 generations.
- When a quote is resolved. `quote-unavailable` expects the refusal at
  preparation, following the
  [trace](../../skills/pap-integration/references/input.md#trace-and-acceptance)
  ("a separate reply preparation ... must fail on resolution").
- A Host that does not go on with an interrupted upload until the user asks
  (`resume` is that request).

## Not covered

- A Host whose sentence was accepted and then hears nothing on a live channel.
  An Agent need not push, so a Host and an Agent that both pass can still wait
  for each other. The text says to look up after a lost final and does not say
  when a final counts as lost, so no case sets a time.
- An Agent that saves its record shortly after replying passes
  `lost-acceptance` and `prepared-is-not-admitted`, as in the work-path folder.
- A second generation cannot be seen on the wire: it is the Agent's own count.
- `quote-unavailable` uses references that were never issued. A hidden item,
  which must look the same, cannot be set up without clarification 8.
- A crash while generating, revocation or expiry during a reply, and the query
  channel for `chat.status`.
- Page requests with an offset beyond the end, a tested Agent asked for other
  page sizes than 1,024 bytes, and characters split between pages.
- Changed bytes at a written offset from a Host, and resuming an upload an Agent
  only half stored.
- Channel cuts with both programs running; these cases restart the program
  instead, after its earlier replies arrived.
- Your two programs connected to each other.

## Owed

Tracked for the work-path peer in
[Issue 31](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/31),
and shared here:

- A wire version of `true` or `1.0` is accepted as `1`.
- A `busy` answer is retried only without the optional `ref`. This peer also
  retries no `busy` from a tested Agent at all, so an Agent that answers a lookup
  with `busy` fails.
- core.md gives `hello` and reconciliation 500 ms; missing it is reported as
  `INCONCLUSIVE`, not `FAIL`.
- `chat_peer.py` replaces the work-path peer's case file and its `Memory`,
  `Connection` and `Case` classes at import time, because `peer.py` does not take
  them as parameters.

The other gaps that Issue lists in the work-path rules apply to these cases too,
since the rules are inherited.
