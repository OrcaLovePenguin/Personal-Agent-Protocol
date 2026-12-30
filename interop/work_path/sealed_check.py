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

from peer import CASES, CASE_SECONDS, INCONCLUSIVE, UNSUPPORTED

HERE = Path(__file__).resolve().parent
NOT_SUPPORTED = {
    ("cut-while-working", "host"), ("query-channel", "agent"), ("attachment", "host"),
    ("attachment", "agent"), ("read-evidence", "agent"), ("follow-up", "host"), ("follow-up", "agent"),
}
# Where a sealed program departs from the specification. Kept visible, never counted as a pass.
DEVIATIONS = {
    ("unprepared-version-after-admission", "agent"): "error.code: expected 'conflict', got 'unknown'",
}

# The sealed Host's own checks, its ACK and the sealed Agent's queue, as replaced below.
PREPARE_CHECKS = ('if record["submission"] != "none":\n            raise Refusal("conflict")\n'
                  '        if record["cancellations"]:\n            raise Refusal("busy")\n        if record.get("manifest"')
HOST_ACK = ('self.send("ack", {"through": str(self.in_seq), "creditBytes": self.window},\n'
            '                      deadline=ack_deadline)')
AGENT_ACK = 'self.enqueue("ack", dict(through=str(self.in_seq), creditBytes=self.window - self.used))'
CACHED_AUTHORITY = ("pap_host.py", "value = load_json(path)", 'value = read.__dict__.setdefault("first", load_json(path))')
ANNOUNCE = ('                self.revoke(current)\n'
            '                _, raw = self.session._encode("revoke", {grant}, None, None)\n'
            '                self.session.transport.send(raw, lambda: 250, lambda: None)\n')
NEW_ORDER = ("domain.py", 'slot["order"] = order\n',
             'slot["order"] = order\n    order["notBeforeMs"] = __import__("time").monotonic_ns() // 1_000_000 + 300\n')
QUEUED = ("domain.py", 'if order["stage"] == "accepted":\n                change(order, "running")',
          'if order["stage"] == "accepted":\n                if now < order["notBeforeMs"]:\n'
          '                    continue\n                change(order, "running")')
STOP_QUEUED = ("domain.py", '            if order["stage"] not in TERMINAL:\n                stop["wins"] = True',
               '            if order["stage"] == "accepted":\n                change(order, "cancelled")\n'
               '                complete(order, "cancelled")\n                stop["wins"] = True\n'
               '            elif order["stage"] not in TERMINAL:\n                stop["wins"] = True')
CORRECTED = ("domain.py", 'require(manifest is not None, "unknown")',
             'require(manifest is not None, "conflict" if "intent" in slot else "unknown")')

# The ledger stays in memory and is saved when a channel opens or the process ends by itself.
VOLATILE = ("store.py", 'result = json.loads(old)\n            yield result\n            new = encode(result).decode()\n'
            '            if new != old:\n                self.db.execute("UPDATE ledger SET state=? WHERE id=1", (new,))\n',
            'result = json.loads(getattr(self, "held", old))\n            yield result\n'
            '            new = encode(result).decode()\n'
            '            if "epochs" in result and result["epochs"] == json.loads(old)["epochs"]:\n'
            '                if not hasattr(self, "registered"):\n                    self.registered = True\n'
            '                    __import__("atexit").register(self.save)\n'
            '                self.held = new\n'
            '            elif new != old:\n'
            '                self.db.execute("UPDATE ledger SET state=? WHERE id=1", (new,))\n'
            '                if "epochs" in result:\n                    self.held = new\n')
SAVE_AT_EXIT = ("store.py", "    @contextlib.contextmanager\n",
                '    def save(self):\n        self.db.execute("UPDATE ledger SET state=? WHERE id=1", (self.held,))\n'
                '        self.db.commit()\n\n    @contextlib.contextmanager\n')
# Queued work is reported as waiting, starts late and stops at once.
NEW_WAITING = ("domain.py", 'slot["order"] = order\n',
               'slot["order"] = order\n    order.update(stage="waiting", '
               'notBeforeMs=__import__("time").monotonic_ns() // 1_000_000 + 300)\n')
