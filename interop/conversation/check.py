"""Run every conversation case, then show that each one catches a defect.

One run at a time. The sealed reference programs implement only part of a
conversation, so most of their cases are UNSUPPORTED, which is not a pass. The
rest is shown with the two test doubles and the mirror, which check the cases
and the checker and are not conformance evidence.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SEALED = HERE.parent
sys.path.insert(0, str(SEALED / "work_path"))
from peer import CASE_SECONDS, INCONCLUSIVE, UNSUPPORTED

# Every other case and role must be reported UNSUPPORTED by the sealed programs.
SEALED_PASS = {(case, "agent") for case in (
    "sentence-taken-in", "prepared-is-not-admitted", "conversation-not-granted", "reply-intent-starts-no-work",
    "identical-prepare", "changed-content-same-id", "new-revision-after-admission", "crossed-revisions-first-wins",
    "reply-id-reused-as-work", "lost-acceptance", "lost-final", "quote-unavailable")}

# (case, meaning, file, original text, replacement) on a copy of the sealed Agent
SEALED_DEFECTS = [
    ("changed-content-same-id", "changed content replaces the admitted revision", "domain.py",
     'require(old in (None, obj), "conflict")\n        slot["manifests"]', 'slot["manifests"]'),
    ("crossed-revisions-first-wins", "a second revision is admitted", "domain.py",
     'require(slot.get("intent") in (None, obj), "conflict")\n        if slot["kind"] == "reply":\n'
     '            if "intent" not in slot:', 'if slot["kind"] == "reply":\n            if True:'),
    ("sentence-taken-in", "the answer miscounts", "domain.py",
     'len(manifest["content"]["text"].split())\n            return', 'len(manifest["content"]["text"])\n            return'),
]

# (case, role, meaning, fault of the test double)
FAULTS = [
    ("sentence-taken-in", "agent", "output before the sentence is submitted", "answer-before-admission"),
    ("sentence-taken-in", "host", "the answer is not shown", "drops-answer"),
    ("sentence-taken-in", "agent", "a polled acceptance names another request", "poll-names-another"),
    ("prepared-is-not-admitted", "agent", "a lookup admits the sentence", "admit-on-status"),
    ("conversation-not-granted", "agent", "the missing permission is ignored", "ignore-permission"),
    ("reply-intent-starts-no-work", "agent", "a reply creates an order", "reply-makes-work"),
    ("reply-intent-starts-no-work", "agent", "a reply creates an order it does not record", "hidden-order"),
    ("deltas-then-final", "agent", "a delta number is skipped", "delta-gap"),
    ("deltas-then-final", "agent", "a delta follows the final", "delta-after-final"),
    ("deltas-then-final", "host", "the first piece is kept as the answer", "shows-partial-as-complete"),
    ("deltas-then-final", "host", "a delta after the final changes the answer", "appends-late-delta"),
    ("final-without-deltas", "host", "waits for deltas", "waits-for-deltas"),
    ("duplicate-delta-applied-once", "host", "a repeated delta is appended", "appends-duplicates"),
    ("missing-delta-recovered", "host", "pieces are joined over a gap", "appends-over-gap"),
    ("missing-delta-recovered", "host", "no lookup after a gap", "no-lookup-on-gap"),
    ("missing-delta-recovered", "host", "the sentence is sent again after a gap", "resends-on-gap"),
    ("large-final-paged", "agent", "a shortened answer is the final", "truncate-large"),
    ("large-final-paged", "agent", "a page declares another total", "page-wrong-total"),
    ("large-final-paged", "host", "the first page is shown as complete", "shows-truncated"),
    ("stop-after-final", "agent", "a late stop rewrites the final", "stop-rewrites-final"),
    ("stop-after-final", "host", "a finished reply is marked stopped", "marks-stopped"),
    ("stop-repeated", "agent", "a repeated stop is answered differently", "stop-replay-changes"),
    ("stop-repeated", "agent", "the generator keeps running after the stop", "generator-survives-stop"),
    ("stop-unknown-request", "agent", "an unknown request is acknowledged", "stop-unknown-ok"),
    ("stop-leaves-work", "agent", "stopping a reply cancels work", "stop-cancels-work"),
    ("stop-leaves-work", "host", "stopping a reply sends work.cancel", "stop-cancels-work"),
    ("identical-prepare", "agent", "the identical preparation is refused", "prepare-not-idempotent"),
    ("duplicate-send-while-answering", "agent", "a second generation", "duplicate-generates"),
    ("changed-content-same-id", "agent", "changed content is accepted", "accept-changed"),
    ("new-revision-after-admission", "agent", "a newer revision is admitted too", "admit-second-revision"),
    ("crossed-revisions-first-wins", "agent", "the newest preparation wins", "latest-revision-wins"),
    ("reply-id-reused-as-work", "agent", "the reply's ID takes work", "reuse-allowed"),
    ("lost-acceptance", "agent", "the admission is only in memory", "memory-only"),
    ("lost-acceptance", "host", "the sentence is sent again after a restart", "resends-after-restart"),
    ("lost-acceptance", "host", "no lookup after a restart", "no-lookup-after-restart"),
    ("lost-final", "agent", "a lookup generates again", "regenerate-on-lookup"),
    ("lost-final", "host", "no lookup after a restart", "no-lookup-after-restart"),
    ("status-while-answering", "agent", "a partial reply is returned as final", "final-while-answering"),
    ("paged-read-interrupted", "agent", "a new channel serves a middle page", "resume-any-offset"),
    ("paged-read-interrupted", "host", "the read resumes at the old offset", "resumes-old-offset"),
    ("quote-unavailable", "agent", "an unresolved quote is accepted", "quote-admitted"),
    ("answer-fails-after-acceptance", "agent", "a failure is reported completed", "fail-as-completed"),
    ("answer-fails-after-acceptance", "host", "a failure is shown completed", "failed-shown-completed"),
    ("failure-recovered", "agent", "a lookup retries the model", "retry-after-failure"),
    ("failure-recovered", "host", "the failed sentence is sent again", "resends-failed"),
    ("busy-before-acceptance", "host", "leaves before the busy arrives", "closes-after-send"),
    ("stop-after-final", "host", "leaves before the stop is acknowledged", "closes-after-stop"),
    ("stop-leaves-work", "host", "leaves before the stop is acknowledged", "closes-after-stop"),
    ("conversation-not-granted", "agent", "leaves before the sentence to refuse", "closes-before-refusal"),
    ("busy-before-acceptance", "agent", "busy is answered but the sentence admitted", "busy-but-admits"),
    ("busy-before-acceptance", "host", "a refused sentence is shown as taken in", "shows-accepted-on-busy"),
    ("busy-before-acceptance", "host", "a new request is sent without the user", "new-request-after-busy"),
    ("long-text", "agent", "the transferred text is ignored", "ignore-transfer-content"),
    ("long-text", "host", "other bytes are sent", "corrupts-bytes"),
    ("sentence-with-two-attachments", "agent", "attachments are ignored", "ignore-attachments"),
    ("sentence-with-two-attachments", "host", "one attachment is left out", "drops-second-attachment"),
    ("upload-interrupted", "agent", "stored bytes are forgotten", "forget-staged"),
    ("upload-interrupted", "agent", "changed bytes are accepted", "accept-changed-bytes"),
    ("upload-interrupted", "host", "the upload resumes without asking", "no-status-before-resume"),
    ("upload-interrupted", "host", "the returned offset is ignored", "ignores-resume-offset"),
    ("send-before-commit", "agent", "an uncommitted transfer is admitted", "admit-uncommitted"),
    ("digest-mismatch", "agent", "the digest is not checked", "no-digest-check"),
    ("send-after-transfer-cancel", "agent", "a cancelled transfer is admitted", "cancel-ignored"),
]

# Every wrong shape of a final's content, where a failure and a stop leave the content open.
FAULTS += [(case, "agent", f"final content of the wrong shape, {fault}", fault)
           for case in ("answer-fails-after-acceptance", "stop-repeated")
           for fault in ("notice-negative", "notice-leading-zero", "notice-number", "notice-no-count",
                         "notice-extra-member", "text-number")]

# Faults the peer sees only as silence, where the text sets no time: neither failed nor passed.
INCONCLUSIVE_FAULTS = {
    ("missing-delta-recovered", "host", "no-lookup-on-gap"),
    ("lost-acceptance", "host", "no-lookup-after-restart"),
    ("lost-final", "host", "no-lookup-after-restart"),
}
# The program ends the channel before reading what the case tests: any result but a pass.
NEVER_PASS = {"closes-after-send", "closes-after-stop", "closes-before-refusal"}

# (role, variant of the test double, cases that must still pass). "push-reply-to" is also set for a Host.
VARIANTS = [
    ("agent", "no-push", ["sentence-taken-in", "lost-final", "stop-after-final", "large-final-paged",
                          "answer-fails-after-acceptance"]),
    ("agent", "push-reply-to", ["sentence-taken-in", "deltas-then-final"]),
    ("agent", "coalesced", ["deltas-then-final", "large-final-paged"]),
    ("agent", "no-delta", ["deltas-then-final"]),
    ("agent", "slow-start", ["duplicate-send-while-answering", "status-while-answering", "stop-repeated",
                             "stop-leaves-work"]),
    ("agent", "denied", ["conversation-not-granted"]),
    ("agent", "late-conflict", ["new-revision-after-admission"]),
    ("agent", "queued-pieces", ["sentence-taken-in", "deltas-then-final", "stop-after-final"]),
    ("agent", "piece-after-stopped", ["stop-repeated", "stop-leaves-work"]),
    ("host", "no-partials", ["deltas-then-final", "duplicate-delta-applied-once", "missing-delta-recovered"]),
    ("host", "extra-status", ["sentence-taken-in", "lost-final"]),
    ("host", "lookup-direct", ["lost-acceptance", "lost-final", "failure-recovered"]),
    ("host", "resend-after-busy", ["busy-before-acceptance"]),
    ("host", "small-chunks", ["long-text", "upload-interrupted"]),
    ("host", "early-send", ["long-text"]),
    ("host", "direct-page", ["paged-read-interrupted"]),
    ("host", "large-page", ["large-final-paged", "paged-read-interrupted"]),
    ("host", "lookup-after-stop", ["stop-leaves-work"]),
]
HOST_PUSH_REPLY_TO = ["sentence-taken-in", "deltas-then-final", "large-final-paged", "stop-after-final"]


def run(case, role, program, **environment):
    done = subprocess.run(
        [sys.executable, "-B", str(HERE / "chat_peer.py"), case, "--testing", role, "--program", program],
        capture_output=True, text=True, timeout=CASE_SECONDS + 30, env=dict(os.environ, **environment),
    )
    return done.returncode, done.stdout.strip()


def command(script, *arguments):
    return " ".join([f"'{sys.executable}' -B '{script}'", *arguments])


def double(role, *arguments):
    return command(HERE / f"{role}_double.py", *arguments)


def sealed(role, source=None):
    script = HERE / "sealed_agent.py" if role == "agent" else SEALED / "work_path" / "sealed_host.py"
    return command(script, f"--source '{source}'") if source else command(script)


def run_changed(case, name, original, replacement):
    with tempfile.TemporaryDirectory(prefix="pap-defect-") as directory:
        copy = Path(directory) / "agent"
        shutil.copytree(SEALED / "agent", copy)
        text = (copy / name).read_text()
        if text.count(original) != 1:
            return None, f"the replaced text for {case} no longer matches {name}"
        (copy / name).write_text(text.replace(original, replacement))
        return run(case, "agent", sealed("agent", copy))


def report(good, line, failures, status):
    print(line, flush=True)
    if not good:
        (failures[1] if status == INCONCLUSIVE else failures[0]).append(line)


def expect_pass(label, result, failures):
    status, output = result
    report(status == 0, f"{label}: {output}", failures, status)


def expect_caught(label, result, failures, wanted=(1,)):
    status, output = result
    word = "MISSED" if status not in wanted else "caught" if status == 1 else "left inconclusive"
    report(status in wanted, f"{label} {word}: {output}", failures, status)


def main():
    failures = [], []  # unexpected, inconclusive
    document = json.loads((HERE / "cases.json").read_text())
    cases = [(case["id"], role) for case in document["cases"] for role in case["roles"]]

    print("== sealed programs")
    for case, role in cases:
        status, output = run(case, role, sealed(role))
        report(status == (0 if (case, role) in SEALED_PASS else UNSUPPORTED), output, failures, status)

    print("== broken copies of the sealed Agent")
    for case, meaning, *replacement in SEALED_DEFECTS:
        expect_caught(meaning, run_changed(case, *replacement), failures)

    print("== test doubles")
    for case, role in cases:
        expect_pass("double", run(case, role, double(role)), failures)

    print("== broken test doubles")
    for one in sorted(set(cases) - {(case, role) for case, role, *_ in FAULTS}):
        report(False, f"no broken variant for {one}", failures, None)
    for case, role, meaning, fault in FAULTS:
        wanted = ((INCONCLUSIVE,) if (case, role, fault) in INCONCLUSIVE_FAULTS
                  else (1, INCONCLUSIVE) if fault in NEVER_PASS else (1,))
        expect_caught(meaning, run(case, role, double(role, "--fault", fault)), failures, wanted)

    print("== conforming variants of the test doubles")
    for role, variant, names in VARIANTS:
        for case in names:
            expect_pass(f"accepted variant {variant}", run(case, role, double(role, "--variant", variant)), failures)
    for case in HOST_PUSH_REPLY_TO:
        expect_pass("accepted: output pushed with replyTo",
                    run(case, "host", double("host"), PAP_PUSH_REPLY_TO="1"), failures)

    print("== checker self-test against chat_mirror.py (not conformance evidence)")
    for case, role in cases:
        program = command(HERE / "chat_mirror.py", f"--case {case} --role {role}")
        expect_pass("self-test", run(case, role, program), failures)

    unexpected, inconclusive = map(len, failures)
    print(f"{unexpected} unexpected result(s), {inconclusive} inconclusive")
    return 1 if unexpected else INCONCLUSIVE if inconclusive else 0


if __name__ == "__main__":
    sys.exit(main())
