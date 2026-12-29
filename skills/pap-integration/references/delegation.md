# Agent delegation and reconciliation

Delegate part of an existing work order to another Agent while preserving the Human's original authority, the available budget, and a verifiable chain of responsibility. Each Agent records what it actually received, spent, executed, and returned. A Host may present those records when authorized.

The **root** Agent owns the overall work. A **parent** delegates a specific part and remains responsible for its direct child. A **delegate** is the Agent receiving that assignment. A delegate can become a parent within an explicit redelegation grant. The current interaction Host has a separate role. A presenter switch leaves the collaboration, grants, and work bindings intact and requires fresh presentation checks. Two independently authenticated Agents can work directly without a Host.

Start with [authority and budget](#confirm-authority-and-budget), then follow [submission and stop](#submit-track-and-stop-a-branch) or [reconnection](#reconnect-without-repeating-an-effect).

## Confirm authority and budget

Before the first collaboration, the Human confirms the root Agent and delegate, permitted scope, total budget, redelegation, and expiration. A grant may cover this work only or a continuing relationship. Apply the effective scope without asking again. Ask for only the proposed increase if purpose, access, operations, destinations, returns, budget, duration, or redelegation would expand.

Verify a grant by its reference and version through a trusted authority. Resolve its permissions as a set of tuples. Each tuple binds all five dimensions together.

| Grant dimension | Resolved type and scope |
| --- | --- |
| `purpose` | Opaque string for the permitted intent. |
| `data` | Array of authorized object and version pairs `{ref, version}`. |
| `operation` | Opaque string for the permitted action class. |
| `destination` | Opaque string bound to the authenticated recipient or execution boundary. |
| `returns` | Array of allowed return classes (opaque strings) for that purpose, data, operation, and destination. |

A receiver cannot combine unrelated tuples to create new authority. Intersect the matching tuples and constraints at each hop with the receiver's own policy and restrict decisions to that intersection. Check on acceptance, at each read, send, charge, and external action, and again before returning results. The local computation allowance below defines the observation point for partitioned computation. A reference carries no permission by itself. The verified grant also identifies the parties, an expiration, allowed redelegation, and whether disconnected execution is allowed. A continuing schedule requires its own authority and budget. Being the current Host, inheriting a one-off work assignment, or receiving permission to report completion grants no schedule permission.

Resolve `budgetRef` to a verifiable reservation bound to the root, the direct parent, and the particular assignment. A reservation has a ceiling in a named unit, expressed as a nonnegative JSON integer. Compare ceilings and charges only within the same unit. The parent atomically reserves each child amount from the available uncommitted balance before the assignment leaves. A delegate may further reserve from that amount if redelegation is allowed. It cannot enlarge it. Before any new reservation or dispatch, require confirmed spend plus the maximum remaining exposure on live obligations plus any requested increase in commitment to fit within the root ceiling. At dispatch, verify the attempt fits its own reservation without counting that reservation twice. Count each unique charge once and each reservation once as it passes down the chain. Hold the remaining reservation against an unknown charge until evidence resolves it. If there is no trustworthy upper bound, freeze new spending for that budget. Record a verified late charge in full even if it exceeds its reservation or puts the ledger over the ceiling. Flag the overrun and prevent new commitments until the obligations and available budget are reconciled within the authorized limit. A post-facto charge records what happened and does not grant authority to overcommit.

For a ceiling of 10 units with 8 confirmed spent and 1 still held for an uncertain charge, only 1 remains available. Two concurrent requests for 1 unit can admit at most one before the uncertain charge is resolved. If that charge later resolves to 2 units and the last unit has already been reserved, record actual spend of 10 and remaining exposure of 1. Flag the overrun in total exposure and admit zero new spending. The late charge records actual spend of 10, while the extra unit remains a reservation until settled or released.

### Local computation during a partition

A grant may explicitly permit isolated local computation using already authorized local copies and a bounded, uniquely reserved allowance. Record the last verified grant version, expiry, allowed inputs and local operations, and remaining local allowance before disconnecting. Before each local step, check that bound record, a trustworthy expiry clock, observed stops and revocations, and the remaining allowance. Pause if any check cannot be established. No disclosures, externally visible writes, dispatches to other Agents, provider calls, or external charges may proceed offline. Local outputs stay private and provisional until an online check authorizes their use.

If the authority records a revocation at time T during a partition, online dispatch and delivery under that grant are fenced from T at the shared authorization decision. Isolated local computation may consume only the remaining allowance until the executor learns of the stop or revocation, its allowance runs out, or the grant expires, whichever occurs first. The parent keeps cancellation pending until it has verified that affected execution and descendants have stopped. On reconnection, apply revocations and stops before releasing anything, account for actual consumption within the original allowance, and discard queued effects and uncommitted outputs that are no longer authorized. Reconcile real prior effects and late charges without claiming an unseen stop had taken effect. Release unused reserved capacity only after trustworthy evidence settles the outstanding exposure.

Independent grants apply only to distinct operations with demonstrably disjoint, locally verifiable reservations and explicit permission for each executor. A separate grant or device does not lift a shared operation's fence. Record actual effects separately if evidence later shows two independent online actions occurred.

### Resolve delegated work from trusted records

A deployment supporting delegation establishes a single durable trusted operation coordinator for each operation. Its identity and authority are fixed by the original grant and reservation records. The coordinator obtains current grant, context, budget, and effect-boundary records from the respective trusted authorities. It owns the operation's current assignment, freeze round, eligible executor membership, live attempts, and the shared wait graph for orders it coordinates. All writes requiring exclusivity use linearizable compare-and-set on this authority. A replica or client cache cannot make these decisions. If participating orders lack a common coordinator or the integration cannot enforce the checks at its execution boundaries, the affected dispatch, replacement, or wait is unavailable.

Resolve a submission or control using the authenticated caller, recipient, pair and direction, message kind and complete body. Include the original operation and assignment, the exact proposed work request, and for replacement the prior assignment and freeze round. References are opaque identifiers resolved through enrolled authorities. Sender claims alone cannot supply grants, lineage, context, reservations, or proof.

A successful resolution supplies the following trusted record to the caller's validator. This is a minimum logical interface. It does not define a new PAP wire message.

| Result member | Required binding |
| --- | --- |
| Operation | Coordinator identity, root and direct parent, current assignment and revision, possible executors with their dispatch rights, and the one immutable admission binding including pair, direction, request ID, kind, and exact intent. |
| Authorization | Authenticated parties, current grant chain with versions and expiry, one effective tuple of purpose, exact data versions, operation class, destination and allowed returns, plus redelegation and offline constraints. The message's operation ID identifies an intended effect and resolves to that tuple's operation class. |
| Lineage | Ordered authenticated issuer and order ID pairs with verified parent-child edges. Each issuer is the Agent that issued that order ID. |
| Inputs | Exact goal and context references, versions, and permitted use and disclosure. For a delta, include the trusted base and delta bound to the same scope and resulting version. |
| Reservation | The current reservation and revision, root, direct parent, executor and assignment binding, unit, ceiling, remaining balance, and outstanding exposure. |
| Replacement | Prior assignment, frozen membership, round, and each member's verified same-round outcome and fence. Include the winning assignment decision and its current revision when one exists. |

Reject malformed requests or structurally impossible lineage as `invalid`. Use `denied` for disallowed scope, revoked authority, or an unfit reservation. Use `conflict` for a visible mismatch with the current assignment, reservation revision, or immutable intent. Use `gap` for an authorized missing context base. Use `unknown` for hidden or absent records within authorized lookup scope, and `busy` for temporary unavailability of the authority. None permits dispatch from cached records or substitution of a different tuple, context, or budget. Knowledge projections follow [Input](input.md) and supply execution input only when their exact versions and permitted use match this resolution.

## Submit, track, and stop a branch

All messages use the [core envelope](core.md). IDs and references are opaque strings, versions are decimal strings, and expiration is a UTC timestamp. Fields are required unless stated otherwise.

| `work.delegate` field | Type and meaning |
| --- | --- |
| `requestId` | String. Delegation request ID from the direct parent. |
| `root`, `parent` | Strings. Root order ID and direct parent order ID. |
| `lineage` | Nonempty array of `{agent, order}` string pairs, ordered from root through direct parent inclusive. |
| `operation`, `assignment` | Operation ID string and assignment version decimal string. An operation identifies equivalent execution of one intended action. An assignment binds an executor to that operation at a particular version. |
| `goalRef` | String. Version-bound reference to this part of the parent's intent. |
| `grantRef`, `grantVersion` | Reference string and decimal version. |
| `expiresAt`, `budgetRef`, `redelegate` | UTC timestamp, reservation reference string, Boolean. All may narrow the verified authorization. |
| `context` | Object with `ref` string and `version` decimal string. A delta also requires both `base` decimal string and `deltaRef` string. |

The parent persists its request, reservation, and immutable assignment before send. The delegate verifies the authenticated direct parent against the last lineage entry. Verify every lineage entry and edge against trusted records or authenticated assertions within the grant chain, including the first and last orders against `root` and `parent`. Reject missing or fabricated links, repeated authenticated Agents or repeated issuer-and-order pairs, cross-root links, and a chain containing the delegate. Compare each order ID with its authenticated issuer. The first and last lineage entries identify the issuer of `root` and `parent` respectively, so equal order strings from distinct issuers are valid. Verify that the operation and assignment correspond to authorized execution. A missing context base yields `gap`. Fetch only authorized matching context. Never borrow state from another order or upgrade the grant to resolve the gap.

Negotiate `work.delegate`, `work.status`, and `work.cancel` in the relevant directions according to [core](core.md). All work admissions share a single `requestId` namespace for the authenticated pair and direction, across operation kinds, authorized conversations, work scopes, and channels. Persist kind, original scope and immutable intent as values under that key. A visible occupied key with a different kind, scope, or intent returns `conflict`. Check current authorization before disclosing a binding. A request-only lookup or stop resolves the same key. Before admission, a stop binds to its authorized scope and reserves the key. A delayed submission in that scope recovers the stop. A submission in another scope cannot create an order under that key, and receives `conflict` only if the binding is visible.

Before dispatch, the delegate atomically records the verified direct parent and binds the immutable request to one child order. Return `work.receipt` from [work](work.md) only after that record is durable. Retries with the same binding recover its receipt. Use `work.status` to recover pre-receipt state and use the work pair once it is known. The parent is responsible for reconciling its direct children. The root may track descendants through authorized status relays that preserve each origin and work pair. Read-only lineage visibility does not confer authority to send as an intermediate Agent.

`work.cancel` uses the direct parent's scoped request ID, plus the order ID if known and a stable cancellation ID. A receiver with cancel authority persists the stop even before receiving the original delegation. This persistent record is a **tombstone**. Apply it at admission and every later execution boundary. On a delayed first submission, return the recorded stop via `cancel.receipt` and do not allocate a runnable child. Persist the original request ID and cancel ID. A request-only `work.status` can recover the latest visible tombstone receipt. A status request with an order ID needs a matching work pair. The parent can also repeat the original `work.cancel` with the same cancel ID in a later channel to read the latest state under current authority.

When an order exists, durably mark the stop and relay it to each direct child using that child's request scope. Serialize stop against creating a child, releasing an executor, and committing an external action. Follow the [cancellation receipt rules](work.md#operations-and-bodies) for the branch. An unavailable descendant keeps the stop `pending` even when the root is already terminal. When the branch settles, a root that was terminal independently of this stop yields `alreadyTerminal` with its original stage. A successful stop yields `stopped` under the work rules. Preserve completed effects and known charges, even when evidence arrives after the stop. A late acceptance does not clear an earlier stop or reopen the branch, and siblings continue under their own grants.

### Coordinate without manufacturing independence

A wait dependency is an actual blocked relation between issuer-scoped orders. Before entering a wait, send the coordinator the waiter and target order pairs and their expected live revisions. The coordinator verifies both orders, authority, and the authoritative graph revision. In one linearizable compare-and-set, check for a path from target to waiter and insert the edge only if neither order is stopping and the edge cannot form a cycle. A losing concurrent writer rereads the current graph before any new decision. Successful admission returns the edge and new graph revision. A cycle or stale precondition yields `conflict`. A missing common coordinator or unverifiable graph disallows the wait. A progress graph supplies observations only. See [monitoring](monitoring.md).

Serialize stop and settlement with wait changes. Starting a stop prevents new waits involving that order and releases its outgoing wait edges. Incoming edges resolve as the target settles or the waiter withdraws. Notify affected waiters of the verified status. Unrelated authorized branches can continue.

Review eligibility depends on the candidate, reviewer, and applicable independence policy. Track prior authorship and exposure to the candidate or its implementation by authenticated reviewer identity. When independent evidence requires a reviewer who has not seen the candidate before assignment, a new channel, return delegation, or a new order cannot restore eligibility. Assign a distinct eligible reviewer or report that no qualifying review occurred.

Use [knowledge exchange](input.md) for inquiries that need only authorized information. Those messages do not allocate work orders or grant execution permission.

## Reconnect without repeating an effect

First fence old submissions so pending sends cannot execute from the superseded channel. Reapply revocations and stops under [core reconciliation](core.md). Recover existing bindings by status and reconcile any operation that could already have been submitted. A disconnection in only one direction still leaves the other direction capable of delivery. A local timeout alone never proves the other executor stayed idle.

An **attempt** is a unique executor-local record of trying an external action under an assignment. A **round** scopes one reconciliation to the current assignment. The coordinator registers every possible executor before granting a dispatch right for an operation. An executor cannot hand that right to another Agent. A redelegated separate effect has its own operation and reservation. Freeze atomically closes membership and fences new dispatch for that version at the coordinator and the effect boundary. Durably record the complete frozen member set, round, assignments, attempt IDs and evidence. An executor already past the external commit point may still have an outcome to reconcile. A configuration that can dispatch around the fence cannot offer replacement. Negotiate `work.freeze`, `work.assign`, and `work.assign.status`, and `work.evidence.get` as distinct initiating operations. A report replies to a freeze. Negotiate `effect.receipt` and `cost.receipt` in the direction that accepts independent delivery of these evidence records. Send freeze and assignment controls from the coordinator authorized for the operation.

| Type | Body | Meaning |
| --- | --- | --- |
| `work.freeze` | `operation`, `assignment`, `round` | Fence dispatch under this assignment and ask each possible executor for a report. |
| `work.report` | Freeze fields plus `executor`, `state` (`unsent`, `attempted`, `unknown`, `done`), `proofRef` | Authenticated report. `unsent` needs evidence of no attempted external send and of the old send right being durably fenced. `attempted` means a send was recorded and the executor must reconcile its effect receipts. `done` needs evidence of real execution. `unknown` preserves uncertainty. |
| `work.assign` | Freeze fields plus `executor`, `requestId`, `grantRef`, `grantVersion` | Validate and admit only a new assignment already durably committed by the coordinator. Here `assignment` is the previous assignment version plus one, and `round` refers to the completed freeze round for that previous version. The grant, scope, reservation, and freeze proof must be verifiable by the receiver before acceptance. |
| `work.assign.status` | `operation`, `assignment`, `round`, `executor`, `requestId` | Read-only lookup of a durable assignment. Returns `assign.receipt` or `unknown`. |
| `assign.receipt` | `operation`, `assignment`, `round`, `executor`, `requestId` | Confirms a durable assignment binding. Execution still requires the matching authorized work request and a check at dispatch. |
| `work.evidence.get` | `operation`, `assignment`, `executor`, `attempt`, `kind` (`effect` or `cost`), and `costRef` for cost only | Read-only lookup returning the corresponding receipt or `unknown`. |
| `effect.receipt` | `operation`, `assignment`, `executor`, `attempt`, `proofRef`, `outcome` (`done`, `notExecuted`, `unknown`) | Evidence of the actual external outcome, or of residual uncertainty, for this attempt. |
| `cost.receipt` | `operation`, `assignment`, `executor`, `attempt`, `proofRef`, `costRef` | Evidence for the actual charge identified by `costRef` and its original approval scope. |

`assignment`, `round`, and `grantVersion` are decimal strings. All other fields are strings. Resolve each `proofRef` to evidence bound to the report or receipt and its authenticated executor. `costRef` resolves to a bound charge record with a nonnegative integer amount in the reservation unit. Validate visibility before sharing references or details.

To assign a replacement, the coordinator compares the current operation revision, old assignment, frozen membership, and freeze round and requires verified same-round `unsent` from every member. One linearizable compare-and-set records the successor version, selected executor, exact new request binding, and its current grant and reservation. Only that winner can be accepted. A stale round, competing executor, or differing request binding yields `conflict` when visible. An exact authorized replay can recover the original receipt. An offline, ambiguous, or unknown member prevents advancement. A `done` report leads to reconciliation of the completed action.

Linearize root cancellation with the successor compare-and-set in the same authoritative record. A committed successor adds the exact verified pair, direction, request ID, scope, and executor to the root's possible descendant set immediately, even before work is sent or admitted. If root cancellation wins first, reject the successor decision. If the successor wins first, fence its admission and effects and durably queue a `work.cancel` for its exact replacement request under the verified cancellation context. The parent remains `pending` until it has authoritative evidence of closure for every member. For an unadmitted replacement, require the matching durable stopped tombstone or equivalent verified closure under the same request and fence. A late assignment receipt only acknowledges the existing assignment record and cannot add membership, release work or clear the stop. A stop of B's old child alone is scoped to that child and its descendants and leaves the shared root and C's separately authorized successor untouched.

An assignment receipt confirms the control decision. To obtain execution the sender still submits the exact authorized work request with that operation, assignment, executor and request binding. Immediately before every externally visible effect, first persist the unique attempt key and then verify the live grant, reservation, stop state, current assignment, exact request binding, executor and channel fence. For each external send, charge, disclosure, or other external effect, the online authority check and consumption of its dispatch right must linearize at the boundary that commits that action, in the same ordering as fence, stop and revocation. Irrevocable provider submission is the commit point for the send. A downstream effect or charge with its own commit point requires the same check there. If revocation or stop wins, the boundary refuses the action. If commit wins, record the authorized submission or effect and reconcile its actual outcome. A cached grant, pre-check, or ticket obtained online before the commit cannot authorize a later commit. The integration must preserve uncertainty about a provider acting after submission. If those checks cannot be enforced or reliably observed, do not dispatch. Loss of a reply never restores a consumed right.

If the assignment receipt is lost, query `work.assign.status` with the exact binding. If work was submitted, query `work.status` with its original request. Recover a missing effect or cost receipt using `work.evidence.get` with the original keys from the durable attempt and charge records. The authorized caller may recover those keys from the coordinator's operation record, subject to current visibility. If a binding, key, or receipt is inaccessible or missing, keep that part unresolved. Neither status lookup nor evidence recovery calls the provider action again. An unknown charge keeps its reservation held under the budget rules until authoritative cost or settlement evidence arrives.

A provider's definitive proof of no effect yields `notExecuted` for that attempt, which is terminal for the attempt even if its cost later changes. It is distinct from `unsent` because the effect boundary was crossed. Do not automatically retry or reassign the operation on this evidence. Further action requires explicit resolution and separate authorization for any new operation, with budget verified independently of the no-effect finding. A verified `done` or `notExecuted` may refine a previously `unknown` outcome for the same attempt. Contradictory verified terminal outcomes stay unresolved for investigation and do not authorize a new attempt.

Reconcile repeated receipts by operation, assignment, executor, attempt, and receipt class, adding `costRef` for distinct evidenced charges. Accept identical evidence replay once. A cost does not establish an effect, and an effect does not establish a charge. Preserve verified late charges even after `notExecuted` or stop. An attempt without evidence of execution cannot satisfy completion.

## Synthetic exchanges

Each row gives a message type and JSON body. Wrap the body in the [core envelope](core.md). Establish grants and reservation records in the fixtures. Agents A and B have independent identities.

| Sender → recipient, type | JSON body |
| --- | --- |
| A → B, `work.delegate` | `{"requestId":"child-r","root":"root-w","parent":"root-w","lineage":[{"agent":"A","order":"root-w"}],"operation":"op1","assignment":"1","goalRef":"goal-v1","grantRef":"grant-ab","grantVersion":"1","expiresAt":"2030-01-01T00:00:00Z","budgetRef":"reserve-ab","redelegate":false,"context":{"ref":"context","version":"1"}}` |
| B → A, `work.receipt` | `{"requestId":"child-r","orderId":"child-w","revision":"1","stage":"accepted","cancelRequested":false}` |
| A → B, `work.status` if receipt lost | `{"requestId":"child-r"}` |
| A → B, `work.cancel` if acceptance is unresolved | `{"requestId":"child-r","cancelId":"stop-1"}` |
| B → A, `cancel.receipt` if cancellation arrived before delegation | `{"requestId":"child-r","cancelId":"stop-1","state":"stopped"}` |
| A → B, `work.status` to recover the stop | `{"requestId":"child-r"}` |
| B → A, `cancel.receipt` when only the stop exists | `{"requestId":"child-r","cancelId":"stop-1","state":"stopped"}` |

### Three-party delegation

A creates root order `w` and uses a grant allowing one further hop. B returns its own order ID `w`. These are two distinct pairs, `{agent:A,order:w}` and `{agent:B,order:w}`. The authority records A as B's parent. B reserves a subset of its budget for C and resolves a distinct sub-operation `op2` with C as executor, an exact context version, and no further redelegation.

| Sender → recipient, type | JSON body |
| --- | --- |
| A → B, `work.delegate` | `{"requestId":"child-r","root":"w","parent":"w","lineage":[{"agent":"A","order":"w"}],"operation":"op1","assignment":"1","goalRef":"goal-v1","grantRef":"grant-ab","grantVersion":"1","expiresAt":"2030-01-01T00:00:00Z","budgetRef":"reserve-ab","redelegate":true,"context":{"ref":"context","version":"1"}}` |
| B → A, `work.receipt` | `{"requestId":"child-r","orderId":"w","revision":"1","stage":"accepted","cancelRequested":false}` |
| B → C, `work.delegate` | `{"requestId":"leaf-r","root":"w","parent":"w","lineage":[{"agent":"A","order":"w"},{"agent":"B","order":"w"}],"operation":"op2","assignment":"1","goalRef":"goal-leaf","grantRef":"grant-bc","grantVersion":"1","expiresAt":"2030-01-01T00:00:00Z","budgetRef":"reserve-bc","redelegate":false,"context":{"ref":"context-leaf","version":"2","base":"1","deltaRef":"delta-leaf"}}` |
| C → B, `work.receipt` | `{"requestId":"leaf-r","orderId":"leaf-w","revision":"1","stage":"accepted","cancelRequested":false}` |

Set the fixture time before expiry and provide verified A→B and B→C grants, reservations, source references, and ancestry matching the bodies. As a negative case, replace only the first lineage order with `root-w` in the A→B request while keeping its root and parent at `w`. B returns `invalid` without allocating an order or consuming any reservation. If C lacks authorized base version `1`, it replies `gap` with no order or execution. After obtaining the exact base, C can accept that same request. A reservation with a visible stale revision yields `conflict` and no acceptance until the precondition is resolved. If A sends the original cancel to B before B admits a child, B fences child admission. If C already exists and is unreachable, B records `pending` and sends a cancel scoped to `leaf-r` when possible. Neither A nor B starts a new operation from a late receipt.

### Remote replacement and recovery

Start with `op1`, assignment `1`, and B as the only registered executor. A is authorized to coordinate. The coordinator freezes B's right in round `1`. B verifies the fence and proves no attempt was sent. The coordinator validates a new direct A-to-C grant and reservation for the same operation and commits exactly one successor with the request binding below.

| Sender → recipient, type | JSON body |
| --- | --- |
| A → B, `work.freeze` | `{"operation":"op1","assignment":"1","round":"1"}` |
| B → A, `work.report` | `{"operation":"op1","assignment":"1","round":"1","executor":"B","state":"unsent","proofRef":"b-fence-v1"}` |
| A → C, `work.assign` | `{"operation":"op1","assignment":"2","round":"1","executor":"C","requestId":"replacement-r","grantRef":"grant-ac","grantVersion":"1"}` |
| C → A, `assign.receipt` | `{"operation":"op1","assignment":"2","round":"1","executor":"C","requestId":"replacement-r"}` |
| A → C, `work.delegate` | `{"requestId":"replacement-r","root":"root-w","parent":"root-w","lineage":[{"agent":"A","order":"root-w"}],"operation":"op1","assignment":"2","goalRef":"goal-v1","grantRef":"grant-ac","grantVersion":"1","expiresAt":"2030-01-01T00:00:00Z","budgetRef":"reserve-ac","redelegate":false,"context":{"ref":"context","version":"1"}}` |
| C → A, `work.receipt` | `{"requestId":"replacement-r","orderId":"replacement-w","revision":"1","stage":"accepted","cancelRequested":false}` |

C resolves the prior freeze and its current reservation before accepting and rechecks at the effect boundary. B's delayed dispatch under assignment `1` fails that check. A concurrent attempt to assign version `2` with a different binding loses the compare-and-set. If the receipt is lost, A queries `work.assign.status` with the `work.assign` fields except the grant fields, and queries `work.status` with `replacement-r` after submission. A local replacement, where authorized, uses the same assignment and work admission checks through the in-process boundary.

| Recovery or rejection case | Expected behavior and evidence |
| --- | --- |
| Cancel `child-r` before admission in its authorized scope. Submit the delayed request, then try explicit work with the same ID in a second scope on the same pair and direction. | The original request recovers the tombstone. The second cannot allocate work and receives `conflict` when the binding is visible. Request-only status is unambiguous after reconnect. |
| B sends an action once. Its outcome is unknown until the provider proves `notExecuted`. Lose B's independently sent proof and later charge receipt. | Freeze reports `attempted` once the send is known. Recover the outcome and charge with requests such as `{"operation":"op1","assignment":"1","executor":"B","attempt":"b-1","kind":"effect"}` and the same key with `"kind":"cost","costRef":"charge-b1"`. The no-effect proof settles the attempt, no successor starts, and the actual late charge is booked once. A contradictory terminal proof preserves uncertainty and triggers investigation. |
| Withhold B's freeze report during one-way loss or supply an earlier round. | A cannot commit assignment `2`. A stale visible report conflicts. Any later evidence reconciles the old action without replay. |
| A's and B's orders concurrently request reciprocal waits. Stop one branch while an unrelated C order runs. | At most one edge is inserted. The other sees conflict against the current graph. The stop prevents new affected waits and releases outgoing edges. Unrelated authorized C work continues. |
| B disconnects with a bounded local allowance. A revokes and cancels during the partition. | B may finish only bounded isolated local steps before observation or expiry. There are zero offline effects or disclosures. A reports pending until verified stop. On reconnection apply revocation first, settle actual allowance use and any real prior effects or charges, and release no revoked output. |

In a separate replacement run, commit C under `replacement-r` and cancel the shared root before C receives work. Require C in the root's possible descendants, a stop sent for `replacement-r`, and `pending` while that stop is unverified. Deliver a late `assign.receipt` and then the delayed delegation. The assignment receipt authorizes no submission and the late work returns C's original stopped tombstone. Finish root cancellation only after C's stop and all other members are verified. In a separate run stop only B's old child and verify C can still accept its authorized replacement exactly once.
