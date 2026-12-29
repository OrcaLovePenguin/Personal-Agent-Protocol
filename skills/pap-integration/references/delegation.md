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

A receiver cannot combine unrelated tuples to create new authority. Intersect the matching tuples and constraints at each hop with the receiver's own policy and restrict decisions to that intersection. Check on acceptance, at each read, send, charge, and external action, and again before returning results. A reference carries no permission by itself. The verified grant also identifies the parties, an expiration, allowed redelegation, and whether disconnected execution is allowed. A continuing schedule requires its own authority and budget. Being the current Host, inheriting a one-off work assignment, or receiving permission to report completion grants no schedule permission.

Resolve `budgetRef` to a verifiable reservation bound to the root, the direct parent, and the particular assignment. A reservation has a ceiling in a named unit, expressed as a nonnegative JSON integer. Compare ceilings and charges only within the same unit. The parent atomically reserves each child amount from the available uncommitted balance before the assignment leaves. A delegate may further reserve from that amount if redelegation is allowed. It cannot enlarge it. Before any new reservation or dispatch, require confirmed spend plus the maximum remaining exposure on live obligations plus any requested increase in commitment to fit within the root ceiling. At dispatch, verify the attempt fits its own reservation without counting that reservation twice. Count each unique charge once and each reservation once as it passes down the chain. Hold the remaining reservation against an unknown charge until evidence resolves it. If there is no trustworthy upper bound, freeze new spending for that budget. Record a verified late charge in full even if it exceeds its reservation or puts the ledger over the ceiling. Flag the overrun and prevent new commitments until the obligations and available budget are reconciled within the authorized limit. A post-facto charge records what happened and does not grant authority to overcommit.

For a ceiling of 10 units with 8 confirmed spent and 1 still held for an uncertain charge, only 1 remains available. Two concurrent requests for 1 unit can admit at most one before the uncertain charge is resolved. If that charge later resolves to 2 units and the last unit has already been reserved, record actual spend of 10 and remaining exposure of 1. Flag the overrun in total exposure and admit zero new spending. The late charge records actual spend of 10, while the extra unit remains a reservation until settled or released.

Offline execution is allowed only within an unexpired grant that explicitly allows it and with locally verifiable remaining reserved funds and execution authority. If the Agent cannot establish that these checks still hold, it pauses. Offline Agents can each act under proven independent authority for separate work. An old assignment, copied credential, or another device's available balance cannot supply missing authority.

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

The parent persists its request, reservation, and immutable assignment before send. The delegate verifies the authenticated direct parent against the last lineage entry. Verify every lineage entry and edge against trusted records or authenticated assertions within the grant chain, including the first and last orders against `root` and `parent`. Reject missing or fabricated links, repeated Agent or order identities, cross-root links, and a chain containing the delegate. Agent and order identity are scoped to their issuers. Verify that the operation and assignment correspond to authorized execution. A missing context base yields `gap`. Fetch only authorized matching context. Never borrow state from another order or upgrade the grant to resolve the gap.

Negotiate `work.delegate`, `work.status`, and `work.cancel` in the relevant directions according to [core](core.md). Before dispatch, the delegate atomically records the verified direct parent and binds the immutable request to one child order. Return `work.receipt` from [work](work.md) only after that record is durable. Retries with the same binding recover its receipt. Use `work.status` to recover pre-receipt state and use the work pair once it is known. The parent is responsible for reconciling its direct children. The root may track descendants through authorized status relays that preserve each origin and work pair. Read-only lineage visibility does not confer authority to send as an intermediate Agent.

`work.cancel` uses the direct parent's scoped request ID, plus the order ID if known and a stable cancellation ID. A receiver with cancel authority persists the stop even before receiving the original delegation. This persistent record is a **tombstone**. Apply it at admission and every later execution boundary. On a delayed first submission, return the recorded stop via `cancel.receipt` and do not allocate a runnable child. Persist the original request ID and cancel ID. A request-only `work.status` can recover the latest visible tombstone receipt. A status request with an order ID needs a matching work pair. The parent can also repeat the original `work.cancel` with the same cancel ID in a later channel to read the latest state under current authority.

