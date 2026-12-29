# Complete input and formal work in two processes

[Input § transfer](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/10) and [Work § recovery](https://github.com/OrcaLovePenguin/Personal-Agent-Protocol/issues/4) share this executable scenario. Run `python3 -m interop.chapters` from the repository root and inspect the `work_report` summary. The scenario runs three independent Host–Agent process pairs to isolate an interruption during upload, work admission, and follow-up admission.

The Host submits one inline Traditional Chinese and English prompt with two ordered UTF-8 dispatch records. The Agent stores the prepared manifest, accepts byte chunks, checks complete length and SHA-256, and computes day totals from the transferred records. The first attachment splits inside a Chinese character. A dropped receipt forces the Host to reconnect and ask for the current byte offset before continuing. An identical replay preserves the offset. A changed replay returns `conflict`. A future-offset chunk, premature commit and premature admission return `gap`. A separate complete transfer with a false SHA-256 is refused at commit with `invalid`. The status lookup before complete admission returns only `unknown`.

The completed order records a formal `withoutWeb` result. The Host then repeats the identical admitted submission and receives the original receipt. The Host independently resolves its report and both evidence objects, and checks that the cited records match the original attachments. A separate follow-up request targets the original work pair and computes the location with the greatest increase. An identical repeat of the follow-up returns its original receipt. The Host reads the answer using its scoped answer reference. The Agent rejects an unrelated answer request ID. A local policy change in the fixture then hides the work. The hidden and absent result requests both produce exactly `{"code":"unknown"}`, and the report read and follow-up status lookup return `unknown`.

For each interruption the Agent saves its ledger, closes the original pipe before releasing its receipt, then drops its in-memory ledger and reloads the saved one on a fresh binding. The Host observes the failed receive and sends only the corresponding status lookup first. The summary reports two process IDs through the trace assertions, distinct epochs, the first application request on the new binding, exact attachment byte counts, one order and one work execution, and one follow-up and one answer computation in each isolated run. The admission attempt during incomplete transfer never allocates work.

This is a local single-pair fixture with a fixed synthetic source format and a scoped disclosure policy. It exercises actual channel replacement and reload in the same Agent process.

## Fixture limits

Only the paired scripts call this code, and it departs from the specification in these ways:

- After a digest failure, `transfer.status` reports `state: "unusable"`, which [input](../../skills/pap-integration/references/input.md) does not allow. No scenario asks for it.
- Extra body members on `work.read` and `transfer.commit` are accepted, although [core](../../skills/pap-integration/references/core.md) requires closed bodies.
- Other malformed input, such as a missing member or bad base64, can end the Agent process instead of returning a refusal.
