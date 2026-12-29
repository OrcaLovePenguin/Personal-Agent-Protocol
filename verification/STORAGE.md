# Storage transfer, synchronization, and credential custody

These finite systems model observable requirements in the [sync chapter](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/sync.md).
Each row names the checked properties and uses the witness names printed by
the checker to connect an event sequence back to that section.

| Chapter section | System and checked safety properties | Representative successful and rejected paths |
| --- | --- | --- |
| Discover available versions | `storage-manifest`: `MANIFEST_SCOPE` prohibits reuse of a foreign or revoked cursor. `MANIFEST_STABILITY` compares pages against the frozen snapshot. | `second-page-from-fixed-snapshot`, `expired-cursor-reopened`, `cross-pair-cursor-rejected`, `revoked-cursor-rejected` |
| Stage and read ordinary data bytes | `storage-copy`: `COPY_STAGE_EXACT` checks the assembled stream against integrity and binding decisions. `COPY_STAGE_AUTH` rechecks byte-stage permission independently of copy. `COPY_READ_AUTH` checks retrieval authority and `COPY_READ_EXACT` checks the version of the readback evidence. | `inline-saved`, `chunked-saved`, `gap-rejected`, `bad-inline-rejected`, `bad-stage-rejected`, `foreign-source-rejected`, `read-without-current-grant-rejected`, `wrong-version-rejected` |
| Make and verify one ordinary data copy | `storage-copy`: `COPY_WRITE_AUTH` checks authorization again at save. `COPY_RECEIPT_DURABLE` requires a saved response to correspond to a stored version. `COPY_AT_MOST_ONCE` detects a second save or an attempted replay after an unknown outcome. `COPY_RELEASE_PROOF` requires the original receipt, verified exact read, unchanged local version, current grant, and explicit consent. `COPY_RELEASE_LOCAL` preserves the remote copy on local release. | `commit-after-revocation-rejected`, `unknown-after-save-keeps-local`, `lost-receipt-recovered`, `verified-loss-distinguished`, `release-after-readback`, `new-local-version-kept` |
| Exchange ordinary data changes and protected changes | `storage-and-vault-history`: `SYNC_DIVERGENCE` prevents replacing a divergent head. `SYNC_RETAIN` preserves version and tombstone records. `SYNC_DELETE_CONSENT` binds the delete to recorded confirmation. `SYNC_EXCLUSION` preserves local and remote heads and records when an item is excluded. `SYNC_RESOLUTION` requires distinct confirmation before resolving a conflict. | `offline-update-conflict`, `offline-delete-conflict`, `reverse-conflict-detected`, `unconfirmed-delete-denied`, `explicit-delete-accepted`, `excluded-branch-denied`, `confirmed-resolution` |
| Exchange ordinary data changes, return to the origin | `storage-return`: `RETURN_SCOPE` checks the original pair, supported return operation and current grant. `RETURN_EDIT` requires an approved edit and a complete snapshot. `RETURN_BASE` checks the current predecessor. `RETURN_RETENTION` checks preservation of the original and evidence that it remains retrievable. `RETURN_OBJECT_BOUNDARY` checks that returning one object leaves its sibling unchanged. `RETURN_VIEW_LOCAL` checks that opening a local view has no synchronization effect. | `valid-return-read-both-versions`, `read-did-not-start-return`, `wrong-pair-rejected`, `base-conflict-rejected`, `incomplete-snapshot-rejected`, `authority-revoked-after-queue`, `sibling-updated-independently` |
| Use a credential through a custodian | `vault-custody`: `VAULT_USE_AUTH` checks purpose, action scope and credential version when executing. `VAULT_USE_ONCE` prevents re-execution during recovery. `VAULT_STATUS_AUTH` checks authorization again when disclosing the outcome. | `use-with-proxy-only`, `wrong-proxy-action-denied`, `verified-not-a-use-grant`, `query-uncertain-use` |
| Synchronize protected copies between custodians | `vault-custody`: `VAULT_COPY_AUTH` guards direction, consent and exclusion at staging and commit. `VAULT_CHANNEL` requires protected delivery. `VAULT_EXACT_VERSION` rechecks the staged revision against the current credential. `VAULT_EXCLUSION` preserves the copied version. `VAULT_PUBLIC_METADATA` prohibits the symbolic protected-data marker in a notification or verification response. | `protected-copy-and-verify`, `proxy-copy-denied`, `reverse-delivery-denied`, `unprotected-delivery-denied`, `changed-credential-denied`, `revoked-after-stage-denied`, `ordinary-event-is-opaque` |

