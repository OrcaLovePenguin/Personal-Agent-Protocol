# PAP synthetic Host

Host implementation 0.2.0 uses PAP wire v1 and the supplied revised integration draft. The draft has no document version. It submits operator-approved synthetic inline text, journals a possible admission before sending it, and recovers the original work pair. The separately supplied Agent executes work and owns its order, outcome, and delegation ledger.

## Launch and inspect

Use Python 3.9 or later on a Unix host. From this directory, start the Host under a driver with dedicated anonymous pipes. Standard output carries PAP frames only. Standard error carries JSON Lines for operator events, refusal codes, and envelope metadata. Drain both output streams during the run. Use an empty state directory for a new pairing and retain the SQLite journal across Host exits.

The initial plan can use the supplied walkthrough identifiers or its own identifiers and version.

```json
[
  {"action":"submit","requestId":"req-count","inputRef":"text-count","inputVersion":"1","text":"red green blue"}
]
```

```sh
python3 -B pap_host.py --fixture --journal state/host.sqlite run --actions state/submit.json
python3 -B pap_host.py --fixture --journal state/host.sqlite inspect
```

Start the Agent and connect its output to Host input and Host output to Agent input, with the driver forwarding complete frames in order. Each frame is four unsigned big-endian length bytes followed by that many UTF-8 JSON bytes. The Agent's first hello supplies the channel and epoch. The Host CLI never starts or selects an Agent. A run returns 0 after processing its local plan. Individual action refusals appear as `refusal` events. A retired connection or local fixture failure yields exit status 2 and a `closed` event. The operator can close either direction through the driver and start a fresh Host process over new pipes.

The state directory is for synthetic test data. It contains one SQLite journal and its lock file. Treat the journal as private fixture data. `inspect` prints current authorized local metadata and omits drafts, report text, and evidence references.

### Trusted launch context

`--fixture` selects the supplied word-count identities, pair, binding, and original six permissions. For an extension such as cancellation or a smaller window, use `--config state/fixture.json` in both the launch and inspection commands. The Host-side launcher file has this shape, with the binding label chosen by the driver. The Agent team can represent the same verified facts with its own interface.

```json
{
  "host":{"principal":"desk-host","endpoint":"01-host","device":"desk-device","role":"app"},
  "agent":{"principal":"count-agent","endpoint":"02-agent","device":"count-device","role":"agent"},
  "pair":"pair-count",
  "grantRef":"grant-count",
  "grantVersion":"1",
  "scope":"count-text",
  "operations":["input.prepare","input.status","chat.send","work.submit","work.status","work.cancel","work.result.get","work.read"],
  "expiresMs":10000,
  "binding":"pipes",
  "maxBytes":4096,
  "windowBytes":8192
}
```

Use this configuration on a fresh synthetic pairing for the cancellation cases, with corresponding Agent-side rights for the same scope. The Host supports one verified scope per connection. `scope` and `operations` come from the driver. Either endpoint may advertise fewer operations. The acceptor is the grant authority in this profile. `verifiedRemote`, when supplied by the trusted launcher, is the observed remote identity object and must equal the enrolled `agent`. An unpaired fixture can substitute its endpoint ID here and verify zero outbound bytes. The Host requires the lower endpoint ID and the ordinary elected dialer path.

The default clock starts at zero at process launch and uses elapsed monotonic real time. Use `--start-ms` to preserve the fixture timeline across processes or let the driver manage a shared clock with `--authority state/authority.json`. The file holds `{"nowMs":0,"revoked":[]}`. Replace it atomically. Advance `nowMs` monotonically and add invalidations shaped as `{"grantRef":"grant-count","grantVersion":"1"}`. The Host checks authoritative invalidations and grant time on I/O and applies peer revocations durably. The optional launcher fields `notBeforeMs` and `priorGrantVersions` narrow grant validity and let a new grant explicitly authorize lookups of same-scope records from specified earlier versions. The current fixture scope, identities and operation permissions must still match. A cached result descriptor must be refreshed after a grant update before reading content.

### Local actions

Each JSON plan is a list of actions for one connection. Actions execute in order after reconciliation. Use `requestId` to select the original journal record.