STOP_WAITING = ("domain.py", STOP_QUEUED[1], STOP_QUEUED[2].replace('order["stage"] == "accepted"', 'not order["invocations"]'))

# A Host that keeps querying on the channel its own gap check has to retire.
GAP_CHECK = "        require(\n            msg[\"channel\"] == self.channel and msg[\"epoch\"] == self.epoch\n"
QUERY_AFTER_GAP = ('        if (msg["channel"], msg["epoch"]) == (self.channel, self.epoch) '
                   'and msg["seq"] != str(self.in_seq + 1):\n{answer}'
                   '            self.send("work.status", {"requestId": "req-r"})\n'
                   '            require(False, "sequence gap")\n') + GAP_CHECK
# A status poll sees queued work as waiting, under another order's identifier.
OTHER_ORDER = ("domain.py", 'if kind == "work.status":\n        return "work.receipt", receipt(request, order)',
               'if kind == "work.status":\n        return "work.receipt", receipt(\n'
               '            request, dict(order, id="order-other") if order["stage"] == "waiting" else order)')

# The sealed Host's scripted status query, to put queries about another request around.
ASK_STATUS = 'self.ask("work.status", work_target(record))\n            elif "receipt" not in record:'
OTHER_TARGET = '{"requestId": "another-request"}'


def ask_first(times):
    """The sealed Host asks about another request before the status query the case lists."""
    # Sent below the Host's reply handling, which would end the action on the busy answer.
    lines = f'self.session.request("work.status", {OTHER_TARGET}, RESPONSE_MS)\n                ' * times
    return ("pap_host.py", ASK_STATUS, lines + ASK_STATUS)


# The sealed Host repeats a query with its members reversed and ends if the answer is another one.
REORDERED = ("pap_host.py", 'self.ask("work.result.get", work_target(record))',
             'target = work_target(record)\n                self.ask("work.result.get", target)\n'
             '                again = self.session.request(\n'
             '                    "work.result.get", dict(reversed(list(target.items()))), RESPONSE_MS)\n'
             '                if again["type"] != "work.result":\n'
             '                    __import__("os")._exit(3)')

