# Work verification

The models check that a Host can recover an accepted order after losing its first receipt, that only the authorized order and follow-up can produce a result, and that an inaccessible record cannot be distinguished from an absent record by the modeled probes. They also check branch stops at a single executor boundary. Delegation propagation and external effects use their own models. The [terminal cancellation model](TERMINAL.md) checks the cancellation receipt separately from the original work stage and formal result, including a terminal root with a descendant still pending.

See the [work chapter](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/work.md). See [input.md](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/input.md) for prepared submission and the [common rules](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/core.md) for authority checks and reconciliation. The request model uses one key per authenticated pair, sending direction, and request ID. Trusted scope and operation kind are immutable attributes of that key, including after a scoped early stop.

| Model | Initial state, participants, and bounds | Checks and required exits |
| --- | --- | --- |
| `work-lifecycle` | Empty durable ledger and connected Host. One request ID, one original and one conflicting prepared input, one restart before the first receipt, one locally executing order, one unrelated origin, and one stop ID. Delivery may be delayed or repeated. Local transitions bound revisions and retain snapshots for reordering. | The same immutable order survives retries, the other origin cannot adopt it, early stop fences later acceptance, and a confirmed stop forbids a new start. A running order can settle its pending stop or preserve a completion that won the race. Read-only lookup recovers the original receipt from any modeled state with a lost receipt and an accepted order. An uncancelled active order with a lost receipt still has a path to visible completion. Stale snapshots and changed content at the same revision do not replace the displayed snapshot. |
| `work-request-namespace` | Empty ledger for one authenticated pair and request ID. Two forward scopes share one slot. Reverse delegation has an independent slot. Forward attempts include reply, work, delegation, and follow-up. Visibility of the forward scopes can change. | First preparation or direct admission pins trusted scope and operation kind. Cross-scope or cross-kind reuse cannot admit new work. Visible conflicts return `conflict` and hidden bindings return `unknown`. Narrow and namespace-wide early cancellation compare hidden and absent slots under the same grant. If absence is unproved or disclosure is unsafe, both worlds return unknown and write nothing. A provably absent slot that can safely be disclosed still permits a stop. Missing capability gives denied before lookup. A matching late preparation returns the original namespace stop without staging a manifest or pinning a kind. Late submission without a trusted exact work manifest returns unknown before checking the stopped slot’s scope or kind. It leaves the tombstone unchanged. Authorized request-only status can still recover the original stop. A separately authorized reverse-direction request stays possible. |
| `work-formal-result` | One running work item. Executor observation and formal recording are separate transitions. One report, one same-order web reference, one unlisted other-order reference, one queue slot, and two presenter generations. Read and evidence grants can change while a response is queued. | Observed stage alone yields no formal report. Successful web results require authorized same-order evidence. A without-web result carries no web source, a failure may have no reason, and formal unknown carries no evidence. Content reads require an exact listed ref. Delivery rechecks the current presenter generation and authority. Any authorized sourced result can still be retrieved under the modeled conditions. |
| `work-followup` | Two visible same-titled work orders, no prior question, one prepared follow-up ID with two input versions, one interruption, independent read and submit permission. | Once accepted, the immutable question and target stay bound. Lookup and content reads cannot restart the question or the original work. A read-only participant can recover a previously accepted question after its submission ability is removed. |
| `work-hidden-versus-absent` | Empty observation, then either a pair of worlds differing by order B and its question or a pair differing only by its answer. Both start with the same permissions, then query or change the same grants together. | While the difference is hidden, compare the entire abstract response tuple, including kind/code and any fields. Probe request-only status, both mismatch directions, result, follow-up status, and answer content. Scope denial is independent of object existence. When both mismatch targets are visible, conflict is reachable. Restoring visibility can distinguish an existing order from an absent order. |
| `work-followup-inflight-visibility` | Two synchronized worlds share readable A and a candidate target B. One has answered question f1 on B and one has no f1. Binding and answer visibility toggle separately. One queued response and one presenter switch are bounded. | Compare status on A and B and answer reads. Loss of B's binding hides its mismatch, while loss of only its answer can still permit a mismatch when both bindings are visible. Neither an old queued response nor a replaced presenter discloses stale private content. Restored lookup-only authority recovers the same f1 answer with no rerun or new root. |

## Property and mutation map

