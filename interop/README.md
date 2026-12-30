# Independent PAP interoperability experiment

Two independently developed endpoints completed the word-count exchange over
anonymous pipes and in-process queues, both with and without the first
admission receipt. They recovered the original order and authorized report
after restart. Each durable Agent ledger recorded one order and one worker
invocation. The [first run archive](host-agent/evidence/first.zip) contains
the original four verdicts and raw frames.

The current tree contains the independently revised pair for the clarified
PAP input. Its dedicated guide gives current run commands, outcomes and
remaining limits. The boundary comparison applies the revised target to both
pairs. [Revised run guide](revised.md) · [Boundary comparison](BOUNDARY.md) · [Revised Agent handoff](handoff-revised.md) · [Causal ancestry follow-up](handoff-ancestry-review.md)

The experiment used only synthetic principals and data. Its
[preregistered acceptance plan](acceptance.md) distinguishes semantic
observations from equipment limits. [Host](host/README.md) and
[Agent](agent/README.md) provide their independent launcher instructions and
assumptions. [Coordinator and executor evidence](handoff-evidence.md) covers
separate instances of the Agent implementation rather than independent
implementations in those roles.

## Check one side against shared cases

The [work-path cases](work_path/README.md) let a Host or an Agent developed
elsewhere check itself over pipes against a test peer and one shared case file.
The [conversation cases](conversation/README.md) do the same for ordinary
conversation, as far as the v0.1.0 text settles it.

## Run the chapter scenarios

The [PAP v0.1.0 chapter guide](chapters/README.md) has the runnable local
exchanges and a 32-condition evidence ledger for the nine chapters.

## Reproduce the original pair

From a checkout containing this experiment, use Python 3.10 or newer on
Unix. A run makes fresh fixture files in the directory supplied to
`--scratch`. An existing directory is an error. The baseline source and
runner are available together at their recorded integration revision.

```sh
run_root=$(mktemp -d)
mkdir "$run_root/baseline"
git archive 99d5c6f9257bd3cc7a6eb9059cec09a84aa35c04 interop \
  | tar -x -C "$run_root/baseline"
baseline="$run_root/baseline/interop"
for binding in pipe queue; do
  for scenario in normal receipt-loss custom-recovery; do
    python3 -I -B "$baseline/host-agent/run.py" \
      --scratch "$run_root/$binding-$scenario" \
      --transport "$binding" --case "$scenario" || exit $?
  done
done
```

