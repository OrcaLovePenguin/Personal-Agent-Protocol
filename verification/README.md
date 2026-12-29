# PAP protocol verification

Run the bounded Personal Agent Protocol (PAP) models from the root of this
checkout with Python 3.11 or newer. They use the standard library and
synthetic identifiers. The command runs locally without a protocol
implementation, endpoint, credential, or checkout of the specification draft.

```sh
python3 -m verification
python3 -m verification --json > verification-report.json
python3 -m unittest discover -s verification -t .
```

The summary counts reachable states, transitions, required witness paths,
recovery checks, terminal states, and detected mutations. The JSON report
includes totals, witnesses and counterexamples. The terminal-state count
includes every reachable state with no outgoing event. Goal-free dead ends
are summed separately across the applicable progress rules. Exit status 1 means a check
failed, exploration hit its state limit, or the checker raised an error.
Invalid command syntax exits with status 2.

## Reproduce a counterexample

Select a model by its reported name. Include `--model` more than once to
check several models. Each check runs the normal rules and each declared
mutation, a controlled change that removes or relaxes a rule.

```sh
python3 -m verification --model control.pair --json
python3 -m verification --replay control.pair trusted-enroll redeem-bootstrap --fault skip-approval
```

The mutation `skip-approval` lets redemption follow enrollment directly.
In the JSON report, find `control.pair` in `models`, then open
`mutations.skip-approval.result.failures.C-PAIR-APPROVAL`. Its `events`
array is an event sequence and `states` shows the initial state followed by
the state after each event. Replay prints those states in order. Include
the original fault when replaying a mutation. The checker explores
breadth-first, so its first violation of each safety property takes a
minimum number of events. A missing witness is established by exhaustion
of the finite graph and has no event sequence to replay.
[Pairing and device authority rules](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/core.md)

To report a disagreement, include the model name, property ID, nominal or
mutated rules, event list, and observed state at the disputed event. Link to
the clause you read differently and describe the behavior it would require.
[Verification issue](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/15)

## Read the results

- **Safety.** Every reachable transition is checked for forbidden effects.
  Expected mutation failures show that the corresponding rule matters for
  at least one path. A mutation that survives or only fails a different
  property fails verification.
- **Witnesses.** Each required outcome must be reachable on some path. A
  model that suppresses all operations fails when required paths disappear.
- **Recovery.** Every reachable state that satisfies a recovery trigger
  must still have a path to the goal. A trigger that never occurs fails the
  check. A goal-free dead end has no outgoing event after a recovery
  trigger. A goal-free cycle can run forever while a recovery exit remains
  available. The report records both so a reviewer can distinguish a dead
  end from indefinite scheduling delay.
- **Conditional eventual recovery.** In the [receipt recovery model](fairness.py),
  a usable link stays usable and a named action that remains enabled must
  eventually run. The checker looks for goal-free executions even under
  those assumptions. A cycle that continually enables and never takes
  an assumed action is unfair and cannot falsify the conditional claim.
  A goal-free dead end still falsifies it. On a cycle counterexample, replay the prefix in
  `events` followed by the events in `cycle.events`. Repeating that cycle
  illustrates the indefinite delay.
- **Cutoffs.** The checker allows up to 100,000 distinct states per graph by default. If the limit
  is reached before exploration finishes, review the reported path to the
  first omitted state. Increase `--max-states` if you want to explore that
  graph to completion.

The report's `bounds` describe the finite choices for each model.
Conclusions apply to the encoded states and events. Review each model's
transition guards and property predicates against the draft when deciding
what those conclusions say about the protocol. Cross-device claims still
need implementation evidence for transport ordering, durable updates,
authority and confidentiality of channels, and actual device behavior.

## Find the draft clause

