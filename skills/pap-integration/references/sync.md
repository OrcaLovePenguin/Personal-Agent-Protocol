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
both directions used by the exchange. Each peer includes the applicable
entry in its `hello.versions` map. Both endpoints must advertise the same
required value on the selected binding.

| Ordinary storage operation | Required advertised entries |
| --- | --- |
| Inventory, byte staging, ordinary copy, status and readback | `storageTransfer: 1` |
| Ongoing `storage.change` | `storageTransfer: 1` and `storageSync: 1` |
| `storage.change` with `kind: "return"` | `storageTransfer: 1`, `storageSync: 1`, and `storageRevision: 1` |

Ongoing changes also require `syncVersion: 1` in the body and a current
agreement for the pair, selected objects, and authorized directions. A
return also requires `revisionVersion: 1` in the body. The body versions
select the message format and cannot substitute for advertised support.
Reject submission of an unsupported variant with `unsupported` before
admitting its mutation. A negotiated `storage.status` or `storage.read`
can recover an older visible outcome or exact version under its current
read grant even if the peer no longer accepts new changes.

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
Use the verified pair, authenticated initiating principal, and direction as
the scope for the phase keys below. The response must correlate to the
request envelope even after reconnect. The durable key never includes the
envelope ID, channel or epoch. Recheck current authorization before lookup,
mutation, or disclosure, including replay of a cached receipt.

| Phase | Key within that scope | Immutable binding or result |
| --- | --- | --- |
| Ordinary staging descriptor | `operationId`, `transferId` | One descriptor and mode, inline or chunked. Each ordinary save operation may stage one stream. A transfer ID cannot be rebound to another operation within the scope. |
| Ordinary stage part | Staging descriptor key and decoded `offset` | Exact decoded bytes and their boundary. The receiver records the part and advances the durable contiguous offset together. |
| Ordinary stage commit | Staging descriptor key, commit phase | Exact validated stream. Inline staging commits the staging phase in its descriptor request. |
| Ordinary apply | `operationId`, in the ordinary apply namespace | First accepted `storage.copy` or `storage.change` type and exact body, including version, destination, transfer ID when required, and change kind and confirmation when applicable. One durable save or tombstone decision. |
| Ordinary readback | Reader's `operationId`, in the ordinary read namespace | Exact receipt, mode, part size when chunked, and bound stream. Each part uses this key plus `transferId` and decoded `offset`. |
| Vault action | `operationId`, in the typed `use` or `change` vault namespace | Exact `vault.use` or `vault.change` body and its own outcome. The same opaque ID in the other namespace identifies a different operation. |
| Vault protected delivery | Vault change key and `deliveryId` | Exact source, recipient, item, version and authorized delivery. At most one delivery binds to a change. |

Identical retries within a phase return its recorded decision or the current
authorized receipt. A different immutable value under an occupied key
returns `conflict` if the binding is visible to the caller. Use `unknown`
for a hidden binding in an otherwise authorized lookup. Changing offsets
adds parts under separate phase keys. Moving from staging to application
uses a different phase key under the same operation. Either is distinct
from changing a body at the same key. A confirmed resolution always has a
new operation ID, and uses a new bound transfer or protected delivery
if it includes contents. The original operation retains its original
outcome. A status read uses the corresponding lookup key and reserves
no mutation key.

### Control bindings

