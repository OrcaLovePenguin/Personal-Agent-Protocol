# Personal Agent Protocol

Personal Agent Protocol (PAP) aims to let independently developed Hosts and Agents interoperate. A Host is an application or environment that supports interaction with an Agent, such as a native app. PAP covers Host-to-Agent and Agent-to-Agent interactions. The same operation should mean the same thing for built-in and external Agents.

PAP focuses on behavior that participants can observe. Implementers choose their own interfaces, models, tools, and execution methods. Using or implementing PAP requires no Apple developer account. Tool publishers handle any signing required to distribute their tools.

The integration guide is a draft for implementers. Use it to plan an adapter or compare two implementations against the same scenarios. A usable release is still pending.

For example, a Host can submit a word-count request to an Agent. If the connection drops before the first receipt, the Host can recover the original order and read its result. The [walkthrough](skills/pap-integration/references/walkthrough.md) traces that exchange from both sides. The optional [synthetic conformance profile](skills/pap-integration/references/core.md#optional-synthetic-conformance-profile) lets two implementers exercise the same cases using anonymous pipes or in-process queues.

## Choose your integration path

| Your role | Where to start |
| --- | --- |
| Host developer | Follow the Host side of the [walkthrough](skills/pap-integration/references/walkthrough.md). Map user input to a request and recover its original outcome after an interruption. |
| Built-in or external Agent developer | Follow the Agent side of the [walkthrough](skills/pap-integration/references/walkthrough.md). Validate the request at your Harness boundary, run the authorized work, and return evidence for its outcome. A Harness controls what its Agent can do and how it checks results. |
| Agent delegating to or receiving from another Agent | Start with the [common rules](skills/pap-integration/references/core.md), then read [delegation](skills/pap-integration/references/delegation.md) for both sides, including cancellation before receipt. |

The [PAP integration Skill](skills/pap-integration/SKILL.md) guides developer agents through inspecting an existing app or Harness, proposing the smallest adapter, and checking conformance. The Skill and its references travel together as a single directory.

## Protocol chapters

- Start with [control](skills/pap-integration/references/core.md), [input](skills/pap-integration/references/input.md), and [work](skills/pap-integration/references/work.md) for pairing, submission, and result recovery.
- Read [delegation](skills/pap-integration/references/delegation.md) and [monitoring](skills/pap-integration/references/monitoring.md) for cross-Agent work and progress. Check [offline limits](skills/pap-integration/references/core.md#offline-delegated-work) before allowing any delegated work during a partition.
- For specific capabilities, read [presentation](skills/pap-integration/references/presentation.md), [reporting](skills/pap-integration/references/reporting.md), [sync](skills/pap-integration/references/sync.md), or [voice](skills/pap-integration/references/voice.md).

## Compatibility

PAP uses Semantic Versioning (SemVer) for its interoperability commitments. Implementations can version independently. Draft versions use `0.y.z` and document compatibility and migration for each version. Starting at `1.0.0`, a breaking interoperability change increments the major version, a backward-compatible addition of optional capabilities increments the minor version, and a correction that preserves existing commitments increments the patch version.

## Interoperability and verification

Use the [interop guide](interop/README.md) to run the frozen Host and Agent and compare the [revised results](interop/revised.md). The [pinned verification guide](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/7c7b34d5107deeb6a18d72323949976a2a922574/verification/README.md) explains the bounded models and how to replay their counterexamples. After integration, the local guide and models live under `verification/`.

## Contributing

Search the [issue tracker](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues) before opening a proposal or bug report. For a proposal, describe the participants, what they need to accomplish, the expected result, and any behavior that must be ruled out. For a bug, include the affected version, steps you can share publicly, and what happened.

You can also open a pull request. Link the relevant issue and show how you checked the change. Only the project owner or explicitly trusted delegates may approve official merges and releases. See the [architecture issue](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/1) for scope decisions and [AGENTS.md](AGENTS.md) for the contribution workflow.

## License

This repository is licensed under the [Apache License 2.0](LICENSE).
