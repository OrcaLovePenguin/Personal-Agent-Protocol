# Input model

The five finite systems in `input.py` model the observable boundaries in the [input chapter](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/input.md). The Host (or sending Agent), receiving Agent, publisher, reader and installed adapter interact through the events named in each model. A required witness gives one path. A progress check tests whether every reachable triggering state has some path to its goal. Neither check requires an endpoint to take that path under continued failure or an unfair schedule.

## Staging and submission

| Source section | Model and properties | Bounds |
|---|---|---|
| Transfer long text and attachments | `input-transfer` checks `transfer-request-binding`, `transfer-current-authority`, `transfer-contiguous`, `transfer-repeat`, `transfer-authoritative-offset`, `transfer-commit-integrity`, `transfer-terminal` and `transfer-complete-input`. | Initially unprepared with three unopened transfers, a live link, and an active grant. The decoded payloads are the two UTF-8 bytes of é and one byte per independent attachment. The model retains exact bytes and accepted chunk boundaries. The fixture's expected byte string is the integrity oracle. |
| Prepare and submit one input | `input-admission` checks `input-prepared-binding`, `input-immutable-admission`, `input-single-admission`, `input-admission-current-authority`, `input-explicit-work-authority`, `input-visible-context`, `input-followup-route`, `input-pinned-kind` `input-early-stop` and `input-untrusted-stop-kind`. | One request and five candidate manifests. Revisions 0 and 1 carry distinct content with the same reply intent. The successful later-revision witness requires that revision 0 reserve first and revision 1 win admission. A separate trace refuses changing intent, and a namespace stop refuses staging a late manifest. Initially no revision is prepared, no admission exists, and work permission is absent. |

Staging interleaves text and attachment chunks with missing or wrong offsets, exact retries, conflicting bytes or boundaries, disconnect and status recovery, cancellation, commit, revoke and submission. The receiver can admit only once all three transfers commit. A supported continuation exists from every authorized staging state whose bytes still match a prefix of the fixture and whose transfers have not been cancelled or rejected. For inline inputs, a competing revision may be prepared before admission. After admission the original request remains bound, and a currently authorized lookup can recover it without starting work again. The explicit work and follow-up witnesses use distinct intent and routing. The separate work models check effect dispatch and uncertain work acceptance.

## Reply and read projections

| Source section | Model and properties | Bounds |
|---|---|---|
| Stream, finish, and stop a reply | `input-reply` checks `reply-query-read-only`, `reply-contiguous-display`, `reply-final-authoritative`, `reply-terminal`, `reply-stop-durable-final` and `reply-independent-work`. | One initially absent text reply, two distinct deltas, one stop ID, three final outcomes and a separately running work order. |
| Subscribe to changes, share knowledge, and correct facts | `input-change` checks `change-once`, `change-contiguous`, `change-current-authority`, `change-projection-binding`, `change-snapshot-validated` and `change-snapshot-no-effects`. | Empty source at start. Up to two event identities, a one-event catch-up page, repeated delivery on two bindings and one snapshot covering the first event. Revoke is terminal for the grant in this model. |
| Read approved projections and map existing connectors locally | `input-knowledge` checks `knowledge-read-disposition`, `knowledge-required-provenance`, `knowledge-effect-isolation`, `knowledge-static-connector` and `knowledge-versioned-correction`. | One current version of a fact, a stale baseline, hidden and absent targets, one installed adapter, temporary provider outages, revocation and one independently authorized effect. |

The reply checks exercise recovery from partial output, immediate stop, a retry after a final wins, and a work cancel alongside generation. Any terminal reply can deliver its authoritative final. The subscription checks allow the same event through live delivery and catch-up, a future cursor, an event from a foreign source, and delivery after revocation. A gap with a current grant can reach an installed, validated snapshot and then a fresh applied event. The snapshot advances the cursor without replaying effects. The knowledge checks distinguish successful empty reads from temporary failure, denial, hidden or absent references and missing capability. Stale corrections, repeated successful corrections, quotes and post-revocation requests cannot create a new fact revision. Read-only reference resolution cannot author an external effect or change the installed operation registry.

## Counterexample guide

For `skip_attachment`, the shortest failing path prepares the manifest, opens and commits text and the first attachment, then sends while the second attachment is still unopened. Inspect the pre-send `parts` and post-send `admitted` fields for `transfer-complete-input`. For `snapshot_without_read`, inspect the transition from an offered snapshot to installation to diagnose `change-snapshot-validated`. Each model registers its mutations and their expected property identifiers. Progress mutations such as `lose_lookup` and `no_snapshot` remove the remaining supported exit from a reachable trigger.

## Reconciliation and implementation checks

An early stop can retain an exact work manifest or outlive it. A late
`chat.send` with the retained trusted manifest can recover the original stop.
Without that proof it returns unknown, with no admission or new staging.
An authorized status lookup can still recover the stop. A preparation refused
by the tombstone creates no proof for a later submission. This fixture
compares manifest identities symbolically. Adapter tests still need to
verify all key, epoch, scope and response metadata on the wire.

The [quiet subscription model](ENGINE.md#reconciliation-and-simultaneous-full-windows)
checks that an empty delta history still resolves the cursor before readiness.
It treats the correlated `change.resumed` response or refusal as an abstract
event. Exact identity fields, a separate empty `change.page` query, and
late deltas held until both peers are ready still require wire-level replay.

These are bounded, separately explored models. Adapter trust, peer authentication, channel replay, durable writes and atomic compare-and-set are modeled at their observable decision points. The checker does not parse the wire, implement Base64, calculate a digest, validate UTF-8 or provenance schemas, exercise a real connector, or prove a composed system. The transfer fixture treats byte equality as successful integrity verification and uses one-byte chunks apart from the conflicting boundary case. Missing references, credentials, model availability, timeouts and policy updates use abstract state rather than live data. The tests do not cover arbitrary request counts, multireader contention, pagination sizes, storage limits or negotiated transport timing. Replay on real endpoints should inject a late reply after stop, attempt admission after transfer or read permission revocation, resume the three-part transfer from its reported byte offset, and compare duplicate catch-up delivery with recovery from a retained-history gap.
