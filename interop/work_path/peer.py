"""Play the other side of one work-path case against a program under test.

The case file holds every expectation. This program holds only the wire rules
from core.md that apply to every case (framing, envelope, handshake, ACK) and
the step kinds described in README.md.
"""

import argparse
import json
import os
from pathlib import Path
import select
import shlex
import signal
import struct
import subprocess
import sys
import tempfile
import time
import uuid

CASES = Path(__file__).with_name("cases.json")
SEALED_AGENTS = {CASES.resolve().with_name("sealed_agent.py"),
                 CASES.resolve().parents[1] / "conversation" / "sealed_agent.py"}
# Our own patience, not the text's.
WAIT_SECONDS = 5  # One message, a process start or an adapter command.
CASE_SECONDS = 60  # No program, however busy it keeps the channel, can withhold a verdict.
QUIET_SECONDS = 0.2
CONTROL_MARGIN = 0.06  # Exercise a Host deadline within 50 ms of the probe on a fresh run.
# A Host may still be working between two of its actions, so it gets longer to end by itself.
HOST_EXIT_SECONDS = 1
# Bounds a Host that polls instead of acting; the message says when it is reached.
EXTRA_QUERIES = 3
# core.md retires a channel whose data stays unacknowledged this long.
ACK_SECONDS = 0.5
PHASE_SECONDS = 0.5  # core.md: hello, then reconciliation, each with its own deadline.
# Messages that consume no data credit, so no ACK deadline applies to them.
NO_CREDIT = {"hello", "sync", "ready", "ack", "revoke", "error", "work.cancel", "cancel.receipt"}
ENVELOPE = {"v", "channel", "epoch", "seq", "id", "type", "body"}
READ_ONLY = {"input.status", "transfer.status", "chat.status", "work.status",
             "work.result.get", "work.read", "work.followup.status"}
STATUS = {kind for kind in READ_ONLY if kind.endswith(".status")}
RECEIPTS = {"work.receipt", "work.followup.receipt"}
NO_RECORD = {"orders": [], "executions": 0, "stopped": False, "reports": [],
             "evidence": [], "cancel": None, "outcome": None}
UNSUPPORTED = 3
INCONCLUSIVE = 4


class Fail(Exception):
    pass


def check(condition, reason):
    if not condition:
        raise Fail(reason)


class Timeout(Fail):
    """Nothing arrived within a bound of our own, which does not show a wrong program."""


def check_arrived(condition, reason):
    if not condition:
        raise Timeout(reason)


class NotTested(Timeout):
    """The channel closed before the program got what the step tests, so nothing is shown."""


def check_tested(condition):
    if not condition:
        raise NotTested("the channel closed before the program was tested")


class Link:
    """Frames as core.md's synthetic pipe profile. A zero length marks a channel cut."""

    def __init__(self, inbound, outbound, limit):
        self.inbound, self.outbound, self.limit, self.buffer = inbound, outbound, limit, b""
        self.write_failed = False
        self.cut_seen = False

    def send(self, raw):
        if self.outbound.closed:
            self.write_failed = True  # Draining in-flight queries after we closed input.
            return
        try:
            self.outbound.write(struct.pack(">I", len(raw)) + raw)
            self.outbound.flush()
        except BrokenPipeError:
            # A Host may exit before the last ACK; reading still shows what it sent.
            self.write_failed = True

    def ended(self):
        """True when the other side has already closed; takes in what it sent, without waiting."""
        while select.select([self.inbound], [], [], 0)[0]:
            data = os.read(self.inbound, 65536)
            if not data:
                return True
            self.buffer += data
        return False

    def receive(self, seconds):
        """Return one frame, b"" when the channel ended, or None when nothing arrived in time."""
        deadline = time.monotonic() + seconds
        while True:
            if len(self.buffer) >= 4:
                size = struct.unpack(">I", self.buffer[:4])[0]
                check(size <= self.limit, f"frame length {size} is over {self.limit}")
                if len(self.buffer) >= 4 + size:
                    raw, self.buffer = self.buffer[4:4 + size], self.buffer[4 + size:]
                    self.cut_seen = not raw
                    return raw
            remaining = max(0, deadline - time.monotonic())
            if not select.select([self.inbound], [], [], remaining)[0]:
                return None
            data = os.read(self.inbound, 65536)
            if not data:
                check(not self.buffer, "stream ended inside a frame")
                return b""
            self.buffer += data


class Pipes(Link):
    """A tested program started as a child process."""

    def __init__(self, command, limit, pass_fds=()):
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True, pass_fds=pass_fds,
        )
        super().__init__(self.process.stdout.fileno(), self.process.stdin, limit)

    def close_input(self):
        if not self.process.stdin.closed:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass

    def kill(self):
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass  # macOS reports EPERM for a group that holds only an exited process.
        self.process.wait()
        self.close_input()
        self.process.stdout.close()