When an order exists, durably mark the stop and relay it to each direct child using that child's request scope. Serialize stop against creating a child, releasing an executor, and committing an external action. The Agent may confirm `stopped` only when it and all possible descendants have proved they cannot continue that branch. An unavailable descendant keeps the stop `pending`. Preserve completed effects and known charges, even when evidence arrives after the stop. A late acceptance does not clear an earlier stop or reopen the branch, and siblings continue under their own grants.

### Coordinate without manufacturing independence

A wait dependency is an actual blocked relation between orders. Before waiting on a peer, verify the cross-branch dependencies needed to establish there is no cycle. If a path would lead back to the original order or cannot be verified, decline that wait and continue any independent authorized work or report the unresolved dependency. A progress graph supplies observations, and its possible relations are not proof of a live dependency. See [monitoring](monitoring.md).

Review eligibility depends on the candidate, reviewer, and applicable independence policy. Track prior authorship and exposure to the candidate or its implementation by authenticated reviewer identity. When independent evidence requires a reviewer who has not seen the candidate before assignment, a new channel, return delegation, or a new order cannot restore eligibility. Assign a distinct eligible reviewer or report that no qualifying review occurred.

Use [knowledge exchange](input.md) for inquiries that need only authorized information. Those messages do not allocate work orders or grant execution permission.

## Reconnect without repeating an effect

First fence old submissions so pending sends cannot execute from the superseded channel. Reapply revocations and stops under [core reconciliation](core.md). Recover existing bindings by status and reconcile any operation that could already have been submitted. A disconnection in only one direction still leaves the other direction capable of delivery. A local timeout alone never proves the other executor stayed idle.

An **attempt** is a unique executor-local record of trying an external action under an assignment. A **round** scopes one reconciliation to the current assignment. Parent and delegate maintain durable records binding each operation to its assignment, possible executors, attempt IDs, and verifiable evidence. Negotiate `work.freeze`, `work.assign`, and `work.assign.status` as distinct initiating operations. A report replies to a freeze. Negotiate `effect.receipt` and `cost.receipt` in the direction that accepts independent delivery of these evidence records. Send freeze and assignment controls from the coordinator authorized for the operation.

| Type | Body | Meaning |
| --- | --- | --- |
| `work.freeze` | `operation`, `assignment`, `round` | Fence dispatch under this assignment and ask each possible executor for a report. |
| `work.report` | Freeze fields plus `executor`, `state` (`unsent`, `unknown`, `done`), `proofRef` | Authenticated report. `unsent` needs evidence of no attempted external send and of the old send right being durably fenced. `done` needs evidence of real execution. `unknown` preserves uncertainty. |
| `work.assign` | Freeze fields plus `executor`, `requestId`, `grantRef`, `grantVersion` | Persist a new assignment after reconciliation. Here `assignment` is the previous assignment version plus one, and `round` refers to the completed freeze round for that previous version. The grant, scope, reservation, and freeze proof must be verifiable by the receiver before acceptance. |
| `work.assign.status` | `operation`, `assignment`, `round`, `executor`, `requestId` | Read-only lookup of a durable assignment. Returns `assign.receipt` or `unknown`. |
| `assign.receipt` | `operation`, `assignment`, `round`, `executor`, `requestId` | Confirms a durable assignment binding. Execution still requires the matching authorized work request and a check at dispatch. |
| `effect.receipt` | `operation`, `assignment`, `executor`, `attempt`, `proofRef`, `outcome` (`done`, `notExecuted`, `unknown`) | Evidence of the actual external outcome, or of residual uncertainty, for this attempt. |
| `cost.receipt` | `operation`, `assignment`, `executor`, `attempt`, `proofRef`, `costRef` | Evidence for the actual charge identified by `costRef` and its original approval scope. |

`assignment`, `round`, and `grantVersion` are decimal strings. All other fields are strings. Resolve each `proofRef` to evidence bound to the report or receipt and its authenticated executor. `costRef` resolves to a bound charge record with a nonnegative integer amount in the reservation unit. Validate visibility before sharing references or details.

