# PAP v0.1.0 chapter interoperability

The chapter runner exercises the [published v0.1.0 prerelease](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/releases/tag/v0.1.0)
with synthetic local Host and Agent fixtures in separate operating-system
processes. The application callbacks own their own requests,
state and authority decisions. They write PAP v1 envelopes directly to anonymous
pipes. The driver starts the participants and verifies that each observed
receive matches an identical peer send. Reconnect retires the original pipes
and uses a second connection with fresh channel and sequence state. The
launcher supplies the synthetic binding and endpoints. A frame cannot choose
its peer or confer access. These runs supplement the
[#17 frozen process interoperability baseline](../README.md). The [#15 finite
models](../../verification/README.md) provide separate model evidence. The
chapter runner records fresh two-process fixture observations.

The two roles are not separate implementations. Both use the chapter
runner's wire module and the [#17 Host codec](../host/pap_wire.py), and
several bodies are built or checked by one function on both sides. A shared
misreading of the specification would pass unnoticed. The presentation
fixture records actions in a log and has no renderer. The wire module allows
50 ms for an ACK, so a run can fail on a heavily loaded machine. It does not
implement live revocation or reconciliation entries. It closes the channel on
a `revoke` frame or a non-empty sync page, where the specification requires
applying them ([core](../../skills/pap-integration/references/core.md),
"Identity and authority" and "Reconciliation").

From the repository root, run with Python 3.10 or newer on Unix.

```sh
python3 -B -m interop.chapters
python3 -B -m interop.chapters --trace > chapter-evidence.json
python3 -B -m interop.chapters work_report desktop
```

The output reports application assertions per group. With `--trace`, it
also retains both processes' PAP frames, including exact input bytes,
sequence and correlation fields. The trace is ordered within each role.
Process IDs and channel tokens vary on each run. The media fixture documents
its independently observed media samples and software sink boundary.

