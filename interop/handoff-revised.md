# Agent handoff over PAP pipes

The revised frozen Agent completed all 13 independent handoff cases. The full
run started 66 endpoint processes, captured 456 complete frames, and checked
598 assertions. Four frames were deliberately dropped and ten were held. The
relay forwarded 452 frames unchanged. It also captured two one-byte partial
prefixes while the operator closed a final B verification link. Neither partial
frame was forwarded or used to establish an assertion.

A coordinated the assignments. B and C ran as executors with separate
persistent ledgers, launch identities and grants. The ancestry cases also
used B as a coordinator for C. The synthetic authority serialized fences and
provider actions. The runner launched actual processes over anonymous pipes,
used native CLI controls and read the ledgers through SQLite in read-only mode.
The cases cover one codebase across several process identities.

## Observed results

| Case | What the run established |
| --- | --- |
| Lost work and assignment receipts | A recovered the same B order by request ID and recovered C's exact assignment through reconciliation. B's old prepared attempt was denied at the worker boundary. C ran once. Separate effect and cost receipts matched the original attempt and both ledgers. |
| Unavailable and superseded freeze proof | Replacement was denied while proof was held. After superseding the first round, A recorded B's genuine first-round report as stale. It still refused replacement until B's second-round proof arrived. The first assignment retained its reservation while evidence was missing. |
| Crash and uncertain send | B exited with code 73 after the authority committed its send and before B committed its local proof. The restarted B recovered the same attempt and an `unknown` effect receipt. A retained B's assignment and rejected replacement on attempted evidence. |
| Definitive no effect and late charge | B withdrew the same attempt, producing a separate `notExecuted` proof. It committed a charge in a later session. A lost and recovered the cost receipt by the exact attempt and charge keys. A rejected replacement after the no-effect outcome, and a repeated charge control left the spent total at one unit. |
| Root stop before and after successor commitment | A rejected replacement after root stop. When C had already been assigned, its held assignment receipt arrived late and could release no work. A fenced a later queued delegation before encoding. Root settlement required matching terminal stop receipts from both known descendants. |
| Genuine delegation in flight during root stop | The relay held a complete C delegation already written by A. A recorded root stop before the relay forwarded those exact bytes. C returned a correlated `conflict`, then processed its exact stop in wire order. No order, effect or charge followed. |
| Exact late delegation after child-only stop | A sent an authorized request-only stop for assigned C while the root remained active. C stored the tombstone. A then used its normal submit command. C received that exact delegation on the same pipe and returned its original stop receipt. Both receipts were recorded by A and C created no order. |
| Old child only | B settled its stop. C remained active and executed once under C's grant. |
| Effect evidence after a lost notice | A recovered B's original effect and distinct cost receipts after reconnect. Repeated reads retained both proof references and one charged unit. |
| Issuer-scoped ancestry | An unavailable root authority blocked C's send. A root stop before send denied the attempt before C received the held child stop. A root stop after send denied execution, charge and publication, while the original attempt could still resolve to `notExecuted`. A and B remained pending through descendant settlement. An independent sibling subsequently executed under its own root. |

The two late-delegation cases exercise different valid wire orderings. For a
root stop, the queued sender is fenced and the already encoded same-channel
delegation still precedes the later stop frame. Exact recovery after a
tombstone was exercised through the authorized child-only stop.

## Replay

Use Python 3.10 or newer from the checkout root. The guide
[for the revised pair](revised.md) identifies the current endpoint
snapshot. Choose a fresh scratch path. The runner verifies both the
committed Agent's internal inventory and the external freeze manifest.

```sh
scratch=$(mktemp -d)
python3 -B interop/handoff.py --scratch "$scratch/handoff" \
  --delivery-manifest interop/agent.second.sha256
python3 -B interop/handoff.py --scratch "$scratch/handoff-ancestor" \
  --delivery-manifest interop/agent.second.sha256 --case ancestor-stop-after-send
```

The [multi-attempt summary](handoff-revised-summary.json) records original
and revised verdicts and hashes. Its original instrumentation used the
relay from `427244f48cb1b3c762982671db9342e4ff7b9c57` with SHA-256
`bb28f93cb6db59a3c86accc925cbaa46f1c543a1dc679e75f5fbd2c348e16c9f`.
A clean extraction with the checkout relay
`23477500f7bd7d1e411a3faac15363cd66bc4c27d92422f567b301ceeab1273e`
also passed all 13 cases. Its separately generated raw traces are distinct
from the captured first attempts.

The first original attempt reported one failure when it expected a late
delegation frame after a root stop. The Agent fenced the queued delegation
before encoding. The [first failed-case archive](host-agent/evidence/baseline-handoff-first.zip)
preserves its wire captures, verdict, ledgers and control diagnostics.
The revised late-child case establishes tombstone recovery in a different
ordering. The revised root-stop case preserves the in-flight ordering
described above.

Each replay keeps the raw evidence in its scratch directory. `summary.json`
identifies each case's trace and result. `result.json` lists expected and
observed assertions, key frame indexes and ledger snapshot hashes.
`events.jsonl` links captures to the original prefix plus body in `frames/`,
and records relay actions, control exits and peer exits. A completed relay
write records delivery to the pipe. Correlated replies and durable ledger
observations establish endpoint consumption.