The coordinator may advance to the next assignment only when every possible old executor has supplied same-round `unsent` evidence. An offline, ambiguous, or unknown executor prevents advancement. A `done` report instead leads to reconciliation of the completed action. If the assignment receipt is lost, query `work.assign.status` with that exact binding and, if work was submitted, query `work.status` with the original work request. A missing or inaccessible binding gives `unknown`. Keep the operation unresolved without resubmitting the assignment.

Reconcile repeated receipts by operation, assignment, executor, attempt, and receipt class, adding `costRef` for distinct evidenced charges. Accept identical evidence replay without counting it twice. Preserve conflicting evidence for investigation without promoting the outcome. A cost does not establish an effect, an effect does not establish a charge, and presentation does not establish either. If both Agents actually executed under independent authority, keep both attempts and their effects even when the purpose and source were identical. An attempt without evidence of execution cannot satisfy completion.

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

To exercise reassignment, start with accepted assignment `1` and B as its only possible executor. Allow A to coordinate and take the new assignment with a verified reservation and grant.

| Sender → recipient, type | JSON body |
| --- | --- |
| A → B, `work.freeze` | `{"operation":"op1","assignment":"1","round":"1"}` |
| B → A, `work.report` | `{"operation":"op1","assignment":"1","round":"1","executor":"B","state":"unsent","proofRef":"b-fence-v1"}` |
| A → A (local), `work.assign` | `{"operation":"op1","assignment":"2","round":"1","executor":"A","requestId":"replacement-r","grantRef":"grant-a","grantVersion":"1"}` |
| A → A (local), `assign.receipt` | `{"operation":"op1","assignment":"2","round":"1","executor":"A","requestId":"replacement-r"}` |
| A → A (local), `work.assign.status` if the receipt was lost | `{"operation":"op1","assignment":"2","round":"1","executor":"A","requestId":"replacement-r"}` |
| A, `effect.receipt` | `{"operation":"op1","assignment":"2","executor":"A","attempt":"a-1","proofRef":"effect-v1","outcome":"done"}` |
| A, `cost.receipt` | `{"operation":"op1","assignment":"2","executor":"A","attempt":"a-1","proofRef":"charge-v1","costRef":"approved-charge-v1"}` |

After the assignment receipt, the local execution boundary accepts a work request under `replacement-r` and verifies assignment `2` at dispatch. Verify zero effects under assignment `1`, one confirmed effect under assignment `2`, and one charge if the approved charge evidence exists. Repeat the receipts to verify that the counts and reservation balance stay the same.

| Recovery or rejection case | Expected behavior and evidence |
| --- | --- |
| Deliver the `work.cancel` above before `work.delegate`, then deliver the delegate message twice across new channels. | Inspect the durable tombstone and matching `cancel.receipt`. Expect zero child orders, external effects, charges at B, and cancellation messages to siblings. |
| Deliver an acceptance after the branch is marked stopping, with a grandchild still offline. | The parent keeps `cancel.receipt.state` at `pending`, uses the late binding only for authorized reconciliation, and starts zero work from the reply. It reports `stopped` only after the grandchild proves no future execution is possible. |
| Change the first submission by setting `redelegate` to `true` with a grant that prohibits it, or omit the direct parent from a longer lineage. | Return `denied` for authority expansion and `invalid` for a structurally incomplete chain. Inspect for zero new reservations or execution at the receiver. If both fields are valid but the saved visible request differs, return `conflict`. |
| Lose B → A while A → B still works. Replace B's report body state with `unknown`, or withhold its report. | Leave assignment `1` unresolved. Expect no activation of assignment `2` and no automated replay of the old action. A late expense receipt may be booked from evidence without declaring success. |
| Disconnect both Agents while each has different verified grants for separate work serving the same purpose. Reconnect twice. | Keep each actual effect separately, with its operation, executor, attempt, and proof. Record missing evidence as unknown. Verify only one entry per actual effect, zero inferred successes, and no new sends during reconciliation. |
| Exhaust the available reservation or supply a wait cycle or previously exposed reviewer. | Observe zero new overcommit, zero new cyclic waits, and zero claims of independent review by an ineligible reviewer. Independent authorized work can advance. |