| Draft chapter | Property mapping and limits |
|---|---|
| [Core][core] | [Control](CONTROL.md) |
| [Input][input] | [Input](INPUT.md) |
| [Work][work] | [Work lifecycle and request keys](WORK.md), [terminal cancellation](TERMINAL.md) |
| [Delegation][delegation] | [Delegation and external effects](DELEGATION.md) |
| [Monitoring][monitoring] | [Read-only monitoring](STREAMS.md#monitoring) |
| [Presentation][presentation] | [Host presentation and reporting](HOST.md) |
| [Reporting][reporting] | [Host presentation and reporting](HOST.md) |
| [Sync][sync] | [Transfer, synchronization, and custody](STORAGE.md) |
| [Voice][voice] | [Live voice](STREAMS.md#voice) |

The links in the first column share a pinned specification draft. The offline
delegation boundary follows the draft and the owner’s recorded decision. It permits
previously authorized local computation within time and reservation limits.
Dispatch, charging and disclosures require a current online authority check.
[Offline delegation decision](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/5#issuecomment-8170630650)

The [checker guide](ENGINE.md) explains how properties and traces are computed.

The [cross-chapter models](COMPOSITION.md) check selected interactions on
the same path, including the distinctions between receipt, completion, cost
and presentation. The [interop guide](INTEROP.md) maps bounded paged reads,
semantic targets, and lost native observations to the draft.

## Check the draft's worked trace

The separate walkthrough checker reads the JSONL recovery example from the
[pinned walkthrough][walkthrough]. Save that Markdown file locally and
pass its path to the checker.

```sh
python3 -m verification.walkthrough /path/to/walkthrough.md
```

This optional command checks one worked sequence with a synthetic binding
and preapproved grants. It drives no endpoint. Its output supplements the
bounded model runs with a check that the example recovers the original order
and reads the formal result.

The checker counts the original UTF-8 bytes of each JSONL envelope, including
any whitespace on the line. It checks the peer's negotiated per-envelope
limit, outstanding data credit and absolute ACK updates. The walkthrough
unit tests replay the full-window case through synthetic length-prefixed pipe
frames and in-process envelope bytes, using trusted direction metadata. The
four-byte pipe prefix is excluded from the data credit. The printed recovery
example uses its own identifier convention to reconstruct sender direction.

These checks cover encoded sizes and credit accounting. Real adapter queue
capacity, scheduling, clock deadlines and operation authorization still need
paired execution evidence.

## Replay shared behavioral cases

Pass the protocol reference checkout's `cases.json` to the fixture runner.
The [case guide](CASES.md) maps each shared scenario to the model transitions,
prohibited actions and independently observed outcomes that it checks.

```sh
python3 -m verification.cases path/to/spec-checkout/skills/pap-integration/references/cases.json
```

The specification checkout supplies the canonical cases. The runner requires
that file explicitly and rejects missing scenarios or divergent outcomes.

## Run the stop decision tables

The [wait table](DELEGATION.md#wait-decisions-at-stop) distinguishes pending,
incoming and outgoing waits. The [late submission table](WORK.md#late-submission-against-a-stopped-request)
distinguishes current submission authority, retained proof, request scope and
slot visibility. Run both executable cross-products with:

```sh
python3 -m unittest verification.test_decisions
```

## Add a model

Use the [model contract](contract.py) to declare an initial state, successor
events, safety properties, required witnesses, and recovery triggers and
goals. Keep state finite and hashable and give each event a unique name
within its source state. Declare a mutation and the expected property
failure for each guard you want to test. Export a `models()` function from
the model module and register a new module in [the command entry point](__main__.py).
Run the model in isolation before running the complete suite.

[core]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/core.md
[input]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/input.md
[work]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/work.md
[delegation]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/delegation.md
[monitoring]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/monitoring.md
[presentation]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/presentation.md
[reporting]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/reporting.md
[sync]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/sync.md
[voice]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/voice.md
[walkthrough]: https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/221f2684bb82db918af95922de0ac93fa9a08c3f/skills/pap-integration/references/walkthrough.md
