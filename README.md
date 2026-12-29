# Personal Agent Protocol

Personal Agent Protocol (PAP) aims to let independently developed Hosts and Agents interoperate. A Host is an application or environment that supports interaction with an Agent, such as a native app. PAP covers Host-to-Agent and Agent-to-Agent interactions. The same operation should mean the same thing for built-in and external Agents.

PAP focuses on behavior that participants can observe. Implementers choose their own interfaces, models, tools, and execution methods. Using or implementing PAP requires no Apple developer account. Tool publishers handle any signing required to distribute their tools.

PAP is in early development. There is no usable specification or release yet. The first goal is for third-party developers to use the specification and a tutorial to connect their own Harness, which controls what their Agent can do and how it checks results, to a Host or another Agent. They should be able to tell what a request authorizes, what result to expect, and why an operation failed.

## Compatibility

PAP uses Semantic Versioning (SemVer) for its interoperability commitments. Implementations can version independently. Draft versions use `0.y.z` and document compatibility and migration for each version. Starting at `1.0.0`, a breaking interoperability change increments the major version, a backward-compatible addition of optional capabilities increments the minor version, and a correction that preserves existing commitments increments the patch version.

## Interoperability and verification

Use the [interop guide](interop/README.md) to run the frozen Host and Agent and compare the [revised results](interop/revised.md). The [pinned verification guide](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/blob/7c7b34d5107deeb6a18d72323949976a2a922574/verification/README.md) explains the bounded models and how to replay their counterexamples. After integration, the local guide and models live under `verification/`.

## Contributing

Search the [issue tracker](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues) before opening a proposal or bug report. For a proposal, describe the participants, what they need to accomplish, the expected result, and any behavior that must be ruled out. For a bug, include the affected version, steps you can share publicly, and what happened.

You can also open a pull request. Link the relevant issue and show how you checked the change. Only the project owner or explicitly trusted delegates may approve official merges and releases. See the [architecture issue](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/1) for scope decisions and [AGENTS.md](AGENTS.md) for the contribution workflow.
