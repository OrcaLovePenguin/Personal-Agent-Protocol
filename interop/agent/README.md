# PAP synthetic Agent

This Agent implements the PAP wire candidate `v:1` from the supplied integration draft. Implementation version is **0.1.0**. The supplied draft has no SemVer revision identifier. [MATERIALS.sha256](MATERIALS.sha256) identifies the input snapshot, and [SHA256SUMS](SHA256SUMS) identifies this submission.

The Agent accepts authorized inline text, counts whitespace-separated words, and stores an immutable report against the original work pair. It can also coordinate another Agent or act as a controlled executor. The coordinator and every executor have separate durable ledgers. A local SQLite fixture authority serializes grants, assignment changes, fences, the synthetic effect and its budget charge. The driver controls each PAP pipe or queue separately.

## Launch the Host-facing Agent

Run from the directory that contains `submission/`. Python 3.10 or newer and its standard library are sufficient. Keep all generated databases, configuration and traces outside `submission/`.

```sh
python3 -B submission/fixture.py scratch/pap
python3 -B submission/agent.py serve --state scratch/pap/count.db \
  --authority scratch/pap/authority.db --context scratch/pap/count.json
```

The second command is for the driver's child process. Connect that child's stdin and stdout to dedicated anonymous binary pipes. Each frame is a four-byte unsigned big-endian payload length followed by the exact UTF-8 JSON envelope. The Agent logs fixed diagnostic codes to stderr. Keep stderr separate from the protocol pipe. The driver starts the independently implemented Host with the verified facts in `scratch/pap/host.json`, mapped to the Host's own launcher interface. The local JSON schema is a launcher interface. No PAP frame authenticates a participant.

