"""Play the other side of one work-path case against a program under test.

The case file holds every expectation. This program holds only the wire rules
from core.md that apply to every case: framing, envelope, handshake and ACK.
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
WAIT_SECONDS = 5
QUIET_SECONDS = 0.2
ENVELOPE = {"v", "channel", "epoch", "seq", "id", "type", "body"}


class Fail(Exception):
    pass


def check(condition, reason):
    if not condition:
        raise Fail(reason)


class Pipes:
    """One process per connection, framed as core.md's synthetic pipe profile."""

    def __init__(self, command, limit):
        self.limit, self.buffer = limit, b""
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True,
        )

    def send(self, raw):
        try:
            self.process.stdin.write(struct.pack(">I", len(raw)) + raw)
            self.process.stdin.flush()
        except BrokenPipeError:
            pass  # A Host may exit before the last ACK. Reading still shows what it sent.

    def receive(self, seconds):
        """Return one frame, b"" at end of stream, or None when nothing arrived in time."""
        deadline = time.monotonic() + seconds
        while True:
            if len(self.buffer) >= 4:
                size = struct.unpack(">I", self.buffer[:4])[0]
                check(0 < size <= self.limit, f"frame length {size} is outside 1..{self.limit}")
                if len(self.buffer) >= 4 + size:
                    raw, self.buffer = self.buffer[4:4 + size], self.buffer[4 + size:]
                    return raw
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.process.stdout], [], [], remaining)[0]:
                return None
            data = os.read(self.process.stdout.fileno(), 65536)
            if not data:
                check(not self.buffer, "stream ended inside a frame")
                return b""
            self.buffer += data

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
            missing = expected.keys() - actual.keys()
            extra = actual.keys() - expected.keys() - set(optional)
            check(not missing and not extra, f"{where}: missing {sorted(missing)}, unexpected {sorted(extra)}")
            for key, value in expected.items():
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
        if isinstance(rule, list):
            check(actual in rule, f"{where}: expected one of {rule}, got {actual!r}")
        else:
            check(isinstance(actual, str) and actual.isdecimal() and int(actual) >= rule["atLeast"],
                  f"{where}: expected a decimal of at least {rule['atLeast']}, got {actual!r}")


