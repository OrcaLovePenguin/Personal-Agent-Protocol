# Coordinator and executor handoff evidence

The frozen synthetic Agent recovered a lost B work acceptance and a lost C
assignment receipt over fresh pipe sessions. A authorized C only after
receiving B's same-round unsent proof. C ran once and served the effect and
charge as separate PAP receipts for the same attempt. B resumed its local
scheduler with zero invocations. The run also exercised root stop before and
after successor commitment, old-child-only stop, and effect and cost lookup
after a lost receipt.

All peers ran the same frozen Agent implementation. A coordinated, B held the
original assignment, and C held any successor. Each peer had a separate ledger
and a verified synthetic launch context. The shared SQLite authority enforced
the grants, fence, effect and charge. A runner transported original framed
bytes through anonymous pipes and inspected durable state read-only. No Host
role participated in these cases.

## Reproduce

Use Python 3.10 or newer. Reproduce this baseline from the pinned
integration checkout to match the original Agent, runner and relay.

```sh
scratch=$(mktemp -d)
mkdir "$scratch/baseline"
git archive 99d5c6f9257bd3cc7a6eb9059cec09a84aa35c04 interop \
  | tar -x -C "$scratch/baseline"
baseline="$scratch/baseline/interop"
shasum -a 256 "$baseline/relay.py"
python3 -B "$baseline/handoff.py" --scratch "$scratch/handoff-run"
python3 -B "$baseline/handoff.py" --scratch "$scratch/handoff-stop-run" \
  --case stop-with-inflight-delegation
```

The pinned reproduction relay SHA-256 is
`23477500f7bd7d1e411a3faac15363cd66bc4c27d92422f567b301ceeab1273e`.
The original captured evidence used relay SHA-256
`bb28f93cb6db59a3c86accc925cbaa46f1c543a1dc679e75f5fbd2c348e16c9f`,
available as `interop/relay.py` at `427244f48cb1b3c762982671db9342e4ff7b9c57`.

Use `--agent` to select an equivalent frozen Agent directory outside that layout.
The runner exits 1 for a failure or an equipment error. Read the case verdicts
for unverified requirements even if the process exits 0.

## Observations

| Case | Evidence |
| --- | --- |
| Replace after lost receipts | A restored B's original order using a request-only lookup, consumed B's authenticated freeze report, and committed C. C's assignment receipt was lost and recovered by assignment status. One C invocation, one effect and one charge shared an attempt key. The effect and charge had distinct proof references. |
| Proof unavailable | A declined replacement while the relay held B's generated report. Assignment 1 still held the one-unit budget with zero spent. The same captured report was then delivered and consumed. A also declined a replacement using stale local revision and round parameters. |
| Root stop before replacement | A declined C after recording the stop. The root stayed pending while B was offline and settled after B's matching stopped receipt. No C order, effect or charge. |
| Root stop after successor commit | C's held assignment receipt reached A after the root stop. It could not release work. C wrote a tombstone for the exact child request. A fenced a subsequent typed outbox entry before encoding. The root stayed pending while B was offline, then settled after both closures. |
| Root stop with C work in flight | The runner held A's complete encoded C delegation while A recorded root stop. The unchanged frame arrived on its original channel and sequence. C returned correlated `conflict`. The following stop wrote C's exact tombstone. Both descendants closed with zero effects and charges. |
| Old child stop | B's own stop settled. C's assignment remained active and executed once under C's grant. |
| Evidence after reconnect | B committed one effect and one charge. A lost the first effect receipt and lacked either PAP receipt before reconnect. It recovered the original effect and obtained the distinct cost receipt on reconnect. Repeated lookups recovered the same keys and proof references. The ledger stayed at one spent unit. A declined replacement after B reported `done`. |

The first attempt required a post-stop delegation frame even though A fenced the
typed outbox before encoding. The missing wire observation is retained as a
failure. The follow-up records the sender fence and adds the in-flight case
above. It preserves delivery order, so the genuine delayed delegation reaches C
before the following stop frame. Recovery of an existing tombstone by a
validly ordered delegation arriving after that stop remains unverified.

The fence report is stored in the shared authority. B's independent ledger
establishes its original order and consumption of local release, with zero
invocations. The run has no independently durable B proof record or explicit
effect boundary denial event. The fixture permits one freeze per assignment.
Prior-round report delivery remains unverified. Its atomic execution commits
attempt, effect and cost together. Provider uncertainty, definitive no effect
after dispatch, and an independently created late charge remain unverified.
Distinct cost receipt delivery after reconnect is supported.

## Read the evidence

[First root-stop attempt](host-agent/evidence/baseline-handoff-first.zip) preserves its wire captures, sender-stop evidence and failing verdict. [Baseline summary](handoff-summary.json) records both attempts with counts
and SHA-256 values. Each replay writes a raw scratch directory. Keep that
directory local. The versioned summary contains synthetic case labels, counts,
verdicts and hashes.

- `summary.json` gives observed counts and the per-case result and trace hashes.
- `result.json` gives assertion expectations, observations, snapshot hashes,
  and frame indexes for selected request and response correlations.
- `events.jsonl` records per-run elapsed time, launches, exits, control calls,
  captures, and dispositions. Each frame record points to its original binary
  capture in `frames/`. Captures include the four-byte frame header. A forward
  event records a completed pipe write. A correlated response or durable
  ledger entry establishes endpoint consumption.
- Named JSON snapshots contain the SQLite ledger row as observed before and
  after critical stages. Peer stderr and control stdout and stderr are stored
  separately from PAP frames.