def unique_keys(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate JSON key")
    return result


def compact(value):
    return json.dumps(value, separators=(",", ":"))


def canonical(value):
    """The same text for equal values, whatever order their members arrived in."""
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


class Variables(dict):
    """"$name" binds on first use by either side and must be equal afterwards."""

    def fill(self, template):
        if isinstance(template, dict):
            return {key: self.fill(value) for key, value in template.items()}
        if isinstance(template, list):
            return [self.fill(value) for value in template]
        if isinstance(template, str) and template.startswith("$"):
            return self.setdefault(template, "x-" + uuid.uuid4().hex[:12])
        return template

    def match(self, expected, actual, where, vary={}, optional=()):
        if isinstance(expected, str) and expected.startswith("$"):
            check(isinstance(actual, str) and actual, f"{where}: expected an identifier, got {actual!r}")
            bound = self.setdefault(expected, actual)
            check(bound == actual, f"{where}: {expected} is {bound!r}, got {actual!r}")
        elif isinstance(expected, dict):
            check(isinstance(actual, dict), f"{where}: expected an object, got {actual!r}")
            missing = expected.keys() - actual.keys() - set(optional)
            extra = actual.keys() - expected.keys() - set(optional)
            check(not missing and not extra, f"{where}: missing {sorted(missing)}, unexpected {sorted(extra)}")
            for key, value in expected.items():
                if key not in actual:
                    continue
                if key in vary:
                    self.match_varied(vary[key], actual[key], f"{where}.{key}")
                else:
                    self.match(value, actual[key], f"{where}.{key}")
        elif isinstance(expected, list):
            check(isinstance(actual, list) and len(actual) == len(expected),
                  f"{where}: expected {len(expected)} item(s), got {actual!r}")
            for index, (one, other) in enumerate(zip(expected, actual)):
                self.match(one, other, f"{where}[{index}]")
        else:
            check(type(actual) is type(expected) and actual == expected,
                  f"{where}: expected {expected!r}, got {actual!r}")

    @staticmethod
    def match_varied(rule, actual, where):
        if rule == {"any": True}:
            return  # The text leaves this member open.
        if isinstance(rule, list):
            check(actual in rule, f"{where}: expected one of {rule}, got {actual!r}")
        else:
            check(isinstance(actual, str) and actual.isdecimal() and int(actual) >= rule["atLeast"],
                  f"{where}: expected a decimal of at least {rule['atLeast']}, got {actual!r}")


def matches(expected, actual):
    """True when every listed member has the value, or one of the listed values."""
    return all(actual.get(key) in (value if isinstance(value, list) else [value])
               for key, value in expected.items())


def check_query(kind, body):
    """Check the closed lookup shapes from the input and work chapters."""
    reason = f"invalid {kind} lookup: {compact(body)}"
    check(isinstance(body, dict), reason)
    fields = {
        "input.status": {"requestId", "inputRef", "inputVersion"},
        "transfer.status": {"requestId", "transferId"},
        "chat.status": {"requestId"},
        "work.status": {"requestId"},
        "work.result.get": {"requestId", "orderId"},
        "work.read": {"target", "kind", "ref"},
        "work.followup.status": {"requestId", "target"},
    }[kind]
    if kind == "work.status" and "orderId" in body:
        fields.add("orderId")
    if kind == "work.read":
        check(body.get("kind") in ("report", "answer", "evidence"), reason)
        if body["kind"] == "answer":
            fields.add("followupRequestId")
    if kind in ("work.read", "chat.status") and "page" in body:
        fields.add("page")
        page = body["page"]
        check(isinstance(page, dict) and page.keys() == {"offset", "limitBytes"}
              and type(page["limitBytes"]) is int and 0 < page["limitBytes"] < 2**53
              and decimal_string(page["offset"]), reason)
    check(body.keys() == fields, reason)
    check(all(isinstance(body[key], str) and body[key] for key in fields - {"target", "page"}), reason)
    if "target" in fields:
        check_query("work.result.get", body["target"])
    if kind == "input.status":
        check(decimal_string(body["inputVersion"]), reason)


def decimal_string(value):
    return isinstance(value, str) and value.isascii() and value.isdecimal() and (value == "0" or value[0] != "0")


class Memory:
    """What the peer remembers across the channels of one case."""

    def __init__(self):
        self.channels = []
        self.receipts = {}
        self.answers = {}
        self.states = {}
        self.cancels = {}
        self.skipped = set()
        self.extras = []

    def applies(self, step):
        """False for a reply to a message that was left out, or for the other branch."""
        return not (step.get("re") in self.skipped or step.get("ifSent") in self.skipped
                    or "ifSkipped" in step and step["ifSkipped"] not in self.skipped)

    def sent_state(self, kind, body):
        """Keep the answer an extra work.status gets: a work.receipt once there is an order."""
        prior = self.states.get(body["requestId"])
        if kind == "work.result":
            if not prior or prior[0] != "work.receipt":
                return
            stage = {"success": "completed", "failure": "failed"}.get(body["outcome"], body["outcome"])
            body = dict(prior[1], stage=stage, revision=body["revision"])
            kind = "work.receipt"
        if kind == "cancel.receipt" and prior and prior[0] == "work.receipt":
            stopped = "cancelled" if body["state"] == "stopped" else prior[1]["stage"]
            snapshot = dict(prior[1], cancelRequested=True, stage=body.get("terminalStage", stopped))
            if snapshot != prior[1]:
                snapshot["revision"] = str(int(prior[1]["revision"]) + 1)
            kind, body = "work.receipt", snapshot
        self.states[body["requestId"]] = (kind, body)


class Connection:
    """One channel, seen from the peer. `tested` is the role of the other end."""

    no_credit = NO_CREDIT
    interrupt = False
    next_result = None

    def __init__(self, link, tested, fixture, epoch, variables, memory):
        self.link, self.tested, self.fixture, self.variables = link, tested, fixture, variables
        self.memory = memory
        self.mine = "agent" if tested == "host" else "host"
        self.channel = "c-" + uuid.uuid4().hex[:8] if tested == "host" else None
        self.epoch = str(epoch) if tested == "host" else None
        self.sent = self.received = self.extras = 0
        self.last_data = self.acked = 0
        self.held = None
        self.seen_ids = set()
        self.labels = {}
        self.requests = {}
        self.asked = {}
        self.queries = {}
        self.unanswered = set()
        self.tested_ready = self.ready_sent = self.revoked = self.retired = self.untried = False
        self.last_page = self.sync_id = self.peer_sync_id = None
        self.phase = None
        self.early_answers = {}
        self.answered_early = set()

    def send(self, kind, body, reply=None, corrupt={}):
        self.sent += 1 + corrupt.get("skip", 0)
        message = {"v": 1, "channel": self.channel, "epoch": self.epoch, "seq": str(self.sent),
                   "id": f"peer-{self.sent}", "type": kind, "body": body}
        if reply:
            message["replyTo"] = reply
        if kind not in self.no_credit:
            self.last_data = self.sent
        message.update(corrupt.get("set", {}))
        if corrupt.get("staleChannel"):
            message["channel"], message["epoch"] = self.memory.channels[-2]
        raw = compact(message)
        if "duplicate" in corrupt:
            # "type" repeats an envelope member; "body.requestId" repeats one inside the body.
            *inside, name = corrupt["duplicate"].split(".")
            target = message["body"] if inside else message
            intact = compact(target)
            raw = raw.replace(intact, f"{intact[:-1]},{compact(name)}:{compact(target[name])}}}")
        self.link.send(raw.encode().ljust(corrupt.get("padTo", 0)))
        return message["id"]

    def read_envelope(self, raw):
        message = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
        check(isinstance(message, dict) and ENVELOPE <= message.keys() <= ENVELOPE | {"replyTo"}
              and type(message["v"]) is int and message["v"] == 1, f"invalid envelope: {raw[:200]!r}")
        if self.channel is None:
            self.channel, self.epoch = message["channel"], message["epoch"]
        check((message["channel"], message["epoch"]) == (self.channel, self.epoch),
              "message for another channel or epoch")
        self.received += 1
        check(message["seq"] == str(self.received) and message["id"] not in self.seen_ids,
              f"sequence or ID error at {message['type']}")
        self.seen_ids.add(message["id"])
        return message

    def start_phase(self, name):
        self.phase = name
        self.phase_end = time.monotonic() + PHASE_SECONDS

    def read_frame(self, seconds):
        if not self.phase:
            return self.link.receive(seconds)
        raw = self.link.receive(min(seconds, max(0, self.phase_end - time.monotonic())))
        check(time.monotonic() <= self.phase_end, f"{self.phase} exceeded 500 ms")
        return raw

    def next_message(self, seconds=WAIT_SECONDS):
        """Return the next message that carries meaning, handling ACK and ready here."""
        if self.held:
            message, self.held = self.held, None
            return message
        while True:
            raw = self.read_frame(seconds)
            if not raw:
                return raw
            message = self.read_envelope(raw)
            if message["type"] == "ack":
                self.take_ack(message)
                continue
            if self.interrupt and message["type"] == "work.receipt":
                # Do not let an ACK, a poll, or a quiet period give a late commit time to land.
                self.link.kill()
                return message
            if message["type"] != "hello":  # No ACK is due before both hellos.
                self.send("ack", {"through": str(self.received), "creditBytes": self.fixture["windowBytes"]})
            if message["type"] == "revoke" and self.mine == "agent" and self.revoked:
                grant = {key: self.fixture[key] for key in ("grantRef", "grantVersion")}
                check(message["body"] == grant, f"revoke for another grant: {message['body']}")
                continue  # The Host is the grant authority and may announce what ended.
            if message["type"] != "ready":
                return message
            check(not self.tested_ready and message.get("replyTo") == self.last_page
                  and message["body"] == {"syncId": self.peer_sync_id}, "ready does not match the sync round")
            check(not self.unanswered, "ready arrived before the reply to a reconciliation query")
            self.tested_ready = True
            if self.ready_sent:
                self.phase = None

    def take_ack(self, message):
        through = message["body"].get("through", "")
        check(through.isdecimal() and int(through) <= self.sent, "ACK beyond what was sent")
        self.acked = max(self.acked, int(through))

    def expect(self, kind=None):
        message = self.next_message()
        check_arrived(message is not None, f"timed out waiting for {kind}")
        check(message != b"", f"channel closed while waiting for {kind}")
        if kind:
            check(message["type"] == kind, f"expected {kind}, got {message['type']} {message['body']}")
        return message

    def operations(self):
        return self.fixture["operations"]

    def hello(self):
        operations = self.operations()
        return {"role": self.fixture[self.mine]["role"],
                "offer": operations if self.mine == "agent" else [],
                "want": operations if self.mine == "host" else [],
                "maxBytes": self.fixture["maxBytes"], "windowBytes": self.fixture["windowBytes"]}

    def check_hello(self, theirs):
        operations = self.operations()
        check(theirs.get("role") == self.fixture[self.tested]["role"], "wrong role in hello")
        named = theirs.get("offer" if self.tested == "agent" else "want", [])
        check(set(operations) <= set(named), f"hello lacks {sorted(set(operations) - set(named))}")

    def open(self, step):
        self.start_phase("hello")
        if self.tested == "host":
            self.send("hello", self.hello())
        self.check_hello(self.expect("hello")["body"])
        if self.tested == "agent":
            self.send("hello", self.hello())
        self.start_phase("reconciliation")
        self.memory.channels.append((self.channel, self.epoch))
        queries = step.get("queries", [])
        self.send_sync(queries if self.mine == "host" else [])
        self.receive_sync(queries if self.tested == "host" else [])

    def send_sync(self, queries):
        self.peer_sync_id = "s-" + uuid.uuid4().hex[:8]
        pages = queries or [None]
        for number, query in enumerate(pages, 1):
            entry = [] if query is None else [{"type": query["type"], "body": self.variables.fill(query["body"])}]
            identifier = self.send("sync", {"syncId": self.peer_sync_id, "page": str(number),
                                            "last": number == len(pages), "revocations": [],
                                            "stops": [], "queries": entry, "cursors": []})
            self.last_page = identifier
            if query:
                self.labels[query["as"]] = identifier
                self.unanswered.add(identifier)

    def receive_sync(self, queries):
        """Take each listed query here or, for a Host, later as a direct message."""
        self.queries = {query["as"]: query for query in queries}
        page, extra = 0, []
        while True:
            message = self.expect()
            if self.extra_query(message):
                self.receive_direct(message)
                if self.retired:
                    return
                continue
            check(message["type"] == "sync", f"expected sync, got {message['type']}")
            body, page = message["body"], page + 1
            self.sync_id = self.sync_id or body.get("syncId")
            check(body.get("syncId") == self.sync_id and body.get("page") == str(page), "bad sync page")
            check(body.keys() == {"syncId", "page", "last", "revocations", "stops", "queries", "cursors"}
                  and body["revocations"] == body["stops"] == body["cursors"] == [] and len(body["queries"]) <= 1,
                  f"unexpected reconciliation page: {body}")
            for entry in body["queries"]:
                check(entry.keys() == {"type", "body"}, f"unexpected reconciliation entry: {entry}")
                check(entry["type"] in STATUS, f"not a status query in sync: {compact(entry)}")
                label = next((name for name, query in self.queries.items() if name not in self.labels
                              and self.fits(query, entry["type"], entry["body"])), None)
                if label:
                    query = self.queries[label]
                    self.variables.match({"type": query["type"], "body": query["body"]}, entry, "sync query")
                    self.labels[label] = message["id"]
                    self.asked[label] = (entry["type"], entry["body"])
                else:
                    extra.append((entry["type"], entry["body"], message["id"]))
            if body.get("last"):
                self.tested_page = message["id"]
                break
        for kind, query_body, reply in extra:
            self.answer_extra(kind, query_body, reply)

    def receive_direct(self, message):
        """An independent status lookup may be blocking the sender's first sync."""
        kind, body = message["type"], message["body"]
        check(kind in STATUS, f"not a status query before ready: {kind}")
        for name, query in self.queries.items():
            if name not in self.labels and self.fits(query, kind, body):
                self.variables.match(query["body"], body, kind)
                self.labels[name] = message["id"]
                self.asked[name] = kind, body
                response = self.early_answers[name]
                self.play_send(response)
                self.answered_early.add(name)
                self.retired = "corrupt" in response
                return
        self.answer_extra(kind, body, message["id"])

    # The one rule for a read-only query from a tested Host (README, "Read-only queries"):
    # it is the scripted step when fits() holds; otherwise it is an extra that
    # admit_extra() allows or fails.

    def fits(self, step, kind, body):
        """True when a query is the one the step lists: the same type and a matching body."""
        if kind != step["type"]:
            return False
        try:  # On a copy, so that a query that does not fit binds no "$name".
            Variables(self.variables).match(step["body"], body, kind, step.get("vary", {}), step.get("optional", ()))
        except Fail:
            return False
        return True

    def extra_query(self, message, step=None):
        """True for a Host's read-only query that is not the step being waited for."""
        return (bool(message) and self.mine == "agent" and message["type"] in READ_ONLY
                and not (step and self.fits(step, message["type"], message["body"])))

    def check_host_phase(self, kind):
        """A status lookup can precede ready. Other reads need both sides ready."""
        check(kind in STATUS or (self.ready_sent and self.tested_ready), f"{kind} before ready")

    def admit_extra(self, kind, body):
        """Fail unless one more query beyond the script is allowed on this channel."""
        check(self.mine == "agent" and kind in READ_ONLY, f"unexpected {kind} {compact(body)}")
        check(not self.retired, f"{kind} sent on a retired channel")
        check(not self.revoked, f"{kind} sent after the authority ended")
        check(kind in self.operations(), f"unnegotiated {kind} {compact(body)}")
        self.check_host_phase(kind)
        check_query(kind, body)
        if kind == "work.status" and "orderId" in body:
            known = self.memory.states.get(body["requestId"])
            check(known and known[1].get("orderId") == body["orderId"],
                  f"unmatched work.status orderId: {compact(body)}")
        self.memory.extras.append(f"{kind} {compact(body)}")
        self.extras += 1
        check(self.extras <= EXTRA_QUERIES, f"more than {EXTRA_QUERIES} extra read-only queries on one channel")

    def answer_if_extra(self, message, step=None):
        if not self.extra_query(message, step):
            return False
        self.answer_extra(message["type"], message["body"], message["id"])
        return True

    def answer_extra(self, kind, body, reply):
        """A Host may ask one more read-only question; it changes nothing."""
        self.admit_extra(kind, body)
        known = self.memory.answers.get((kind, canonical(body)))
        if kind == "work.status":
            known = self.memory.states.get(body.get("requestId"))
        self.send(*(known or ("error", {"code": "busy"})), reply)

    def ready(self):
        if not self.ready_sent:
            self.send("ready", {"syncId": self.sync_id}, self.tested_page)
            self.ready_sent = True
            if self.tested_ready:
                self.phase = None

    def wait_ready(self):
        self.ready()
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.tested_ready:
            check_arrived(time.monotonic() < deadline, "timed out waiting for ready")
            message = self.next_message(QUIET_SECONDS)
            check(message != b"", "channel closed before ready")
            check(not message, f"expected ready, got {message and message['type']}")

    def play(self, step):
        """Send the step when the peer owns its sender role, otherwise require it."""
        if not self.memory.applies(step):
            return
        if step["from"] == self.mine:
            self.play_send(step)
        else:
            self.play_receive(step)

    def play_send(self, step):
        if step.get("re") in self.answered_early:
            return
        body = self.variables.fill(step["body"])
        if step.get("lost"):
            return
        probe = "corrupt" in step or self.untried  # The frame that puts the program to the test.
        reply = None
        if "re" in step:
            if step["re"] not in self.labels:
                self.await_query(step["re"])
            reply = self.labels[step["re"]]
        if ("corrupt" in step or "intact" in step) and self.tested == "host":
            # A query already on its way arrives first; none is due after the bad frame.
            self.quiet_while_open(step.get("intact", False))
        if probe:
            check_tested(not self.link.ended())
            self.link.write_failed = False
        identifier = self.send(step["type"], body, reply, step.get("corrupt", {}))
        if "corrupt" in step:
            self.phase = None  # We deliberately interrupted the round. No ready is due.
        if probe:
            check_tested(not self.link.write_failed)
            self.untried = False
        self.unanswered.discard(reply)
        if step.get("re") in self.asked:
            kind, asked = self.asked[step["re"]]
            self.memory.answers[kind, canonical(asked)] = (step["type"], body)
        if step["type"] in ("work.receipt", "cancel.receipt", "work.result"):
            self.memory.sent_state(step["type"], body)
        if "as" in step:
            self.labels[step["as"]] = identifier
            self.requests[step["as"]] = (step["type"], body)

    def await_query(self, label):
        """A Host left a status query out of sync, so it has to send it directly."""
        check(label in self.queries, f"no message is labeled {label}")
        self.ready()
        self.play_receive(dict(self.queries[label], **{"from": self.tested}))

    def play_receive(self, step):
        kind = step["type"]
        if self.mine == "agent" and kind == "work.result.get" and self.next_result:
            # The worker has finished by this step, whether the Host polls or asks for the result.
            self.memory.sent_state("work.result", self.variables.fill(self.next_result))
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            if self.tested == "host":
                check(self.ready_sent, f"{kind} expected before ready")
            message = self.next_message(HOST_EXIT_SECONDS if step.get("may") else WAIT_SECONDS)
            if not step.get("may"):
                check_arrived(message is not None, f"timed out waiting for {kind}")
                check(message != b"", f"channel closed before required {kind} {compact(step['body'])}")
            if self.answer_if_extra(message, step):
                continue
            if step.get("may") and (not message or message["type"] != kind):
                self.held = message or None  # Left for the step that expects it.
                self.memory.skipped.add(step["as"])
                return
            reply = self.labels[step["re"]] if "re" in step else None
            busy = (step.get("retry") == "busy" and message["type"] == "error"
                    and message["body"].get("code") == "busy"
                    and message["body"].keys() <= {"code", "ref"})
            waiting = ("retryWhile" in step and message["type"] == kind
                       and matches(step["retryWhile"], message["body"]))
            if self.tested == "agent" and (busy or waiting):
                check(message.get("replyTo") == reply, f"{message['type']}: wrong or missing replyTo")
                if waiting:
                    self.check_intermediate(step, message["body"])
                time.sleep(0.05)
                self.labels[step["re"]] = self.send(*self.requests[step["re"]])
                continue
            check(message["type"] == kind, f"expected {kind}, got {message['type']} {compact(message['body'])}")
            if self.tested == "host":
                self.check_host_phase(kind)
            check(message.get("replyTo") == reply, f"{kind}: wrong or missing replyTo")
            self.variables.match(step["body"], message["body"], kind,
                                 step.get("vary", {}), step.get("optional", ()))
            if kind in RECEIPTS:
                self.check_revision(kind, message["body"])
            if kind == "work.followup.receipt":
                answered = message["body"]["stage"] == "answered"
                check(("answerRef" in message["body"]) == answered, "answerRef belongs to answered, and only there")
            if kind == "work.cancel":
                first = self.memory.cancels.setdefault(message["body"]["cancelId"], message["body"])
                check(message["body"] == first, f"a repeated cancel changed its body from {compact(first)}")
            self.unanswered.discard(reply)
            if "as" in step:
                self.labels[step["as"]] = message["id"]
                self.asked[step["as"]] = (kind, message["body"])
            return
        raise Timeout(f"{kind}: the expected state never arrived")

    def check_intermediate(self, step, body):
        """A state the poll waits through must still be a sound answer about this work."""
        kind = step["type"]
        finished = {"answerRef", "terminalStage"}  # Only the finished state has these.
        wanted = {key: value for key, value in step["body"].items() if key not in finished}
        states = {key: value if isinstance(value, list) else [value] for key, value in step["retryWhile"].items()}
        self.variables.match(wanted, body, kind, dict(step.get("vary", {}), **states), step.get("optional", ()))
        if kind in RECEIPTS:
            self.check_revision(kind, body)

    def check_revision(self, kind, body):
        """A later receipt is the original or a newer snapshot, never an older or altered one."""
        prior = self.memory.receipts.setdefault((kind, body["requestId"]), body)
        check(int(body["revision"]) >= int(prior["revision"]), f"{kind}: revision went back")
        check(body["revision"] != prior["revision"] or body == prior, f"{kind}: two contents at one revision")
        self.memory.receipts[kind, body["requestId"]] = body

    def expect_refusal(self, codes, retires=False, reply=None):
        """The tested side refuses by closing the channel or by an error, and does nothing else."""
        self.retired = retires
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            message = self.next_message(QUIET_SECONDS)
            if message == b"":
                check(not isinstance(self, QueryConnection), "query channel closed without an error reply")
                return
            if message is None or message["type"] == "revoke":
                continue
            if self.extra_query(message):  # Counted, not answered: the channel may be broken.
                self.admit_extra(message["type"], message["body"])
                continue
            check(message["type"] == "error" and message["body"].get("code") in codes,
                  f"expected a refusal {codes} or a closed channel, got {message['type']} {message['body']}")
            check(not reply or message.get("replyTo") == reply, "the refusal has a wrong or missing replyTo")
            if retires:
                if self.tested == "agent" and message["body"]["code"] == "gap":
                    self.send("work.status", {"requestId": self.variables["$request"]})
                after = self.next_message(WAIT_SECONDS)
                reason = "this failure retires the channel, and it stayed open after the error"
                check_arrived(after is not None, reason)
                check(after == b"", reason)
            else:
                self.expect_silence(QUIET_SECONDS)
            return
        raise Timeout(f"no refusal {codes} and the channel stayed open")

    def check_acked(self):
        """A program that never acknowledges would be retired by a real peer."""
        deadline = time.monotonic() + ACK_SECONDS
        while not self.revoked and self.acked < self.last_data:
            check(time.monotonic() < deadline, "no ACK covers the last data message the peer sent")
            message = self.next_message(0.05)
            if self.answer_if_extra(message):
                continue
            check(not message, f"unexpected {message and message['type']}")
            if message == b"":
                break
        check(self.revoked or self.acked >= self.last_data, "the channel ended without the ACK that was due")

    def cut(self):
        """End this channel and leave the tested program running."""
        self.expect_silence(QUIET_SECONDS)
        self.check_acked()
        self.link.cut_seen = False
        self.link.send(b"")
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.link.cut_seen:
            check_arrived(time.monotonic() < deadline, "no zero-length frame in answer to the channel cut")
            raw = self.link.receive(QUIET_SECONDS)
            check(raw != b"" or self.link.cut_seen, "the program ended at a channel cut")
            if raw:
                try:
                    self.check_in_flight(self.read_envelope(raw))
                except ValueError as error:
                    raise Fail(f"invalid JSON during a channel cut: {error}") from None

    def check_in_flight(self, message):
        """Judge a frame sent before the cut was confirmed. Nothing is sent back: the channel is gone."""
        if message["type"] == "ack":
            self.take_ack(message)
        elif self.extra_query(message):
            self.admit_extra(message["type"], message["body"])
        else:
            check(False, f"unexpected {message['type']} during a channel cut")

    def settle(self):
        """Require that the tested side sends nothing more and has acknowledged."""
        self.expect_silence(QUIET_SECONDS if self.tested == "agent" else HOST_EXIT_SECONDS)
        self.check_acked()

    def finish(self):
        """End cleanly: the program may save and exit when its input closes."""
        self.settle()
        self.link.close_input()
        self.expect_silence(WAIT_SECONDS, until_closed=True)

    def quiet_while_open(self, control=False):
        """Let a query on its way arrive before a test; a channel closed meanwhile tests nothing."""
        self.expect_silence(QUIET_SECONDS + (CONTROL_MARGIN if control else 0))
        check_tested(not self.link.ended())

    def expect_silence(self, seconds, until_closed=False):
        while True:
            message = self.next_message(seconds)
            if self.answer_if_extra(message):
                continue
            if message and self.revoked and message["type"] == "error":
                continue
            check(not message, f"unexpected {message and message['type']} {message and message['body']}")
            check_arrived(not until_closed or message is not None, "the tested program did not end the connection")
            return


class QueryConnection(Connection):
    """core.md's HTTPS query exchange over pipes: a hello session, then one reply per request."""

    def operations(self):
        """A read channel need only serve reads; core.md keeps the rest on ready duplex."""
        return [name for name in self.fixture["operations"] if name in READ_ONLY]

    def check_acked(self):
        pass  # This exchange has no ACK.

    def open(self, step):
        self.start_phase("query hello")
        self.link.send(compact(self.hello()).encode())
        raw = self.read_frame(PHASE_SECONDS)
        self.phase = None
        check(raw, "the query channel closed before hello")
        answer = self.read_envelope(raw)
        check(answer["type"] == "hello", "expected hello on the query channel")
        self.check_hello(answer["body"])
        self.sent = 1  # The hello body was the client's sequence "1".
        self.ready_sent = True

    def next_message(self, seconds=WAIT_SECONDS):
        raw = self.link.receive(seconds)
        return self.read_envelope(raw) if raw else raw


def replace_file(path, value):
    staged = path.with_suffix(".new")
    staged.write_text(json.dumps(value))
    os.replace(staged, path)


class Case:
    memory_type = Memory
    connection_type = Connection

    def __init__(self, case, fixture, tested, command, workspace):
        self.case, self.tested, self.command = case, tested, command
        self.fixture = dict(fixture, operations=fixture["operations"] + case.get("operations", []))
        self.state = workspace / "state"
        self.state.mkdir()
        self.context = workspace / "context.json"
        self.context.write_text(json.dumps(self.fixture))
        self.actions = workspace / "actions.json"
        self.trust = workspace / "trust.json"
        self.worker = workspace / "worker.json"
        self.trusted = {"nowMs": 0, "revoked": []}
        replace_file(self.trust, self.trusted)
        replace_file(self.worker, {"mode": "normal"})
        self.last_epoch = 0
        self.link = None
        self.memory = self.memory_type()
        self.variables = Variables({"$" + key: value for key, value in case.get("defaults", {}).items()})

    def adapter(self, verb, *extra):
        return [*self.command, verb, "--state", str(self.state), "--context", str(self.context), *extra]

    def run(self):
        try:
            self.play_steps()
            self.check_records()
        except Fail as failure:
            if self.host_deadline() and ("channel closed" in str(failure) or isinstance(failure, Timeout)):
                raise Timeout(f"sealed Host pipe deadline; {failure}") from None
            if self.host_deadline():
                raise type(failure)(f"{failure}; sealed Host pipe deadline") from None
            raise
        if self.host_deadline():
            raise NotTested("sealed Host pipe deadline; no refusal established")

    def host_deadline(self):
        """Only the sealed adapter has a known local operator log. Never infer the cause from EOF."""
        log = self.state / "host.log"
        if self.tested != "host" or str(CASES.with_name("sealed_host.py").resolve()) not in self.command:
            return False
        return log.exists() and any('"reason":"pipe deadline"' in line for line in log.read_text().splitlines())

    def play_steps(self):
        connection, epoch, lost = None, 0, False
        try:
            for number, step in enumerate(self.case["steps"], 1):
                if step.get("testing", self.tested) != self.tested:
                    continue
                try:
                    if "connect" in step:
                        epoch += 1
                        connection = self.connect(step["connect"], epoch, number)
                    elif "ready" in step:
                        connection.wait_ready() if self.tested == "agent" else connection.ready()
                    elif "disconnect" in step:
                        connection.cut()
                        connection = None
                    elif "restart" in step:
                        # Always abrupt: the input is never closed first, so only what
                        # the program had already saved survives.
                        if not lost and connection and not connection.interrupt:
                            connection.settle()
                        self.stop()
                        connection, lost = None, False
                    elif "trust" in step:
                        if connection:  # Let a query already on its way arrive first.
                            connection.quiet_while_open(step.get("intact", False))
                        self.trusted = dict(self.trusted, **step["trust"])
                        replace_file(self.trust, self.trusted)
                        if connection:
                            connection.revoked = not step.get("intact", False)
                            connection.untried = True
                    elif "worker" in step:
                        replace_file(self.worker, {"mode": step["worker"]})
                    elif "refused" in step:
                        if step["from"] == self.tested:
                            connection.expect_refusal(step["refused"], step.get("retires", False),
                                                      connection.labels.get(step.get("re")))
                            lost = True
                    else:
                        connection.interrupt = step.get("interrupt", False)
                        connection.play(step)
                        lost = step.get("lost", False)
                except Fail as failure:
                    details = "; extra queries: " + ", ".join(self.memory.extras) if self.memory.extras else ""
                    raise type(failure)(f"step {number}: {failure}{details}") from None
            if connection and not lost:
                connection.finish()
        finally:
            self.stop()

    def stop(self):
        if self.link:
            if not self.link.process.stdout.closed:
                self.link.kill()
            self.link = None

    def start_adapter(self, command):
        """The two bundled Agent adapters signal fixture setup on a private, non-PAP pipe."""
        limit = self.fixture["maxBytes"]
        bundled = any(Path(arg).resolve() in SEALED_AGENTS for arg in self.command if arg.endswith("sealed_agent.py"))
        if self.tested != "agent" or not bundled:
            self.link = Pipes(command, limit)
            return
        reader, writer = os.pipe()
        with os.fdopen(reader, "rb") as setup:
            with os.fdopen(writer, "wb"):
                self.link = Pipes([*command, "--setup-fd", str(writer)], limit, pass_fds=(writer,))
            check_arrived(select.select([setup], [], [], WAIT_SECONDS)[0], "sealed Agent setup timed out")
            check_tested(setup.read(1) == b"1")

    def connect(self, step, epoch, number):
        query = step.get("route") == "query"
        if self.tested == "host":
            replace_file(self.actions, self.variables.fill(step.get("hostDoes", [])))
        if not self.link:
            extra = ["--trust", str(self.trust)]
            if not query:
                extra += (["--actions", str(self.actions)] if self.tested == "host"
                          else ["--worker", str(self.worker)])
            self.start_adapter(self.adapter("query" if query else "run", *extra))
        kind = QueryConnection if query else self.connection_type
        connection = kind(self.link, self.tested, self.fixture, epoch, self.variables, self.memory)
        if self.tested == "host":
            replies = {one["re"]: one for one in self.case["steps"][number:]
                       if one.get("testing", "host") == "host" and one.get("from") == "agent" and "re" in one}
            connection.early_answers = replies
            connection.next_result = next((one["body"] for one in replies.values()
                                           if one.get("type") == "work.result"), None)
        connection.open(step)
        if self.tested == "agent" and not query:
            check(int(connection.epoch) > self.last_epoch, "the accepting Agent reused an epoch")
            self.last_epoch = int(connection.epoch)
        return connection

    def check_records(self):
        """Read the tested program's own records; nothing here is derived from the wire."""
        done = subprocess.run(self.adapter("records"), capture_output=True, timeout=WAIT_SECONDS)
        check(done.returncode == 0, f"records command failed: {done.stderr.decode()[-300:]}")
        requests = json.loads(done.stdout)["requests"]
        known = self.variables.get("$request")
        if known is None and len(requests) == 1:
            known = requests[0]["requestId"]
        mine = [entry for entry in requests if entry["requestId"] == known]
        check(len(mine) <= 1, f"records: {known} is listed twice")
        for entry in requests:
            check(entry in mine or not any(entry.get(name) for name in ("orders", "executions", "reports")),
                  f"records: another request has an order, execution or report: {entry}")
        entry = dict(NO_RECORD, **(mine[0] if mine else {}))
        wanted = dict(self.case["records"][self.tested])
        for label, by_role in self.case.get("recordsIfSent", {}).items():
            if label not in self.memory.skipped:
                wanted.update(by_role.get(self.tested, {}))
        for name, expected in wanted.items():
            self.variables.match(expected, entry[name], f"records.{name}")


def host_control(case):
    """Replay the same actions with a live grant and intact answer, in separate storage."""
    steps = []
    for step in case["steps"]:
        if step.get("testing", "host") != "host":
            continue
        if "corrupt" in step:
            intact = dict(step, intact=True)
            del intact["corrupt"]
            steps.append(intact)
            if step["corrupt"].get("staleChannel"):
                steps.append({"ready": True})
            records = {"orders": ["$order"]}
            break
        if "trust" in step:
            steps.append({"trust": {}, "intact": True})
            continue
        steps.append(step)
    else:
        if not any("intact" in one for one in steps):
            return None
        records = {"reports": [steps[-1]["body"]["content"]["text"]]}
    return dict(case, steps=steps, records={"host": records})


def unsupported(case, tested, command):
    """Return the capabilities the case needs from this role and the program does not declare."""
    needs = set(case.get("needs", {}).get(tested, []))
    if not needs:
        return []
    done = subprocess.run([*command, "describe"], capture_output=True, timeout=WAIT_SECONDS)
    check(done.returncode == 0, f"describe command failed: {done.stderr.decode()[-300:]}")
    return sorted(needs - set(json.loads(done.stdout)["supports"]))


def main(cases_file=CASES, case_type=Case):
    """Run one script with its own case, memory and connection types."""
    document = json.loads(cases_file.read_text())
    cases = {case["id"]: case for case in document["cases"]}
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("case", choices=cases)
    parser.add_argument("--testing", required=True, choices=("host", "agent"), help="role of your program")
    parser.add_argument("--program", required=True, help="adapter command that starts your program")
    args = parser.parse_args()
    case = cases[args.case]
    if args.testing not in case["roles"]:
        parser.error(f"{args.case} has no {args.testing} role")
    name = f"{args.case} ({args.testing})"
    command = shlex.split(args.program)
    def out_of_time(*_):
        raise Timeout(f"no verdict after {CASE_SECONDS:g} seconds")

    signal.signal(signal.SIGALRM, out_of_time)
    with tempfile.TemporaryDirectory(prefix="pap-work-path-") as workspace:
        try:
            signal.setitimer(signal.ITIMER_REAL, CASE_SECONDS)
            missing = unsupported(case, args.testing, command)
            if missing:
                print(f"UNSUPPORTED {name}: the program does not declare {', '.join(missing)}")
                return UNSUPPORTED
            if args.testing == "host" and (control := host_control(case)):
                with tempfile.TemporaryDirectory(prefix="pap-control-") as separate:
                    try:
                        case_type(control, document["fixture"], "host", command, Path(separate)).run()
                    except Fail as failure:
                        if "exceeded 500 ms" in str(failure):
                            raise
                        raise NotTested(f"intact Host control did not complete: {failure}") from None
            case_type(case, document["fixture"], args.testing, command, Path(workspace)).run()
        except (Timeout, subprocess.TimeoutExpired) as failure:
            kind = "not tested" if isinstance(failure, NotTested) else "timing"
            print(f"INCONCLUSIVE {name}: {kind}: {failure}")
            return INCONCLUSIVE
        except (Fail, OSError, ValueError, KeyError, TypeError, AttributeError) as failure:
            print(f"FAIL {name}: {failure}")
            return 1
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    print(f"PASS {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