| Action | Fields beyond `action` | Effect |
| --- | --- | --- |
| `submit` | `requestId`, `inputRef`, `inputVersion`, `text`, optional `padTo` | Prepare immutable inline text and then submit once. `padTo` optionally pads the preparation envelope to the requested UTF-8 byte length for the credit fixture. |
| `inputStatus` | `requestId` | Recover the original preparation with `input.status` when negotiated. |
| `submitPrepared` | `requestId` | Explicitly submit an already confirmed, unsent preparation under its original grant. |
| `status` | `requestId` | Query the journaled request and include its order ID when known. |
| `cancel` | `requestId`, `cancelId` | Record and send a scoped stop. Repeat the same IDs to read its latest receipt using the exact original cancellation body. A new request ID allows an early stop in a fixture where the Agent has verified early scope. |
| `result` | `requestId` | Look up the formal result for the verified work pair. |
| `read` | `requestId`, optional `evidenceRef` | Read the verified report or one evidence reference authorized by the current formal result. Delivers plain text or evidence fields as JSON after full verification. |
| `hold` | `ms` from 0 to 500 | Keep the channel active while the driver or Agent changes fixture state. |

One plan can include several original request IDs. Use the same journal across Host process exits. The Agent's ledger and the driver's clock file stay independently managed. Use a new plan to inspect later results. A `busy` result means the program can try another authorized result lookup after work progresses. Plan actions never retry a submission whose admission is uncertain. After an unresolved lookup the Host keeps the affected submission scope frozen. Read and cancellation actions for existing work remain available subject to negotiation and scope. On reconnect, pending stops go in sync pages before status queries. The Host automatically includes at most eight entries per round and logs deferred entries. Explicit `cancel` or `status` can recover deferred records after readiness.

### Operator scenarios

1. **Work after Host restart.** Start with the first plan above and a fresh pair. Capture but withhold the Agent's first correlated `work.receipt`, then close the first transport and ensure the original Host exits. Let the Agent finish. Start a fresh Host on the same journal with the plan below. The fresh Host first sends `work.status` in reconciliation with `requestId` alone, then uses the recovered order ID for the result and report. Compare the journal work pair and returned text with the Agent's single order, worker invocation, and report. Repeat with several different inputs and with the second transport implementation.

   ```json
   [
     {"action":"result","requestId":"req-count"},
     {"action":"read","requestId":"req-count"}
   ]
   ```

2. **Interrupted stop.** Grant and negotiate `work.cancel`. Submit a fresh request and issue a stop with `cancelId` of your choice. Let the Agent receive the stop and withhold its receipt. Reconnect with the same journal. Expect the original stop body in its sync page and, independently, the original status lookup. Include a `cancel` action with the same IDs to recover a later `stopped` or `alreadyTerminal` when the first status is `pending`. Compare the work snapshot, cancellation, and execution evidence separately.
3. **Late stop.** After the Agent has a terminal order, use `cancel` with a fresh cancellation ID for that request and observe `alreadyTerminal` with the original stage. Query the result separately. The Host never interprets the refusal to stop completed work as a successful stop.
4. **Early stop.** Under a fixture with verified early-stop scope, cancel an unused request ID. Expect `stopped` and no order ID. Reconnect and use `status` or repeat the original cancellation. The Host blocks fresh preparation while a stop for the original request is unresolved or confirmed.
5. **Late admission and lost preparation.** If an already transmitted `chat.send` reaches an early stopped slot while the Agent still has exact explicit-work intent proof, recover the original stop. If the proof is missing, expect only `unknown`. Use a separate `status` lookup with the original request ID to recover the stop. If the first `input.prepared` disappears, reconnect and use `inputStatus` with the original journal. After a matching preparation receipt, use `submitPrepared` to authorize the first send explicitly. An unsuccessful lookup leaves preparation unresolved.
6. **Authority and framing.** Remove a permission from the fixture or the peer's offer, substitute an unpaired identity out-of-band, or invalidate the grant between result and read. Confirm no preparation or report bytes cross an unauthorized boundary. To exercise the one-message credit case, select 256 for both post-hello byte limits, submit `café` with `padTo:256`, and have the Agent hold and restore credit as the walkthrough specifies. The Host counts the encoded envelope, including padding, toward credit.
7. **Agent reassignment.** Supply an authorized synthetic root request using the Agent's independently documented fixture and control. The Host can run the root submission, interruption, status, result, evidence reads, and root cancellation on its paired connection. Use the Agent-side fixture to interrupt the original assignment, exercise freeze and proof, and inspect actual attempts and replacement. Verify two different cases from `cases.json`: an unknown original assignment stays unresolved, and an accepted original with verified same-round unsent proof may be reassigned. An Agent may expose its evidence in the authorized root result. Without that evidence the Host observes only the root. PAP's Agent-to-Agent `work.delegate`, `work.freeze`, `work.assign`, and their evidence are outside Host authority.

