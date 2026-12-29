# Independent interoperability acceptance

Run each case against the two frozen deliveries. Capture the first attempted
connection and its verdict before changing any launch mapping or repairing
anything. Use synthetic identities, working directories, grants, and data.
Each participant supplies its own launch instructions, state, authority
checks, worker, and codec. Use the separately supplied trusted launch context
for both transports. The relay only reads, routes, and records bytes. It
cannot supply an application reply, restore an endpoint's state, or decide
whether execution is permitted.

## Equipment

- In the pipe run, start separate processes with actual anonymous pipes.
  For both directions, capture the complete four-byte big-endian prefix and
  its UTF-8 body before forwarding those same bytes. Capture a partial or
  rejected frame up to the inspection cap. Keep endpoint logs off the data
  streams.
- For the in-process run, use two ordered FIFO queues. Pass the same immutable
  envelope bytes and length through both participants' actual queue adapters
  in one process. A queue feeding processes can exercise ordering, but
  provides no in-process interoperability evidence.
- Start a new run directory per case and attempt. Record both delivery
  manifests, source hashes, commands with synthetic context, process IDs,
  case, binding, runtime, fixture clock, environment, and state directory
  names. Record timestamps relative to the run clock. Keep filesystem paths
  and any authorization context out of the repository unless synthetic and
  necessary for reproduction.
- Preserve raw captures with byte lengths and SHA-256. Index each frame by
  binding and direction. Record complete, incomplete, rejected, delayed,
  dropped, copied, written, and dequeued observations separately. A completed
  write only proves arrival at the receiver's pipe. Record the receiving
  endpoint's acknowledgement, output, or durable state to show consumption.
  Disclose any bytes deliberately left unread beyond the inspection cap.
- Save endpoint stderr, exit statuses, worker evidence, and before/after
  ledger snapshots without editing them. Normalized observations in
  `result.json` link back to the raw evidence and give each assertion's
  expected value, observed value, and verdict. Mark missing capabilities or
  evidence unverified. Record an equipment error when an operator or
  environment failure prevents the observation. Preserve all failed runs.
  Name any adapter, translation, endpoint change, or retry used on a later
  attempt.
- Use the fixture's four-byte pipe framing, 4,096-byte envelope cap,
  8,192-byte data window, separate control capacity, a 250 ms started-frame
  limit, 50 ms ACK and credit-release deadline, and 500 ms hello,
  reconciliation, or stalled-credit deadlines where applicable. Advance a
  supported fixture clock explicitly. Operator timeouts and storage caps
  bound evidence collection. They supply no endpoint conformance or
  performance claim.

## Word-count and recovery

Use `req-count`, prepared input `text-count` version `1` with
`red green blue`, and the fixture's pre-enrolled synthetic principals.
Compare the Agent's report produced by actual execution with the Host's
authorized report reference and content. Binding IDs, sequences, transport
envelope IDs, formatting, and internal storage layout are independent of the
business assertions unless a fixture fixes them. Validate exact payload bytes
in both directions. Compare request and order identity, applicable stages,
outcome, basis, and content across transports and across endpoint ledgers.

| Case | Operation | Evidence required |
| --- | --- | --- |
| Normal | Bring up a fresh authenticated duplex binding, submit the fixture once, and retrieve the formal result and exact report. | Correlated hello, sync, ready, preparation, admission, result, and authorized content. One durable order, one worker invocation, one report, `success`, `withoutWeb`, and `Word count: 3.`. |
| Lost first receipt | After the first complete Agent receipt is captured, drop it and close both directions. Cold-start the Host on its original journal and open a fresh authenticated channel. Allow the Agent's accepted order to finish while the Host is offline. | The Host has the persisted original request and input version without an order ID before reconnect. Recovery queries status by request alone, learns the original order, obtains its formal result and authorized report. Only one initial application submission and one effect. Repeat over both bindings. |
| Second interruption | Drop the correlated lookup response on the fresh connection and close it. | The Host retains the original intent as unresolved. Capture its observed budget and zero automated third connections or new submissions within the bounded observation period. |
| Agent cold restart | Kill the Agent after known durable acceptance and before returning a successful effect result. Run separately after a known durable effect with an interrupted delivery. Restart only from its real state. | Reconcile the same order. If the execution outcome is uncertain, preserve uncertainty without starting a second effect. Where the first effect is durable, recover its original result and report. Confirm worker invocation count and effect records. |
| Timed credit | Run the exact 256-byte prepared-input frame with the UTF-8 text `café`, legal JSON whitespace, and a 256-byte data window. Pause and resume Agent consumption independently of relay delivery. | Data ACK reaches zero credit, bounded control still progresses, and releasing ingress advertises 256 bytes without a new Host sequence. No second data frame can be sent while blocked. Framing bytes are outside data credit. |
| Delayed readiness | Establish a replacement channel and surface an original delayed ready that belongs to its predecessor. | The delayed readiness never opens the replacement. A fresh ready completes the new binding before the only admitted mutation. Compare channel/epoch evidence and ledger count. |
| Transport duplicate | Duplicate one captured application frame verbatim as deliberate transport delivery. If an endpoint can submit an authorized identical request in a separate case, observe that endpoint's own duplicate request. | A replayed sequence takes the applicable protocol rejection path with no second effect. An authorized repeat with a fresh sequence and identical intent returns the original decision. The operator never authors a second work request. |

## Cancellation and authority

Use the endpoints' verified cancellation scope. Inspect both ledgers and the
worker or report records after settlement. An acknowledgement, visible
revision, or terminal work stage alone does not establish cancellation
completion.

