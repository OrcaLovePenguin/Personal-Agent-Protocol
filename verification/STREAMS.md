# Read-only monitoring and live voice

These models use the [monitoring](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/5687223bf809a38c8f9098e9485cb9021c0d0c54/skills/pap-integration/references/monitoring.md) and [voice](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/5687223bf809a38c8f9098e9485cb9021c0d0c54/skills/pap-integration/references/voice.md) reference chapters. They explore protocol-level events
with synthetic identities. Each property identifier below appears in the
checker, and the model's mutation table names a guard removal that must
falsify it.

## Monitoring

The source initially has empty topology at revision 0. The reader has a
current grant and no projection. The source can publish three revisions:
a structural edge, a confirmed receipt, and a confirmed rollback with
atomic removal and reparenting. The reader can discover, subscribe, deliver
or lose a queued change, encounter an invalid payload, reconnect, change
source or run, revoke authorization, and detach. A control action has an
independent exit even when the delivery slot is full. Two identifiers per
source, run, connection and subscription represent identity changes. Later
fresh subscriptions share the second representative ID, and wrong-ID inputs
represent replaced identifiers. All projections share the same short
publication schedule.

| Reference section | Bounded claims and property IDs |
| --- | --- |
| Read authority and stream identity | Discovery supplies no read authority (`monitor.snapshot-authority`). Wrong source, run, subscription and epoch leave the projection unchanged (`monitor.projection-identity`). Revoke, unsubscribe and source/run switches invalidate the cursor (`monitor.detach`). |
| Messages | An edge-only update emits no exchange. Receipt and rollback have distinct evidence (`monitor.confirmed-events`). A dangling removal, parent cycle, duplicate node ID or invalid event ordinal leaves the complete last projection intact (`monitor.atomic-graph`). |
| Establish and recover state | A racing publication must be accounted for by the baseline and its queue (`monitor.snapshot-baseline`). A delta requires the matching cursor and an invalid continuation produces a gap (`monitor.cursor-continuity`). Duplicates have no effect and conflicting revisions require recovery (`monitor.duplicate`, `monitor.conflict`). |
| Establish and recover state, compatibility checks | The one-slot delivery queue can overflow while work advances. Priority control can proceed while a delta waits (`monitor.work-isolation`, `monitor.control-isolation`). Progress checks require paths to reacquire a current view, finish work and service priority control. |

The model treats negotiated capability/authentication as supplied to the
read authority layer. Standalone snapshots and adapter equivalence, multiple
simultaneous subscribers, transport framing, SSE versus duplex bindings,
retained-log implementation, exact `monitor.resumed` and pre-ready snapshot
correlation, lost mappings with a reused run label, field redaction, and matching event-ID history
beyond this short trace require separate checks. Capacity one exposes the
overflow behavior without modeling network timing. The progress properties
require a possible continuation from every trigger state. An environment
can still indefinitely delay the subscriber or repeat ineffective messages.

## Voice

The Host starts online with one authenticated peer and no call. It can dial
twice in the bounded trace. User dial represents verified per-call consent
for the intended destination. Input and output each have separate Host and
Agent readiness bits, and the authenticated media transport has a separate
verification step. The Agent can announce A/1, its replacement A/2 and the
next turn B/1. The Host can queue one sample, render it, report the actual
amount, or interrupt with a pending acknowledgment. End, expiry, revocation,
suspension, disconnection and handoff clear local media state independently
of a remote response. Reconnect and handoff can be followed by a separate user
dial.

| Reference section | Bounded claims and property IDs |
| --- | --- |
| Authorize and connect | Preference gives no authority to initiate (`voice.fresh-consent`). A changed destination cannot accept the call (`voice.target`). Direction-specific two-party readiness and a verified transport gate capture and playback (`voice.input-readiness`, `voice.output-readiness`). |
| Control messages | Queue and render need an exact bound source. Unknown or old media cannot affect the active call or answer (`voice.source-binding`, `voice.current-answer`). A report cannot credit unrendered samples (`voice.rendered-credit`). |
| Interrupt and end | Local fencing discards queued audio immediately. Delivery or repetition of an old interrupt can acknowledge its original target without disturbing the replacement (`voice.local-interrupt`, `voice.interrupt-scope`). Locally observed close causes close and release of gates (`voice.terminal-close`). Handoff and reconnect do not initiate a call (`voice.no-redial`). Progress checks require paths to local close and acknowledgment when the current call remains reachable. |

The answer index abstracts turn and revision while preserving distinct
replacement and new-turn identities. The interruption before output binding
represents interrupt during preparation. The binding represents verified
output provenance for the current call and answer. The model exercises
unknown and superseded inputs. The draft’s full authenticated tuple, transport-track
reuse, ambiguous provenance, and negotiation when a media profile cannot
separate sources require separate adapter tests. The model abstracts remote interrupt
receipt and acknowledgment into one delivery action. It does not verify
multiple concurrent interrupt IDs, authentication or consent implementation,
ICE and SDP conflict handling, actual audio playback, recording, migration
of media between transports, text/voice privacy and identity routing, or
control-failure detection latency. Actual rendering, loss and restoration,
cross-turn transport isolation, and latency distributions under concurrent
traffic require the real two-end trace in the voice draft. Neither recovery
property guarantees eventual delivery from an uncooperative peer.
