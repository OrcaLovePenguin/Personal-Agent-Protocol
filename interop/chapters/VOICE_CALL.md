# Live voice call evidence

Run `python3 -m interop.chapters voice_call` from the repository root. The
runner starts separately spawned Host and Agent processes for three
exchanges. It checks the [voice chapter](../../skills/pap-integration/references/voice.md)
for the published v0.1.0 prerelease using a local fixture profile.

The launcher provisions one fresh scoped consent per synthetic dial and
passes a dedicated anonymous UNIX datagram descriptor to each endpoint for
each media source. The media path carries 10 ms units of generated
16 kHz mono signed PCM. The receiving descriptor supplies the trusted
sender, pairing, call, media epoch, direction, and source identity. PCM
datagrams contain no identity fields. The Host checks the verified identity
against the speaking revision at enqueue and again at its software sink.
Control frames travel over separate anonymous pipes. The fixture offer and
answer describe the local media profile. No endpoint opens a network listener,
captures a microphone, plays sound through a speaker, or stores PCM.

- **Interrupt and replace.** The Host interrupts a preparing revision, renders
  10 ms from its replacement, fences and clears a second buffered unit before
  awaiting the receipt, then renders 20 ms from the next turn. It rejects
  superseded, ambiguous, unannounced, wrong-peer, wrong-pair, wrong-call,
  wrong-epoch and wrong-direction units. A duplicate interrupt acknowledges
  the first turn while the second stays active, reusing its ID for the second
  conflicts, and an unknown revision is refused. Agent receipts match the Host
  sample counts.
- **End and reconnect.** One call ends with reason `revoked` and the other on a
  real control-pipe disconnect. Each drops queued output and closes its media
  descriptors. The order of the Agent's close and its `call.ended`
  acknowledgement is not checked. The next control generation refuses an
  injected old-call output binding and admits fresh text.
- **Consent and text.** Unrecognized consent and a changed transport
  destination are denied. Directional gates open only after both declarations.
  A text-only profile refuses a forced invite and admits text with no media
  endpoint. An authorized call admits independent text during the speaking
  revision and negotiates no work submission.
- **Timing.** Two synthetic calls report Host monotonic input-send completion
  to first sink write, last sink write relative to simulated barge-in, local
  fence timing, and remote receipt timing. A dropped queued frame is excluded
  from reported playback.

The sink consumes full sample units immediately and counts them. The
reported milliseconds of playback are sample durations, and timestamps
measure software events. They do not measure playback duration or latency
through an audio device.