## Starting states and bounds

- **Manifest.** A provider and reader start with a scoped inventory grant and
  no open snapshot. One source edit and two possible snapshot identities
  distinguish a stable second page from a fresh inventory. A foreign query
  represents a cursor from any different namespace. Revocation and expiry
  can occur before continuation.
- **Copy.** A sender has one local version and the receiver has no bytes.
  Staging and save are separately revocable. Read and status disclosure
  share a grant in this slice, independent of both write grants. One
  immutable operation stages inline or in two ordered chunks and saves at
  most once. A newer local version, loss after save, reply loss and
  disconnect can occur before reconciliation. Repeating an identical part or
  a known operation uses its existing identity. The loss event represents
  actual receiver-side loss. A separately authorized status result verifies it.
- **History.** Two peers start partitioned with the same version. Each can
  create one branch. Peer B can create a confirmed delete intent instead of
  a put. Either peer can deliver its version first after reconnect. Conflict
  resolution abstracts a user confirmation naming both competing heads as
  one event. Replicas retain earlier revisions or tombstones. This common
  model covers version and deletion conflicts for ordinary and vault
  histories. It does not combine those conflicts with protected delivery.
- **Return.** A receiver may import one base and the origin may independently
  advance that object or a sibling in the same store. The model explores
  approval, local viewing, queueing, revocation and receiving in different
  orders. The original import receipt and correct base are represented by
  the import event and the bound prior version. The grant combines the
  original pair's required read and write rights. Successful application
  and proof of retained custody are recorded atomically as required by the
  proposal. Readback of each version is independent after reconciliation.
- **Custody.** A requester starts with a proxy grant. The environment may
  authorize copy independently, with or without retaining proxy rights,
  exclude the item or revoke consent. One protected delivery and one proxy
  attempt can interleave with reconnects and at most one credential rotation.
  The two authorized custodians are abstracted as a direction and an
  approved delivery predicate. Approval of copy covers both custodians.
  The checker sees only a symbolic ordinary-event marker.

The checked progress conditions are conditional path-existence claims
`AG(trigger → EF goal)`. They cover continuing a valid inventory, recovering
the original copy receipt, releasing after proof and confirmation, resolving
an authorized divergence, recovering return evidence, verifying stored
custody, and querying an uncertain proxy action. They do not require every
schedule to progress. The model permits indefinite delay, renewed partitions
and revocation. Progress therefore assumes a path where the environment can
reconnect, grant consent or maintain the authority needed for the named
condition. The finite explorer reports no implementation liveness guarantee.

## Counterexample guide

A replay of `unknown-means-resubmit` in `storage-copy` starts from a valid
stage, commits once while losing the receipt, then queries the original
operation. When status cannot supply a record, the mutation admits a second
save. The checker reports `COPY_AT_MOST_ONCE`. The earlier
`unknown-after-save-keeps-local` witness demonstrates why `unknown` cannot
justify retry. It is reachable even with a durable remote copy.

The other mutations remove a named scope, integrity, consent, predecessor,
retention, confidentiality or disclosure check, or permit a disallowed
effect such as overwriting a concurrent head. Each maps to an exact
property ID in the model declaration. The checker compares the expected
property with the observed violation and keeps a shortest event sequence.
It also checks nominal witnesses so that disabling legitimate operations
cannot pass verification.

## Evidence and remaining checks

This slice uses only synthetic identifiers and opaque test predicates.
It checks state transitions. It does not implement byte encodings, compute
digests, handle real values, inspect cryptographic primitives, parse JSON,
authenticate a transport, or demonstrate persistence under process loss.
Byte counts, digest and binding comparisons are represented by validity
predicates. Pagination models access and snapshot stability, without
testing JSON limits or data structures. Arbitrary numbers of objects,
operations, readers, historical versions and reordered parts are outside
the bounds. Full per-field edit validation, multi-peer conflict
reconciliation, the independent version matrix and HTTPS-only edited-return route,
operation-ID retention across real restarts, and enforcing
data isolation in logs, errors and actual channels require implementation
evidence. The cooperative Host and Agent wire exchanges still need a
paired replay with synthetic objects.
