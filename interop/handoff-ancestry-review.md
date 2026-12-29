# Causal follow-up for the Agent handoff

Seven cases passed on the original audited runner and frozen Agent. They
establish that an authoritative ancestor stop can prevent an action in a
different operation before the intermediate Agent receives its cancellation.
They also establish that stopping one branch leaves an eligible sibling under
the same root active.

## Isolate the ancestor check

A admitted B under the issuer-scoped root `[A, root-work]`. B admitted C under
a separate operation rooted through B's actual admitted order. The runner
captured A's complete original stop frame after A committed the authoritative
root stop. It held that frame before any write to B. B's local order had no
cancel request and B had sent no stop to C.

Each case checked C's direct operation, assignment, grant, authority node,
local order and fixture clock before and after A's stop. The C assignment was
still current and submitted, with its own one-unit reservation. C had no direct
freeze, stop, or cancel request. The worker had already reached the stage
required for each proposed action. The runner sent native worker commands and
issued the read on C's actual B–C PAP link.

| Checked operation | State before A's stop | Observation while A→B remained held |
| --- | --- | --- |
| Send | Local attempt prepared. No provider send. | Worker returned `denied`. No provider record appeared. |
| Execute | Original provider send committed. Effect unknown. | Worker returned `denied`. Effect stayed unknown. |
| Charge | Effect completed. Charge absent. | Worker returned `denied`. No charge or spend appeared. |
| Publish | Effect completed and charged. Disclosure absent. | Worker returned `denied`. No disclosure record appeared. |
| PAP report read | Published C report previously transmitted as `Word count: 4.`. | The exact read received a correlated `denied`. No content frame answered it. |

A matched no-stop control performed the same five native worker steps and
read C's exact report over PAP. In each blocked case the relay trace places
the completed observation strictly between the hold and release of the
original A→B frame and before its write to B. The runner then delivered that
frame unchanged. B subsequently sent the downstream stop.

## Stop only B's subtree

The sibling case admitted two distinct C orders. The B→C order listed
`[A, root-work]` and B's actual order as ancestors. A independently admitted
the second C order with the same `[A, root-work]` and A as its issuer. A sent
a work cancellation for B's exact request and order. B propagated that stop
to its C child, and both stop receipts settled. The root remained active.

A native send for the stopped nested order was denied. The sibling executed
once, consumed one unit and produced `Word count: 4.` over the A–C PAP link.
The nested operation produced no effect or charge. Both C orders used the
same executor identity and separate peer grants, so the observation tests
branch scope across operations within that executor.

## Replay and evidence

Place [handoff-ancestry-review.py](handoff-ancestry-review.py) beside the
audited `handoff.py`, `relay.py`, and frozen `agent/` directory. The review
runner checks the bytes of the original harness files against the audited
revision, and verifies the Agent's manifest. Set a fresh scratch directory.

```sh
python3 -B interop/handoff-ancestry-review.py --delivery-manifest interop/agent.second.sha256 --scratch ./handoff-ancestry-review-run
```

The final run started 30 endpoint processes and passed 315 assertions. Its
trace captured 193 complete frames and wrote 192. The remaining capture was
an ACK whose write stopped with zero bytes during operator shutdown after
the final sibling report. The trace recorded five deliberate holds and no
partial captures or policy drops.
[Run summary](handoff-ancestry-review-summary.json)

The archive contains captures, traces, observations, ledger rows and
diagnostics for both attempts. The first established the result. The final
attempt added an explicit ordering assertion for all five ancestor probes
and counted every frame correlated to the denied read. The provider and its
charges are synthetic and the three identities run the same frozen Agent
implementation. [Raw replay evidence](handoff-ancestry-review-evidence.zip)
