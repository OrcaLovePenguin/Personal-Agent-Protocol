"""Stand in for the tested side by saying exactly what the case file says.

This checks the checker and the case file: every case can be played to the end,
and a changed answer is caught, including for capabilities the sealed programs
lack. It implements no protocol behaviour and is evidence about no product.
"""

import argparse
import json
import os
from pathlib import Path
import sys

import peer

SUPPORTS = ["attachment", "evidence", "followup", "query-channel", "reconnect", "trust", "worker"]


def split(steps):
    """Group a role's steps by the channel that opens each group."""
    groups = []
    for step in steps:
        if "connect" in step:
            groups.append([step])
        elif groups:  # Settings written before the first channel are the peer's.
            groups[-1].append(step)
    return groups


class Mirror:
    memory_type = peer.Memory
    connection_type = peer.Connection

    def __init__(self, case, fixture, role, state, broken):
        self.case, self.fixture, self.role, self.broken = case, fixture, role, broken
        self.other = "agent" if role == "host" else "host"
        self.memo = state / "mirror.json"
        saved = json.loads(self.memo.read_text()) if self.memo.exists() else {"channels": 0, "variables": {}}
        self.opened = saved["channels"]
        self.observed = saved.get("observed", {})
        self.trust = state.parent / "trust.json"
        self.variables = peer.Variables({"$" + k: v for k, v in case.get("defaults", {}).items()})
        self.variables.update(saved["variables"])
        self.memory = self.memory_type()
        self.link = peer.Link(0, sys.stdout.buffer, 65536)

    def save(self):
        peer.replace_file(self.memo, {"channels": self.opened, "variables": self.variables,
                                     "observed": self.observed})

    def run(self):
        steps = [s for s in self.case["steps"] if s.get("testing", self.role) == self.role]
        for group in split(steps)[self.opened:]:
            self.opened += 1
            self.save()
            if not self.channel(group):
                return

    def channel(self, group):
        """Play one channel. True means a cut was answered and another channel follows."""
        opening = group[0]["connect"]
        kind = peer.QueryConnection if opening.get("route") == "query" else self.connection_type
        connection = kind(self.link, self.other, self.fixture, self.opened, self.variables, self.memory)
        if kind is peer.QueryConnection:
            self.serve_query(connection)
        else:
            connection.open(opening)
        deferred = self.broken.get("deferReady") if self.opened == 2 else None
        for step in group[1:]:
            if "ready" in step:
                if deferred:
                    if deferred == "extra":
                        connection.send("work.result.get", self.variables.fill({"requestId": "$request", "orderId": "$order"}))
                        connection.expect("error")
                        connection.ready()
                    continue
                connection.wait_ready() if self.other == "agent" else connection.ready()
            elif "disconnect" in step:
                self.drain(connection)
                if "inFlight" in self.broken:
                    connection.send("work.status", self.variables.fill(self.broken["inFlight"]))
                self.link.send(b"")
                return True
            elif "restart" in step:
                break
            elif "refused" in step:
                if self.observed.get("orders"):
                    if not connection.ready_sent:
                        connection.ready()
                    self.drain(connection)
                    return False
                if step["from"] == self.role and not self.refuse(connection, step):
                    return False
            elif "from" in step:
                self.play(connection, step)
                if deferred == step.get("type") and deferred:
                    connection.ready()
            self.save()
        self.drain(connection)
        return False

    def serve_query(self, connection):
        self.link.receive(peer.WAIT_SECONDS)
        connection.received = 1  # The hello body was sequence "1".
        connection.send("hello", dict(connection.hello(), **self.broken.get("hello", {})))

    def drain(self, connection):
        """Keep acknowledging until the peer cuts or closes the channel."""
        while connection.next_message(peer.WAIT_SECONDS):
            pass

    def play(self, connection, step):
        if not self.memory.applies(step):
            return
        if step["from"] == self.role:
            if step.get("may"):
                self.memory.skipped.add(step["as"])
                return
            body = self.variables.fill(step["body"])
            body.update(self.broken.get("set", {}).get(step["type"], {}))
            self.save()
            reply = connection.labels.get(step.get("re"))
            for _ in range(2 if self.broken.get("again") == step["type"] else 1):
                connection.send(step["type"], body, reply)
            connection.unanswered.discard(reply)
            if "as" in step:
                connection.labels[step["as"]] = f"peer-{connection.sent}"
        elif not step.get("lost"):
            if "corrupt" in step:
                raw = self.read_unchecked(connection)
                if self.role == "host" and raw and len(raw) <= self.fixture["maxBytes"]:
                    try:
                        receipt = connection.read_envelope(raw)
                    except peer.Fail:
                        return
                    self.observed["orders"] = [receipt["body"]["orderId"]]
                    connection.send("ack", {"through": str(connection.received),
                                            "creditBytes": self.fixture["windowBytes"]})
                return
            message = connection.expect(step["type"])
            if self.role == "host" and step["type"] == "work.content":
                trust = json.loads(self.trust.read_text())
                if not trust["revoked"] and trust["nowMs"] == 0 and step["body"]["kind"] == "report":
                    self.observed["reports"] = [message["body"]["content"]["text"]]
            self.variables.match(step["body"], message["body"], step["type"],
                                 step.get("vary", {}), step.get("optional", ()))
            connection.unanswered.discard(message.get("replyTo"))
            if "as" in step:
                connection.labels[step["as"]] = message["id"]

    def read_unchecked(self, connection):
        """Take the peer's broken frame without judging it, past any ready or ACK."""
        while raw := self.link.receive(peer.WAIT_SECONDS):
            if json.loads(raw)["type"] not in ("ready", "ack"):
                return raw
            connection.read_envelope(raw)  # Preserve sequence numbers for an intact control.

    def refuse(self, connection, step):
        """True when the refusal leaves the channel in use, as a query refusal does."""
        reply = self.broken.get("reply", connection.labels.get(step.get("re")))
        if self.broken.get("close") == step.get("re") and "close" in self.broken:
            return False
        if "answer" in self.broken:
            answer = self.broken["answer"]
            connection.send(answer["type"], self.variables.fill(answer["body"]), reply)
        elif reply:
            connection.send("error", {"code": step["refused"][0]}, reply)
            if isinstance(connection, peer.QueryConnection):
                return True
        if reply and not step.get("retires"):
            self.drain(connection)
        return False  # Ending the process closes the channel.

    def records(self):
        expected = self.variables.fill(self.case["records"][self.role])
        entry = dict(peer.NO_RECORD, requestId=self.variables.get("$request", "none"), **expected)
        entry.update(self.observed)
        entry.update(self.broken.get("records", {}))
        return {"requests": [entry]}


def main(cases_file=peer.CASES, mirror_type=Mirror, supports=SUPPORTS):
    """Run a mirror with only its own cases and declared capabilities."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", required=True)
    parser.add_argument("--role", required=True, choices=("host", "agent"))
    parser.add_argument("--break", dest="broken", type=json.loads, default={})
    parser.add_argument("verb", choices=("describe", "run", "query", "records"))
    for name in ("--state", "--context", "--trust", "--worker", "--actions"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.verb == "describe":
        print(json.dumps({"supports": supports}))
        return
    document = json.loads(cases_file.read_text())
    case = next(one for one in document["cases"] if one["id"] == args.case)
    fixture = json.loads(args.context.read_text())
    mirror = mirror_type(case, fixture, args.role, args.state, args.broken)
    if args.verb == "records":
        print(json.dumps(mirror.records()))
        return
    try:
        mirror.run()
    except (peer.Fail, OSError) as failure:
        print(f"mirror: {failure}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
