### Monitoring ([#6](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/6))

Run `python3 -m interop.chapters streams`. The fixture negotiates `monitor.read` with
`monitor:1` over anonymous pipes. The Agent grants the launcher-bound reader
two synthetic sources sharing the same run label. An existing hidden source
and a missing source both yield correlated `denied` responses. The Host
verifies that cancellation was unavailable in negotiation.

- **Confirmed events and topology.** The Host compares the direct and initial
  streaming snapshots for revision 1. The existing delegation edge produces
  no event. Native fixture actions record mailbox receipt and staging rollback.
  The Host checks their endpoints, order and stable IDs. It ignores an exact
  duplicate, checks the atomic removal of a module and its edge, and leaves
  revision 3 unchanged after a delta with a cyclic parent.
- **Backlog and recovery.** Delivery is paused at the subscription queue.
  The Agent advances native work from revision 3 through 7 with a two-delta
  queue, discards the overflow and sends `monitor.gap`. The Host preserves
  revision 3 until it opens a fresh pipe binding, rediscovers and acquires a
  revision-7 snapshot under a fresh subscription. It checks that the snapshot
  generates zero events and locally rejects a saved retired-epoch frame.
- **Source switch and unsubscribe.** While an old-source delta is in flight,
  the Host retires that projection. It rejects the late delivery, opens the
  other source's distinct topology, and observes only that source's executed
  event. The Agent acknowledges duplicate unsubscribe and advances work again
  with zero subscribers. A later direct read confirms completion.

This covers the first acceptance row in part. The cases exercise duplicate
delivery, invalid topology, rollback, removal and late delivery on source
switch. Live grant revocation and all ordering variants remain untested.
The second row is partial. The queue case stalls the delivery consumer at a
deterministic application boundary. SSE, actual pipe saturation, revocation
and stopping through a stalled transport remain untested. The third row is
partial. The observations cover read-only negotiation, stage provenance and
synthetic graph output. Production authentication, product UI and independent
product endpoints remain outside this fixture.
