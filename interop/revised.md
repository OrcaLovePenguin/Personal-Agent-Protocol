# Revised independent PAP interoperability

The revised Host and Agent passed all 60 first Host–Agent runs and all 38
runs with strengthened assertions. Both use the clarified PAP #14 input
at `221f2684bb82db918af95922de0ac93fa9a08c3f`. The prior 0.1.0 pair,
its first wire captures, and its original successes and failures remain
available independently. [Baseline reproduction](README.md)

| Binding | First targeted | Stronger targeted | Load lanes, first and stronger |
| --- | ---: | ---: | ---: |
| Anonymous pipes between processes | 17/17 | 4/4 | 15/15 + 15/15 |
| Ordered queues within a process | 13/13 | 4/4 | 15/15 + 15/15 |

Each set of 30 load lanes settled 480 requests. The ordinary, delayed and
interrupted schedules used one or four isolated lanes with 16 distinct
requests apiece. The stronger comparison requires one invocation and a
completed order, result, reference and delivered report for each request.
[Oracle regression checks](host-agent/test_oracle.py) reject evidence with
offsetting invocation counts, constant worker output or a mismatched
result identity.

## Evidence by operation

- Normal work, the dropped first receipt and custom five-word recovery
  passed on both bindings. Dropping the recovery receipt left the original
  request unresolved and created no second submission. The Agent process
  also recovered from a kill after acceptance and after the effect completed,
  with one invocation in each scenario.
- Losing `input.prepared` left one durable manifest and zero orders.
  A fresh Host recovered the original request, reference and version with
  `input.status`. Its explicit `submitPrepared` action authorized the
  sole submission. Both bindings returned the exact report.
- Early, active, late and lost-receipt cancellations passed on both bindings.
  Early cancellation retained one tombstone. Active cancellation went from
  pending to stopped with a cancelled result. Cancellation of completed work
  preserved the original result.
- An unpaired context emitted zero PAP bytes and recorded the native Host
  refusal and Agent denial in both bindings. Revocation was recorded in
  the authority ledger before the captured read could reach the Agent. The
  Agent denied it and emitted no report bytes.
- Both bindings rejected a duplicated transport sequence without repeating
  the effect. On pipes a prior ready could not ready a fresh binding, and
  partial delivery expired with no admission. Both bindings restored
  credit at the same watermark after the exact 256-byte UTF-8 frame drained.
- The [boundary comparison](BOUNDARY.md) applied the revised target to both
  independent pairs. The revised pair passed all seven cases. The original
  pair passed five against that revised target. Its different late
  `chat.send` responses followed the earlier rule. Boundary controls used
  either the stock Host CLI or its native session, journal and transport
  to drive arbitrary probe tuples. The 16-frame operator hold measured
  queue slots in that direction. It did not establish the 65,536-byte
  reserved application-ingress bound.

- The [revised controller and executor runs](handoff-revised.md) passed
  all 13 pipe scenarios, covering separately running instances of one Agent
  implementation. These runs observed native worker fence denials, uncertain
  send recovery, later charge delivery, same-round freeze proof, and
  issuer-scoped cancellation across separate coordinators.
- The [causal ancestry follow-up](handoff-ancestry-review.md) passed all seven
  additional scenarios. It held A's cancellation before delivery to B.
  C's direct authority stayed eligible while the authoritative ancestor stop
  denied send, execution, charge, publication and a correlated PAP read.
  With the A→B stop released, B propagated cancellation. In a separate
  targeted stop, a sibling of B's subtree under the same active root
  remained eligible and ran once.

## Reproduce

Use Python 3.10+ on a Unix host. The visible checkout contains the revised
submissions and exact manifests. The runner verifies every input file
before launching. Scratch paths must be new.

```sh
scratch=$(mktemp -d)
for binding in pipe queue; do
  for case in normal receipt-loss prepare-loss custom-recovery; do
    python3 -I -B interop/host-agent/run.py \
      --scratch "$scratch/$binding-$case" \
      --transport "$binding" --case "$case" || exit $?
  done
done
python3 -B interop/host-agent/test_oracle.py
```

The fixed revised source and driver are at
`73d7e9931a4e89554f58e151ab4cd45a2fce79b8`. Extract them plus their
input material into scratch to resolve both unchanged endpoint README
links and run standalone checks.

```sh
mkdir "$scratch/revised-source"
git archive 73d7e9931a4e89554f58e151ab4cd45a2fce79b8 interop \
  | tar -x -C "$scratch/revised-source"
revised="$scratch/revised-source/interop"
mkdir "$revised/revised-materials"
git archive 221f2684bb82db918af95922de0ac93fa9a08c3f \
  README.md skills/pap-integration | tar -x -C "$revised/revised-materials"
(cd "$revised" && shasum -a 256 -c agent/MATERIALS.sha256)
python3 -B "$revised/host/selfcheck.py" --scratch "$scratch/host-checks"
python3 -B "$revised/agent/check.py" --scratch "$scratch/agent-checks"
python3 -B "$revised/agent/check_revision.py" --scratch "$scratch/revision-checks"
```

The exact revised manifest hashes are
`2269122e05c3abff15ca73117ca12526e47652be53fd5d2b12a8f68cc34dcdeb` for
the [Host](host.second.sha256) and
`f815f652eff9ee65bc75f6a9cb111694161d1cd676f9c4035fff657f4fec1676` for
the [Agent](agent.second.sha256).

The extracted Host's 24 standalone tests and both extracted Agent suites
passed. These controlled endpoint suites exercised equal-length projection
changes, interrupted page assembly, restart from zero and related
authorization behavior. The Host–Agent matrix does not establish independent
paged projection-change interoperability.

## Raw evidence

[First revised exchanges](host-agent/evidence/revised-first.zip) and
[revised fault cases](host-agent/evidence/revised-faults.zip) include all raw
transport captures and verdicts. [Revised load](host-agent/evidence/revised-load.zip)
includes every lane's observations and frame hashes, plus complete frame
bodies for the retained reference lanes. ZIP manifests give member
SHA-256 values and byte sizes. Any original diagnostic containing a
machine-local path stays in scratch and its hash is recorded if the
versioned text was redacted. The experiment used no external services or
production accounts.
