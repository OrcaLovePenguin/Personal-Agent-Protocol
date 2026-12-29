# Contributing to Personal Agent Protocol

Personal Agent Protocol (PAP) defines observable interoperability behavior between a Host and an Agent or between two Agents. A Host can be a native app or another environment that supports interaction with an Agent. Check the [architecture issue](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/1) for scope and compatibility decisions and the [architecture responsibility issue](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/3) for who coordinates the work.

## Work and review

- Discuss work in the relevant issue. After the initial repository setup, use one writer per work item and a short-lived branch. Submit changes to `main` through a pull request that links the issue, includes verification evidence, and records open decisions.
- Match review to risk. Review documentation for accuracy, clarity, and working links. For specification changes, independently review the observable behavior, responsibility boundaries, and compatibility evidence before approval.
- The project owner sets direction and approves changes to the public contract, access, and release policy. Only the project owner or explicitly trusted delegates may approve official merges and releases.

## Compatibility evidence

For a specification change, identify the affected participants, operations, and versions. Show how existing implementations are affected, and use the same scenarios to check expected behavior for built-in and external Agents where applicable. Distinguish expected behavior from results verified with implementations. Explain any migration required and justify the compatibility classification against the versioning policy in [README.md](README.md). Keep affected documentation in step with the specification.
