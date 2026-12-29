## Desktop presentation and problem reporting

The desktop chapter exercises PAP v0.1.0 on separate Host and Agent processes.
The presentation exchange negotiates `presentation.offer` in one direction
and artifact proposals, actions and status in the other. The Host saves a
module with its first view and saves a second view over the same module. It
reopens the SQLite store, edits the module once, and resolves both views to the
new value. Correlated lookups preserve the original storage result with
presentation `unknown`. No native visibility observer or native renderer is
attached.

The ordered-action exercise uses a local semantic target fixture. The Host
commits one fixture point operation, switches the selected presenter from A to
a simulated B, and interrupts the rest. After selecting A again, it denies a
proposal using the old offer and reports the stored 1-of-3 result through
status. This is evidence of authority changes and ordered accounting in the
Host model. Native view instances and B's own channel are outside this run.

The reporting exchange negotiates `report.propose` independently of artifact
capability. The Host rejects an extra recipient and send flag, acknowledges
an inert pending suggestion, discards it on presenter switch, and keeps the
admitted identifier in a reopened SQLite journal. On handback it denies the
old authority, rejects the retired identifier under fresh authority, and
acknowledges a new proposal. The Host model requires a separate local action
to open the draft. A local edit invalidates confirmation, and a second
confirmation becomes invalid when the presenter changes. Cancellation
discards the local draft. There is no external reporting transport in this
exercise. Actual editor visibility, submission, and recipient delivery
reconciliation require additional evidence.
