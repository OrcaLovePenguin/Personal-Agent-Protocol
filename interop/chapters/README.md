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
| [#4](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/4) 1. Interleave Host reopen and Agent restart without creating a second order or effect | Partial. `work_report` cuts three pipe bindings, reopens durable Agent state, recovers the original order and answer, and observes one execution. Cold restart of both processes and an external effect remain. |
| #4 2. Prove changed intent conflicts and distinguish formal, source-free, failure and unresolved outcomes | Partial. The fixture checks attachment replay conflict, a formal `withoutWeb` result, independently readable evidence, a same-order follow-up and a missing admission receipt. Same-ID work intent conflicts and all failure classifications remain. |
| #4 3. Revoke at send, lookup and presentation without exposing old content or cancelling the original work when generation stops | Partial. Hidden and absent result queries have identical bodies, and an answer tied to the hidden order is denied. Live revoke timing, presentation enforcement and stop-versus-work cancellation remain. |
| [#5](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/5) 1. Reserve the last budget once and preserve late receipt or uncertain cost facts | Partial, prior sealed [handoff](../handoff-evidence.md). Recovered effect and cost receipts have distinct proof keys and one spent unit. A parent-child race over the final reservation, unknown late cost and over-budget handling remain. |
| #5 2. Refuse ancestor cycles, extension, incomplete chains and non-independent review | Partial, prior sealed [causal follow-up](../handoff-ancestry-review.md). Causal ancestry is checked across authorities; one stopped branch leaves its sibling active. Grant extension, re-delegation to an ancestor, reviewer independence and termination of waiting cycles remain. |
| #5 3. Handle asymmetric loss, repeated loss, late admission after cancellation and independent offline work | Partial, prior sealed [handoff](../handoff-evidence.md). Frozen peers recover lost work and assignment receipts, fence late dispatch and replace only after an unsent proof. Repeated disconnection, a newly ordered late admission after cancellation and independent real external operation remain. |
| [#6](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/6) 1. Reject wrong-source late events and avoid inventing delivery under topology errors | Partial. `streams` verifies receipt and rollback events, duplicate suppression, atomic topology removal, refused cyclic topology and late deliveries after presenter change. Live revocation and all out-of-order variants remain. |
| #6 2. Recover over subscribe-only transport without blocking work, revoke or stop | Partial. The fixture advances work while its bounded queue falls behind and with no subscribers. The fresh binding installs a snapshot without synthesizing events. Standalone SSE, physical transport saturation and stopping while stalled remain. |
| #6 3. Keep monitoring read-only and constrain the evidence projection | Partial. Snapshot reads do not grant cancellation. Hidden and missing sources get identical denial, and the fixture gives separate stage signals with no raw conversation, credentials or reasoning. Product UI and production identity remain. |
| [#7](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/7) 1. Require personal confirmation and invalidate it when its binding changes | Partial. `desktop` refuses supplied recipient/send fields, keeps proposals inert and invalidates a confirmation on local edit or presenter change. Forged delivery receipts, destination changes, revoke and expiry remain. |
| #7 2. Distinguish pending, uncertain and confirmed receipt after offline, duplicate or delayed submission | Partial. The fixture cancels a draft, preserves a retired identifier on reopen and rejects attempted reuse. Real delivery, offline submission and prior receipt recovery remain. |
| #7 3. Run the same case with built-in and external Agents | Unchecked on products. One synthetic Agent fixture exercises the shared contract. A receiver service is outside this protocol scope. |
| [#9](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/9) 1. Recover the same work over a fresh binding | Partial. `work_report` queries the original business key and never resubmits on pipe replacement. Explicit wire injection of retired `ready` remains. |
| #9 2. Negotiate read without cancellation and silence existence under denial | Partial. `streams` negotiates monitoring, reads snapshots, lacks cancel capability and gives indistinguishable hidden/missing errors. An on-wire cancel probe is unchecked here. |
| #9 3. Process revocation before recovery and reject invalid protocol | Partial. The binding validates closed envelopes, versions, roles, frame caps, epochs and sequence. Reserved-message fault injection and simultaneous revocation in this runner remain. The prior [boundary comparison](../BOUNDARY.md) contains executable fault coverage. |
| #9 4. Explain binding fields, state and deployment premises | [Core specification](../../skills/pap-integration/references/core.md) describes roles, payloads, state and binding mappings. This local fixture opens no service. Deployed identity, network bindings and platform setup remain. |
| [#10](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/10) 1. Recover multibyte input and two attachments | `work_report` checks UTF-8 split bytes, order, exact replay, changed replay, missing chunks and one complete admission. |
| #10 2. Hide invisible references and reject stale corrections | Partial. A hidden and absent result produce identical responses, and the hidden follow-up cannot be read. A stale correction against a shared copy remains. |
| #10 3. Deduplicate change events and separate authority boundaries | Unchecked here. The monitoring stream's event deduplication does not exercise a Knowledge projection or tool text. |
| #10 4. Separate text, screenshots, attachments and media policy | Partial. `work_report` transfers ordinary attachments and text. `voice_call` exercises separate explicit media admission. Screenshot and source-to-destination policy enforcement remain. |
| [#11](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/11) 1. Share a data version across distinct views | Partial. `desktop` creates two views over one module and resolves both to one edit after reopening SQLite. Cross-vault references and real rendering remain. |
| #11 2. Report only the actions performed before handoff | Partial. Presenter switch leaves one of three actions performed and persisted. Storage and `unknown` presentation are recoverable independently. Fresh transport and native visibility evidence remain. |
| #11 3. Keep takeover and handback under local policy | Partial. The fixture denies the prior proposal after handback. Local/shared desktop failover and original work query by a different authorized presenter remain. |
| #11 4. Deny unsupported formats and unauthorized native actions | Partial. The ordered-action scenario enforces its fixture's owner and current target. Unknown/embedded formats and native action enforcement remain. |
| [#12](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/12) 1. Retain local bytes until verified readback and approval | Partial. `sync_cases` retains local bytes through lost receipt and checks exact readback. User approval and release remain. |
| #12 2. Deduplicate replay and preserve divergent inputs | Partial. Storage replay yields one save, changed replay conflicts and a divergent local input remains. Concurrent offline changes, delete and resolution remain. |
| #12 3. Separate exclusion, deletion and invalid authority | Unchecked here. Exclusions, tombstones, expiry and revocation remain. |
| #12 4. Separate ordinary storage from credential proxy scope | Partial. A proxy action gets only metadata and cannot copy or query a vault change. No credential value exists in the fixture. Actual protected delivery and credential custody remain. |
| [#13](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/13) 1. Reject interrupted output and keep the replacement turn independent | `voice_call` observes the authorized synthetic samples in the software sink and verifies stale output and duplicate interrupt handling. Real audio-device drain remains. |
| #13 2. Invalidate consent and avoid auto-redial on reconnect | Partial. `voice_call` handles a simulated `call.end` with reason `revoked` and, in a separate case, a physical pipe disconnect. Each reconnect opens a fresh control binding without a second accepted invitation. Live grant changes, expiry and presenter handoff remain. |
| #13 3. Separately authorize media reuse and prioritize stopping | Partial. The fixture does not send media on its text-only path. Actual secondary processing, persistence consent and background transport contention remain. |
| #13 4. Describe and measure start and stop observations | Partial. The software sink records fixture-monotonic timing. It does not establish native audio latency or deployed call performance. |

See [work and input](WORK_REPORT.md), [monitoring](STREAMS.md),
[desktop and reporting](DESKTOP.md), [storage and credentials](SYNC_CASES.md),
and [voice](VOICE_CALL.md) for scenario details.
