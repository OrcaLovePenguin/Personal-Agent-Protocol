## Storage transfer and credential custody

This PAP v0.1.0 exercise runs an independent Host and Agent over the
chapter runner's pipe transport. It uses two synthetic ordinary byte
strings and an opaque synthetic vault item. The Host retains both ordinary
versions as temporary local files. The Agent persists staging, application
decisions, and saved versions in SQLite. Inspect the chapter's endpoint
summaries and frame trace from `python3 -m interop.chapters`.

| PAP #12 acceptance condition | Exercised behavior and remaining gap |
| --- | --- |
| Retain the local copy until exact readback and explicit approval | The Agent rejects a bad digest. Valid staging alone produces `unknown` on application status. The Agent commits the copy and drops its response by closing the channel. The Host retains its original during the interruption, reconnects, checks the original operation twice, rejects a substituted read receipt, and compares exact-version readback with the original bytes and stream binding. The fixture keeps the original after readback. Explicit approval and the local release action remain unverified. |
| Replay is safe and divergence preserves both inputs | After database reopen, the identical replay returns the original receipt. A replay with a different transfer identifier returns `conflict`. The receiver counts one durable save. A put with an empty base against the receiver's existing saved head yields a durable conflict decision and keeps both inputs, one on each side. Two-way concurrency, reverse arrival order, delete conflicts, and resolution remain unverified. |
| Exclusion, deletion, or revoked grants | This exercise performs no protocol deletion. Exclusion, scoped tombstones, confirmation, expiry, and live revocation remain unverified. |
| Scoped credential use and metadata-only controls | A caller with ordinary storage access is denied proxy use for an item outside its vault grant. The allowed synthetic item admits one proxy action and metadata-only status recovers the same result. Duplicate use keeps one admission. The proxy grant cannot submit or look up a vault change. Protected delivery, custody verification, actual credential use, and vault response loss remain unverified. |

The fixture reopens the Agent's database within the same process between
bindings. The two endpoints run in separate processes. This checks durable
storage across reconnection and database reopen. Crash recovery, production
authentication, HTTPS or WSS bindings, protected credential delivery, product
interoperability, inventory, chunking, and approved revision return are
outside this run. No credential value exists in either fixture.
