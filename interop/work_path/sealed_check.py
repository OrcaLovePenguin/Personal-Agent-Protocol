"""Run every case against the sealed peers, then show that the check catches defects.

One run at a time. The last part plays every case against mirror.py, which checks
the checker and the case file for capabilities the sealed programs lack; it is
not conformance evidence.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from peer import CASES, UNSUPPORTED

HERE = Path(__file__).resolve().parent
NOT_SUPPORTED = {
    ("cut-while-working", "host"), ("query-channel", "agent"), ("attachment", "host"),
    ("attachment", "agent"), ("read-evidence", "agent"), ("follow-up", "host"), ("follow-up", "agent"),
}
# Where a sealed program departs from the specification. Kept visible, never counted as a pass.
DEVIATIONS = {
    ("unprepared-version-after-admission", "agent"): "error.code: expected 'conflict', got 'unknown'",
}

# (case, role, meaning, (file, original text, replacement), ...) on a copy of a sealed program
DEFECTS = [
    ("lost-first-receipt", "agent", "the worker runs twice",
     ("domain.py", 'order["invocations"] = 1\n                order["dueMs"]',
      'order["invocations"] = 2\n                order["dueMs"]')),
    ("lost-first-receipt", "host", "no status query after reconnect",
     ("pap_host.py", 'queries.append(("work.status", work_target(record)))', "pass")),
    ("stop-before-work", "agent", "the late submission ignores the stop",
     ("domain.py", 'if slot.get("tombstone") and kind == "chat.send":', "if False:")),
    ("stop-before-work", "host", "the stop leaves the request unresolved",
     ("pap_host.py", 'record["submission"] = "stopped"\n            if operation == "input.prepare":',
      'record["submission"] = "uncertain"\n            if operation == "input.prepare":')),
    ("duplicate-and-changed-submission", "agent", "a duplicate creates a second order",
     ("domain.py", 'if "order" not in slot:', "if True:")),
    ("version-not-admitted", "agent", "a second version is accepted after admission",
     ("domain.py", 'require(slot.get("intent") in (None, obj), "conflict")\n        if slot["kind"]',
      'if slot["kind"]')),
    ("cut-while-working", "agent", "a new channel reuses the epoch",
     ("channel.py", 'generation = 1 + (int(previous["epoch"]) if previous else 0)', "generation = 1")),
    ("revoked-before-report", "agent", "revocation is ignored",
     ("store.py", 'and [cfg["grantRef"], cfg["grantVersion"]] not in auth["revoked"]\n', "\n")),
    ("revoked-before-report", "host", "authority is read once, not at every check",
     ("pap_host.py", "value = load_json(path)", 'value = read.__dict__.setdefault("first", load_json(path))')),
    ("expired-before-report", "agent", "expiry is ignored",
     ("store.py", '<= authority_time(auth) < grant["expiresMs"])', "<= authority_time(auth))")),
    ("expired-before-report", "host", "the trusted clock is read once, not at every check",
     ("pap_host.py", "value = load_json(path)", 'value = read.__dict__.setdefault("first", load_json(path))')),
    ("raw-wrong-version", "agent", "any wire version is accepted",
     ("shape.py", 'type(result["v"]) is int and result["v"] == 1', 'type(result["v"]) is int')),
    ("raw-wrong-version", "host", "version 2 is accepted",
     ("pap_wire.py", 'safe_integer(msg["v"], 1, 1)', 'safe_integer(msg["v"], 1, 2)')),
    ("raw-duplicate-field", "agent", "a repeated member is accepted",
     ("shape.py", "require(key not in result)\n", "require(True)\n")),
    ("raw-duplicate-field", "host", "a repeated member is accepted",
     ("pap_wire.py", 'require(key not in obj, "duplicate JSON key")', "pass")),
    ("raw-over-limit", "agent", "the frame cap is not enforced",
     ("channel.py", 'require(0 < len(raw) <= (BOOTSTRAP if self.phase == "hello" else self.max_bytes))',
      "require(0 < len(raw))")),
    ("raw-over-limit", "host", "the frame cap is not enforced",
     ("pap_wire.py", 'require(0 < length <= cap, "invalid frame length")', "pass")),
    ("raw-sequence-gap", "agent", "a skipped sequence is accepted",
     ("channel.py", 'require(msg["seq"] == str(self.in_seq + 1) and msg["id"] not in self.ids, "gap")',
      'require(msg["id"] not in self.ids, "gap")')),
    ("raw-sequence-gap", "host", "a skipped sequence is accepted",
     ("pap_wire.py", 'and msg["seq"] == str(self.in_seq + 1) and msg["id"] not in self.seen_ids',
      'and msg["id"] not in self.seen_ids')),
    ("raw-stale-channel", "agent", "a frame of an old channel is accepted",
     ("channel.py", 'require((msg["channel"], msg["epoch"]) == (self.channel, self.epoch), "gap")', "pass")),
    ("raw-stale-channel", "host", "a frame of an old channel is accepted",
     ("pap_wire.py", 'msg["channel"] == self.channel and msg["epoch"] == self.epoch\n            and ', "")),
    ("cancel-completed-first", "agent", "completed work is reported as stopped",
     ("domain.py", 'stop.update(state="alreadyTerminal", terminalStage=order["stage"])',
      'stop.update(state="stopped")')),
    ("cancel-completed-first", "agent", "alreadyTerminal lacks terminalStage",
     ("domain.py", 'result["terminalStage"] = stop["terminalStage"]', "pass")),
    ("cancel-completed-first", "host", "a pending cancellation is never updated",
     ("pap_host.py", 'cancel["receipt"] = body', 'cancel.setdefault("receipt", body)')),
    ("cancel-failed-first", "agent", "failed work is reported as stopped",
     ("domain.py", 'if stop.get("wins") and order["stage"] == "cancelled":', 'if stop.get("wins"):')),
    ("cancel-verified-stop", "agent", "a verified stop is reported as already terminal",
     ("domain.py", 'stop["state"] = "stopped"\n        elif',
      'stop.update(state="alreadyTerminal", terminalStage="cancelled")\n        elif')),
    ("cancel-repeated", "agent", "a repeated cancel returns the first answer",
     ("domain.py", "return cancel_receipt(original)", 'return cancel_receipt(dict(original, state="pending"))')),
    ("cancel-repeated", "host", "a pending cancellation is never updated",
     ("pap_host.py", 'cancel["receipt"] = body', 'cancel.setdefault("receipt", body)')),
    ("cancel-before-sent", "agent", "an early stop stays pending",
     ("domain.py", 'if not order:\n        stop["state"] = "stopped"', 'if not order:\n        stop["state"] = "pending"')),
    ("cancel-before-sent", "host", "the cancelled request is prepared and sent anyway",
     ("pap_host.py", 'if record["submission"] != "none":\n            raise Refusal("conflict")\n'
      '        if record["cancellations"]:\n            raise Refusal("busy")\n        if record.get("manifest"',
      'if record.get("manifest"')),
    ("read-evidence", "host", "the report is read instead of the evidence",
     ("pap_host.py", 'kind = "evidence"', 'kind = "report"')),
    ("read-evidence", "host", "a second submission after the receipt",
     ("pap_host.py", 'self.ask("chat.send", body)', 'self.ask("chat.send", body)\n        self.ask("chat.send", body)')),
]

# Conforming differences that must still pass, as (case, role, meaning, replacements...)
VARIANTS = [
    ("read-evidence", "host", "one extra status query",
     ("pap_host.py", 'self.ask("chat.send", body)',
      'self.ask("chat.send", body)\n        self.ask("work.status", work_target(self.get_record(request_id)))')),
    ("lost-first-receipt", "host", "status sent directly after reconnect instead of inside sync",
     ("pap_host.py", 'queries.append(("work.status", work_target(record)))', "pass"),
     ("pap_host.py", 'self.emit({"event": "ready"})\n',
      'self.emit({"event": "ready"})\n        for record in self.journal.records():\n'
      '            if record["submission"] == "uncertain":\n'
      '                self.ask("work.status", work_target(record))\n')),
    ("duplicate-and-changed-submission", "agent", "a duplicate returns the original receipt",
     ("domain.py", 'return "work.receipt", receipt(request, slot["order"])\n    if kind == "chat.status":',
      'return "work.receipt", dict(receipt(request, slot["order"]), revision="1", stage="accepted")\n'
      '    if kind == "chat.status":')),
]

# (case, role, meaning, instruction to mirror.py)
MIRROR_DEFECTS = [
    ("unprepared-version-after-admission", "agent", "unknown answered for conflict",
     {"set": {"error": {"code": "unknown"}}}),
    ("cut-while-working", "host", "status for another order", {"set": {"work.status": {"orderId": "w-other"}}}),
    ("query-channel", "agent", "a submission accepted on the query channel",
     {"answer": {"type": "work.receipt", "body": {"requestId": "$request", "orderId": "$order", "revision": "4",
                                                  "stage": "completed", "cancelRequested": False}}}),
    ("attachment", "agent", "wrong offset after the part",
     {"set": {"transfer.receipt": {"nextOffset": "9"}}}),
    ("attachment", "host", "other attachment bytes", {"set": {"transfer.part": {"bytes": "eA=="}}}),
    ("read-evidence", "agent", "the report returned for evidence", {"set": {"work.content": {"kind": "report"}}}),
    ("follow-up", "host", "the question is submitted again", {"again": "work.followup"}),
    ("follow-up", "agent", "two receipts at one revision", {"set": {"work.followup.receipt": {"revision": "1"}}}),
    ("follow-up", "agent", "the original work runs again", {"records": {"executions": 2}}),
]


def run(case, role, program):
    done = subprocess.run(
        [sys.executable, "-B", str(HERE / "peer.py"), case, "--testing", role, "--program", program],
        capture_output=True, text=True, timeout=90,
    )
    return done.returncode, done.stdout.strip()


def sealed(role, source=None):
    program = f"'{sys.executable}' -B '{HERE / f'sealed_{role}.py'}'"
    return program + (f" --source '{source}'" if source else "")


def mirror(case, role, broken=None):
    program = f"'{sys.executable}' -B '{HERE / 'mirror.py'}' --case {case} --role {role}"
    return program + (f" --break '{json.dumps(broken)}'" if broken else "")


def run_changed(case, role, replacements):
    with tempfile.TemporaryDirectory(prefix="pap-defect-") as directory:
        copy = Path(directory) / role
        shutil.copytree(HERE.parent / role, copy)
        for name, original, replacement in replacements:
            text = (copy / name).read_text()
            if text.count(original) != 1:
                return None, f"the replaced text for {case} ({role}) no longer matches {name}"
            (copy / name).write_text(text.replace(original, replacement))
        return run(case, role, sealed(role, copy))


def report(good, line, failures):
    print(line, flush=True)
    if not good:
        failures.append(line)


def main():
    failures = []
    cases = [(case["id"], role) for case in json.loads(CASES.read_text())["cases"] for role in case["roles"]]

    print("== sealed programs")
    for case, role in cases:
        status, output = run(case, role, sealed(role))
        if (case, role) in NOT_SUPPORTED:
            report(status == UNSUPPORTED, output, failures)
        elif (case, role) in DEVIATIONS:
            expected = status == 1 and DEVIATIONS[case, role] in output
            report(expected, f"{'DEVIATION' if expected else 'CHANGED'} {output}", failures)
        else:
            report(status == 0, output, failures)

    print("== broken copies of the sealed programs")
    for case, role, meaning, *replacements in DEFECTS:
        status, output = run_changed(case, role, replacements)
        caught = status == 1
        report(caught, f"{'caught' if caught else 'MISSED'}: {meaning}: {output}", failures)

    print("== conforming variants of the sealed programs")
    for case, role, meaning, *replacements in VARIANTS:
        status, output = run_changed(case, role, replacements)
        report(status == 0, f"accepted: {meaning}: {output}" if status == 0 else f"REJECTED: {meaning}: {output}",
               failures)

    print("== checker self-test against mirror.py (not conformance evidence)")
    for case, role in cases:
        status, output = run(case, role, mirror(case, role))
        report(status == 0, f"self-test {output}", failures)
    for case, role, meaning, broken in MIRROR_DEFECTS:
        status, output = run(case, role, mirror(case, role, broken))
        caught = status == 1
        report(caught, f"self-test {'caught' if caught else 'MISSED'}: {meaning}: {output}", failures)

    print(f"{len(failures)} unexpected result(s)")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