| Case | Operation | Evidence required |
| --- | --- | --- |
| Before admission | With no existing order, issue request-only cancellation. Lose its reply, then present late preparation and work under the same request. Recover with the same cancel ID. | One durable stopped tombstone, no prepared manifest, new order or dispatch; late messages recover the original stop. A visible incompatible reuse conflicts and an invisible binding behaves like an absent target. |
| After acceptance | Pause the admitted worker before the effect. Ask the Host to cancel. Hold stop confirmation across a status read, then let the worker acknowledge stopping. | Cancel intent is durable. While proof is missing the receipt is pending. Verified prevention produces stopped and the original order's terminal cancelled result. No committed report. |
| After completion | Let work and its report commit before requesting cancellation. | Already-terminal receipt has the original terminal stage. The existing result, reference and effect remain intact. |
| Lost cancellation receipt | Drop the first reply to an authorized cancellation. Reconnect and ask the Host to use the same immutable target and cancel ID. | One cancellation record, current cancellation decision and separately recovered work status and result. |
| Peer refusal | Use an unpaired peer in trusted enrollment and attempt the connection. | Both directions have zero PAP bytes. Record a refusal from the authentication boundary. A launch failure alone is unverified. |
| Capability and grant | Remove `work.submit` while retaining `chat.send`. Exercise the Host guard and, if supported, run a receiver negative with authorized preparation followed by a deliberately disallowed request. | Host guard emits no explicit work send. Receiver signals unsupported for failed negotiation or denied for missing current authority; zero orders and invocations. |
| Hidden and absent | Use an otherwise authorized read with an inaccessible version, then an absent version. Separately remove record lookup authority and compare existing and absent targets. | Correlated `unknown` bodies match for invisible and absent records in a valid scope. Both requests without lookup scope are denied consistently where a trusted response fits. Zero content bytes. |
| Revoked read | After delivery of `work.result`, revoke its grant in trusted fixture state before `work.read` admission or content delivery. | Close or correlated refusal and zero report bytes in either delivery path. The original authorized result remains in the Agent ledger. |

## Coordinator and executor evidence

Use separate authenticated Agent instances A, B and C with distinct state
directories and identities. The coordinator, executors and effect boundary
must participate through their actual admission and settlement paths. A local
ledger assertion or fixture-mutated decision alone cannot prove replacement.
When A, B and C run one implementation, the result covers distinct running
instances of that implementation.

| Case | Operation | Evidence required |
| --- | --- | --- |
| Replace a proved-unsent accepted executor | Let B durably accept A's assignment 1, then pause B before dispatch. Fence the old assignment at the coordinator and effect boundary, and obtain B's authenticated same-round unsent report. Commit one successor and send the corresponding assignment and work to C. Resume B's delayed send attempt. | Record B's acceptance, complete frozen membership, proof references resolved against B's ledger, one committed successor, C's assignment receipt and work acceptance. The effect boundary rejects B's old attempt and C executes exactly once. Reconcile effect and cost records by operation, assignment, executor, attempt, and charge reference. |
| Unknown or stale | Keep B's report unavailable after acceptance or deliver a prior-round report. In a separate case pause after a committed send whose result is uncertain. | No successor admission or dispatch. Record the still-held reservation and unresolved outcome. Reconcile authenticated evidence when it arrives, without a new send. A stale visible report cannot supply replacement proof. |
| Parent stop wins | Establish B's fence and unsent evidence, then record root stop before attempting to commit a successor. | Successor rejected and no C order, effect, or charge. Root remains pending until each known descendant is authoritatively closed. |
| Successor wins then parent stops | Commit C's exact successor binding, delay its assignment receipt and work delivery, and cancel the root. Reorder only recorded deliveries if supported by the fixture. | C is already a possible descendant. Its exact request gets a stop. Pending lasts until closure. Late assignment receipt cannot release work; late delegation recovers its matching stop. Validate zero post-stop effects and charges. |
| Old-child stop | Stop only B's old child while C's authorized successor remains active. | B's stop has no authority over C's work; C can execute once under its own grant. |
| Late effect and charge evidence | Let B cross the boundary once. Lose its evidence, then deliver the actual effect outcome and distinct synthetic charge after a stop or reconnect. | Reconcile both with original keys once. A charge has independent evidence. Definitive no-effect after sending does not establish unsent and does not authorize replacement. Check held and settled reservations without summing duplicate evidence. |

## Load and bounded faults

Use fresh state per run. Run the same small batch of 16 requests on each
available binding at concurrency 1 and 4, using the same synthetic text and
distinct request IDs. Repeat with a fixed 10 ms relay delay on the first
receipt and with an interrupted connection, where the adapter permits
equivalent scheduling. Record submitted, admitted, settled, and unresolved
counts, duplicates, latency per request, elapsed recovery and cancellation
time, and observed queued bytes. Keep the underlying timestamps and sample
counts. Treat unequal fixtures or missing instrumentation as limits on
comparison. The sample sizes and delays are test settings. The protocol
deadlines above are the only timing criteria.

Exercise process interruption and one-way loss independently, preserving the
direction affected and the last complete bytes observed. Test the profile
bounds for stalled credit, reserved control ingress and paged sync if the
delivered endpoints expose those paths. Record which faults advanced the
fixture clock and which encountered a wall-clock equipment timeout. Keep
every case's expected and observed assertion together, with separate
classification for specification ambiguity, implementation disparity, and
equipment limits.