Negotiate each operation with the peer in the direction of its request.
Use the [core binding rules](core.md#bindings) for the session, envelope,
bounds, and correlated responses. The two duplex bindings are in process
and WSS. Duplex writes require a ready channel. Authorized status queries
may also appear as typed `queries` entries during duplex reconciliation.
Return their correlated response only after the last reconciliation page.

| Operation | Allowed bindings |
| --- | --- |
| `storage.stage.inline`, `storage.stage.open`, `storage.stage.part`, `storage.stage.commit` | Ready duplex or negotiated HTTPS transfer. |
| `storage.copy`, `storage.change` | Ready duplex or negotiated HTTPS transfer. The latter requires explicit support for application in addition to staging. |
| `storage.stage.status`, `storage.status` | Duplex status or HTTPS query. |
| `storage.manifest.open`, `storage.manifest.next`, `storage.read`, `storage.read.part` | Ready duplex or HTTPS query with bounded replies. |
| `vault.use`, `vault.change` | Ready duplex only. These carry control metadata. |
| `vault.status` | Duplex status or HTTPS query. |
| `vault.verify` | Ready duplex or HTTPS query. |
| Protected vault payload delivery | Separately approved custodian-to-custodian binding only. |

This chapter defines no SSE write, stage, or status binding. An HTTP
operation requires the current grant and an independently authenticated
channel for the selected route. After an HTTP timeout or lost response,
retire that channel and reauthenticate before using the original lookup
key. No authorization transfers automatically between bindings.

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
returns `invalid`. After a lost stage reply, query `storage.stage.status` with the original
operation and transfer. A `receiving` reply permits continuing at its
authoritative `nextOffset` under the same binding and grant. If it equals
`totalBytes`, only commit remains. A `staged` reply confirms the completed
staging decision. An unavailable, denied, or indeterminate lookup blocks
further writes. A missing stage record after an uncertain open can be retried
only when authoritative reconciliation establishes that the original open
did not take effect and its authorization remains valid. Status does not
create a stage or invoke the applying operation. Staging never saves an
object. Only the copy or change operation can apply bytes from its own
staged stream.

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
the exact version. To resume on another authorized channel, the read
operation and transfer ID must still resolve to that exact bound byte
stream and authorized projection. Recheck authority before each part.
If policy changed the projection, stop serving parts from the old stream
and discard its incomplete assembly. Equal lengths or offsets do not
authorize continuation. An expired read handle is a separate read attempt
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
operation claims its apply key with the exact validated request before a
save can begin. It records the immutable bytes and their receipt together.
A subsequent matching application request can only recover that decision.
A stage record without an apply record cannot supply a `storage.status`
outcome. The same apply key also fences a change or confirmed resolution
from being executed again. An existing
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
| `return` | `transferId`, `revisionVersion` (JSON integer `1`), `importReceipt: Receipt`, `editProofRef` (nonempty opaque string) |
| `delete` | `confirmationId` |

### Return an approved edit

The original pair must still allow writes back to the origin. Before
submission, an authorized editing integration records the user's
approval of an exact edit against the imported object. The sender passes
`editProofRef` and the original `importReceipt`. The reference identifies
an immutable approval record. It grants no access and must never be
dereferenced as a URL or treated as a sender assertion of approval.

The deployment must supply a trusted approval resolver reachable by the
original receiver. For example, a Host editing interface may commit
a user-approved edit to an authority-controlled approval store that the
origin can query through an independently authenticated integration. The
resolver must prove the identity and authority of the approving user or
authorized approval service and bind the approval to the authenticated
sender, pair, approved write scope and destination, return operation ID,
exact original import receipt and predecessor version, proposed new
version, and the exact approved delta. Bind the document schema and
comparison profile as well, so both endpoints interpret the same fields
and values. The receiver verifies that the import receipt matches the
receipt it recorded for the original copy and that the change names the
original store, module, and object. The receiver must also verify that
the only base is the imported predecessor and that this remains its
current head.

An exact delta specifies the fields to set or remove and each set's
complete approved value. Field locations must be unambiguous in the
trusted profile. For example, an object-key path can address one field
and a set of an array field can supply the complete replacement array.
Absent fields and explicit null values must stay distinct under the
profile. Reject ambiguous edits, duplicate fields or conflicting paths.
The origin loads the immutable predecessor, interprets the approved
delta through the trusted profile, and computes the expected complete
replacement. Decode and validate the staged return using the same schema
and comparison profile. Accept only if its complete contents match the
computed replacement, every untouched field is preserved, and the result
actually differs from the predecessor. A valid staged digest proves only
that the staged bytes arrived intact. It supplies no edit approval. An
integration lacking a trusted resolver or an interoperable comparison
profile must not advertise `storageRevision: 1`.

A resolver outage returns `busy` and leaves the write unapplied. An absent,
revoked, or mismatched approval returns `denied` without proof details.
Wrong contents under a valid approval return `invalid`. A superseded
base follows the applicable conflict rule. Recheck both grants and the
trusted approval at application. A successful return appends a new
version and records evidence of retention in the same transaction.
Its `saved` outcome includes `retainsBase`, the origin's exact-version read
receipt for the retained predecessor. A currently authorized reader can
use each receipt independently. A read-only pair cannot return a revision.
A sibling object from the same store has its own version history.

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
| `vault.status` | Original requester or sender → custodian | `operation: Operation`, `kind` (`use` or `change`) |
| `vault.use.outcome` | Custodian → requester, reply to use or status | `operation: Operation`, `state` (`pending`, `completed`, `uncertain`, or `rejected`), `code?` |

Set `kind` to `use` to look up the original action. Under its current
status scope, the custodian reads only the `use` namespace and returns
`vault.use.outcome` or a correlated error. Reserve the exact action body
under that key before any invocation. Repeated status and matching
duplicates cannot invoke the action again. A caller with only a use grant
cannot look up a change.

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

Set `kind` to `change` in `vault.status` to query only the original
custodian-to-custodian change. The reply is `vault.change.outcome` or a
correlated error. Checking a staged protected delivery and checking an
applied change are separate facts. Without an apply record, a staged
delivery supplies no change outcome. Under the current change grant,
reserve the exact change body before applying it. Neither status nor
duplicate delivery performs another save or deletion. An authorized
lookup with no visible record for the supplied kind returns `unknown`.
There is no fallback lookup in the other vault namespace.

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

The sender opens a chunked stage with this `storage.stage.open` body. The
synthetic payload is the two ASCII bytes `ab`. The parts encode one byte
each, so their padded Base64 fields total eight ASCII characters.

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
    "totalBytes": "2",
    "encodedLength": "8",
    "mediaType": "application/octet-stream",
    "sha256": "fb8e20fc2e4c3f248c60c39bd652f3c1347298bb977b8b4d5903b85055620603"
  }
}
```

Use the HTTPS transfer binding for the stage below and the query binding
for status after reauthentication. The corresponding authorized duplex
operations follow the same keys and yield the same durable facts.

| Step | Operation | Body and observation |
| --- | --- | --- |
| 1 | `storage.stage.receipt` | `{"operation":{"pairId":"pair-a","operationId":"op-1"},"transferId":"transfer-a","nextOffset":"0","state":"receiving"}` |
| 2 | `storage.stage.part` | `{"operation":{"pairId":"pair-a","operationId":"op-1"},"transferId":"transfer-a","offset":"0","bytes":"YQ=="}`. Offset zero is persisted and the reply is dropped. |
| 3 | `storage.stage.status` | On a fresh authenticated query channel send `{"operation":{"pairId":"pair-a","operationId":"op-1"},"transferId":"transfer-a"}`. |
| 4 | `storage.stage.receipt` | `{"operation":{"pairId":"pair-a","operationId":"op-1"},"transferId":"transfer-a","nextOffset":"1","state":"receiving"}`. |
| 5 | `storage.stage.part` | On a fresh authorized transfer channel send `{"operation":{"pairId":"pair-a","operationId":"op-1"},"transferId":"transfer-a","offset":"1","bytes":"Yg=="}`. The receipt has `nextOffset:"2"` and `state:"receiving"`. |
| 6 | `storage.stage.commit` | Send `{"operation":{"pairId":"pair-a","operationId":"op-1"},"transferId":"transfer-a"}`. The receipt has `nextOffset:"2"` and `state:"staged"`. |
| 7 | `storage.status` | Send `{"operation":{"pairId":"pair-a","operationId":"op-1"}}`. Observe `unknown` because no apply record exists. |

A replay of step 2 with the same bytes during staging returns the
current offset without appending. Substituting `Yg==` at offset zero
returns `conflict`. An inline stage for the same decoded bytes uses one
field, `YWI=`, and an encoded length of `"4"`. It requires a new operation
and transfer identity if compared alongside the chunked fixture.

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

Submit the `storage.copy` body above once and drop its saved response.
After reauthentication query `storage.status` with the step 7 body twice.
Both calls must return the same saved receipt shown above. Count exactly
one saved version and one application commit. No status query or stage
retry can add another save.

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

A `vault.status` request for the proxy attempt uses the following body.

```json
{"operation":{"pairId":"pair-a","operationId":"op-2"},"kind":"use"}
```

The corresponding change lookup uses the following body and requires a
change status grant.

```json
{"operation":{"pairId":"pair-a","operationId":"op-3"},"kind":"change"}
```

If the custodian independently accepted both types under the same opaque
ID, varying `kind` selects the corresponding receipt and never executes
either operation. An authorized lookup for an occupied ID with no record
in the requested namespace returns `unknown`.

This `vault.change.outcome` body is invalid. `saved` requires a receipt
and the additional field is forbidden. The placeholder carries no value.

```json
{
  "operation": {"pairId": "pair-a", "operationId": "op-3"},
  "state": "saved",
  "value": null
}
```

### HTTPS-only approved return

Consider an object `doc-r` from `library-a` in `pair-a` copied to
`library-b`. The original version is `{"writerId":"writer-a","revision":"1"}`.
The agreed fixture schema has required string fields `owner` and `title`.
Its comparison profile compares exact field names and string values and
rejects unknown, missing or duplicate members. The bytes below are UTF-8
without a newline. Advertise the three ordinary storage version entries
and negotiate every request below in its applicable direction. Establish
fresh authenticated HTTPS channels using the core bootstrap. All steps
run without a duplex connection.

| Version | Exact bytes as UTF-8 text | Base64 | SHA-256 |
| --- | --- | --- | --- |
| Predecessor, A → B | `{"owner":"B","title":"A"}` | `eyJvd25lciI6IkIiLCJ0aXRsZSI6IkEifQ==` | `3ad6bcf5511740a280de74faba6f00e63d8e80be5952703cf17b01b31ab20ac8` |
| Approved return, B → A | `{"owner":"B","title":"C"}` | `eyJvd25lciI6IkIiLCJ0aXRsZSI6IkMifQ==` | `f0a6c09fe80e35004ec1b25d2467a28a612a78586a3cebdc0bc14d1bb93146d8` |
| Negative fixture, B → A | `{"owner":"X","title":"C"}` | `eyJvd25lciI6IlgiLCJ0aXRsZSI6IkMifQ==` | `1ce15b8e92ce66adbb51c78833d792de573b68a52ffbcd9ce72067dab576fa49` |

1. Optionally discover the predecessor with `storage.manifest.open` and
   `storage.manifest.next` on HTTPS query. Stage the predecessor with
   `storage.stage.inline` on HTTPS transfer, using `mediaType:
   "application/json"`, `totalBytes: "25"`, `encodedLength: "36"` and
   the matching digest, original object identity, source A and destination
   B. Use `copy-r` and `stream-r1` for the operation and transfer IDs.
2. Apply `storage.copy` on HTTPS transfer, using `copy-r` and
   `stream-r1`. Save its `receipt` as the import receipt. If the outcome
   is lost, retrieve it using `storage.status` on HTTPS query. Reading or
   importing this object does not initiate a return.
3. The editing integration records approval to set `title` to `"C"` and
   leaves `owner` untouched. It supplies a resolvable `proof-r` for
   `return-r` and the new version `{"writerId":"writer-b","revision":"1"}`.
   On HTTPS transfer, stage the approved bytes with a new stream
   `stream-r2`, source B, destination A, and `return-r`. Use the same
   lengths and the approved row's digest. Submit this return body on
   HTTPS transfer.

```json
{
  "operation": {"pairId": "pair-a", "operationId": "return-r"},
  "object": {
    "target": {"pairId": "pair-a", "storeId": "library-a", "moduleId": "notes", "objectId": "doc-r"},
    "version": {"writerId": "writer-b", "revision": "1"}
  },
  "destinationId": "library-a",
  "syncVersion": 1,
  "base": [{"writerId": "writer-a", "revision": "1"}],
  "kind": "return",
  "transferId": "stream-r2",
  "revisionVersion": 1,
  "importReceipt": {
    "operation": {"pairId": "pair-a", "operationId": "copy-r"},
    "object": {
      "target": {"pairId": "pair-a", "storeId": "library-a", "moduleId": "notes", "objectId": "doc-r"},
      "version": {"writerId": "writer-a", "revision": "1"}
    },
    "destinationId": "library-b"
  },
  "editProofRef": "proof-r"
}
```

4. Observe one saved revision with both the new `receipt` and
   `retainsBase`. Using separate authorized `storage.read` operations
   on HTTPS query, ask the origin for each exact receipt. For chunked
   reads choose `partBytes: "16"` and request two `storage.read.part`
   responses on HTTPS query at offsets `"0"` and `"16"` for each stream.
   Verify the returned bytes against their respective predecessor and
   approved return entries. Each read is read-only and independent.
5. Reset the fixture to immediately before step 3. Keep approval limited
   to the title change. Stage the negative fixture with its own matching
   digest and submit the same scoped return in this independent run.
   Staging can succeed because the bytes are intact, but the origin must
   reject application with `invalid` because `owner` differs from the
   approved complete replacement. Check that no revision or retention
   receipt is emitted and the predecessor still reads back unchanged.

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