class Connection:
    """One channel, seen from the peer. `tested` is the role of the other end."""

    def __init__(self, link, tested, fixture, epoch, variables):
        self.link, self.tested, self.fixture, self.variables = link, tested, fixture, variables
        self.mine = "agent" if tested == "host" else "host"
        self.channel = "c-" + uuid.uuid4().hex[:8] if tested == "host" else None
        self.epoch = str(epoch) if tested == "host" else None
        self.sent = self.received = 0
        self.seen_ids = set()
        self.labels = {}
        self.requests = {}
        self.unanswered = set()
        self.tested_ready = self.ready_sent = False
        self.last_page = self.sync_id = self.peer_sync_id = None

    def send(self, kind, body, reply=None):
        self.sent += 1
        message = {"v": 1, "channel": self.channel, "epoch": self.epoch, "seq": str(self.sent),
                   "id": f"peer-{self.sent}", "type": kind, "body": body}
        if reply:
            message["replyTo"] = reply
        self.link.send(json.dumps(message, separators=(",", ":")).encode())
        return message["id"]

    def next_message(self, seconds=WAIT_SECONDS):
        """Return the next message that carries meaning, handling ACK and ready here."""
        while True:
            raw = self.link.receive(seconds)
            if not raw:
                return raw
            message = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
            check(isinstance(message, dict) and ENVELOPE <= message.keys() <= ENVELOPE | {"replyTo"}
                  and message["v"] == 1, f"invalid envelope: {raw[:200]!r}")
            if self.channel is None:
                self.channel, self.epoch = message["channel"], message["epoch"]
            check((message["channel"], message["epoch"]) == (self.channel, self.epoch),
                  "message for another channel or epoch")
            self.received += 1
            check(message["seq"] == str(self.received) and message["id"] not in self.seen_ids,
                  f"sequence or ID error at {message['type']}")
            self.seen_ids.add(message["id"])
            if message["type"] == "ack":
                through = message["body"].get("through", "")
                check(through.isdecimal() and int(through) <= self.sent, "ACK beyond what was sent")
                continue
            if message["type"] != "hello":  # No ACK is due before both hellos.
                self.send("ack", {"through": str(self.received), "creditBytes": self.fixture["windowBytes"]})
            if message["type"] != "ready":
                return message
            check(not self.tested_ready and message.get("replyTo") == self.last_page
                  and message["body"] == {"syncId": self.peer_sync_id}, "ready does not match the sync round")
            check(not self.unanswered, "ready arrived before the reply to a reconciliation query")
            self.tested_ready = True

    def expect(self, kind=None):
        message = self.next_message()
        check(message is not None, f"timed out waiting for {kind}")
        check(message != b"", f"channel closed while waiting for {kind}")
        if kind:
            check(message["type"] == kind, f"expected {kind}, got {message['type']} {message['body']}")
        return message

    def open(self, step):
        operations = self.fixture["operations"]
        hello = {"role": self.fixture[self.mine]["role"],
                 "offer": operations if self.mine == "agent" else [],
                 "want": operations if self.mine == "host" else [],
                 "maxBytes": self.fixture["maxBytes"], "windowBytes": self.fixture["windowBytes"]}
        if self.tested == "host":
            self.send("hello", hello)
        theirs = self.expect("hello")["body"]
        check(theirs.get("role") == self.fixture[self.tested]["role"], "wrong role in hello")
        named = theirs.get("offer" if self.tested == "agent" else "want", [])
        check(set(operations) <= set(named), f"hello lacks {sorted(set(operations) - set(named))}")
        if self.tested == "agent":
            self.send("hello", hello)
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
        remaining, page = list(queries), 0
        while True:
            message = self.expect("sync")
            body, page = message["body"], page + 1
            self.sync_id = self.sync_id or body.get("syncId")
            check(body.get("syncId") == self.sync_id and body.get("page") == str(page), "bad sync page")
            check(body.keys() == {"syncId", "page", "last", "revocations", "stops", "queries", "cursors"}
                  and body["revocations"] == body["stops"] == body["cursors"] == [] and len(body["queries"]) <= 1,
                  f"unexpected reconciliation page: {body}")
            for entry in body["queries"]:
                check(remaining, f"unexpected reconciliation query: {entry}")
                query = remaining.pop(0)
                self.variables.match({"type": query["type"], "body": query["body"]}, entry, "sync query")
                self.labels[query["as"]] = message["id"]
            if body.get("last"):
                check(not remaining, f"sync lacks {[q['type'] + ' ' + json.dumps(q['body']) for q in remaining]}")
                self.tested_page = message["id"]
                return

    def ready(self):
        if not self.ready_sent:
            self.send("ready", {"syncId": self.sync_id}, self.tested_page)
            self.ready_sent = True

    def wait_ready(self):
        self.ready()
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.tested_ready:
            check(time.monotonic() < deadline, "timed out waiting for ready")
            message = self.next_message(QUIET_SECONDS)
            check(message != b"", "channel closed before ready")
            check(not message, f"expected ready, got {message and message['type']}")

    def play(self, step):
        """Send the step when the peer owns its sender role, otherwise require it."""
        if step["from"] == self.mine:
            self.play_send(step)
        else:
            self.play_receive(step)

    def play_send(self, step):
        body = self.variables.fill(step["body"])
        if step.get("lost"):
            return
        reply = self.labels[step["re"]] if "re" in step else None
        identifier = self.send(step["type"], body, reply)
        self.unanswered.discard(reply)
        if "as" in step:
            self.labels[step["as"]] = identifier
            self.requests[step["as"]] = (step["type"], body)

    def play_receive(self, step):
        for _ in range(40):
            if self.tested == "host":
                check(self.ready_sent, f"{step['type']} expected before ready")
            message = self.expect()
            reply = self.labels[step["re"]] if "re" in step else None
            if step.get("retry") == "busy" and message["type"] == "error" and message["body"] == {"code": "busy"}:
                time.sleep(0.05)
                self.labels[step["re"]] = self.send(*self.requests[step["re"]])
                continue
            check(message["type"] == step["type"],
                  f"expected {step['type']}, got {message['type']} {json.dumps(message['body'])}")
            check(self.tested == "agent" or self.tested_ready, f"{step['type']} arrived before ready")
            check(message.get("replyTo") == reply, f"{step['type']}: wrong or missing replyTo")
            self.variables.match(step["body"], message["body"], step["type"],
                                 step.get("vary", {}), step.get("optional", ()))
            self.unanswered.discard(reply)
            if "as" in step:
                self.labels[step["as"]] = message["id"]
            return
        raise Fail(f"{step['type']}: still busy")

    def finish(self):
        """End cleanly and require that the tested side sends nothing more."""
        if self.tested == "agent":
            self.expect_silence(QUIET_SECONDS)
            self.link.close_input()
        self.expect_silence(WAIT_SECONDS, until_closed=True)

    def expect_silence(self, seconds, until_closed=False):
        message = self.next_message(seconds)
        check(not message, f"unexpected {message and message['type']} {message and message['body']}")
        check(not until_closed or message == b"", "the tested program did not end the connection")


