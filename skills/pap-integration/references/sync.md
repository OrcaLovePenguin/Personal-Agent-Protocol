# Storage transfer, synchronization, and credential custody

This proposal lets a participant keep a retrievable copy, exchange approved
changes over time, or ask a custodian to perform one credential-backed action.
Each action requires its own authorization. A Host or Agent can serve either
side of a copy exchange. The sender proves its right to disclose and the
receiver proves its right and ability to accept. A custodian is a trusted
component responsible for storing and using protected values.

Read [negotiation](#negotiation-and-common-body-types) and [version discovery](#discover-available-versions) first. For ordinary data, choose [byte transfer](#stage-and-read-ordinary-data-bytes), [single-copy](#make-and-verify-one-ordinary-data-copy), or [ongoing changes](#exchange-ordinary-data-changes). For protected values, choose [custodian use](#use-a-credential-through-a-custodian) or [custodian-to-custodian copy](#synchronize-protected-copies-between-custodians).

## Negotiation and common body types

Use the [control envelope](core.md) and negotiate the exact operation names in
both directions used by the exchange. `storageTransfer: 1` in the versions map
enables single-copy operations. Ongoing storage exchanges also require
`syncVersion: 1` in the request body and a current agreement for the pair,
selected objects, and authorized directions. A receiver that only implements
single-copy operations must reject ongoing sync as `unsupported`.
`vaultSync: 1` enables independent vault operations. A vault grant names the
permitted credential reference, use or copy purpose, custodian, and direction.
A proxy grant can be scoped to one action and never implies a copy grant.

The tables list closed JSON body shapes. Fields are required unless marked
with `?`. Optional fields are omitted when absent. This chapter uses
`<type>` as schema notation. Names ending in `Id` and version writers are
opaque strings. A `Version` identifies an immutable revision issued by one
writer for the referenced object. Its revision is a canonical decimal string.
Equal revisions from different writers are distinct. Compare revision
identifiers for equality within their scope. Times are UTC strings.

| Type | Closed JSON fields |
| --- | --- |
| `Target` | `pairId`, `storeId`, `moduleId`, `objectId` |
| `Version` | `writerId`, `revision` |
| `ObjectVersion` | `target: Target`, `version: Version` |
| `Operation` | `pairId`, `operationId` |
| `Receipt` | `operation: Operation`, `object: ObjectVersion`, `destinationId` |
| `VaultItem` | `pairId`, `itemId` |
| `VaultVersion` | `item: VaultItem`, `version: Version` |
| `VaultReceipt` | `operation: Operation`, `object: VaultVersion`, `destinationId` |

Pair, original store, module, and object together identify ordinary data.
Imported versions keep that identity. The receiving store's identity stays
separate in `destinationId`. Vault item references are opaque and local to
the pairing. IDs in bodies identify targets for validation against
authenticated context. They carry no authority. The party that issues an
operation ID retains it across retries and reconnects to the same pair.
Receivers bind it durably to the authenticated sender, exact request,
and outcome. A reused ID with a changed request returns `conflict`.

## Discover available versions

A manifest is a read-only inventory of ordinary data authorized for an
authenticated reader. Negotiate its operation names independently of staging,
copy, readback, and vault operations. Negotiating a manifest gives the peer
no permission to retrieve bytes or submit changes.

| Type | Direction | Body |
| --- | --- | --- |
| `storage.manifest.open` | Reader → inventory provider | `pairId`, `storeId`, `moduleId`, `limit` (positive JSON integer) |
| `storage.manifest.next` | Reader → inventory provider | `manifestId`, `cursor` |
| `storage.manifest.page` | Inventory provider → reader | `manifestId`, `entries: ManifestEntry[]`, `nextCursor?` |

A `ManifestEntry` has exactly `object: ObjectVersion` and `kind`
(`version` or `tombstone`). The provider binds the manifest and every
cursor to the authenticated reader, pair, store, module, and a fixed
inventory snapshot. Each page has at most the requested number of entries
and the final page omits `nextCursor`. A cursor yields the same page while
its snapshot and grant remain valid. Reopening after an expired snapshot
creates a fresh inventory, never a continuation of the earlier listing.
Validate current scope before serving every page. If a policy change shrinks
the visible scope, invalidate the snapshot and require a fresh authorized
listing. A missing entry may be excluded or out of scope. Only an authorized
delete operation creates a tombstone.

## Stage and read ordinary data bytes

Negotiate these storage byte operations independently of conversational input.
Staging grants identify the submitting participant, pairing, original store,
module and object, immutable version, operation, and receiving destination.
The sender checks disclosure permission before sending the descriptor or
bytes. The receiver checks authorization on every stage operation and again
at application. A readback grant is separate from write and manifest rights,
applies to the exact saved receipt, and is rechecked before serving any bytes.

| Type | Closed JSON fields |
| --- | --- |
| `ByteBinding` | `operation: Operation`, `object: ObjectVersion`, `sourceId`, `destinationId` |
| `ByteStream` | `binding: ByteBinding`, `transferId`, `totalBytes`, `encodedLength`, `mediaType` (string), `sha256` (64 lowercase hexadecimal characters) |

The authenticated peer and pairing must match the operation and binding.
`sourceId` identifies the current source of the bytes, while `object.target`
identifies their original data source. For readback the source is the receipt
issuer, the destination is the authenticated reader, and the operation is
the reader's own read operation. Each side binds a transfer ID immutably to
this full descriptor and purpose within the pairing. Changed bindings,
declared lengths or digest on the same transfer ID are a `conflict`.
`totalBytes`, `encodedLength` and byte offsets are canonical decimal strings.
Bytes use standard padded Base64 without whitespace. The encoded length
counts ASCII characters across the payload fields. For a chunked transfer
it is the sum of each part's encoded length, including padding.

| Type | Direction | Body |
| --- | --- | --- |
| `storage.stage.inline` | Sender → receiver | `stream: ByteStream`, `bytes` (Base64 string) |
| `storage.stage.open` | Sender → receiver | `stream: ByteStream` |
| `storage.stage.part` | Sender → receiver | `operation: Operation`, `transferId`, `offset`, `bytes` (Base64 string) |
| `storage.stage.commit` | Sender → receiver | `operation: Operation`, `transferId` |
| `storage.stage.status` | Sender → receiver | `operation: Operation`, `transferId` |
| `storage.stage.receipt` | Receiver → sender, reply to a stage operation | `operation: Operation`, `transferId`, `nextOffset`, `state` (`receiving` or `staged`) |

Inline staging validates and stages the entire stream in one operation. A
chunked stage starts empty and appends contiguous decoded bytes at the
specified offset. A duplicate part at its original offset with identical
bytes is idempotent. A changed replay or overlapping part returns
`conflict`. A skipped offset returns `gap`. Commit verifies the exact
decoded byte count, sum of encoded lengths, and SHA-256 digest of the
assembled decoded bytes. Inline staging makes the same checks on its single
payload. Exceeding declared or local resource bounds fails without staging
a copy. Missing bytes return `gap` and inconsistent encoded length or digest
returns `invalid`. A peer can query the original stage after a lost stage
reply and resume only that transfer at the confirmed offset. A staging
receipt confirms byte assembly. It makes no claim about a saved object.
Only the copy or change operation can apply bytes from its own staged stream.

| Type | Direction | Body |
| --- | --- | --- |
| `storage.read` | Reader → custodian | `operation: Operation`, `receipt: Receipt`, `mode` (`inline` or `chunked`), `partBytes?` (positive decimal string) |
| `storage.read.result` | Custodian → reader | `receipt: Receipt`, `stream: ByteStream`, `bytes?` (Base64 string) |
| `storage.read.part` | Reader → custodian | `operation: Operation`, `transferId`, `offset` |
| `storage.read.part.result` | Custodian → reader | `operation: Operation`, `transferId`, `offset`, `bytes` (Base64 string) |

Inline read requires `bytes` in the result and omits `partBytes` in the
request. Chunked read omits `bytes` in the first result and requires
`partBytes` in the request. In chunked mode, offsets are multiples of
`partBytes` below `totalBytes`. The last part contains the remaining
bytes, and an empty stream needs no parts. This fixes encoded length and
part boundaries across retries. A repeated authorized read with the same
operation and request yields the same stream descriptor while the read is
retained. It cannot substitute another version. The reader validates the
binding, decoded and encoded lengths, and SHA-256 digest before accepting
the exact version. An expired read handle is a separate read attempt
requiring a fresh authorization check and the original saved receipt.

## Make and verify one ordinary data copy

| Type | Direction | Body |
| --- | --- | --- |
| `storage.copy` | Sender → receiver | `operation: Operation`, `object: ObjectVersion`, `destinationId`, `transferId` |
| `storage.status` | Sender → receiver | `operation: Operation` |
| `storage.outcome` | Receiver → sender, reply to copy, change, or status | One of the storage outcomes below |

A sender stages the contents with the storage byte operations. The receiver
matches that stream's immutable binding against the authenticated sender,
operation, destination and exact object version before saving it. The copy
operation records the immutable bytes and their receipt together. An existing
identical object version can return a receipt without writing a second copy.
An ordinary copy cannot add a new revision to an object already present at
the destination. That requires a negotiated change operation.

Each storage outcome contains `operation: Operation` and `state`. The
following shapes specify all additional fields by state.

| State | Additional fields |
| --- | --- |
| `pending` | None. No durable save has been confirmed. |
| `saved` | `receipt: Receipt`, `retainsBase?: Receipt`. The second receipt is required on a return and forbidden otherwise. |
| `deleted` | `object: ObjectVersion`, `destinationId`. This outcome refers to a recorded tombstone. |
| `conflict` | `heads: Version[]`. These are the competing durable local versions or tombstones. |
| `rejected` | `code`, one of `invalid`, `unsupported`, `denied`, `conflict` |
| `missing` | None. The receiver has verified loss of a previously saved version. |

After an uncertain submission, query the original operation. A `pending`
response leaves the outcome open. An authenticated `unknown` means the
receiver cannot supply an operation record. It gives no evidence about
whether the commit happened. After an attempted submit with uncertain
outcome, query only the original operation and retain the local copy.
If the receiver cannot establish the outcome, require reconciliation of
the destination and exact version before considering a separately
authorized new operation. Offline or transient
`busy` leaves the last known result uncertain. Revocation produces
`denied`. The `missing` outcome and `unknown` error have distinct meanings.

To release a local copy, the sender checks the saved receipt against its
original operation and reads the recorded object version back. It verifies
that the retrieved contents match that exact version. If the version has
changed locally in the meantime, retain the current version. Release applies
only to the named local copy, after the user's explicit confirmation and
current authorization have been checked. Its implementation is local and emits
no remote deletion. Opening a view or reading the received data is read-only
with respect to synchronization.

## Exchange ordinary data changes

An ongoing agreement identifies the previously shared version of each object
and the directions where a peer may send changes. A participant can send an
initial version with an empty base for an agreed object that has no previously
shared version. For a subsequent change it names the agreed predecessor.
A send must represent an authorized data change. Receiving data or comparing
version summaries does not itself supply that authorization.

`storage.change` travels from the participant making a change to the original
partner. Its body includes `operation: Operation`, `object: ObjectVersion`
(the new version), `destinationId`, `syncVersion` (JSON integer `1`),
`base: Version[]`, and `kind` with the applicable additional fields below.
The receiver replies with `storage.outcome`. The base array is empty for an
initial version, has one element for a normal change, or contains the distinct
competing heads for a user-confirmed resolution.

| Kind | Additional fields |
| --- | --- |
| `put` | `transferId`, `confirmationId?` |
| `return` | `transferId`, `revisionVersion` (JSON integer `1`), `importReceipt: Receipt` |
| `delete` | `confirmationId` |

For `return`, both peers must support `revisionVersion: 1` and the original
pair must still allow writes back to the origin. The sender binds an actual
user-approved edit to the original import receipt when the edit is committed.
The base includes the exact imported predecessor. The receiver validates
that predecessor against the receipt recorded for its original delivery and checks that
the operation refers to the original store, module, and object. The returned
payload is the complete new version, including untouched fields. Before saving, the receiver checks the
complete snapshot against the authorized edit and the predecessor. It
rejects unchanged contents, missing fields outside the approved edit,
mismatched changes, and payloads based on a superseded local head. A
digest change by itself cannot establish an approved edit. A successful
return appends the new version and records evidence of retention in the
same transaction. Its `saved` outcome includes `retainsBase`, an
exact-version read receipt issued by the return receiver for the
predecessor in its own store. The sender validates that receipt against the
imported predecessor and can read it back from the receiver. The new
version's receipt alone never proves retention. A read-only pair cannot
return a revision. The return sender and receiver must both recheck the
current read and write grants for the original scope. An authorized
reader can use a saved receipt to request either version independently.
A sibling object from the same store has its own history.

The receiver compares the base with its current heads before advancing the
object. Divergence returns `conflict` and leaves both sides' versions and
operation evidence available for reconciliation. Arrival order provides no
resolution. After explicit resolution, a new operation identifies all
competing heads and proposes the chosen complete version or explicit
tombstone. A resolution uses `confirmationId` for either kind. The peer
requires its current heads to be among the named inputs and validates the
confirmation against that conflict. A normal put omits `confirmationId`.
Persisted ordinary versions remain immutable.

For `delete`, the new version identifies a tombstone. `confirmationId`
references the existing recorded user confirmation for the exact pair,
object, affected base versions and destinations. Each destination validates
the permission and confirms its own durable tombstone. A concurrent update
versus deletion follows the same conflict rule and retains the updated
version and deletion intent. Exclusion or disabling synchronization suspends
exchange, and retains the copies and receipts. A local disappearance alone
cannot produce a tombstone.

## Use a credential through a custodian

A requester with a scoped use grant can ask the custodian to execute the
single allowed action. The requester never needs the underlying value.
The custodian resolves the action ID against the trusted grant. The action
definition and parameters come from an authorized application integration.
The PAP body supplies neither executable instructions nor a destination
chosen by the requester.

| Type | Direction | Body |
| --- | --- | --- |
| `vault.use` | Requester → custodian | `operation: Operation`, `item: VaultItem`, `actionId` |
| `vault.status` | Original requester or sender → custodian | `operation: Operation` |
| `vault.use.outcome` | Custodian → requester, reply to use or status | `operation: Operation`, `state` (`pending`, `completed`, `uncertain`, or `rejected`), `code?` |

Only the `rejected` outcome has a `code` field, using the same error set as
a rejected storage outcome. The custodian rechecks the credential version
and current grant at use. It records the attempt so status recovery does
not trigger a second action. When it cannot determine whether the action
completed, it reports `uncertain`. This response contains no external
service output. A proxy grant cannot authorize a secret read, exact-version
readback by the requester, or enrollment for vault synchronization.

## Synchronize protected copies between custodians

Both custodians require an active protected-copy agreement and an authorized
direction for each item. They verify the current credential version and
receiving capability at delivery and commit. With ongoing sync enabled,
eligible existing and newly added items use an empty base on first delivery.
An update uses the item's current shared predecessor. Exclusions are per item.

| Type | Direction | Body |
| --- | --- | --- |
| `vault.change` | Source custodian → destination custodian | `operation: Operation`, `object: VaultVersion`, `destinationId`, `base: Version[]`, `kind` (`put` or `delete`), and kind-specific fields below |
| `vault.change.outcome` | Destination custodian → source custodian, reply to change or status | `operation: Operation`, `state`, and state-specific fields below |
| `vault.verify` | Authorized custodian → custodian that issued the receipt | `receipt: VaultReceipt` |
| `vault.verify.result` | Receipt issuer → authorized custodian | `receipt: VaultReceipt`, `state` (`present` or `missing`) |

For `put`, the additional fields are `deliveryId` and
`confirmationId?`. The delivery ID identifies a
delivery bound to the particular sender, receiver, item, exact version and
operation over the separately approved protected channel. A resolving put
also requires `confirmationId`, as for ordinary sync. That channel is
between authorized custodians. The destination verifies custody of the exact
received version before recording a saved receipt. An ordinary input transfer,
message, status event or view carries no part of the value. For `delete`,
the only additional field is `confirmationId`, bound to the affected item
and destinations as above. There is no protected value delivery for a delete.

Vault change outcomes use the storage outcome states and rules without
return retention receipts, substituting
`VaultReceipt` for `Receipt` and `VaultVersion` for `ObjectVersion`.
Exact-version verification checks that the destination still holds that
version in protected custody, and returns metadata only. Custodians do
any verification requiring the value within the protected boundary. A
`present` response confirms custody and carries no permission to use or
copy the value. A temporary failure to verify uses a control error and is
distinct from verified loss.

Use the same base and conflict rules as ordinary sync. Each custodian retains
its version when concurrent edits or deletion conflict. Authorized versions
must remain usable under their own grants until resolution. A confirmation
authorizes the scoped tombstone, never a broader purge. Check both grants
again after reconnect and before application, including changes to the
credential, exclusion, disablement, expiry and revocation. Recheck disclosure
permission even on status and receipt queries. Failed checks leave existing
copies intact and prevent completing a staged delivery. A notification can
prompt an already authorized status query for the named operation. It cannot
start a new transfer.

Keep vault references, outcomes and errors free of secret values,
value-derived fingerprints, credential fields and protected channel
contents. Restrict metadata to the authorized recipients. Secret values
remain inside custodians and approved protected delivery. The protocol
leaves cryptography and the protected channel's implementation to the
authorized integration.

## Example bodies

This `storage.stage.inline` body stages one synthetic byte. A receiver
rejects this body with `encodedLength` set to `"3"` because `YQ==`
contains four Base64 characters.

```json
{
  "stream": {
    "binding": {
      "operation": {"pairId": "pair-a", "operationId": "op-1"},
      "object": {
        "target": {"pairId": "pair-a", "storeId": "library-a", "moduleId": "notes", "objectId": "sheet-a"},
        "version": {"writerId": "writer-a", "revision": "1"}
      },
      "sourceId": "library-a",
      "destinationId": "library-b"
    },
    "transferId": "transfer-a",
    "totalBytes": "1",
    "encodedLength": "4",
    "mediaType": "application/octet-stream",
    "sha256": "ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb"
  },
  "bytes": "YQ=="
}
```

A single copy and its durable response refer to the same pair, original
source, object, version and destination. The transfer ID is synthetic.

```json
{
  "operation": {"pairId": "pair-a", "operationId": "op-1"},
  "object": {
    "target": {"pairId": "pair-a", "storeId": "library-a", "moduleId": "notes", "objectId": "sheet-a"},
    "version": {"writerId": "writer-a", "revision": "1"}
  },
  "destinationId": "library-b",
  "transferId": "transfer-a"
}
```

```json
{
  "operation": {"pairId": "pair-a", "operationId": "op-1"},
  "state": "saved",
  "receipt": {
    "operation": {"pairId": "pair-a", "operationId": "op-1"},
    "object": {
      "target": {"pairId": "pair-a", "storeId": "library-a", "moduleId": "notes", "objectId": "sheet-a"},
      "version": {"writerId": "writer-a", "revision": "1"}
    },
    "destinationId": "library-b"
  }
}
```

This `vault.use` body requests a single action under a scoped grant.

```json
{
  "operation": {"pairId": "pair-a", "operationId": "op-2"},
  "item": {"pairId": "pair-a", "itemId": "item-a"},
  "actionId": "check-access"
}
```

The next body is syntactically a `vault.change`. The destination rejects
it with `denied` if the caller only holds a proxy-use grant.

```json
{
  "operation": {"pairId": "pair-a", "operationId": "op-3"},
  "object": {
    "item": {"pairId": "pair-a", "itemId": "item-a"},
    "version": {"writerId": "custodian-a", "revision": "1"}
  },
  "destinationId": "custodian-b",
  "kind": "put",
  "base": [],
  "deliveryId": "delivery-a"
}
```

This `vault.change.outcome` body is invalid. `saved` requires a receipt
and the additional field is forbidden. The placeholder carries no value.

```json
{
  "operation": {"pairId": "pair-a", "operationId": "op-3"},
  "state": "saved",
  "value": null
}
```

## Interoperability criteria

- Drop the receipt after durable save. Reconnect to the same pair and query
  the original ID. Observe the same receipt, exactly one saved version,
  and an exact-version read. Deny release before readback and explicit
  confirmation. Show distinguishable results for temporary unavailability,
  revocation and confirmed loss.
- Compare inline and chunked submission and readback of the same bytes.
  Lose a staging reply and verify that status locates the original transfer
  and its offset. Change the digest, lengths, offset or destination, and
  verify that incorrect streams never become saved copies. Lose the durable
  outcome and return `unknown` on status. Observe that the sender does not
  submit another copy or release the local version.
- Page through a fixed authorized inventory while its source changes.
  Revoke its grant or substitute a cursor from another pair. The old
  snapshot fails closed and bytes remain inaccessible with a manifest-only
  grant.
- Use two source stores with the same module and object ID. Verify that
  receipts and readers cannot substitute their versions, and that an
  operation whose embedded pair differs from the authenticated pair fails.
- Import two objects from the same store. Observe no return on import or
  local read. Edit one as authorized, return the complete new version once,
  and read both revisions by receipt. Refresh the second object independently.
  Try single-copy mode, a different pair, a missing revision capability,
  and a revoked grant. Verify that each attempt leaves the original intact.
- Make concurrent edits from the same base while peers are disconnected.
  Repeat with a put versus a confirmed delete. Observe conflict and the
  preservation of both inputs in either delivery order. Exclusion alone
  produces no tombstone.
- Exercise the proxy and copy paths with synthetic credential references.
  Verify separate grants, metadata-only verification, no secret in controls
  or errors, and rejection of stale consent, wrong destination, or a
  revoked grant at commit. Drop the response and verify that recovery checks
  the original operation rather than invoking the action again.