| Contract section | Safety property IDs and deliberate guard removals |
| --- | --- |
| Identify one work item | `W-immutable-order` and `W-origin` catch duplicate reallocation and cross-origin adoption. `W-unified-request-key`, `W-shared-scope-key`, and `W-namespace-isolation` catch separate per-kind or per-scope namespaces and loss of direction isolation. `W-hidden-scope-binding` catches disclosure of a hidden bound scope. `W-early-cancel-authority` and `W-early-cancel-scope` catch incorrectly denying authorized ambiguous absence, allowing an ambiguous early stop, or letting a conflicting late scope claim the tombstone. `W-no-late-manifest` catches staging after an early stop. `W-early-cancel-nondisclosure` checks both counterfactual worlds for zero writes and identical unknown replies. `W-early-cancel-trusted-kind` checks that untyped late submission cannot disclose the stop. `W-tombstone-scope` independently checks that a recorded stop does not create work in its own slot. |
| Operations and bodies | `W-stop-before-order`, `W-stop-before-dispatch`, and `W-stop-confirmation` catch bypassed tombstones, dispatch after a confirmed stop, and confirmation while the executor still runs. `W-snapshot-monotonic` catches stale or same-revision conflicting replacement. `W-terminal-stage`, `W-revision-step`, and `W-read-only-status` check terminality, revision advancement, and lookup integrity. |
| Read a formal result | `W-formal-evidence` catches deriving success from a completed stage or substituting another order's source. `W-content-binding` catches resolving unlisted refs. `W-delivery-authority` catches late delivery after grant removal or presenter change. `W-read-only-result` checks that reading cannot write the formal record. |
| Ask a follow-up | `W-followup-immutable`, `W-followup-preserves-root`, `W-followup-read-only`, and `W-followup-submit-authority` catch rebinding, repeating the original work, rerunning on lookup, and bypassing submit permission. `W-followup-terminal` checks terminal stages remain terminal. |
| Visibility and recovery | `W-no-resubmission` catches a Host sending again after uncertain acceptance. `W-hidden-work-noninterference` catches differences revealing a hidden pair or the actual target of a follow-up. `W-hidden-answer-noninterference` catches revealing an inaccessible answer. `W-visible-mismatch-only` catches checking only one of the two bindings. `W-scope-before-lookup` catches looking up the record when the operation itself is unauthorized. The in-flight model checks `W-inflight-binding-privacy`, `W-inflight-answer-privacy`, `W-inflight-delivery-visibility`, `W-inflight-presenter`, and `W-inflight-lookup-read-only`. |

For example, under `ignore-tombstone` the shortest violating sequence is:

1. `cancel or query same cancel ID`
2. `host sends original`
3. `transport delivers original`

The resulting accepted order coexists with the earlier tombstone, falsifying `W-stop-before-order`. Report the model, fault, property, event names, and the order/tombstone fields before and after the last transition. An equivalent hidden-work example initializes `missing-work`, withdraws B visibility, and probes a mismatched pair. Under `disclose-hidden-pair`, the hidden ledger can return conflict while the absent ledger returns unknown.


## Late submission against a stopped request

Apply operation-level authorization before accessing the stopped slot.
The namespace model represents exact retained work intent with a trusted
preparation in the submitting scope. The input model checks the individual
manifest identity within that scope. A refused late preparation stages
nothing, and a validated delegation does not supply proof for a later
`chat.send`.

| Work submission authorization | Exact retained work intent for this submission | Stopped binding | Outcome |
| --- | --- | --- | --- |
| Missing | Any | Any | `denied` before slot lookup |
| Current | Missing, erased, supplied for another scope, or supplied only by a blocked prepare or delegation | Untyped or already bound | `unknown` with no stop metadata and no write |
| Current | Present | Matching stopped work visible under that scope | Return the original stop and its cancellation ID |
| Current | Present | Binding hidden from the caller | `unknown` with no stop metadata and no write |

A validated operation with sufficient intent and visibility can still receive
a scope or kind conflict when it attempts to reuse an incompatible binding.
For example, validated delegation can conflict across scopes and a
scope-matching preparation can conflict with a stop already bound to
delegation. An independently authorized request-only status lookup can
recover the visible stop even when submission authority or intent proof is
missing.

The executable cross-product covers two scopes, two authorization states,
two visibility states and five stopped-slot/proof setups. The review
sequences `forward a cancel - → forward b admit work` and
`forward a cancel - → forward a admit delegate → forward a admit work`
both return `unknown` without altering the slot. Separate controls recover
a stop with retained work intent and preserve authorized visible conflicts.

## Bounds and implementation checks

The lifecycle fixture models a submitter with trusted exact preparation.
The [input admission model](INPUT.md) separately checks loss of that proof
after an early stop. Narrow and namespace-wide cancellation use the same
synthetic absent-slot proof and visibility inputs for both worlds. The
storage policy that supplies safe authoritative absence remains outside
the model.

The namespace model keeps a short ledger with fixed synthetic keys. Durable
non-reuse markers after detail retirement and freezing the namespace on loss
of that ledger still need implementation evidence. Current authorization, exact
read projection and immutable result content are also tested separately from
the endpoint’s raw UTF-8 decoding and Base64 serialization.

- The shared request key is the authenticated pair, sending direction, and request ID. Trusted work scope and operation kind are immutable attributes of a reservation or admission. The model represents permissions as a choice among a verified narrow scope, explicit namespace-wide early-stop authority, and ambiguous authority. The engine distinguishes visible scope and kind conflicts for witness selection. Their wire error code is the same `conflict`.
- The relational result applies to modeled application responses. It does not cover timing, transport sizes, logs, raw framing, or side effects outside these systems. It assumes trusted identity and visibility decisions and does not verify how those decisions are provisioned.
- The models abstract over storage atomicity, grant enforcement, content and proof resolution, decimal encoding, and complete public JSON shapes. Formal-record and provenance events represent verified external facts. A real implementation needs crash/restart, same-title, stop races, response reordering, cross-type replay, hidden/absent response-shape comparison, and late delivery replay across matching built-in and external implementations.
- Progress obligations are `AG(trigger -> EF goal)`. An enabled recovery path is not a promise that a scheduler will take it. Retries may repeat indefinitely, a caller may never reconnect or query, and external confirmation may never arrive. An eventual-delivery claim requires reconnect and stable applicable authority, eventual usable evidence, and fair scheduling of the required work and delivery events. These work models do not declare fairness assumptions. The [separate receipt model](ENGINE.md#weak-fairness) checks such a conditional eventual recovery claim.
