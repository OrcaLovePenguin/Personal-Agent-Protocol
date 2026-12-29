# Terminal work and cancellation receipts

This model checks that a cancellation receipt reports what the stop did while the work snapshot and formal result preserve what the work did. It follows the revised cancellation rules and examples in the work chapter. See the [chapter links](README.md#find-the-draft-clause) for the document revision.

The initial state has no root order or descendant, current authority, and no stop. The model has one root, one stop ID, one optionally delayed descendant offer, and one dropped cancellation receipt. An executor can observe success, failure, or cancellation. A descendant can be unoffered, in flight, running, or settled. An in-flight offer accounted for before the stop keeps the branch pending until it is fenced. A running descendant settles only when its stop or independent completion can be verified.

| Safety property | Observable promise |
| --- | --- |
| `WC-branch-settlement`, `WC-final-cancellation`, `WC-stop-cause` | Pending continues until the root and any affected descendant settle. A final receipt cannot reopen. A stop that prevented admission or won the root race can report stopped. |
| `WC-replay-latest`, `WC-replay-authority`, `WC-terminal-field` | The same cancellation ID and target return the current decision under present authority. Only already-terminal carries the actual terminal stage. An incompatible visible target is refused. |
| `WC-original-outcome`, `WC-original-read` | Cancellation preserves the existing terminal snapshot and result. Authorized reads report the original outcome while cancellation remains pending. |
| `WC-fence` | A preacceptance stop prevents order creation. A stop also blocks late descendants from starting even when a prior offer arrives after the stop. |

A representative trace is `submit original work` → `send descendant offer` → `executor records completed` → `request stop c1` → `lose the cancellation receipt` → `read root result` → `deliver descendant offer` → `replay same stop c1`. Stop first reports pending, the root read reports success, and the last replay reports already-terminal with stage completed. The descendant remains unstarted. In the preacceptance trace, `request stop c1` → `submit original work` → `replay same stop c1` retains an absent root and returns stopped.

The engine checks that pending can reach a final visible cancellation decision and that a completed root can be read while cancellation remains pending. These are `AG(trigger -> EF goal)` checks for reachable recovery paths. They require an available reconciling event and do not guarantee delivery or completion if a participant stays unavailable. Seven mutants exercise incomplete branch settlement, stale replay, replacement or hiding of an original outcome, the late-child and preacceptance fences, and revoked replay.

The model assumes verified authority and authoritative absence for the early-stop fixture. It abstracts the formal result to one committed outcome per terminal root. It does not prove storage atomicity, distributed descendant discovery, cancellation ambiguity or isolation across work scopes, actual effect and charge preservation, or wire serialization. Real participants still need to replay a completed root with an unreachable child and compare independent observations of the branch, result, effects, and charges.
