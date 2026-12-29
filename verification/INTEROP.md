# Reviewer counterexamples for paging and presentation

These systems exercise findings 4–7 from the [independent integration
review](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/pull/14#issuecomment-8171277029).
The [pinned draft](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/tree/d4b6e1b926b58b1156b1fb2896636448ad35d734/skills/pap-integration/references)
specifies the paging, receipt and semantic target behavior checked here.

| System | Safety properties | Reproduction and recovery |
| --- | --- | --- |
| `interop-oversized-result` | `PAGING_READ_ONLY` preserves the original execution count. `PAGING_NO_TRUNCATION` requires exact bytes on completion. `PAGING_IMMUTABLE` checks each page against the original version. `PAGING_AUTHORITY` prevents disclosure from an old projection or revoked grant. `PAGING_CONTIGUOUS` checks the accepted offset. | Return the size notice without content. Lose an outstanding page and retry its offset after reauthentication. Update the live source without changing the saved result. For a projection change or revocation, clear the partial stream. Check a gap, the exact end, a past-end offset and a binding that cannot fit a page. |
| `interop-semantic-target` | `TARGET_SEMANTICS` checks that the request for record 2 points to that record. `TARGET_SCOPE` binds the attempt to the current grant, Host, offer-local alias and revision. `TARGET_PARENT` checks the offered parent. `TARGET_MISSING_DATA` prevents stale or invented values after removal. | Point to the second of two same-type siblings under a fresh offer. Reject an alias from a previous offer, a different Host, a previous revision, a wrong parent or a revoked grant. Reject a raw scene pointer. Refresh both views after removing the bound field. |
| `interop-stored-native-observation` | `DISPLAY_EVIDENCE` requires observation for presentation success and proof for a final negative. `DISPLAY_STORAGE_INDEPENDENT` preserves verified storage facts across observation failure. `DISPLAY_ACCESS` keeps the original receipt scoped to an authorized reader. `DISPLAY_ONCE` keeps status and duplicates observational. | Store the artifact, reach native commit and lose the callback. Recover the stored artifact through the authorized local path while the original proposal status stays `unknown`. Query or repeat the proposal without a second native commit. Recover authoritative evidence to refine the original receipt. Separately verify a native commit prevented by handover and deny the successor the original receipt. |

## What the draft specifies and what this model assumes

- **Oversized outcomes.** The revised [Input](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/d4b6e1b926b58b1156b1fb2896636448ad35d734/skills/pap-integration/references/input.md)
  and [Work](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/d4b6e1b926b58b1156b1fb2896636448ad35d734/skills/pap-integration/references/work.md)
  define a bounded notice and authorized paged reads of stable bytes. The
  model starts from one terminal result already produced. Three octets,
  including a split multibyte character, represent final text or the
  frozen serialized report. Two raw capacities and a binding that cannot
  fit a minimum page stand in for the envelope-size calculation. The model
  checks offset and content decisions. JSON parsing, Base64, terminal
  sequence metadata, negotiated frame sizes and the binding-close variant
  require adapter tests.
- **Semantic targets.** The [Presentation chapter](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/d4b6e1b926b58b1156b1fb2896636448ad35d734/skills/pap-integration/references/presentation.md#resolve-semantic-targets)
  requires the Host to advertise offer-local aliases with closed semantic
  references for views, nodes and rows. The Agent selects the exact reference
  and submits its alias. The Host pins and rechecks the authorized instance,
  revision and parent at acceptance and each native commit. The model
  abstracts that map to two records in two views, two offers, a Host switch,
  one field removal and a revocation. `unavailable` denotes the absence of a
  current valid value. Full descriptor grammar, arbitrary parent graphs,
  native instance resolution, and cross-adapter wire replay require separate
  checks.
- **Native observation.** The revised Presentation lookup table defines
  `busy`, `unknown`, and a final receipt backed by observed delivery.
  The model starts with one accepted identity and permits a durable store
  before native commit. It abstracts the authorized local saved-artifact
  read separately from receipt lookup. Recovering storage does not imply a
  new wire response exposing `stored: true` while presentation is unknown.
  The model can distinguish a lost callback from authoritative prevention
  and recovering evidence from starting a second native attempt. Native
  event provenance, durable logs across process loss, actual display output
  and billing are outside the bounds.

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
