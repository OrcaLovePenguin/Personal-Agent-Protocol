---
name: pap-integration
description: Plan, implement, or assess Personal Agent Protocol adapters for an existing Host app, a built-in or external Agent Harness, or either side of Agent-to-Agent delegation.
---

# Integrate with PAP

A Host is an app or environment through which a person interacts with an Agent. A Harness controls the work an Agent can perform and how it checks results. PAP describes what these participants can observe at their integration boundary. Use the draft references in this directory as one revision when mapping messages, identifiers, states, and evidence.

## Locate the boundary

1. Identify the role, the peer, and the operation the user authorized. Inspect the existing app or Harness from its normal entry points. Locate its input handling, permission checks, durable work records, execution boundary, result reporting, and recovery path as applicable. Cite the relevant files and entry points in the plan.
2. Read [common rules](references/core.md), then use the reading map below. Map existing types and states to the selected reference chapters, including what establishes a completed operation and which side can provide that evidence. Name any missing peer capability or open draft decision that prevents a mapping.
3. Propose the smallest adapter at the existing boundary. For a Host, connect input, work tracking, and recovery to the corresponding request and receipt. For an Agent, connect authorization, dispatch, and durable outcome lookup to the Harness that already owns those decisions. Apply the same observable behavior to built-in and external Agents. For delegation, map the requester and receiver independently, including how the receiver enforces the delegated scope and how the requester checks the returned outcome.
4. Keep the user's existing permission and data boundaries. Planning and local verification within the requested scope can proceed. Stop before enabling a service, connecting a live peer, using real data, or changing permissions or a public contract unless the user has authorized that action. Surface specification gaps instead of filling them with new protocol behavior.

## Read for the operation

| When | Read |
| --- | --- |
| First Host–Agent integration | [Walkthrough](references/walkthrough.md), [input](references/input.md), and [work](references/work.md) |
| Sending or accepting delegated work | [Delegation](references/delegation.md) and [offline authority at the effect boundary](references/core.md#offline-delegated-work) |
| Monitoring work across a participant boundary | [Monitoring](references/monitoring.md) |
| Choosing what to display in the Host | [Presentation](references/presentation.md) |
| Delivering a report | [Reporting](references/reporting.md) |
| Synchronizing across devices | [Sync](references/sync.md) |
| Exchanging voice input or output | [Voice](references/voice.md) |

## Verify and report

For two independent adapters, start with the [optional synthetic conformance profile](references/core.md#optional-synthetic-conformance-profile) and the [fixture](references/walkthrough.md#conformance-fixture). They supply verified test identities, a fixed binding, byte limits, and the same interruption case for both adapters.

Use the portable [shared review vectors](references/cases.json) as canonical behavioral examples to replay and compare. See [Replay shared review vectors](references/walkthrough.md#replay-shared-review-vectors). Use the chapters for wire grammar.

Pair each implemented scenario with the peer's expected messages and states. Include a success case and the relevant rejection or interruption case. For each, record the PAP draft revision separately from the implementation version, the participating roles, the expected and observed outcome, the forbidden side effect, and the evidence that would demonstrate it. Use original request and work identity when checking recovery. Compare program-internal and external paths where both are in scope.

Label evidence as a worked example, a controlled check, or a run with both implementations. Include checks you could not run, unsupported capabilities, and unresolved draft decisions. Ground a conformance claim in the scenarios actually verified.

## Example requests

- “Inspect this Host and propose an adapter for submitting work and recovering the original receipt after an interruption. Point to the existing entry points and give me the acceptance cases.”
- “Map my Harness to the PAP Agent side for a built-in or external connection. Identify how it will check authorization, prevent a second execution after reconnect, and record evidence.”
- “Compare these two Agents as delegation requester and receiver. Trace cancellation before receipt and report what evidence each side can produce.”
