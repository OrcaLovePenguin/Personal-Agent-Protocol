# Shared behavioral examples

Run the examples from a checkout containing the verification package and point
it to the [pinned protocol reference file](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/5687223bf809a38c8f9098e9485cb9021c0d0c54/skills/pap-integration/references/cases.json).

```sh
python3 -m verification.cases path/to/spec-checkout/skills/pap-integration/references/cases.json
PAP_CASES_FIXTURE=path/to/spec-checkout/skills/pap-integration/references/cases.json \
  python3 -m unittest verification.test_cases
```

The JSON in the protocol references is the source of expected behavior.
The verifier keeps an allowlist of required scenarios and maps their semantic
events to nominal model transitions. It checks the unavailable events at the
end of each trace and compares the projected facts against the fixture using
their JSON types. A missing scenario, changed outcome, or enabled prohibited
event fails the command. Rule links resolve relative to the JSON file.

| Scenario | Model replay and observations |
| --- | --- |
| `request-key-cross-kind` | Both `work-request-namespace` and `input-admission` replay the same actions and check the same three facts. The first observes the pinned slot and its disposition. The second observes the original manifest, staged manifests, and count of orders. The runner's tests force each model's independent cross-kind mutation and require it to fail. |
| `cancel-before-admission` | `work-request-namespace` records an authorized early stop and checks that a matching late admission is stopped and has no runnable slot. |
| `unknown-assignment-cannot-replace` | `lost-delegation-assignment` loses the submitted message and reconnects. An unknown lookup leaves replacement disabled. |
| `admitted-assignment-replaced-after-fence` | `lost-delegation-assignment` recovers an admitted order with a missing receipt, then observes replacement after same-round unsent evidence and checks that the old executor cannot dispatch. |
| `root-cancel-fences-before-relay` | `delegation-cancellation` checks that an admitted grandchild cannot dispatch after the root fence, even before relay, and that pending descendants prohibit root confirmation. |
| `root-cancel-after-descendant-proof` | The same model relays the stop down each branch, confirms descendants, then confirms the root. |
| `stale-report-confirmation-after-handback` | `desktop-work-reporting` preserves the local draft while retiring its earlier confirmation when the presenter changes and returns. |
| `fresh-report-confirmation-after-handback` | The same model accepts an explicit new confirmation and records the authorized external submission. |
| `partial-artifact-status-after-handback` | `host-artifacts` checks that durable storage survives authority expiry while an uncommitted, queued display supplies no presented receipt. |
| `stored-and-presented-artifact-status` | The same model observes separate stored and presented receipts once both storage and authorized display have completed. |
| `presenter-returns-with-old-offer` | `host-desktop` rejects a queued proposal under the original offer after another presenter held authority and the first returned. |
| `partial-transfer-receipt-lost` | `input-transfer` reauthenticates with a partially received text transfer and checks the persisted offset and the admission gate. |

In `partial-artifact-status-after-handback`, the old queued display never
commits. [The lost-observation model](INTEROP.md#partial-receipt-replay)
covers a different history in which the native commit occurred but its
evidence is missing. With independently verified storage, that lookup returns
correlated `artifact.status` with `stored: true` and `presentation: "unknown"`.
If storage also cannot be verified, it returns a correlated `unknown` error.

These are portable action and outcome examples with synthetic identities.
The modeling adapter chooses those identities and interprets event nouns.
The fixtures do not specify a wire grammar, authentication procedure or
concrete retries, and replay does not exercise real persistence or two
deployed peers. Exhaustive properties and native implementation evidence
have separate checks.