The operator verifies the complete submissions against
[Host's first manifest](host.first.sha256) and
[Agent's first manifest](agent.first.sha256). Their respective SHA-256
hashes are `ee9b871aa2a81c1ed801ff3f655e192e6afb42f24e9ab6ef19c0b64a326eb827`
and `92b3e04f4df28cdffef6e3fe0c79806fe9588f54e846d18dae8dd10d1020f680`.
When working from a different revision, extract the original endpoints and
explicitly supply the four paths.

```sh
mkdir "$run_root/frozen"
git archive 427244f48cb1b3c762982671db9342e4ff7b9c57 \
  interop/host interop/agent interop/host.first.sha256 interop/agent.first.sha256 \
  | tar -x -C "$run_root/frozen"
frozen="$run_root/frozen/interop"
python3 -I -B interop/host-agent/run.py \
  --host-dir "$frozen/host" --host-manifest "$frozen/host.first.sha256" \
  --agent-dir "$frozen/agent" --agent-manifest "$frozen/agent.first.sha256" \
  --scratch "$run_root/original-pair" --transport pipe --case receipt-loss
```

The same four flags accept another frozen pair with the documented
interfaces. Keep cases and evidence roots distinct. The original endpoint
READMEs link to their input at `../materials`. To resolve those links when
reading the extracted snapshot, materialize the original source beside the
extracted endpoints.

```sh
mkdir "$frozen/materials"
git archive 5687223bf809a38c8f9098e9485cb9021c0d0c54 \
  README.md skills/pap-integration | tar -x -C "$frozen/materials"
```

The pipe driver runs separate Host and Agent programs. The queue driver
runs the real adapters in one Python process and exchanges their original
UTF-8 envelope bytes through two ordered FIFOs. It checks and removes the
Host adapter's length prefix before enqueueing, and restores the same
four-byte framing on the Host-bound adapter interface. It neither decodes
nor serializes payloads for delivery. The two programs each own their
distinct durable state. Upon an intentional cut the operator starts the
documented fresh session. The Host has no background reconnecting process.

## Baseline observations

| Exercise | Result |
| --- | --- |
| First pipe and queue attempts | All four passed. After losing the first `work.receipt`, the Host's journal had an unresolved request and no order ID. A fresh Host used request-only status during reconciliation and learned the original order. The verified result was `success` and `withoutWeb` and resolved to `Word count: 3.`. |
| Nonfixture work | Both bindings recovered `sample-custom-31`, input version 2 and a newly allocated order and report reference. The actual report for `café tea leaf mint citrus` was `Word count: 5.`. |
| Further interruption | Losing the fresh connection's status receipt left the Host unresolved with one original submission. The Host has no automated reconnect. The operator opened only the initial and one fresh connection. |
| Process kill | The pipe Agent was killed once after durable acceptance and once after durable completion but before result delivery, in fresh cases. The Agent and Host recovered from their original state files with one invocation and the same formal result. |
| Cancellation | Both bindings recorded an early tombstone with no prepared manifest or order, an active stop going from pending to stopped with a cancelled result and no report, and an already-terminal stop preserving the completed result. Dropped cancellation receipt recovery used the same cancel ID and original order over two reconciliation pages. |
| Authority | An unpaired trusted identity produced zero PAP bytes in both bindings. Without negotiated `work.submit`, the Host refused before any preparation or submission. Revocation after result delivery and before the read reached the Agent released zero report bytes and preserved the original Agent outcome. |
| Credit | Both bindings sent exactly 256 UTF-8 bytes with `café`, obtained zero credit, then restored 256 at the same watermark after explicit ingress release. |
| Stale, duplicate and partial transport | A real old ready on a fresh pipe did not authorize any admission. A later fresh ready allowed a new run. The actual duplicate on both bindings was rejected as a repeated sequence with no repeat effect. Forwarding only the first 12 bytes of a genuine pipe work-send frame and stalling one direction produced Agent `gap` with zero admission and left the Host uncertain. |

All eight initial nonpassing observations remain in the archives. The two
lost-cancel comparisons expected a stop body where the observation contained
its enclosing reconciliation entry. The queue credit driver invoked a
control CLI while an in-process Agent callback still held the SQLite lock.
Five queue load runs disconnected on an instrumentation race between FIFO
append and recording the append. The corrected comparisons, deferred ingress
release and atomic FIFO evidence operations passed in new directories. No
endpoint source changed.

### Load

Each lane sent 16 distinct requests serially through a regular session. In
the four-lane experiment each lane used separate processes and isolated
state. On queues, Host and Agent within a lane shared one process. The load
conditions were ordinary traffic, 10 ms relay delay on the first receipt, and
a cut dropping the first receipt followed by recovery. After the documented
equipment corrections, all 30 lane runs settled all 480 requests with one
invocation and report apiece. This includes 3 single-lane and 12
concurrent-lane runs per binding. Run this representative four-lane reproduction in Bash.

```bash
pids=()
for lane in 1 2 3 4; do
  python3 -I -B "$baseline/host-agent/run.py" \
    --scratch "$run_root/pipe-batch-$lane" --transport pipe --case batch \
    --load-label "lane$lane" &
  pids+=("$!")
done
status=0
for pid in "${pids[@]}"; do
  wait "$pid" || status=1
done
test "$status" -eq 0
```

Each capture stores the per-request elapsed time from submission to report
content and the peak observable FIFO payload bytes. On this arm64 Darwin
host using Python 3.15.2, ordinary load median/max elapsed time was
184/184 ms on one pipe lane and 202/207 ms on four, and 219/221 ms on one
queue lane and 266/277 ms on four. With a cut the maxima were 499/557 ms and
517/1147 ms respectively. These include the operator's wait and replay
schedule. The largest measured queue payload occupancy was 507 bytes.
Kernel pipe backlog was unmeasured. The figures characterize these runs
only.

## Evidence and limits

- [First exchanges](host-agent/evidence/first.zip) holds the original two
  normal and two receipt-loss attempts. The first queue equipment allowed
  extra relay buffer capacity. Later queue runs used a 16-entry boundary.
- [Additional faults](host-agent/evidence/baseline-faults.zip) includes
  first and follow-up cases, plus the six single-lane load runs.
  [Concurrent load](host-agent/evidence/baseline-load.zip) preserves the
  initial and follow-up four-lane verdicts, snapshots and event logs. It
  includes raw frames for the five initial equipment failures. Successful
  four-lane runs have complete frame lengths and hashes in the archive.
  Their raw bodies remain in the original scratch evidence.
- Each archive has a manifest of its relative members, SHA-256 values and
  byte lengths. Every frame file retains its captured bytes. Where a
  diagnostic embeds a machine-local path, the versioned copy substitutes
  `<local-path>` and records the original file's hash. The original machine
  output stays with the scratch evidence. No databases are included.
- `result.json` records expected and observed values. `events.jsonl` links
  frame hashes, direction and dispositions to named endpoint logs and
  snapshots. A pipe write records delivery to the pipe. Receiving endpoint
  logs and ledgers establish the application observation.
- The early stop run established the Host's local prevention and the Agent's
  durable tombstone. This pair exposes no Host action that submits a late
  preparation after that stop or chooses arbitrary report refs for a
  hidden-versus-absent comparison. Cross-team proof of those receiver cases,
  crossed dials, full bilateral windows and reserved-control exhaustion
  remains unverified. Stale readiness and partial-frame timing were checked
  on pipes. The queue adapter handles complete entries and offers no
  partial-frame surface.
