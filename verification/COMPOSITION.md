# Cross-chapter verification

The products below check how the PAP draft's independently defined authorities
and receipts interact. See the [reference chapters](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/tree/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references).
The offline restriction comes from the [project owner's decision](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/5#issuecomment-8170630650). The pinned core and delegation chapters carry that restriction.

## Host, root Agent, and delegate

`async-work-delegation` extends the [walkthrough](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/walkthrough.md)
to Host H, root Agent A, and delegate B. H's request journal outlives transport
reception. A owns the request-to-order binding, reservation, reconciled evidence,
and formal outcome. B owns its child binding and local computation. The
modeled external service has distinct effect and proof observations. A local
transport `ack`, an order receipt, a cost receipt, an effect receipt, and the
formal result have separate state. None represents a presentation or a report
submission.

The queue admits up to two envelope copies total. Loss, duplication, or choosing
either entry for delivery can interleave with admission, revocation, evidence
processing, and outage. This abstracts scheduling across the principals and
possible adapter-delayed callbacks. PAP's ordered binding would fence a sequence
gap instead of treating this queue as a valid out-of-order stream. The model
carries old entries as injected delayed deliveries and verifies they cannot
change receiver state. Authentic identity, correlation, negotiation, sync,
sequence validation, and fixed input preparation are abstracted. In particular,
one model event can summarize the lookup request and enqueue its correlated
reply. The outage makes A unavailable and retires both channels in the same
transition. On recovery both links move to their next epochs, applying current
authority before ready. The epoch number is shared only as a bound for this
failure scenario. The live grant authority route can fail and recover while
both PAP channels remain ready. Each delegation admission or evidence transfer
requires that route, and the external commit transition checks PAP readiness,
authority reachability, and the current grant together. The transition assumes
an integration serializes the live check with the effect. H's observed channel ack and A's admission buffer are
volatile. The request, order, reservation, and actual outcomes persist.

Replay the following loss and recovery using the engine's `replay` with
the events below in order. H learns no order ID from the dropped receipt.
The original `req-root` is the fixed identity in the re-run of `work.status`.
Later `work.result.get` uses its original pair, `req-root` and `ord-root`.
Neither lookup dispatches work.

```text
H chat.send
receive chat.send e1
A ack received chat.send
receive ack e1
A admit or recover root work
A emit initial work.receipt
lose root work.receipt e1
A durably reserve one budget unit for child request
A work.delegate
receive work.delegate e1
A outage: retire both channels and discard volatile inbox
B durably completes approved local computation
A recovers; reconcile and ready in epoch 2
B commits external effect
B observes independent charge evidence
B emit cost.receipt
receive cost.receipt e2
B observes authoritative service outcome
B emit effect.receipt
receive effect.receipt e2
A persist root report and formal outcome
revoke only A/B delegation authority
H work.status → A regenerated receipt
receive root work.receipt e2
H work.result.get → A result
receive work.result e2
```

Replaying only through `receive ack e1` leaves the Host without an order
identity. Through `receive cost.receipt e2`, A has a charge and no established
effect or formal success. In the final state A's recorded result remains
readable under the unaffected H/A grant even after A/B is revoked. The fixed
fixture includes one authorized reservation and one attempt/charge identity,
so replaying a cost receipt does not increment the total. An independently
negotiated immutable `work.read` and the rendered report bytes are outside this
product.

### Offline revocation and evidence

The shortest separating suffix begins with an admitted B assignment, completed
approved local computation, and disconnected A/B. In world U the grant remains
live. In world R the authority durably revokes it without notifying B. Up to the
commit decision B sees the same assignment, cached grant, budget, and
disconnection in both worlds. An external send based only on that view executes
in both and violates immediate revocation in R. Waiting prevents offline
external progress in U. Authentication, durable logs, and a later notice
cannot distinguish the worlds at the earlier commit point.

A ready PAP channel is independently insufficient. In the work replay, insert
`toggle live A/B authority route` after `A recovers; reconcile and ready in epoch 2`.
The grant still exists and B's local computation remains recorded, but
`B commits external effect` is disabled. Restoring the route permits the commit
if the grant is still current. The `treat_ready_channel_as_live_authority`
negative control enables that same commit with the route still down. The
admitted-child progress obligation includes this temporarily unavailable
state and requires a recovery path with restored authority and subsequent
evidence delivery.

In the model both suffixes are reachable from the replay prefix ending at
`B durably completes approved local computation`. In R insert
`revoke only A/B delegation authority`. Neither suffix permits
`B commits external effect` nominally. The `trust_offline_grant_cache`
negative control enables the same action in both and falsifies the offline
boundary, as well as the active-grant boundary in R. The `omit_effect_grant_check`
control instead demonstrates an online revoked commit. Under the owner's
decision, a detached B may do already approved local computation while its
locally verifiable grant, expiry and reservation allow it. Sending, charging,
and disclosure require an online check serialized against revocation at the
commit boundary. A merely recent successful lookup cannot provide that
serialization. Local preparation does not advance effect or cost.
Independent authority for different work is a distinct scope. A pending stop
cannot be certified as complete while B might still act. Stop propagation and
multiple executors are separate from this bounded product.

A committed attempt without authoritative outcome evidence is reachable.
It cannot produce a formal success through a transport ack, cost receipt,
or silence. The `omit_service_proof` control lets B report success without
observing that evidence. Actual integration needs a trusted evidence source
and correlation to the original operation, assignment, executor and attempt.
Where the service can never provide definitive evidence, a successful result
is not guaranteed. This is a limit on what the protocol can attest about the
external world. The paired-world argument excludes the combination of
unconditional offline irreversible execution and instantaneous revocation.
It does not show a contradiction when offline execution is confined to the
owner's approved local computation and external commitment is fenced online.

## Presenter, original work owner, and reporting

`desktop-work-reporting` keeps A's work owner and H's lookup grant fixed
through the same-channel A → B → A presenter sequence. H advances the desktop
epoch separately. Old `report.authority` IDs do not become current again.
Even a previously received proposal needs current authority when the Human
opens it. A switch drops pending proposals and invalidates unconsumed
confirmations attached to Agent-originated drafts. The accepted native draft
remains available for a fresh local confirmation, bound to the current desktop
epoch and the exact draft and recipient. An independently created local draft
uses a separate provenance and its confirmation does not depend on the presenter.
In this fixture the exact draft and recipient are fixed. A recorded external submission requires one explicit native
confirmation and consumes it. Submission here is an attempt, with acceptance
by a designated recipient outside the product. The work lookup is H's
authorized original-owner query for the formal outcome, without presenting
content from A as B. B's same lookup has no work access and is an observable
no-op in the stored state.

A parallel two-action native request commits only a contiguous prefix under its
original offer. Moving the presenter invalidates the remaining commit without
discarding the prefix. A can still finish the independent order, and H can
recover its outcome. Replay:

```text
A queue report.propose under current authority
H accepts A native action sequence
H commits next native action
H switch presenter
H records interrupted native prefix
A commits independent order outcome
H queries original A work pair
B queries A work pair as current presenter
H switch presenter
receive A report.propose desktop-e1
A queue report.propose under current authority
receive A report.propose desktop-e3
Human opens proposal as native draft
Human confirms exact native draft
H records one external submission
```

The second `H switch presenter` is explicit handback. The delayed proposal at
desktop epoch 1 never becomes pending at epoch 3. With
`omit_desktop_epoch_check` it does. The
`retain_obsolete_proposal` and `retain_obsolete_confirmation` controls leave
obsolete state at the switch. The submission boundary separately checks the
current confirmation. Other controls allow a stale native commit, let B inherit
work access, or let an Agent proposal stand in for confirmation.

Replay the confirmation invalidation:

```text
A queue report.propose under current authority
receive A report.propose desktop-e1
Human opens proposal as native draft
Human confirms exact native draft
H switch presenter
H switch presenter
```

At the end the draft survives, the confirmation is empty, and
`H records one external submission` is unavailable. Appending a fresh
`Human confirms exact native draft` then enables that submission.
For the independent local-draft control, begin with
`Human creates independent native draft`, confirm it, switch, and submit.

## Progress assumptions and limits

Each progress predicate is checked from every reachable trigger state
(`AG(trigger → EF goal)`). A's committed result stays recoverable even if B's
grant is revoked. An admitted child under continued authority can reach
formal result and settled charge even after interruption. A native sequence
can reach full completion or an interrupted prefix. An existing local draft
can be confirmed and submitted. There is no authorization to retry an
uncertain first submission. If it never reached durable admission, lookup
may leave it unresolved. Link revocation can independently prevent further
B evidence delivery even though a pre-revocation effect occurred. Previously
recorded facts remain available to their still-authorized owners.

A scheduler can enqueue and lose the same epoch-2 status receipt forever.
Duplicates, idle processing of refused lookups, and withheld service proof
can also prevent a witness from being realized in a live run. Eventual
completion requires the relevant grants to remain valid, eventual endpoint
recovery, fair servicing of enabled authorized work, fair delivery of
repeated authorized reads/evidence, an external authority fence that can be
reached, and an authoritative outcome from the service. Native report
submission additionally requires that the Human chooses to confirm it.
Progress checks find recoverable states within these bounds. They do not
establish those external assumptions or interoperability with real peers.

Losing the Host's initial submission before admission can leave its work
unresolved even when the authority route continues to toggle. The desktop's
terminal states represent completed draft, work-query, and native-sequence
scenarios after the only handback. All triggered progress
obligations still have witnesses under the finite model assumptions.

## Lost delegation and certified recovery

`lost-delegation-assignment` starts with a durable assignment and no
confirmed child receipt. The same-key status lookup can report acceptance if
the original reached the delegate. An initially missing or invisible binding
reports `unknown`; that observation cannot certify that the assignment never
ran or can no longer run. The original request is never resubmitted. A
same-round `work.freeze` / `work.report` exchange can independently prove
`unsent` and durably fence the only possible old executor. Admission and
external dispatch are distinct: an admitted child with no dispatched attempt
can still provide an unsent proof after its send right is durably fenced. That proof permits
version 2 of the same operation with a new assignment and request under the
verified grant and reservation. The durable status query still uses the
original request key. Multiple possible old executors require the same proof
from each and are outside this product.

```text
A sends original assignment work
lose original work.delegate
retire old A/B epoch and reconcile
A queries original work.status: unknown
B freezes original assignment without executing
A verifies B's same-round fenced unsent proof
A authorizes version 2 under the same operation
```

The first four events alone leave the assignment unresolved. The
`unknown_grants_reassignment` control permits version 2 immediately at that
point, before any freeze evidence. The `accept_retired_assignment` control
allows the original delayed envelope to admit a child after the epoch fence.
Without eventual authority at the original executor, the query can still
remain unknown and the replacement stays disabled. For the admitted case:

```text
A sends original assignment work
B admits original work.delegate
lose original child work.receipt
retire old A/B epoch and reconcile
A queries original work.status: accepted
B freezes original assignment without executing
A verifies B's same-round fenced unsent proof
A authorizes version 2 under the same operation
```

Inserting `B dispatches original external attempt` before the freeze
disables the unsent proof. The `infer_unsent_after_attempt` control enables
the replacement anyway and violates the dispatch-evidence condition.

## External commit race and crash recovery

`external-commit-recovery` varies PAP channel availability independently from
reachability of the live grant authority. A preliminary authorization read
can be cached while both routes are up. Revocation can still win before the
external commit. The nominal model has one serialized transition for current
grant validation and external commit, which also requires the authority route.
It can be implemented only if the integration provides a valid serialization
boundary at or across the service commit point. Successful PAP handshakes
and cached grant checks do not supply that atomicity. The
`split_authority_check_from_commit` control checks the preliminary grant and
then commits on the cached check despite either revocation or lost reachability.

B persists the attempt ID and a possibly-sent marker before dispatch. Its
one-use in-process send permit is not restored after a crash. Provider
submission and the service's eventual decision are separate transitions.
The same durable claim survives a crash before submission and a crash after
submission. While B is down, the service record and journal survive. On restart the evidence lookup
uses the original attempt ID. This reconciliation uses an independently
authorized audit path for retrieving existing evidence, without creating
another delegated effect or disclosing private evidence through revoked A/B
authority. It requires the deployment to preserve an authorized means of
reading that record. The service's actual charge is a separate record and
its lookup has a separate result. No charge proof can be inferred from
knowing that the effect happened. `resend_after_crash` enables a second
send while the record is uncertain, including after a crash before any send.
`promote_contradictory_terminal_evidence` overwrites a previously established
terminal outcome, which nominal reconciliation preserves while retaining the
conflicting evidence separately. The work product's
`omit_charge_proof` control instead emits a cost receipt without independent
charge evidence and is detected at booking.

```text
B durably reserves attempt ID before dispatch
B durably marks attempt as possibly sent
B commits through live authority fence
service verifies done for original attempt
B crashes after service commit before effect receipt
authority durably revokes A/B scope
B restarts from durable attempt journal
B reconciles effect by original attempt ID
```

The final state records one send, a verified effect, and no charge proof. A
deployment with no authoritative effect lookup cannot promise this recovery
or treat the missing proof as success.

The no-send crash has a distinct trace:

```text
B durably reserves attempt ID before dispatch
B durably marks attempt as possibly sent
B crashes before external send
B restarts from durable attempt journal
authority proves original attempt fenced before send
B reconciles proof of no send
```

The first restart still has an unresolved durable claim. Authoritative fence
evidence settles it as `neverSent`, with no provider outcome or charge. In contrast, inserting
`B commits through live authority fence` before
`B crashes after send before provider outcome receipt` permits
`service verifies notExecuted for original attempt` and a later separately
authorized charge. Both histories lose the volatile dispatch permit. The
model treats authoritative proof of a fenced dispatch and the service's
decision about a submitted attempt as independent evidence. A missing
provider record supplies neither. The mutation `call-unsent-provider-notExecuted`
tests that the checker rejects a provider outcome without prior submission.

## Cold Host restart and lookup

`cold-host-work-recovery` separates the original pairing and request key
from the conversation source hint and the currently open draft. It also
separates authorized status recovery from authorization to submit new work.
The accepted follow-up is a fixed question bound to an existing order, with
a different business key from the root request. Replay:

```text
H journals original followup
H submits exact journaled request
A durably accepts original request
lose original work card or followup receipt
H exits and cold restarts
H recovers source-only conversation hint
H clears original draft
H opens unrelated draft
H loses submit capability but retains original status capability
H exits and cold restarts
H queries original status and receives unique update
```

The same sequence starting with `H journals original work` exercises root
binding recovery. The status update returns the original accepted identity
under its original pairing after the volatile source hint is lost again.
It leaves the unrelated draft unchanged. The negative controls drop the
durable key on exit or draft clear, resubmit the original, query a different
pairing, or write the recovered request over the current draft. The lookup
event summarizes the correlated status query and reply. Persistence mechanics
and the data displayed on the card require runtime verification.
