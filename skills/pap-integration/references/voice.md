# Live voice calls

This unratified draft defines optional live voice between a Host and a selected Agent. Each call requires a fresh user action. The Host can send text while a call is active and can immediately mute an interrupted answer. Text chat remains usable for Agents without a voice capability.

Use the [common control rules](core.md) to authenticate the peer and negotiate `call.audio` before signaling. This capability groups the listed call control messages for one directionally authorized Host-to-Agent call. The Host can initiate an invite only as caller, and either participant can send the in-call control messages assigned to its role. Send real-time audio on a separate protected media transport bound to the authenticated control peer, pairing, call and media epoch. The proposed transport uses WebRTC and carries negotiation descriptions on the protected control channel. It requires a receiver that can identify and suppress old output sources. Live media and sensitive negotiation material stay out of ordinary chat JSON, logs, durable queues, and [reconnect replay](core.md).

## Authorize and connect

1. The Host identifies the exact Agent and media destinations, including any relay or processor, and tells the user the purpose, that original microphone audio can leave the device, and what retention applies. The user must actively initiate each call. A local preference may suppress a repeated disclosure only for the same user, pairing, recipient, purpose, destinations and policy version. Any change or revocation invalidates that preference's applicability and requires new authorization.
2. The Host binds `consentRef` to this specific call, media epoch, purpose, recipient, approved destinations, policy revision and expiry. The Agent verifies that binding through the authenticated relationship before accepting. Transport negotiation that would introduce a new processor, relay or destination requires fresh authorization. Neither party records, forwards, or changes processor without separate authorization.
3. Both sides establish the media transport and verify that it terminates at the intended peer. Each announces readiness in both permitted directions, as defined below. Start media for a direction only after both endpoints declared readiness for that direction, transport readiness is established, and consent is still valid. Unknown or mismatched peer, call, or epoch never opens the media gate. Unsupported peers return `unsupported`. A failed consent check returns `denied`. The Host keeps capture blocked in either case.

## Control messages

Every body has `callId` (a nonempty opaque identifier unique to one user-initiated call) and `mediaEpoch` (a decimal string, with `"1"` on initial invite). This draft closes a call on loss of its authenticated control relationship. A fresh dial allocates a new call ID and starts at epoch `"1"`. A different epoch never resumes the old call. Direction labels identify the stream from the Host's perspective. Fields are required. Identifiers are nonempty opaque strings and counters are decimal strings.

| Message | Direction | Additional body fields |
|---|---|---|
| `call.invite` | Host → Agent | `target` (authenticated Agent identifier), `purpose` (literal `liveDialogue`), `consentRef`, `offer` (SDP string) |
| `call.accept` | Agent → Host | `answer` (SDP string) |
| `call.ice` | Either way | `candidate` (ICE candidate string), `mid` (string, media section identifier) |
| `call.ready` | Either way | `direction` (`input` for Host microphone to Agent, `output` for Agent audio to Host) |
| `call.turn` | Agent → Host | `turnId`, `revision`, `state` (`listening`, `preparing`, `speaking`, `yielding`, or `ended`) |
| `call.output` | Agent → Host | `turnId`, `revision`, `sourceId` (identifier for one verifiable output media source) |
| `call.played` | Host → Agent | `turnId`, `revision`, `sourceId`, `playedMs` (nonnegative JSON integer, cumulative milliseconds actually rendered for this source) |
| `call.interrupt` | Host → Agent | `turnId`, `revision`, `interruptId` |
| `call.interrupted` | Agent → Host | `turnId`, `revision`, `interruptId` |
| `call.end` | Either way | `reason` (`user`, `revoked`, `disconnected`, `expired`, or `unavailable`) |
| `call.ended` | Reply to end | `reason` (same value as received) |

Accept an ICE candidate only for a matching authenticated call, epoch and negotiated media section. Keep candidate and SDP handling transient. Identical signaling retries can repeat the response for the same active call during its current control session. Conflicting duplicate negotiation data returns `conflict` and closes the affected call. The Host must never use `call.accept` by itself as evidence of media readiness.

