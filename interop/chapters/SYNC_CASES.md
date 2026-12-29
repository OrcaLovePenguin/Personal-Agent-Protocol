## Storage transfer and credential custody

This PAP v0.1.0 exercise runs a Host and an Agent over the chapter runner's
pipe transport. It uses two synthetic ordinary byte strings and an opaque
synthetic vault item. The Host retains both ordinary versions as temporary
local files. The Agent persists staging, application decisions, and saved
versions in SQLite. Inspect the endpoint summaries from
`python3 -m interop.chapters sync_cases`, and add `--trace` for the frames.

- **Copy and readback.** The Agent rejects a bad digest. Valid staging alone
  produces `unknown` on application status. The Agent commits the copy and
  drops its response by closing the channel. The Host retains its original,
  reconnects, checks the original operation twice, rejects a substituted read
  receipt, and compares exact-version readback with the original bytes and
  stream binding.
- **Replay and divergence.** After database reopen, the identical replay
  returns the original receipt, and a replay with a different transfer
  identifier returns `conflict`. A put with an empty base against the saved
  head yields a durable conflict decision and keeps both inputs, one on each
  side.
- **Credential proxy.** Proxy use of an item outside the vault grant is
  denied. The allowed synthetic item runs one proxy action, a duplicate use
  runs no second one, and metadata-only status recovers the result. The proxy
  grant cannot submit or look up a vault change.

The fixture reopens the Agent's database within the same process between
bindings. The two endpoints run in separate processes. No credential value
exists in either fixture.