The fixture uses the identities, grant, initial clock and capabilities from [walkthrough.md, Conformance fixture](../materials/skills/pap-integration/references/walkthrough.md#conformance-fixture). `02-agent` accepts and sends the first hello. For the named walkthrough request, `allocator: "fixture"` makes the first two channels `c1` and `c2`, and the work pair and report ref match the example. Remove that option to use opaque allocation for every request. Text and IDs vary independently. Omit a capability from a local offer or want list to test negotiation, or edit the initial fixture grants before initializing a custom authority to test effective permissions.

For cancellation and input-status tests, initialize a fresh directory with `--extended-host`. To lose the initial work receipt, forward the ACK, drop the `work.receipt`, and close that session. Restart the same Agent command with the same database. Request `work.status` for the original request ID in reconciliation before any fresh submission. Once a receipt supplies the order ID, use the work pair for result lookup. The same target pair and the exact result reference authorize reading the report, subject to the current grant. `work.result.get` may yield `busy` while the worker finishes. A new acceptance or another invocation is unnecessary.

```sh
python3 -B submission/agent.py inspect --state scratch/pap/count.db
python3 -B submission/agent.py advance --state scratch/pap/count.db --authority scratch/pap/authority.db
python3 -B submission/agent.py revoke --authority scratch/pap/authority.db grant-count 1
python3 -B submission/agent.py clock --authority scratch/pap/authority.db 10000
```

`inspect` shows synthetic data and is an operator action outside PAP. `advance` performs one local scheduler step if no process is running. It can resume accepted or running local computation and settle a confirmed stop. It does not enable disconnected delegation. A restarted session also runs that scheduler. The authority clock is an explicit, nondecreasing test value. The real pipe's transport timers use local monotonic time. Use an injected monotonic test timer with the queue interface for controlled deadline tests.

## Connect the Agent peers

Use the same binary driver to connect one session of A to B, then one session of A to C. Use each peer's own state file and both sides' verified context files. The authority file is the same trusted fixture file in all three processes.

| Link | Coordinator process arguments | Executor process arguments |
| --- | --- | --- |
| A–B | `--state scratch/pap/A.db --context scratch/pap/AB.json` | `--state scratch/pap/B.db --context scratch/pap/BA.json` |
| A–C | `--state scratch/pap/A.db --context scratch/pap/AC.json` | `--state scratch/pap/C.db --context scratch/pap/CA.json` |

Both processes run `python3 -B submission/agent.py serve`, with `--authority scratch/pap/authority.db` and their respective arguments from the table. For example, A dials B logically. B emits hello first, and the driver relays it to A. The driver forwards each direction in wire order and can intentionally drop a receipt and close the paired pipes. It gives each endpoint only its own verified launcher context.

Run the following local coordination commands where `coord` inserts the common CLI arguments. Local commands can run while the connection is live. The payload files are created by `fixture.py`.

```sh
coord() {
  python3 -B submission/agent.py coordinate --state scratch/pap/A.db \
    --authority scratch/pap/authority.db --context scratch/pap/AB.json "$@"
}
coord open scratch/pap/open.json
coord submit scratch/pap/submit-B.json
```

B admits the exact delegated request under its enrolled grant. B initially waits for an operator release. To check reconnect, drop B's acceptance receipt after admission, close both processes, and relaunch A–B. A's durable sent outbox entry causes `work.status` in reconciliation. Confirm receipt stage `accepted` and the same order in A's `received` and B's ledger. A replacement decision requires that original acceptance to be resolved.

```sh
coord freeze scratch/pap/freeze-B.json
```

A fences assignment 1 in the authority before sending `work.freeze`. Wait for `work.report` with verified `unsent` in A's ledger. B's later `release` for the original operation is fenced. Close the A–B link, commit the successor, and connect A–C.

```sh
coord replace scratch/pap/replace-B-with-C.json
```

A sends `work.assign` on A–C. Wait for `assign.receipt` in A's ledger. If it is lost, relaunch the link and A queries `work.assign.status` during reconciliation. A receipt confirms only the assignment. Now submit the authorized work and release C after C's `work.receipt`.

```sh
coord submit scratch/pap/submit-C.json
python3 -B submission/agent.py release --state scratch/pap/C.db count-operation
python3 -B submission/agent.py inspect --state scratch/pap/C.db
python3 -B submission/agent.py inspect-authority --authority scratch/pap/authority.db
```

The authority lists one effect, its executor, one attempt key and its synthetic charge. C's separate ledger has the child order, invocation and report. To drive typed lookups from A, put the operation's exact PAP body in a file and run `agent.py send --state scratch/pap/A.db --pair pair-AC OPERATION BODY.json`. Inspect A's durable `received` array for correlated responses. `work.evidence.get` uses the original attempt key and accepts `kind: "effect"` or `kind: "cost"` with the exact `costRef` for the latter. The coordinator fixture allows one direct child at a time per operation. Create more operations with distinct IDs and reservations if desired.

For a separate branch-stop run, call `coord cancel-root scratch/pap/stop-root.json` after committing C's successor and before submitting C's work. This fences both members and queues each exact child request's stop. Reconnect each link to let the stop reach that member. A late assignment receipt allows no submission, and C's ledger has a stopped tombstone and no order. Reissue the local `cancel-root` command if a received child cancellation was still pending. It sends the same scoped cancel ID for that unsettled child. A reports `stopped` only after both child receipts confirm settlement. This operator-root is maintained by the coordinator. A Host-facing work order is a separate incoming order and does not implicitly become that root.

Custom fixtures use `init-agent --state FILE` and `init-authority --authority FILE --fixture FILE`. The authority input object contains `clockMs` and `grants`; see `fixture.py` for the format. Every preverified delegation member has its complete, immutable PAP delegation body, resolved inline text, scope, executor, pairing, reserved units and unit. The role, pair, grant version and exact body are checked against that record. The fixture designer can select any synthetic input, references, principals, scopes, grants, ceilings and reservations that meet the profile. A context delta is available only if the trusted fixture explicitly supplies `contextBaseAvailable: true` and the final resolved text. The implementation assumes trusted fixture file access by the launched processes and its operator.

## Queue binding and standalone checks

```sh
python3 -B submission/check.py --scratch scratch/checks
(cd submission && shasum -a 256 -c SHA256SUMS)
```

For in-process integration, instantiate `channel.Session(cfg, local_store, authority_store, send_callback)` with `binding: "queue"` and supply the same verified fixture separately. The callback enqueues complete encoded bytes in the receiver's ordered queue. Call `flush()` for the first hello, `receive(raw_bytes)` for each delivered envelope, and `tick()` to service background work, local actions and deadlines. Call these serially per session. Retire the session on a raised `Refusal` or decode error, and use a new instance and queues for reconnect. `check.py` shows two bounded ordered paths at the test boundary and a pipe relay for the real Agent peers. Probe frames in the tests exercise the Agent boundary directly.

The standalone suite exercised these controlled cases:

| Roles and binding | Observed outcome and evidence |
| --- | --- |
| App-role probe → Agent, pipe and queue | Original work pair recovered after dropping the receipt. One invocation and exact report. The pipe run restarted the Agent process. |
| App-role probe → Agent, pipe and queue | Missing negotiated `work.submit` produced `unsupported` and no order. Cross-kind prepare conflicted. Unknown report returned no content. Revocation blocked further report bytes. The pipe rejected an unpaired endpoint before its first PAP byte. |
| App-role probe → Agent, pipe and queue | Early stop reserved an empty tombstone. A lost in-flight stop receipt recovered after reconnect through a two-page stop and status round. Late stop preserved the completed outcome. |
| App-role probe → Agent, pipe and queue | A padded UTF-8 frame occupied exactly 256 bytes. The first ACK reported credit 0. After drain, a same-watermark ACK restored 256. An ACK claiming an unsent sequence retired the channel. |
| A ↔ B and A ↔ C, independent Agent processes | A resolved a lost B acceptance, rejected replacement before verified proof, fenced B, rejected a stale replacement decision and dispatched only C. One synthetic effect was committed, charged once and read back through PAP. |
| A ↔ B and A ↔ C, independent Agent processes | A's root stop included a committed successor that had no work order. A stayed pending until both independent peers confirmed the stop. No effects were committed. |

All are controlled local checks. The Host-facing peer was a frame probe. The other separately developed Host has not been connected to this submission.

## Limits and source mapping

- [core.md](../materials/skills/pap-integration/references/core.md) defines the verified synthetic profile, phase and credit handling. The Agent supports one direct session per launcher, a 4096-byte bootstrap and post-hello cap by default, an 8192-byte data window, bound control send queues, at most eight reconciliation pages and 16384 sync bytes. It uses monotonic 250 ms frame and 500 ms phase or credit-stall deadlines. ACKs are emitted synchronously on enqueue or drain. Pipe writes are individually bounded. No live listener, HTTPS, SSE, cross-device authentication or production credential lifecycle is supplied.
- [input.md](../materials/skills/pap-integration/references/input.md) and [work.md](../materials/skills/pap-integration/references/work.md) define prepared inline input, the durable request namespace, cancellation and immutable report reads. This implementation supports inline work and a small inline conversational reply whose final is read using `chat.status`. It does not implement streaming replies, attachment transfers, follow-ups, or external citations. Report reads support exact JSON byte paging when needed. Payload retention is indefinite for this synthetic fixture. Preserve the database during recovery.
- [delegation.md](../materials/skills/pap-integration/references/delegation.md) defines the direct delegation, freeze, assign and evidence grammar. The trusted operation authority is bound to local SQLite with one enrolled executor per assignment. It supports direct replacement after verified `unsent` proof, controlled root stops and a single transactional synthetic effect. It has no external providers, disconnected delegated computation, independent late provider charges, multi-hop redelegation, or wait graph. No additional PAP message was added.
- [cases.json](../materials/skills/pap-integration/references/cases.json) supplies behavioral cases. The checks cover the applicable shared-slot conflict, early cancellation and admitted assignment replacement. They do not claim coverage of the transfer, presentation, monitoring, storage, voice or reporting cases. A dedicated full-window bilateral soak and hostile reserved-control burst were not run. The profile is a local synthetic check and results do not establish production interoperability.
