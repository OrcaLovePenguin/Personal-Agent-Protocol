# Reviewer counterexamples for paging and presentation

These systems exercise findings 4–7 from the [independent integration
review](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/pull/14#issuecomment-8171277029).
The [pinned draft](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/tree/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references)
specifies the paging, receipt and semantic target behavior checked here.

| System | Safety properties | Reproduction and recovery |
| --- | --- | --- |
| `interop-oversized-result` | `PAGING_READ_ONLY` preserves the original execution count. `PAGING_NO_TRUNCATION` requires exact bytes on completion. `PAGING_IMMUTABLE` checks each page against the original version. `PAGING_AUTHORITY` prevents disclosure from an old projection or revoked grant. `PAGING_CONTIGUOUS` checks the accepted offset. `PAGING_EPOCH` catches migration of a partial prefix and a nonzero first offset. | Return the size notice without content. Retry a lost page at the same offset on the active channel. After reconnect, discard incomplete bytes and restart at offset zero. Update the live source without changing the saved result. For a projection change or revocation, clear the partial stream. Check a gap, the exact end, a past-end offset and a binding that cannot fit a page. |
| `interop-semantic-target` | `TARGET_SEMANTICS` checks that the request for record 2 points to that record. `TARGET_SCOPE` binds the attempt to the current grant, Host, offer-local alias and revision. `TARGET_PARENT` checks the offered parent. `TARGET_INSTANCE` binds one concrete view instance even when the semantic reference is shared. `TARGET_MISSING_DATA` prevents stale or invented values after removal. | Point to the second of two same-type siblings under a fresh offer. Reject an alias from a previous offer, a different Host, a previous revision, a wrong parent or a revoked grant. Reject a raw scene pointer. Change focus between two instances, reject the old alias, and point to the newly selected instance only under a fresh offer. Refresh both views after removing the bound field. |
| `interop-stored-native-observation` | `DISPLAY_EVIDENCE` requires observation for presentation success and proof for a final negative. `DISPLAY_STORAGE_INDEPENDENT` preserves verified storage facts across observation failure. `DISPLAY_ACCESS` keeps the original receipt scoped to an authorized reader. `DISPLAY_ONCE` keeps status and duplicates observational. `DISPLAY_PARTIAL_WIRE` requires the correlated partial response when storage is proven. `DISPLAY_RESTORE_AUTHORITY` checks the separate local display grant at its native boundary. | Store the artifact, reach native commit and lose the callback. Recover the stored artifact through the authorized local path and return correlated `artifact.status` with `stored: true` and `presentation: "unknown"`. If storage cannot be verified, return correlated `error` with `code: "unknown"`. Query or repeat the proposal without a second native commit. Recover authoritative evidence to refine the original receipt. Separately verify a native commit prevented by handover and deny the successor the original receipt. |

## What the draft specifies and what this model assumes

- **Oversized outcomes.** The revised [Input](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/input.md)
  and [Work](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/work.md)
  define a bounded notice and authorized paged reads of stable bytes. The
  model starts from one terminal result already produced. Three octets,
  including a split multibyte character, represent final text or the
  frozen serialized report. Two raw capacities and a binding that cannot
  fit a minimum page stand in for the envelope-size calculation. The model
  checks offset and content decisions. Two projections have the same byte
  length but different content. A change in projection retires the active
  stream. A fresh epoch needs offset zero, including when the reference
  and total length are unchanged. JSON parsing, Base64, terminal
  sequence metadata, negotiated frame sizes and the binding-close variant
  require adapter tests.
- **Semantic targets.** The [Presentation chapter](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/presentation.md#resolve-semantic-targets)
  requires the Host to advertise offer-local aliases with closed semantic
  references for views, nodes and rows. The Agent selects the exact reference
  and submits its alias. The Host pins and rechecks the authorized instance,
  revision and parent at acceptance and each native commit. The model
  abstracts that map to two records in two views, two offers, a Host switch,
  one field removal and a revocation. Two native instances share the same
  semantic references. A focus change invalidates the first offer before
  native commit. A fresh offer selects the second instance. `unavailable`
  denotes the absence of a current valid value. Full descriptor grammar,
  arbitrary parent graphs, native handle resolution and actual focus event
  delivery require adapter checks.
- **Native observation.** The revised Presentation lookup table defines
  `busy`, partial `artifact.status`, `unknown` errors, and final receipt evidence.
  The model starts with one accepted identity and permits a durable store
  before native commit. It abstracts the authorized local saved-artifact
  read separately from receipt lookup. A wire witness binds its response
  shape and `replyTo` to the query or retry and binds partial evidence to
  the original offer and proposal. The local object can exist while its
  authoritative storage evidence is unavailable. A user-requested local
  restore checks both current storage-read and separately revocable native
  presentation authority before commit. The restored view leaves the original
  proposal evidence unchanged. Replaying the proposal requires its current
  proposer authority in addition to original receipt access. Status still
  works after handback when receipt access remains valid. The model excludes frame
  encoding, a concrete storage journal, actual callbacks and rendering,
  and billing.

## Progress and counterexamples

The explorer checks conditional path existence for each reachable trigger
state. A lost page can complete under current authority, a second-record
action can land under a valid offer, and a lost native observation can be
reconciled without redisplay. Scheduling, credential renewal, delivery of
native evidence and eventual completion on every path are outside the
claims.

For a short replay, remove the presentation evidence guard with
`infer-negative-from-missing-callback`. A store followed by a status
lookup can incorrectly label a still-unobserved attempt as definitely
unpresented, violating `DISPLAY_EVIDENCE`. The nominal witness
`native-commit-lost-callback-remains-unknown` distinguishes the reviewer's
harder case where a real native commit occurred. The
`redisplay-on-identical-retry` mutant reaches a second native commit and
violates `DISPLAY_ONCE`. Each mutation names the exact property the
checker must falsify.

## Partial receipt replay

For `interop-stored-native-observation`, replay
`store-complete-artifact → native-commit-without-observation → observation-bound-ends → read-stored-artifact-through-authorized-local-path → query-original-presentation-status`.
The local read succeeds and the wire projection is
`type=artifact.status, reply_to=query, offer_id=offer-a, proposal_id=proposal-a, stored=true, presentation=unknown`.
Insert `lose-storage-verification` before the query to get
`type=error, reply_to=query, code=unknown`. The
`drop-stored-bit-in-wire-status` mutation preserves local storage and the
successful local read while omitting the wire storage fact. It violates
`DISPLAY_PARTIAL_WIRE`.

Replay `issue-current-host-offer → queue-point-for-second-record → focus-second-instance-of-same-view → reject-target-focus → issue-current-host-offer → queue-point-for-second-record → commit-offered-point`
for `interop-semantic-target`. The first offer cannot commit on the
second instance. The second offer points to the same semantic record on
the newly selected native instance.