# (case, role, meaning, (file, original text, replacement), ...) on a copy of a sealed program
DEFECTS = [
    ("lost-first-receipt", "agent", "accepted work is kept only in memory", VOLATILE, SAVE_AT_EXIT),
    ("stop-before-work", "agent", "the early stop is kept only in memory", VOLATILE, SAVE_AT_EXIT),
    ("raw-sequence-gap", "host", "a gap is answered, then queried on the same channel",
     ("pap_wire.py", GAP_CHECK,
      QUERY_AFTER_GAP.replace("{answer}", '            self.send("error", {"code": "gap"}, msg["id"])\n'))),
    ("raw-sequence-gap", "host", "a gap is met with a query and silence",
     ("pap_wire.py", GAP_CHECK, QUERY_AFTER_GAP.replace("{answer}", ""))),
    ("cancel-completed-first", "agent", "a status poll is answered for another order while work waits",
     NEW_WAITING, STOP_WAITING, OTHER_ORDER),
    ("stop-before-work", "host", "more extra status queries than are allowed", ask_first(4)),
    ("stop-before-work", "host", "the status query names another request and never the right one",
     ("pap_host.py", ASK_STATUS, ASK_STATUS.replace("work_target(record)", OTHER_TARGET))),
    ("cut-while-working", "agent", "an invalid frame is sent before the cut is confirmed",
     ("agent.py", 'framed = struct.pack(">I", len(raw)) + raw\n',
      'framed = struct.pack(">I", len(raw)) + raw\n'
      '        if not raw:\n            framed = struct.pack(">I", 15) + b"not JSON at all" + framed\n')),
    ("cancel-before-sent", "host", "the stop receipt is not recorded",
     ("pap_host.py", 'cancel["receipt"] = body', "pass")),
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
     CACHED_AUTHORITY),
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
    ("raw-duplicate-body-field", "agent", "a repeated member inside the body is accepted",
     ("shape.py", "require(key not in result)\n", 'require(key not in result or key == "requestId")\n')),
    ("raw-duplicate-body-field", "host", "a repeated member inside the body is accepted",
     ("pap_wire.py", 'require(key not in obj, "duplicate JSON key")',
      'require(key not in obj or key == "requestId", "duplicate JSON key")')),
    ("raw-sequence-gap", "agent", "a gap is answered but the channel stays open",
     ("channel.py", 'require(msg["seq"] == str(self.in_seq + 1) and msg["id"] not in self.ids, "gap")',
      'if msg["seq"] != str(self.in_seq + 1):\n            self.in_seq = int(msg["seq"])\n'
      '            self.refusal(msg["id"], "gap")\n            self.flush()\n            return')),
    ("lost-first-receipt", "agent", "no ACK is ever sent", ("channel.py", AGENT_ACK, "pass")),
    ("lost-first-receipt", "host", "no ACK is ever sent", ("pap_wire.py", HOST_ACK, "pass")),
    ("cancel-verified-stop", "host", "a repeated cancel changes its body",
     ("pap_host.py", 'self.ask("work.cancel", target)',
      'first = not getattr(self, "repeated", False)\n        self.repeated = True\n'
      '        self.ask("work.cancel", {k: v for k, v in target.items() if not (first and k == "orderId")})')),
    ("revoked-before-report", "host", "the report is fetched again after revocation", CACHED_AUTHORITY,
     ("pap_host.py", '_, body = self.ask("work.read", query)\n        if "content" in body:',
      '_, body = self.ask("work.read", query)\n        self.ask("work.read", query)\n        return\n'
      '        if "content" in body:')),
    ("revoked-before-report", "host", "another grant is announced as revoked",
     ("pap_host.py", "                self.revoke(current)\n",
      ANNOUNCE.replace("{grant}", 'dict(current, grantRef="other")'))),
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
    ("cancel-before-sent", "host", "a cancelled request the Host kept to itself is submitted",
     ("pap_host.py", 'self.ask("work.cancel", target)', "pass"),
     ("pap_host.py", PREPARE_CHECKS, 'if record.get("manifest"'),
     ("pap_host.py", 'if record["cancellations"]:\n            raise Refusal("busy")\n        require(', "require(")),
    ("read-evidence", "host", "the report is read instead of the evidence",
     ("pap_host.py", 'kind = "evidence"', 'kind = "report"')),
    ("read-evidence", "host", "a second submission after the receipt",
     ("pap_host.py", 'self.ask("chat.send", body)', 'self.ask("chat.send", body)\n        self.ask("chat.send", body)')),
]

