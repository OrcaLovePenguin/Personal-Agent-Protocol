# Delegation and reconciliation

These models check the [delegation chapter](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/d4b6e1b926b58b1156b1fb2896636448ad35d734/skills/pap-integration/references/delegation.md) and the corresponding work obligations.
The seven state graphs separate admission, coordination, stopping, accounting,
replacement, independently authorized effects, and current online authority. In each graph, enabled
events can interleave in any order. A model mutation changes a transition
guard or ledger update and must violate the listed property on a reachable
path. [Issue #15](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/15)
tracks the verification work.

## Requirement map

| Chapter and clause | Model | Checked safety properties and evidence |
| --- | --- | --- |
| Delegation, authority and lineage | `delegation-admission` | `verified-lineage` checks the authenticated parent and exact ancestor chain against missing, forged, repeated, cross-root and delegate entries. `inseparable-authority` rejects authority composed from unrelated tuple dimensions. `hop-narrows-authority` enforces both the parent's scope and receiver policy. `constraints-narrow` checks the grant version, expiry and redelegation constraint. |
| Delegation, context, binding and returns | `delegation-admission` | `exact-context-base` checks delta admission against the exact base. Valid context arrival enables admission. `immutable-delegation` checks that altered visible content cannot replace the binding. Exact replay and visible conflict are required witnesses. `current-return-authority` checks expiry at the return boundary. |
| Delegation, waits and reviewer eligibility | `delegation-coordination` | `verified-waits` and `acyclic-waits` check actual dependencies independently of the admission guard. Two opposite waits can both prepare against an empty graph, then must revalidate at commit. `independent-review` tracks candidate exposure across channel changes. Sibling completion and eligible review remain reachable. |
| Delegation and work, stop before acceptance | `delegation-cancellation` | `tombstone-blocks-admission` prevents creating an order after a durable stop. Request-only status can recover the tombstone. `durable-stop` preserves the stop when late acceptance identifies an order. |
| Delegation and work, branches and stop confirmation | `delegation-cancellation` | `stop-blocks-new-child` and `stop-blocks-new-effect` check the respective boundaries after a local stop. `recursive-stop-proof` checks all existing or pending descendants before confirming a branch. `branch-local-cancellation` protects a sibling. Required traces include pending while a grandchild link is down, eventual confirmation after reconnection, and completion before stop. |
| Delegation, available funds and nested reservation | `delegation-budget` | `no-unauthorized-commitment` checks the atomic reservation boundary after two quotes for the last unit. `reservation-conservation` counts a pass-through reservation once, and `unknown-exposure-held` prevents releasing an unresolved obligation. `no-spend-without-bound` and `no-dispatch-during-overrun` check whether new spending may proceed. |
| Delegation, actual charge and reconciliation | `delegation-budget` | `record-full-verified-cost` checks an evidenced late charge above its reservation. `unique-charge-conservation` checks actual booked spend and idempotency. `overrun-flag-matches-exposure` checks the sum of spend and obligations against the ceiling. Unused exposure can be released after a late overrun. |
| Delegation, freeze and competing assignment writes | `delegation-reassignment` | `unsent-requires-fence` requires a durable fence and zero attempted sends. `same-round-all-executors` rejects missing, stale or unknown reports and rejects verified `notExecuted` as a substitute for `unsent`. `one-replacement-binding` checks both competing writes for the next version against a single durable binding. Either writer can win. |
| Delegation, receipt recovery and external effects | `delegation-reassignment` | `matching-work-required` separates binding recovery from admitting work. `at-most-one-external-effect` checks against the external outcome, including an outcome observed after a partition. `effect-needs-proof` and `cost-needs-proof` separate evidence classes. The lost assignment receipt can be recovered by exact lookup, after which matching work can execute. |
| Delegation, independently authorized work | `delegation-independent-effects` | `independent-authority` checks each executor's own verified grant. `online-authority-at-effect` checks availability of the current authorization service. `keep-distinct-effects` preserves separately keyed effects with the same purpose and source. `reconcile-without-execution` checks that replayed proof does not execute the action again. |

| Delegation, current authority at the external boundary | `delegation-online-boundary` | `current-online-boundary-proof` requires current grant, online authority and an exact reservation at commit. Mutations permit committing queued intent during an authority outage, after revocation, or after losing the reservation. The proof applies to a new send, charge or disclosure. |

## Starting states and boundaries

- Admission begins with trusted records for the root and direct parent and two
  grants and policies that intersect on complete tuples. The root and direct parent
  deliberately share an order label under distinct Agent identities. The child starts
  unbound. Inputs exercise individual bad ancestor shapes, mixed tuples,
  expansion, stale version, a missing context base and changed immutable
  content. A single expiry event abstracts time. Proof verification, grant
  and reservation resolution, every other context combination, and the full
  request schema are outside this graph.
- Coordination starts with three orders, one verified wait route and no
  waiting or review assignments. The graph represents established wait
  dependencies, and lets independent work proceed while deps remain blocked.
  Review has two fixed identities and one candidate. Self-authorship, changes
  of candidate, observation graph delivery and review policy negotiation remain
  external.
- Cancellation starts with a bound root and its child and sibling requests in
  flight. The child can create one grandchild, whose link can fail. Stop and
  action commit at a receiver are serialized transitions. A stop request at
  the root or child can race a pending admission or late acceptance. The
  model uses one durable cancel identity per branch, without modeling wire
  identifiers, multiple cancel IDs or work-pair visibility. Confirming a
  branch requires every pending or accepted descendant to stop. An existing
  committed action remains durable. Late external resolution is exercised in
  the reassignment graph instead of the cancellation graph.
- The budget starts at 8 confirmed units and 1 held unit of a 10-unit ceiling.
  Two requests can quote 1 unit each before a reservation succeeds. The old
  charge can become unbounded or settle at 1 or 2 units. Each live reservation
  can pass through one more hop, dispatch once, settle once or be released
  before dispatch. The charge keys are synthetic and proof is trusted at
  admission. The model covers only one unit, one unknown obligation, two
  competing reservations and one extra hop. Broader conservation over
  arbitrary trees, storage transactions, unit validation, fee structure and
  provider cost ceilings need separate evidence.
- Reassignment starts with one old send right, two possible executor
  identities and no reports. Only executor 0 owns the existing send right.
  Executors report using the requestor's current round and a verified local
  fence. A later round can invalidate stored reports while their fences stay
  durable. The return link can fail independently of freeze delivery. The
  old attempt may complete at its external boundary before its evidence is
  available to the coordinator. Two authorized writers compete for one
  version slot. The winning writer's exact status lookup and matching work
  are abstracted as canonical identities, with authentication and proofs
  assumed. Distinct packet encodings, attempts beyond this bound, and double
  spending by an underlying service or overlapping initial send rights are
  outside the graph. A compare-and-set operation on the version slot is a
  modeled atomicity guarantee. Product storage and partition behavior need
  independent implementation evidence.
- Independent effects start with two separate operations and verify grants
  separately. The two agents use the same purpose, source and executor-local
  attempt label. Losing the peer PAP link leaves the authorization service
  independent. Both effects can commit while the peer link is down only with
  their own current verified authority and online authorization. The model
  admits reconciliation by verified proof and preserves the partition between
  those operation keys. Actual credential and evidence verification, conflicting
  proof handling, and delivery within arbitrary topologies are outside this graph.

- The current authorization graph starts with a bound assignment, exact
  reservation, and a live grant, with no external action queued. It interleaves
  intent preparation and atomic commit with loss of authority connectivity,
  loss of reservation or revocation. It treats current authorization as a
  shared decision, separate from peer connectivity or a cached approval.
  Cancellation and reassignment abstract a permitted external commit under
  this precondition. Their conclusions about stop ordering and replacement
  depend on the caller enforcing the online boundary. The online graph checks
  the precondition separately, without claiming a product-level composition
  proof. Recording evidence of an expense already incurred is a ledger update
  in the budget graph. It is distinct from committing a new charge.

The offline delegation decision allows only preauthorized, bounded local
computation within expiry and reservation. Delegated external sends, charges
and disclosure require current online authority at their boundary. A peer
outage cannot make a remote revocation or branch stop immediately visible.
The cancellation check represents that uncertainty as pending. The separate
cross-chapter model covers offline computation and indistinguishable remote
states. These graphs assume authentic evidence and do not infer an external
effect from the transport receipt or charge.
[Offline delegation decision](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/5#issuecomment-8170630650)

## Reading a counterexample

In `delegation-reassignment`, the `accept-stale-report` mutation finds this
shortest path to `same-round-all-executors`.

1. Start freeze round 1.
2. Deliver the freeze to each executor in turn.
3. Receive round 1's fenced unsent report from each executor.
4. Start freeze round 2.
5. Commit version 2 from writer 0 while only round 1 reports are recorded.

The counterexample is a stale authorization for the new assignment even
though durable fences prevented further old sends in that trace. In the
nominal model, the two round 2 reports enable a replacement. The
`bypass-assignment-cas` mutation instead lets both writers commit version 2
after valid evidence. The two mutations exercise separate decisions.

The verifier checks `AG(trigger → EF goal)` for the listed recovery
conditions. Every reachable trigger state has a recovery path under these
bounds. A path can delay indefinitely by changing a link or repeatedly
querying state. Eventual recovery along every execution would require
additional fairness and environmental assumptions about delivery, available
evidence, and execution scheduling. No unconditional eventual recovery is
claimed.