An Agent may announce a turn as listening or preparing, then speaking, then yielding or ended. A turn begins at revision `"1"` and revisions increase when a replacement supersedes the current answer. State updates within the same revision move forward in control order. If a turn yields and later supplies fresh audio, use a new revision and source. Ended turns are terminal. The Agent announces a unique media source bound to the exact speaking revision with `call.output`. Only the current speaking revision and its authenticated media source may be audible.

### Authenticated output binding

A participant may advertise `call.audio` only when its configured media profile can satisfy the applicable input and output verification gates, including output-source provenance at render time for a Host. A binding profile must supply a trusted interface that resolves each received audio unit to the verified media peer, authenticated pairing, call ID, media epoch, output direction and output source identity. The Host compares that identity with an authenticated `call.output` for the exact active turn and revision. The interface must distinguish unknown and ambiguous provenance from a verified binding. A `sourceId` in control signaling is an expected identity. It does not by itself identify any audio unit. A receiver-local track label, packet arrival time or the order of control messages cannot fill in missing provenance.

The media profile must preserve this binding through the decoder and playback buffer. Before enqueueing and again at rendering, require the verified binding to match the current unfenced turn and revision and require the output gate to be open. Discard audio received before verification or for an unknown, mismatched, superseded or ambiguous source. On binding loss or replacement, invalidate the old binding and discard its buffered units. A reused transport stream can carry a fresh revision only when the receiver can distinguish the old and new sources for each unit on that stream. If the stack cannot do this, use a new verifiably distinct source and confirm that output from the previous source has stopped. Keep playback muted until both checks succeed. Profile-specific source identifiers and the media verification mechanism remain deployment choices.

The Host reports cumulative rendered audio with `call.played`. It reports the final actual amount when playback stops and never credits buffered samples that were discarded. The receiver ignores stale or repeated progress. Call turn and playback messages supply dialogue progress only. Use [durable work results](work.md) to report work completion.

## Interrupt and end

When the user interrupts a preparing or speaking answer, the Host mutes its current source if any, fences the revision locally, and discards any queued audio for it before sending `call.interrupt`. It keeps the invalidated source silent immediately, including during a control round trip or retry. The Agent fences the exact revision from further output before acknowledging. An interrupt for an already invalidated revision can be acknowledged idempotently when the Agent can verify the original revision. An unknown revision returns `unknown`. Reusing an interrupt identifier for a different target returns `conflict`. A delayed interrupt cannot invalidate a newer revision or another turn. A fresh answer needs a verifiable binding and current readiness before playback. The Host stays muted for the invalidated source if no acknowledgment arrives.

Ending a call immediately closes local capture and playback gates, clears unsent or unplayed audio, and releases transient media state. A reachable peer performs the same actions before acknowledging. Closing is terminal for the call and remains effective if the acknowledgment is lost. Each endpoint closes its own media on locally observed expiry, revocation, control failure, peer replacement, Host change, or loss of the peer binding. A suspended endpoint closes invalid media before processing any input on wake. A returning connection starts with capture and playback gated and requires a new user dial to start voice. The deployment must define and validate how promptly it detects control failure. Background transfers, monitoring, and generation must not block local stop or starve call control.

Interrupting an audio revision and ending the session affect voice only. The sender uses [chat stop](input.md) for a text reply and [work cancellation](work.md) for durable work. An unconfirmed stop of remote generation is visible as missing acknowledgment while local playback remains stopped.

## Text, voice, and privacy

During a call the Host can send text through the ordinary [input path](input.md), including its own request identity and input revision. The Agent tracks microphone turns separately from submitted text and does not infer a merge from their arrival time. Host drafts stay local until submitted. Interim speech recognition data can inform the current dialogue under call consent. Treat it as provisional. Any external effect, durable knowledge correction, or work admission must pass its own explicit input, provenance and authority checks. Keep raw audio out of other Agents, other channels, and retained knowledge without separately approved routing and purpose.

## Trace and acceptance