# Conforming differences that must still pass, as (case, role, meaning, replacements...)
VARIANTS = [
    *((case, "agent", "queued work is reported as waiting", NEW_WAITING, STOP_WAITING)
      for case in ("cancel-completed-first", "cancel-failed-first", "cancel-verified-stop", "cancel-repeated")),
    ("cancel-before-sent", "host", "one status query between telling the Agent and the late preparation",
     ("pap_host.py", PREPARE_CHECKS, 'if record.get("manifest"'),
     ("pap_host.py", 'self.ask("work.cancel", target)',
      'self.ask("work.cancel", target)\n        self.ask("work.status", {"requestId": request_id})')),
    ("revoked-before-report", "host", "a status query is in flight with the read when the grant is revoked",
     ("pap_wire.py", "request_id = self.send(operation, body, pad=pad)\n",
      'request_id = self.send(operation, body, pad=pad)\n'
      '        beside = self.send("work.status", body["target"]) if operation == "work.read" else None\n'),
     ("pap_wire.py", 'if msg.get("replyTo") == request_id:\n                return msg\n',
      'if msg.get("replyTo") == request_id:\n                return msg\n'
      '            if beside and msg.get("replyTo") == beside:\n                continue\n')),
    ("lost-first-receipt", "agent", "work is running at the receipt and a restart mid-run ends unknown",
     ("domain.py", 'if order["stage"] == "accepted":\n                change(order, "running")\n'
      '                order["invocations"] = 1\n                order["dueMs"] = now + cfg.get("workDelayMs", 35)\n'
      '                continue',
      'if order["stage"] == "unknown":\n                continue\n'
      '            if order["stage"] == "running" and order["pid"] != __import__("os").getpid():\n'
      '                change(order, "unknown")\n                complete(order, "unknown")\n'
      '                continue\n'
      '            if order["stage"] == "accepted":\n                change(order, "running")\n'
      '                order.update(invocations=1, pid=__import__("os").getpid(), dueMs=now + 400)\n'
      '                continue')),
    *((case, "agent", "work starts late and queued work stops at once", NEW_ORDER, QUEUED, STOP_QUEUED)
      for case in ("cancel-completed-first", "cancel-failed-first", "cancel-verified-stop", "cancel-repeated")),
    ("unprepared-version-after-admission", "agent", "conflict answered and work starts late",
     CORRECTED, NEW_ORDER, QUEUED),
    *((case, "host", "one status query after the first cancel",
       ("pap_host.py", 'self.ask("work.cancel", target)',
        'self.ask("work.cancel", target)\n        if not getattr(self, "looked", False):\n'
        '            self.looked = True\n            self.ask("work.status", work_target(record))'))
      for case in ("cancel-completed-first", "cancel-verified-stop")),
    ("revoked-before-report", "host", "the grant authority announces the revocation",
     ("pap_host.py", "                self.revoke(current)\n", ANNOUNCE.replace("{grant}", "current"))),
    ("cancel-before-sent", "host", "the cancelled request is still prepared after the Agent was told",
     ("pap_host.py", PREPARE_CHECKS, 'if record.get("manifest"')),
    ("cancel-before-sent", "host", "the cancel is kept to itself and the request is still prepared",
     ("pap_host.py", 'self.ask("work.cancel", target)', "pass"),
     ("pap_host.py", PREPARE_CHECKS, 'if record.get("manifest"')),
    ("read-evidence", "host", "one extra status query",
     ("pap_host.py", 'self.ask("chat.send", body)',
      'self.ask("chat.send", body)\n        self.ask("work.status", work_target(self.get_record(request_id)))')),
    ("stop-before-work", "host", "a status query about another request before the listed one", ask_first(1)),
    ("lost-first-receipt", "host", "another request is reconciled first inside sync",
     ("pap_host.py", 'queries.append(("work.status", work_target(record)))',
      'queries.extend([("work.status", {"requestId": "another-request"}), ("work.status", work_target(record))])')),
    ("read-evidence", "host", "a query repeated with its members in another order", REORDERED),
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

READ_AND_WRITE = ["input.prepare", "chat.send", "work.submit", "work.status", "work.cancel",
                  "work.result.get", "work.read"]
# Conforming differences mirror.py can show; its query hello offers only reads by default.
MIRROR_VARIANTS = [
    ("query-channel", "agent", "the query channel also names write operations", {"hello": {"offer": READ_AND_WRITE}}),
]

# (case, role, meaning, instruction to mirror.py)
MIRROR_DEFECTS = [
    ("query-channel", "agent", "the query channel cannot read the report", {"hello": {"offer": ["work.status"]}}),
    ("query-channel", "agent", "a refusal answers the wrong message", {"reply": "peer-99"}),
    ("attachment", "agent", "the report ignores the attachment",
     {"set": {"work.content": {"content": {"text": "Word count: 3."}}}}),
    ("attachment", "agent", "submission before commit is not answered gap", {"set": {"error": {"code": "unknown"}}}),
    ("follow-up", "agent", "a pending receipt names an answer", {"set": {"work.followup.receipt": {"answerRef": "early"}}}),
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


# These broken copies differ only in what never arrives, so the peer may not call it a failure.
ONLY_SILENCE = {"a gap is answered but the channel stays open", "a repeated cancel returns the first answer"}


# The broken Hosts above whose fault the peer provokes after such a silence.
PROVOKED = {("raw-wrong-version", "version 2 is accepted"), ("raw-duplicate-field", "a repeated member is accepted"),
            ("raw-duplicate-body-field", "a repeated member inside the body is accepted"),
            ("raw-over-limit", "the frame cap is not enforced"), ("raw-sequence-gap", "a skipped sequence is accepted"),
            ("raw-stale-channel", "a frame of an old channel is accepted"),
            ("revoked-before-report", "authority is read once, not at every check"),
            ("expired-before-report", "the trusted clock is read once, not at every check")}


def gives_up(case):
    """The sealed Host, ending right after the request whose answer the case uses as its test."""
    trigger = {"raw-stale-channel": 'kind == "sync" and body["queries"]',
               "revoked-before-report": 'kind == "work.read"',
               "expired-before-report": 'kind == "work.read"'}.get(case, 'kind == "chat.send"')
    sent = "        self.transport.send(raw, deadline or self._deadline(FRAME_MS), self._check)\n"
    return ("pap_wire.py", sent, sent + f"        if {trigger}:\n            __import__('os')._exit(0)\n")


def run(case, role, program):
    done = subprocess.run(
        [sys.executable, "-B", str(HERE / "peer.py"), case, "--testing", role, "--program", program],
        capture_output=True, text=True, timeout=CASE_SECONDS + 30,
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


def report(good, line, failures, status=None):
    print(line, flush=True)
    if not good:
        (failures[1] if status == INCONCLUSIVE else failures[0]).append(line)


def main():
    failures = [], []  # unexpected, inconclusive
    cases = [(case["id"], role) for case in json.loads(CASES.read_text())["cases"] for role in case["roles"]]

    print("== sealed programs")
    for case, role in cases:
        status, output = run(case, role, sealed(role))
        if (case, role) in NOT_SUPPORTED:
            report(status == UNSUPPORTED, output, failures, status)
        elif (case, role) in DEVIATIONS:
            expected = status == 1 and DEVIATIONS[case, role] in output
            report(expected, f"{'DEVIATION' if expected else 'CHANGED'} {output}", failures, status)
        else:
            report(status == 0, output, failures, status)

    print("== broken copies of the sealed programs")
    for case, role, meaning, *replacements in DEFECTS:
        status, output = run_changed(case, role, replacements)
        caught = status == (INCONCLUSIVE if meaning in ONLY_SILENCE else 1)
        report(caught, f"{'caught' if caught else 'MISSED'}: {meaning}: {output}", failures, status)

    print("== broken Hosts that close before they are tested: never a pass")
    untested = [defect for defect in DEFECTS if defect[1] == "host" and (defect[0], defect[2]) in PROVOKED]
    report(len(untested) == len(PROVOKED), f"{len(untested)} of {len(PROVOKED)} broken Hosts found", failures)
    for case, role, meaning, *replacements in untested:
        status, output = run_changed(case, role, [*replacements, gives_up(case)])
        held = status == INCONCLUSIVE and ": not tested: " in output
        report(held, f"{'untested' if held else 'WRONG'}: {meaning}: {output}", failures)

    print("== conforming variants of the sealed programs")
    for case, role, meaning, *replacements in VARIANTS:
        status, output = run_changed(case, role, replacements)
        report(status == 0, f"accepted: {meaning}: {output}" if status == 0 else f"REJECTED: {meaning}: {output}",
               failures, status)

    print("== checker self-test against mirror.py (not conformance evidence)")
    for case, role, meaning, instruction in MIRROR_VARIANTS:
        status, output = run(case, role, mirror(case, role, instruction))
        report(status == 0, f"self-test accepted: {meaning}: {output}", failures, status)
    for case, role in cases:
        status, output = run(case, role, mirror(case, role))
        report(status == 0, f"self-test {output}", failures, status)
    for case, role, meaning, broken in MIRROR_DEFECTS:
        status, output = run(case, role, mirror(case, role, broken))
        caught = status == 1
        report(caught, f"self-test {'caught' if caught else 'MISSED'}: {meaning}: {output}", failures, status)

    unexpected, inconclusive = map(len, failures)
    print(f"{unexpected} unexpected result(s), {inconclusive} inconclusive")
    return 1 if unexpected else INCONCLUSIVE if inconclusive else 0


if __name__ == "__main__":
    sys.exit(main())
