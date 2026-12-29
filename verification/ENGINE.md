# Finite-state checker

Each model defines a finite labeled transition graph from one initial state.
Its bounds and transition policy are part of the model. Every state must be a
hashable frozen dataclass. States may contain scalars, enums,
nested frozen dataclasses, tuples and frozen sets. Floats must be finite.
State identity includes each field and its concrete type, irrespective of
Python object equality or dataclass field comparison settings. Model rules
must depend only on these field values and types. A source state must give each
outgoing transition a distinct event name. An event label can recur in other
states. Predicates and transitions must be deterministic.

## Obligations and evidence

| Check | Meaning | Evidence |
| --- | --- | --- |
| Safety | Every generated edge, including self-loops and edges to previously seen states, satisfies its edge predicates. When a model provides `invariants(state)`, the checker also evaluates it once for each distinct reachable state, starting with the initial state. | The shortest initial-state path ending in an offending edge for each property. |
| Witness | Each required goal predicate is true at some reachable state (EF goal). | The shortest initial-state path to that state. A missing witness is `goal:NAME` and requires a complete graph. |
| Recoverability | For every reachable trigger state, there exists a finite path to a goal state (AG(trigger → EF goal)). The trigger may itself be a goal. | A failure `progress:NAME` carries the shortest initial-state path to a trapped trigger. A nominal rule also requires at least one unresolved trigger. Otherwise it fails coverage as `progress-vacuity:NAME`. |
| Terminal state | A reachable state has no outgoing events. An expected shutdown and an unexpected deadlock both appear here. | Count and shortest example. Use a triggered progress obligation to give a terminal state semantic weight. |
| Nonprogress | Starting at an unresolved trigger, a finite run can end without the goal, or an infinite run can repeat a goal-free cycle. | Counts of goal-free reachable dead ends and cyclic strongly connected components. Each nonempty category has a trace with the trigger step. A cycle example also includes a nonempty, repeatable segment whose final state equals its first. |

Nonprogress reports are diagnostics. A reachable cycle can coexist with a
goal exit. A recoverability pass therefore gives a recovery path from every
trigger. A universal eventuality claim also requires the absence of goal-free
finite maximal paths and goal-free infinite paths under the stated assumptions.

## Weak fairness

A progress rule may name exact event labels with `fair_events`. For each
listed label, the checker treats an infinite run as weakly fair when the
event occurs infinitely often or is disabled infinitely often. Enablement
uses the full graph, including an edge that reaches the goal. A transient
enablement imposes no obligation to take the event at that point.
Finite dead ends count as failed responses regardless of fairness.

An infinite run inside a finite graph eventually has a recurrent set inside
one strongly connected component. For a fair, goal-free infinite run that
component must contain an internal occurrence or a disabling state for each
listed label. Conversely, strong connectivity joins a witness for each
label into a repeatable closed walk. The checker returns such a walk and the
path to it for a cycle failure `fairness:NAME`. If a finite goal-free
terminal run exists, the checker can report that counterexample instead.

The per-rule `passed` field includes recoverability, fairness and nominal
coverage. The `recoverability_passed` field represents AG(trigger → EF goal)
on its own. A nominal model must contain a reachable occurrence of every declared
fairness label, checked as `fairness-labels:NAME` independently of the
liveness result. Mutations can intentionally remove such edges. Those runs
still apply the exact weak fairness semantics to the remaining graph.

In the receipt recovery model, reconnect is enabled while the link can be
restored. Readback of the original request is enabled after reconnect,
including during a retry after a stale receipt. Weak fairness covers these two
events. A permanent outage disables reconnect, making infinite waiting fair
in that mutation. Another mutation disables readback during the retry so
alternating between stale receipt and retry can delay readback indefinitely.
The two waiting cycles illustrate dependence on link and service availability.

## Exploration and reproducibility

The checker enumerates reachable states by breadth-first search, deduplicating
by typed state identity and ordering outgoing edges by event name. Parent edges
preserve shortest paths from the initial state. Reverse reachability from
the goal set identifies every state with a recovery path. For diagnostics, a
multi-source traversal starting at unresolved triggers follows only goal-free
paths. Two iterative depth-first passes (Kosaraju's algorithm) find strongly
connected components in that subgraph. Each component with multiple states or
a self-loop admits a repeatable cycle. The representative cycle is shortest
through its chosen entry. Prefixes for diagnostics need only demonstrate the
waiting execution and may include a goal before the recorded trigger step.

`check(model, fault="", max_states=100_000)` returns a JSON-compatible
dictionary. A state limit is reached unsuccessfully only if the checker
finds another unique state beyond it. A cutoff produces an inconclusive result
with the first overflow trace and any safety failures already observed.
Goal absences, progress and deadlock counts require a complete graph.
A model exception or an invalid event definition aborts the check.

`verify(model, max_states=100_000)` requires the nominal graph to pass and every
mutation to complete with its declared failure identifier. A different failure
or a cutoff cannot satisfy a mutation. Additional failures remain visible
in its result.

`replay(model, events, fault="")` returns the exact sequence of model states,
starting with the initial state. Replay a cycle by putting its cycle events
after its prefix events. Reports and command-line replay show enum fields
as objects with the qualified enum type and its member name. An ordinary
string keeps its scalar representation. Traces are deterministic for the
same model and invocation. All claims concern the finite abstraction only. They provide no
implementation, unbounded execution or external-service evidence.

## Reconciliation and simultaneous full windows

The quiet subscription model starts with a restored change cursor whose
stream has zero new events. Each peer supplies its final sync page. The
cursor receives a correlated `change.resumed` or refusal before either
matching `ready`. An unrelated authorized operation can then proceed.
A modeled outage enables a timeout that closes the epoch. The mutation
waiting for the next change leaves an otherwise usable channel indefinitely
in reconciliation with neither a cursor response nor a timeout enabled for
that stall. Page reception, cursor service, readiness exchange and subsequent
service use the named weak fairness events. The timeout models retirement,
without a claim about elapsed time.

The duplex model begins with both data windows full and consumers paused
until their queued stop or revoke applies. The two directions reserve control
capacity independently. Applying the controls frees the consumers to drain
data. ACK reception returns absolute credit in each direction, and both senders
can then send one more data envelope. A saturating control overrun retires
the epoch. Mutants put control behind data credit, omit the restored-credit
ACK, or admit control beyond the reserve. This checks the ordering in a
bounded usable-link scenario with scheduled service, one queued stop or
revoke per direction, and one outstanding ACK per direction. Exact byte
sizes, real buffering and the binding's deadlines require separate evidence.