class Case:
    def __init__(self, case, fixture, tested, command, workspace):
        self.case, self.fixture, self.tested, self.command = case, fixture, tested, command
        self.state = workspace / "state"
        self.state.mkdir()
        self.context = workspace / "context.json"
        self.context.write_text(json.dumps(fixture))
        self.actions = workspace / "actions.json"
        self.last_epoch = 0
        self.variables = Variables({"$" + key: value for key, value in case.get("defaults", {}).items()})

    def adapter(self, verb, *extra):
        return [*self.command, verb, "--state", str(self.state), "--context", str(self.context), *extra]

    def run(self):
        connection, epoch, lost = None, 0, False
        try:
            for number, step in enumerate(self.case["steps"], 1):
                if step.get("testing", self.tested) != self.tested:
                    continue
                try:
                    if "connect" in step:
                        epoch += 1
                        connection = self.connect(step["connect"], epoch)
                    elif "ready" in step:
                        connection.wait_ready() if self.tested == "agent" else connection.ready()
                    elif "disconnect" in step:
                        if not lost:
                            connection.finish()
                        connection.link.kill()
                        connection, lost = None, False
                    else:
                        connection.play(step)
                        lost = step.get("lost", False)
                except Fail as failure:
                    raise Fail(f"step {number}: {failure}") from None
            connection.finish()
        finally:
            if connection:
                connection.link.kill()
        self.check_records()

    def connect(self, step, epoch):
        extra = []
        if self.tested == "host":
            self.actions.write_text(json.dumps(step.get("hostDoes", [])))
            extra = ["--actions", str(self.actions)]
        link = Pipes(self.adapter("run", *extra), self.fixture["maxBytes"])
        connection = Connection(link, self.tested, self.fixture, epoch, self.variables)
        try:
            connection.open(step)
            if self.tested == "agent":
                check(int(connection.epoch) > self.last_epoch, "the accepting Agent reused an epoch")
                self.last_epoch = int(connection.epoch)
        except BaseException:
            link.kill()
            raise
        return connection

    def check_records(self):
        """Read the tested program's own records; nothing here is derived from the wire."""
        done = subprocess.run(self.adapter("records"), capture_output=True, timeout=WAIT_SECONDS)
        check(done.returncode == 0, f"records command failed: {done.stderr.decode()[-300:]}")
        requests = json.loads(done.stdout)["requests"]
        check(len(requests) == 1, f"records: expected one request, got {requests}")
        expected = {"requestId": "$request", **self.case["records"][self.tested]}
        self.variables.match(expected, requests[0], "records")


def main():
    document = json.loads(CASES.read_text())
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
    with tempfile.TemporaryDirectory(prefix="pap-work-path-") as workspace:
        try:
            Case(case, document["fixture"], args.testing, shlex.split(args.program), Path(workspace)).run()
        except (Fail, OSError, ValueError, KeyError, TypeError, AttributeError,
                subprocess.TimeoutExpired) as failure:
            print(f"FAIL {name}: {failure}")
            return 1
    print(f"PASS {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
