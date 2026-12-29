# Live voice call evidence

Run `python3 -m interop.chapters voice_call` from the repository root. The
runner starts independently spawned Host and Agent processes for three
exchanges. It verifies observable behavior against the released
[voice chapter](../../skills/pap-integration/references/voice.md) using a
local fixture profile.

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

| Issue #13 condition | Observed in the local fixture | Remaining evidence |
|---|---|---|
| Interrupt A, permit B, discard late and ambiguous A, and scope the retry to A | Interrupts a preparing revision, renders 10 ms from its replacement, fences and clears a second buffered unit before awaiting the receipt, then renders 20 ms from B. Rejects superseded, ambiguous, unannounced, wrong-peer, wrong-pair, wrong-call, wrong-epoch and wrong-direction units. A duplicate interrupt acknowledges A while B remains active. Reusing the ID for B conflicts and an unknown revision is refused. Agent receipts match the Host sample counts. | Reused WebRTC tracks and receiver implementations on intended endpoints. |
| Close invalid media on loss, authority revocation or Host change, and never replay on reconnect | One call closes locally before acknowledging a terminal `revoked` end. The other closes on a real control-pipe disconnect. Each drops queued output and closes its media descriptors. The next control generation refuses an injected old-call output binding and admits fresh text. | Actual grant change and expiry sources, Host and peer replacement, suspend/wake and warning-preference UI. |
| Require fresh authorization for another media destination or processor and preserve control under load | Unrecognized consent and a changed transport destination are denied. Directional gates open only after both declarations. A text-only profile refuses a forced invite and admits text with no media endpoint. An authorized call admits independent text during the speaking revision and records no work admission. | Recorder and relay controls, live background transfer/monitor contention, and product authorization UI. |
| Identify timing and failure observations | Two synthetic calls report Host monotonic input-send completion to first sink write, last sink write relative to simulated barge-in, local fence timing, and remote receipt timing. A dropped queued frame is excluded from reported playback. | Audible and substantive response, actual speech boundary and barge-in detection, generation time, real load, failures and false interruptions across representative live samples, and p50/p95. |

The sink consumes full sample units immediately and counts them. The
reported milliseconds of playback are sample durations, and timestamps
measure software events. They do not measure playback duration or latency
through an audio device. The launcher profile exercises per-source
descriptors during a local fixture run. Independent implementation and
product interoperability remain open.
