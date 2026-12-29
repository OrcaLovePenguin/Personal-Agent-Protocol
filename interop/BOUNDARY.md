# PAP Host–Agent boundary acceptance

The revised pair passed all seven cases against PAP #14 revision `221f2684bb82db918af95922de0ac93fa9a08c3f`. The original pair passed five against that target. The two differences concern the exact manifest proof required for `chat.send` to recover an earlier stop. The original supplied text at `5687223bf809a38c8f9098e9485cb9021c0d0c54` allowed a matching `chat.send` to recover the stop before manifest lookup. The 5/7 count compares against the revised target.

| Case | Original pair | Revised pair |
| --- | --- | --- |
| Early stop, late prepare and no retained intent proof | A fresh stock Host submitted a late prepare and received the original correlated `stopped` receipt without sending `chat.send`. Separate Host session requests with no retained manifest recovered the stop before and after that prepare, including with a different input version. The last three responses fail the revised rule. | Same stock Host preparation behavior. All three direct requests returned correlated `error` with exactly `{"code":"unknown"}`. Authorized request-only status recovered the original stop. Both pairs preserved one durable stop and created zero manifests, orders or invocations. |
| Retained exact manifest | The real Host prepared explicit work, its preparation reply was withheld, and a fresh Host cancelled before work admission. The exact, wrong-version and wrong-reference session requests each recovered `stopped`. The wrong-version and wrong-reference responses fail the revised rule. | The exact pair recovered the original `stopped` receipt. Wrong version and wrong reference returned only correlated `unknown`. Both pairs preserved the one prepared manifest and allocated zero orders. |
| Hidden and absent records | Same as revised. | The stock Host generated and read the report. A separately initialized current grant with read permission in another scope gave the same exact correlated `unknown` body for inaccessible and absent content. Result queries gave the same refusal. Without lookup permission, both read targets got the same exact correlated `denied` body. No negative query returned content. The original order and its one invocation remained intact. |
| Crossed logical dial | Same as revised. | Agent refused a reverse dial while the correctly elected Host was waiting. With the Host endpoint ordered higher, its launcher explicitly refused the elected-dialer topology. Both invalid configurations emitted zero PAP bytes and allocated zero epochs. An elected control exchange emitted two hellos and allocated one epoch. |
| One full data allowance | Native Host stall took 504 ms. | Native Host stall took 500 ms. Both pairs sent a 256-byte `input.prepare`, applied the Agent's real zero-credit ACK, carried a successful `work.cancel` while full and held a second data frame until native timeout. |
| Both send allowances full | Same as revised. | A native 233-byte report response filled the Agent's send allowance. While the Host withheld receive, its native 256-byte prepare filled Agent ingress and elicited a captured zero-credit ACK before the Host ACKed the report. During that overlap the Host sent an exempt stop. Both original correlated replies arrived. One prior legitimate report invocation remained, with zero orders for the paused input. |
| Sixteenth and seventeenth queued controls | The seventeenth timed out after 252 ms. | The seventeenth timed out after 251 ms. At the Agent's advertised zero credit, the queue held 16 native negotiated stop envelopes in FIFO order while the operator held the Agent consumer. The seventeenth hit the native Host adapter's queue deadline and did not advance the sequence beyond 20. The operator retired the binding without delivering the held slice. |

The positive late preparation and report use the stock Host CLI. Arbitrary negative lookup and submission tuples use the original Host `Session.request()` with the unmodified Host fixture guard, journal, open/receive state machine, encoding and reply correlation. Flow-control scheduling also uses the original Host `Session.send()` and `receive()` after negotiation. The original Agent services all requests. Read authorization fixtures were initialized before traffic using the original Agent CLI. Relays forward the original frames, and the lost preparation control drops one complete frame. Local event barriers schedule the synthetic consumer and never supply protocol messages.

The simultaneous-full case measures sender credit, with the original report present in the pipe until native Host receive. The Host adapter has no delayed application ingress consumer. The 16-frame case measures the native queue transport's slot bound for this direction. Independent reserved ingress allocation, the 65,536-byte boundary and sustained bilateral application-ingress saturation remain unverified.

## Reproduce

Use Python 3.10+ both for the runner and endpoints. Run these commands
from an integration checkout containing `interop/boundary.py`. Extract the
pinned driver and revised pair together. Extract the original pair separately
so both runs use identical observer code.

```sh
scratch=$(mktemp -d)
mkdir "$scratch/original-input" "$scratch/revised-input"
git archive 427244f48cb1b3c762982671db9342e4ff7b9c57 \
  interop/host interop/agent interop/host.first.sha256 interop/agent.first.sha256 \
  | tar -x -C "$scratch/original-input"
git archive 73d7e9931a4e89554f58e151ab4cd45a2fce79b8 \
  interop/relay.py interop/host-agent/run.py interop/host interop/agent \
  interop/host.second.sha256 interop/agent.second.sha256 \
  | tar -x -C "$scratch/revised-input"
original="$scratch/original-input/interop"
revised="$scratch/revised-input/interop"
shasum -a 256 "$revised/host-agent/run.py" "$revised/relay.py"

python3 -I -B interop/boundary.py --interop "$revised" --scratch "$scratch/original-run" \
  --host "$original/host" --host-manifest "$original/host.first.sha256" \
  --agent "$original/agent" --agent-manifest "$original/agent.first.sha256"
python3 -I -B interop/boundary.py --interop "$revised" --scratch "$scratch/revised-run" \
  --host "$revised/host" --host-manifest "$revised/host.second.sha256" \
  --agent "$revised/agent" --agent-manifest "$revised/agent.second.sha256"
```

The original invocation exits 1 because the two preserved comparisons against `221f268` fail. These runs used Python 3.15.2 on arm64 Darwin. Observer-only timing values are single-run measurements.

| Verified SHA-256 | Digest |
| --- | --- |
| Original Host manifest | `ee9b871aa2a81c1ed801ff3f655e192e6afb42f24e9ab6ef19c0b64a326eb827` |
| Original Agent manifest | `92b3e04f4df28cdffef6e3fe0c79806fe9588f54e846d18dae8dd10d1020f680` |
| Revised Host manifest | `2269122e05c3abff15ca73117ca12526e47652be53fd5d2b12a8f68cc34dcdeb` |
| Revised Agent manifest | `f815f652eff9ee65bc75f6a9cb111694161d1cd676f9c4035fff657f4fec1676` |
| Independent `boundary.py` | `2f53d4d8fa69c425670e103b3277d3d8ede2a04ec0ce42c6c53952baa1370791` |
| Reused `relay.py` | `23477500f7bd7d1e411a3faac15363cd66bc4c27d92422f567b301ceeab1273e` |
| Reused `host-agent/run.py` | `4ac4b3afb891e66d7e6008f0d7c9a709c3aa6c3c1313d41a8e7ec3a70bcd94a2` |

The [boundary evidence archive](boundary-evidence.zip) records each case verdict, byte count, raw-frame SHA-256, direction and correlation. The [initial credit evidence archive](boundary-credit-first.zip) preserves the two original failed verdicts, endpoint diagnostics, ledger observations, and all 20 raw frames from those cases. Both verdicts came from an ordering assertion the first driver did not enforce. The Host logged sending the stop before receiving the zero-credit ACK. It received both the ACK and the correlated stop receipt, and a second data frame remained blocked. The corrected ordering waits for the Host to apply the actual ACK before sending the stop.