## Ordered queues

Run the same Host from a Python driver, replacing the pipe endpoints with queue inputs and outputs. One invocation serves one authenticated channel using the same validators and journal. Each bounded queue carries complete length-prefixed byte frames. The independently supplied Agent attaches its own queue adapter, if available. Use a fresh queue pair for a reconnect, the same journal, and a distinct binding label when changing from pipes to queues. The Host keys its epoch history by the binding label supplied by the trusted launcher.

```python
from queue import Queue
from pap_host import FIXTURE, run_in_process

agent_to_host, host_to_agent = Queue(maxsize=16), Queue(maxsize=16)
fixture = {**FIXTURE, "binding": "queues"}
# Start the independently supplied Agent or the test driver concurrently.
run_in_process(fixture, "state/queue-host.sqlite", agent_to_host, host_to_agent,
               actions, print)
```

The queue path accepts `None` as an out-of-band disconnect marker. The runner returns or raises `Failure` to the caller. The driver owns teardown and fault injection. Use the same set of explicit plans and compare resulting work pairs, formal outcomes, and report bytes across bindings.

## Limits and evidence

See [core](../revised-materials/skills/pap-integration/references/core.md#optional-synthetic-conformance-profile), [walkthrough](../revised-materials/skills/pap-integration/references/walkthrough.md), [input](../revised-materials/skills/pap-integration/references/input.md#prepare-and-submit-one-input), [work](../revised-materials/skills/pap-integration/references/work.md), [delegation](../revised-materials/skills/pap-integration/references/delegation.md#reconnect-without-repeating-an-effect), and [review vectors](../revised-materials/skills/pap-integration/references/cases.json).

- The implementation uses a 4,096-byte bootstrap and message ceiling, an 8,192-byte default data window, 500 ms for each handshake phase, 250 ms per started pipe frame, 50 ms for inbound data ACKs, and 500 ms without ACK or credit progress. Queue transport accepts complete frames; partial-frame timing is exercised on pipes. The Host consumes control directly and buffers at most eight reconciliation pages and 16,384 bytes per round. The Host queue adapter uses a conservative cap of 16 complete transport frames. The fixture driver controls queueing and transport pauses. No delayed ingress consumer is modeled in the Host application.
- Local limits are 100 plan actions, 10,000 incoming envelope IDs per connection, 800 ms for a direct reply, and 64 KiB assembled content per paged read. Paged content is assembled in memory against the exact authorized reference and channel. A disconnect discards incomplete bytes. An `unknown`, `denied`, or `gap` continuation refusal retires that read for the current channel. On a fresh connection use `read` for the original request and reference. Paging starts at offset zero after authorization. A result descriptor refusal for lost authority, visibility, or size clears its presentation authority while preserving the prior observation. Journals from 0.1.0 discard saved partial pages on first open and retain original work and cancellation records.
- The operator or driver requests the one fresh connection in the walkthrough. The Host has no background reconnection and never silently replays a mutation. Unresolved records persist indefinitely in the journal. Unresolved preparation needs an offered `input.status` before the Host permits explicit submission. There is no unverified fallback for unknown durable state.
- Scope covers synthetic explicit inline work, status, cancellation, result and report/evidence readback. Attachment staging, ongoing knowledge streams, general chat, monitor projection, presenter switching, deployed authentication, HTTP, and Agent-to-Agent authorities are unavailable. The driver supplies trusted verification and keeps one active Host process per journal. It observes the Agent-owned effects ledger separately.

Run controlled checks from this directory with a fresh scratch directory outside this submission.

```sh
python3 -B selfcheck.py --scratch ../scratch/host-checks
```

The 24 controlled checks exercise the actual Host CLI with pipes, restart its SQLite journal, and run the same Host with queue injection. They verify exact lookup after losing preparation, a tombstone returned by preparation, both late-send intent-proof cases, stable cancellation and order IDs across restart, and two separate report projections. Paging checks cover same-channel assembly through a split UTF-8 character, an interruption and restart at zero, equal-length projection changes, mid-page grant revocation, and migration from a prior journal. Other checks cover malformed input, missing capability, wrong role and unpaired endpoints, byte and timing bounds, and stale reconciliation. Test inputs inject bounded protocol fragments. Agent execution counts, generated reports, branch cancellation and safe reassignment remain checks for the independent paired run.