For the prior delegation evidence, run the
[pinned handoff replay](../handoff-ancestry-review.md#replay-and-evidence).
It starts separate Agent processes using the same frozen implementation and
checks the original runner and Agent manifests. Use a fresh scratch
directory. See [handoff and reconnect evidence](../handoff-evidence.md)
for the separate receipt-loss and budget cases. The ancestry replay passed
all seven cases on this checkout.

## Coverage and gaps

The 32 rows below track the original acceptance conditions and the evidence
that applies to each. A row listed as partial still has unchecked elements.
A chapter is covered when it has an executable valid exchange and related
refusal, fault or recovery. Product integration is unverified for all nine
chapters. These runs exercise synthetic policy and endpoints, and the
pinned #5 evidence uses multiple instances of one implementation.

| Issue and condition | Executable evidence and remaining gap |
| --- | --- |
| [#4](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/4) 1. Interleave Host reopen and Agent restart without creating a second order or effect | Partial. `work_report` cuts one pipe binding in each of three runs, reloads the Agent's saved ledger in the same process and recovers the original receipt. After admission it repeats one identical `chat.send` and one identical `work.followup`, gets the original receipts, and counts one order, one work run, one question and one answer run. Host reopen, restart of either process, crash-safe durability, concurrent admissions, deployed authentication and an external effect remain. |
| #4 2. Prove changed intent conflicts and distinguish formal, source-free, failure and unresolved outcomes | Partial. The fixture checks attachment replay conflict, a formal `withoutWeb` result, independently readable evidence, a same-order follow-up and a missing admission receipt. Same-ID work intent conflicts, failure and unresolved outcomes, web evidence and paging remain. |
| #4 3. Revoke at send, lookup and presentation without exposing old content or cancelling the original work when generation stops | Partial. Hidden and absent result queries have identical bodies. After the grant narrows, the report read and the follow-up status lookup also return `unknown`. Live revoke timing, presentation enforcement, presenter change and stop-versus-work cancellation remain. |
| [#5](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/5) 1. Reserve the last budget once and preserve late receipt or uncertain cost facts | Partial, prior sealed [handoff](../handoff-evidence.md). Recovered effect and cost receipts have distinct proof keys and one spent unit. A parent-child race over the final reservation, unknown late cost and over-budget handling remain. |
| #5 2. Refuse ancestor cycles, extension, incomplete chains and non-independent review | Partial, prior sealed [causal follow-up](../handoff-ancestry-review.md). Its cases cover ancestor stops and branch isolation only. Refusal of ancestor cycles, grant extension, incomplete chains and non-independent review, and termination of waiting cycles, remain. |
| #5 3. Handle asymmetric loss, repeated loss, late admission after cancellation and independent offline work | Partial, prior sealed [handoff](../handoff-evidence.md). Frozen peers recover lost work and assignment receipts, fence late dispatch and replace only after an unsent proof. Repeated disconnection, a newly ordered late admission after cancellation and independent real external operation remain. |
| [#6](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/6) 1. Reject wrong-source late events and avoid inventing delivery under topology errors | Partial. `streams` verifies receipt and rollback events, duplicate suppression, atomic topology removal, refused cyclic topology and late deliveries after presenter change. Live revocation and all out-of-order variants remain. |
| #6 2. Recover over subscribe-only transport without blocking work, revoke or stop | Partial. The fixture advances work while its bounded queue falls behind and with no subscribers. The fresh binding installs a snapshot without synthesizing events. Standalone SSE, physical transport saturation and stopping while stalled remain. |
| #6 3. Keep monitoring read-only and constrain the evidence projection | Partial. Snapshot reads do not grant cancellation. Hidden and missing sources get identical denial, and the fixture gives separate stage signals. Its synthetic payloads carry no raw conversation, credentials or reasoning, and no check inspects them for it. Product UI and production identity remain. |
| [#7](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/7) 1. Require personal confirmation and invalidate it when its binding changes | Partial. `desktop` refuses supplied recipient/send fields, keeps proposals inert and invalidates a confirmation on local edit or presenter change. Actual editor visibility, forged delivery receipts, destination changes, revoke and expiry remain. |
| #7 2. Distinguish pending, uncertain and confirmed receipt after offline, duplicate or delayed submission | Unchecked. The fixture has no submission, so no pending, uncertain or confirmed receipt exists. Offline, duplicate and delayed submission and prior receipt recovery remain. |
| #7 3. Run the same case with built-in and external Agents | Unchecked on products. One synthetic Agent fixture exercises the shared contract. A receiver service is outside this protocol scope. |
| [#9](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/9) 1. Recover the same work over a fresh binding | Partial. `work_report` sends the status lookup first on the replacement binding and repeats an admission only once its original receipt is in hand. Explicit wire injection of retired `ready` remains. |
| #9 2. Negotiate read without cancellation and silence existence under denial | Partial. `streams` negotiates monitoring, reads snapshots, lacks cancel capability and gives indistinguishable hidden/missing errors. An on-wire cancel probe is unchecked here. |
| #9 3. Process revocation before recovery and reject invalid protocol | Partial. Earlier evidence covers a [duplicated transport sequence](../revised.md) refused without repeating the effect (line 41), and Host self-checks for [closed envelopes and duplicate keys](../host/selfcheck.py) (line 149), invalid pipe frame lengths (line 163) and revocation ahead of a deferred receipt (line 264). A wrong envelope version, a sequence gap, simultaneous revocation and recovery between two endpoints, and telling non-retryable errors from lookup-only ones remain. |
| #9 4. Explain binding fields, state and deployment premises | [Core specification](../../skills/pap-integration/references/core.md) describes roles, payloads, state and binding mappings. This local fixture opens no service. Deployed identity, network bindings and platform setup remain. |
| [#10](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/10) 1. Recover multibyte input and two attachments | `work_report` checks UTF-8 split bytes, attachment order, exact replay, changed replay, missing chunks and a wrong digest. A complete submission is admitted once, and an identical repeat returns the original receipt with one work run. |
| #10 2. Hide invisible references and reject stale corrections | Partial. A hidden and absent result produce identical responses, and the hidden follow-up's status lookup returns `unknown`. A stale correction against a shared copy remains. |
| #10 3. Deduplicate change events and separate authority boundaries | Unchecked here. The monitoring stream's event deduplication does not exercise a Knowledge projection or tool text. |
| #10 4. Separate text, screenshots, attachments and media policy | Partial. `work_report` transfers ordinary attachments and text. `voice_call` exercises separate explicit media admission. Screenshot and source-to-destination policy enforcement remain. |
| [#11](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/11) 1. Share a data version across distinct views | Partial. `desktop` creates two views over one module and resolves both to one edit after reopening SQLite. Cross-vault references and real rendering remain. |
| #11 2. Report only the actions performed before handoff | Partial. A presenter switch leaves one of three actions in a fixture action log, with no renderer, and stores the 1-of-3 receipt. Storage and `unknown` presentation are recoverable independently. Fresh transport and native visibility evidence remain. |
| #11 3. Keep takeover and handback under local policy | Partial. The fixture denies the prior proposal after handback. Local/shared desktop failover, another presenter's own channel and original work query by a different authorized presenter remain. |
| #11 4. Deny unsupported formats and unauthorized native actions | Partial. The fixture refuses a proposal on a retired offer (`denied`) or an expired one (`conflict`), and a scene with an unknown scene or node member (`invalid`). Unknown format versions, unoffered targets or verbs, changed target bindings and native action enforcement remain. |
| [#12](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/12) 1. Retain local bytes until verified readback and approval | Partial. `sync_cases` rejects a bad digest, retains local bytes through a lost receipt and checks exact readback. User approval and release remain. |
| #12 2. Deduplicate replay and preserve divergent inputs | Partial. Storage replay yields one save, changed replay conflicts and a divergent local input remains. Two-way concurrent offline changes, reverse arrival order, delete conflicts, resolution, crash recovery, inventory, chunking and approved revision return remain. |
| #12 3. Separate exclusion, deletion and invalid authority | Unchecked here. Exclusions, scoped tombstones, deletion confirmation, expiry and revocation remain. |
| #12 4. Separate ordinary storage from credential proxy scope | Partial. A proxy action returns only metadata, a duplicate use runs no second action, and the proxy grant cannot submit or look up a vault change. No credential value exists in the fixture. Actual protected delivery, credential use, custody, vault response loss, production authentication and HTTPS or WSS bindings remain. |
| [#13](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/13) 1. Reject interrupted output and keep the replacement turn independent | Partial. `voice_call` observes the authorized synthetic samples in the software sink and verifies stale output and duplicate interrupt handling. Real audio-device drain and reused WebRTC tracks and receivers on intended endpoints remain. |
| #13 2. Invalidate consent and avoid auto-redial on reconnect | Partial. `voice_call` handles a simulated `call.end` with reason `revoked` and, in a separate case, a physical pipe disconnect. Each reconnect opens a fresh control binding without a second accepted invitation. Actual grant change and expiry, Host or peer replacement, suspend and wake and warning-preference UI remain. |
| #13 3. Separately authorize media reuse and prioritize stopping | Partial. Unrecognized consent and a changed transport destination are denied, and the text-only path sends no media. Actual secondary processing, persistence consent, recorder and relay controls, background transport contention and product authorization UI remain. |
| #13 4. Describe and measure start and stop observations | Partial. The software sink records fixture-monotonic timing. Native audio latency, actual speech and barge-in detection, generation time, load, failures and false interruptions in live samples, p50/p95 and deployed call performance remain. |

See [work and input](WORK_REPORT.md), [monitoring](STREAMS.md),
[desktop and reporting](DESKTOP.md), [storage and credentials](SYNC_CASES.md),
and [voice](VOICE_CALL.md) for scenario details.