For a ready call C1, the Agent first declares A at revision 1 as speaking, then binds its source with `call.output`.

```json
{"callId":"C1","mediaEpoch":"1","turnId":"A","revision":"1","state":"speaking"}
```

```json
{"callId":"C1","mediaEpoch":"1","turnId":"A","revision":"1","sourceId":"source-a"}
```

The Host mutes A locally and sends this `call.interrupt`. The Agent stops A's output and sends `call.interrupted` with the same body.

```json
{"callId":"C1","mediaEpoch":"1","turnId":"A","revision":"1","interruptId":"interrupt-a"}
```

The Agent then declares B speaking and binds B with this body.

```json
{"callId":"C1","mediaEpoch":"1","turnId":"B","revision":"1","sourceId":"source-b"}
```

Inject late media from source A and repeat the original interruption message while B plays. The acknowledgment still refers only to A. Test the following verifier inputs with the same call and transport unless the case says otherwise.

| Receiver evidence | Expected result |
| --- | --- |
| Transport stream `track-1` is reused. A late unit verifies as `source-a` for A/1 and a current unit verifies as `source-b` for B/1. | Discard A/1. Render only the B/1 unit once the output gate allows it. |
| The reused track supplies only `track-1`; the receiver cannot establish whether a unit belongs to A/1 or B/1. | Discard the ambiguous unit and keep playback muted. Binding B in control alone cannot unmute it. |
| A unit names `source-b` but its verified media peer, pairing, output direction, call ID or epoch differs from B's binding. | Discard the unit even though the source string matches. |
| A `source-b` unit arrives before the authenticated B/1 binding. | Discard it. Later verification only permits eligible future units. |
| An adapter has a media stack but cannot supply the authenticated output binding required by its role. | Omit `call.audio` from the relevant negotiation. A forced invite cannot open either gate. Ordinary text remains available when authorized. |
| A buffered A/1 unit reaches the renderer after local interrupt and before `call.interrupted` arrives. | Discard it and exclude it from `call.played`. |
| A new, distinguishable B/1 source is verified, but the old source has not been confirmed stopped and the stack cannot disambiguate their units. | Stay muted. Playback may begin only after verifying distinct provenance and confirming that the prior source stopped on the isolation path. |

Give this attempted binding for the old call to a Host that has disconnected and reauthenticated with another peer. The receiver must discard it and both media gates remain closed until a fresh authorized dial.

```json
{"callId":"C1","mediaEpoch":"1","turnId":"B","revision":"2","sourceId":"source-late"}
```

A controlled two-end check should observe these gates and outcomes.

- Reject invite when consent is missing, reject a changed destination, and verify that a warning preference never initiates a call. A text-only Agent receives normal text while producing zero media traffic.
- Withhold input or output readiness, confirm zero media for that direction, then verify two-party readiness permits only the approved peer and direction. Change the authenticated peer and verify the old source and microphone stop.
- Send text during speech, interrupt while an answer is being prepared, and repeat an interrupt while the next answer plays. Verify separate input identities, actual rendered progress, no stale audio, and no work cancellation or completion caused by audio control.
- Revoke authorization, drop control connectivity, suspend and resume the Host, and reconnect during large upload and monitoring traffic. Capture and playback close for the old call. No audio replays or resumes on its own. Check local suppression independently of remote acknowledgments.

For real-call acceptance, measure at the Host using a single monotonic clock. Capture the end of the user's last effective speech, the first actual audible response, the first substantive response, the start of the user's barge-in, and the last rendered sample of the interrupted answer. Report turn detection separately from response generation when measurable, and include sample count, p50, p95, failures, false interruptions and cutoffs. Include silence, simultaneous text and speech, correction mid-turn, short acknowledgment, disconnection and background load. Compare directly observed playback with `call.played` and interrupt acknowledgments. Latency targets and the transport profile, consent verifier, and deployment policy remain open for adoption. Synthetic traces and simulated media establish expected checks only. A real call on the intended endpoints is required to accept live latency and interruption behavior.
