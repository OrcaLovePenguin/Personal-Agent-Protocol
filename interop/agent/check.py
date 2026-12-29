"""Standalone controlled probes. No Host adapter is implemented here."""
import argparse
import json
import os
import selectors
import struct
import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

from channel import Session
from coordinator import operate
from shape import OPERATIONS
from store import Store, encode, initial_authority, initial_local

HERE = Path(__file__).resolve().parent


def identity(principal, endpoint, role="agent"):
    return dict(principal=principal, endpoint=endpoint, device=principal + "-device", role=role)


HOST = dict(principal="desk-host", endpoint="01-host", device="desk-device", role="app")
AGENT = dict(principal="count-agent", endpoint="02-agent", device="count-device", role="agent")
APP_OPS = list(OPERATIONS[:9])
PEER_OPS = list(OPERATIONS)


def context(local, peer, pair="pair-count", grant="grant-count", binding="pipe", **extras):
    return dict(local=local, peer=peer, pair=pair, grantRef=grant, grantVersion="1",
                scope="count-text", binding=binding,
                direction="accept" if local["endpoint"] > peer["endpoint"] else "dial", **extras)


def grant(cfg, allowed, reverse=()):
    one, two = cfg["local"], cfg["peer"]
    return dict(pair=cfg["pair"], version="1", expiresMs=10000, authority=two["principal"],
                endpoints=sorted([one["endpoint"], two["endpoint"]]),
                principals=sorted([one["principal"], two["principal"]]),
                identities={party["endpoint"]: party for party in (one, two)},
                directions={two["principal"]: {op: ["count-text"] for op in allowed},
                            one["principal"]: {op: ["count-text"] for op in reverse}})


def read(store):
    with store.transaction() as result:
        return result


def agent_process(root, path, cfg, label):
    context_file = root / (label + ".json")
    context_file.write_bytes(encode(cfg))
    return subprocess.Popen([sys.executable, "-B", str(HERE / "agent.py"), "serve", "--state", str(path),
                             "--authority", str(root / "authority.db"), "--context", str(context_file)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def frame(raw):
    return struct.pack(">I", len(raw)) + raw


class ProbePipe:
    def __init__(self, root, path, cfg, label):
        self.process = agent_process(root, path, cfg, label)
        self.descriptor = self.process.stdout.fileno()
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.descriptor, selectors.EVENT_READ)
        self.proc_error = None

    def send(self, raw):
        self.process.stdin.write(frame(raw))
        self.process.stdin.flush()

    def exact(self, size):
        data = b""
        while len(data) < size:
            if not self.sel.select(0.7):
                raise TimeoutError("Expected a PAP frame")
            chunk = os.read(self.descriptor, size - len(data))
            if not chunk:
                raise EOFError(self.process.stderr.read().decode())
            data += chunk
        return data

    def receive(self):
        size = struct.unpack(">I", self.exact(4))[0]
        return self.exact(size)

    def close(self):
        self.process.stdin.close()
        code = self.process.wait(timeout=1)
        self.proc_error = self.process.stderr.read().decode()
        self.sel.close()
        self.process.stdout.close()
        self.process.stderr.close()
        return code


class ProbeQueue:
    def __init__(self, path, auth, cfg):
        self.qin, self.qout = deque(), deque()
        self.session = Session(cfg, path, auth, lambda raw: self.qout.append((len(raw), raw)))
        self.session.flush()

    def send(self, raw):
        self.qin.append((len(raw), raw))
        while self.qin:
            length, payload = self.qin.popleft()
            assert length == len(payload)
            self.session.receive(payload)
        self.session.tick()

    def receive(self):
        size, raw = self.qout.popleft()
        assert len(raw) == size
        return raw

    def close(self):
        self.session.closed = True
        return 0


class Frames:
    def __init__(self, link):
        self.link = link
        self.seq = 0
        self.synced = False
        self.first = self.read()
        self.channel = self.first["channel"]
        self.epoch = self.first["epoch"]
        assert self.first["type"] == "hello"

    def send(self, kind, payload, reply=None, padded=None):
        self.seq += 1
        msg = dict(v=1, channel=self.channel, epoch=self.epoch, seq=str(self.seq),
                   id=f"h{self.seq}", type=kind)
        if reply:
            msg["replyTo"] = reply
        msg["body"] = payload
        raw = encode(msg)
        if padded is not None:
            assert len(raw) <= padded
            raw = raw.ljust(padded)
        self.link.send(raw)
        return msg["id"]

    def read(self):
        return json.loads(self.link.receive())

    def expect(self, kind, code=None, ack_data=True):
        msg = self.read()
        while msg["type"] == "ack" and kind != "ack":
            msg = self.read()
        assert msg["type"] == kind, (kind, msg)
        if code:
            assert msg["body"] == {"code": code}, msg
        if ack_data and kind not in ("hello", "sync", "ready", "cancel.receipt", "error", "ack"):
            self.send("ack", dict(through=msg["seq"], creditBytes=self.first["body"]["windowBytes"]))
        return msg

    def handshake(self, wants, query=None, stop_then_query=None):
        caps = self.first["body"]
        self.send("hello", dict(role="app", offer=[], want=wants,
                               maxBytes=caps["maxBytes"], windowBytes=caps["windowBytes"]))
        sync = self.expect("sync")
        if stop_then_query:
            ident = self.send("sync", dict(syncId="hr", page="1", last=False, revocations=[],
                              stops=[{"type": "work.cancel", "body": stop_then_query}], queries=[], cursors=[]))
            ready = self.send("sync", dict(syncId="hr", page="2", last=True, revocations=[],
                               stops=[], queries=[{"type": "work.status", "body": query}], cursors=[]))
            previous = self.expect("cancel.receipt")
            assert previous["replyTo"] == ident
        else:
            ready = self.send("sync", dict(syncId="hr", page="1", last=True, revocations=[], stops=[],
                               queries=[{"type": "work.status", "body": query}] if query else [], cursors=[]))
        status = self.expect("work.receipt") if query else None
        if status:
            assert status["replyTo"] == ready
        last = self.expect("ready")
        assert last["replyTo"] == ready and last["body"] == {"syncId": "hr"}
        self.send("ready", {"syncId": sync["body"]["syncId"]}, sync["id"])
        return status


def manifest(request="req-count", text="red green blue", **extra):
    return dict(requestId=request, inputRef="text-count", inputVersion="1", intent="work",
                content={"text": text}, attachments=[], **extra)


def request(man):
    return {key: man[key] for key in ("requestId", "inputRef", "inputVersion")}


def probe_trace(root, binding):
    root.mkdir()
    cfg = context(AGENT, HOST, binding=binding, allocator="fixture", workDelayMs=80, offer=APP_OPS)
    path = root / "agent.db"
    local = Store(path, initial_local)
    auth = Store(root / "authority.db", initial_authority)
    with auth.transaction() as data:
        data.update(clockMs=0, grants={"grant-count": grant(cfg, APP_OPS)})

    def launch(label, override=None):
        values = dict(cfg, **(override or {}))
        return ProbePipe(root, path, values, label) if binding == "pipe" else ProbeQueue(local, auth, values)

    conn = Frames(launch("first"))
    conn.handshake(APP_OPS)
    man = manifest()
    conn.send("input.prepare", man)
    conn.expect("input.prepared")
    conn.send("chat.send", request(man))
    conn.expect("ack")
    conn.expect("work.receipt", ack_data=False)   # Read then deliberately drop at the probe boundary.
    assert conn.link.close() == 0
    # A fresh process, or explicit local scheduling for a detached in-process instance.
    if binding == "queue":
        probe = launch("scheduler")
        probe.session.tick()
        time.sleep(0.09)
        probe.session.tick()
        probe.close()
    time.sleep(0.09)
    recovered = Frames(launch("recovery"))
    outcome = recovered.handshake(APP_OPS, {"requestId": "req-count"})
    assert outcome["body"]["orderId"] == "ord-count" and recovered.channel != conn.channel
    pair = dict(requestId="req-count", orderId="ord-count")
    for _ in range(20):
        recovered.send("work.result.get", pair)
        response = recovered.read()
        while response["type"] == "ack":
            response = recovered.read()
        if response["type"] == "work.result":
            recovered.send("ack", dict(through=response["seq"], creditBytes=8192))
            break
        assert response["body"] == {"code": "busy"}, response
        time.sleep(0.01)
    assert response["body"]["resultRef"] == "count-report-v1"
    recovered.send("work.read", dict(target=pair, kind="report", ref="count-report-v1"))
    assert recovered.expect("work.content")["body"]["content"] == {"text": "Word count: 3."}
    recovered.send("work.cancel", dict(pair, cancelId="late"))
    assert recovered.expect("cancel.receipt")["body"]["state"] == "alreadyTerminal"
    recovered.send("work.cancel", dict(requestId="early", cancelId="preflight"))
    assert recovered.expect("cancel.receipt")["body"]["state"] == "stopped"
    recovered.send("input.prepare", manifest("early", "one"))
    assert recovered.expect("cancel.receipt")["body"]["cancelId"] == "preflight"
    recovered.send("chat.send", request(manifest("early", "one")))
    recovered.expect("error", "unknown")
    live = manifest("interrupt", "one two")
    recovered.send("input.prepare", live)
    recovered.expect("input.prepared")
    recovered.send("chat.send", request(live))
    running_pair = {key: value for key, value in recovered.expect("work.receipt")["body"].items()
                    if key in ("requestId", "orderId")}
    stop = dict(running_pair, cancelId="interrupted-cancel")
    recovered.send("work.cancel", stop)
    dropped = recovered.expect("cancel.receipt")
    assert dropped["body"]["state"] == "pending"
    assert recovered.link.close() == 0
    recovered = Frames(launch("cancel-recovery"))
    outcome = recovered.handshake(APP_OPS, running_pair, stop_then_query=stop)
    assert outcome["body"]["stage"] == "cancelled", outcome
    recovered.send("work.cancel", stop)
    assert recovered.expect("cancel.receipt")["body"]["state"] == "stopped"
    recovered.send("work.read", dict(target=pair, kind="report", ref="hidden"))
    recovered.expect("error", "unknown")
    recovered.send("input.prepare", manifest("collision", "word"))
    recovered.expect("input.prepared")
    reply = dict(manifest("collision", "word"), intent="reply")
    recovered.send("input.prepare", reply)
    recovered.expect("error", "conflict")
    assert recovered.link.close() == 0
    restricted = Frames(launch("no-submit"))
    restricted.handshake([op for op in APP_OPS if op != "work.submit"])
    restricted.send("input.prepare", manifest("no-submit"))
    restricted.expect("input.prepared")
    restricted.send("chat.send", request(manifest("no-submit")))
    restricted.expect("error", "unsupported")
    restricted.link.close()
    slots = next(iter(read(local)["slots"].values()))
    assert slots["req-count"]["order"]["invocations"] == 1
    assert slots["early"].get("order") is None and not slots["early"].get("manifests")
    assert slots["no-submit"].get("order") is None
    assert slots["interrupt"]["order"]["stage"] == "cancelled"
    if binding == "pipe":
        unpaired = launch("wrong-endpoint", {"peer": dict(HOST, endpoint="03-unpaired")})
        assert unpaired.process.wait(timeout=1) == 2 and unpaired.process.stdout.read() == b""
        unpaired.close()
    rev = Frames(launch("revoke"))
    rev.handshake(APP_OPS)
    with auth.transaction() as data:
        data["revoked"].append(["grant-count", "1"])
    if binding == "pipe":
        assert rev.link.process.wait(timeout=1) == 2
        assert rev.link.process.stdout.read() == b""
        rev.link.close()
    else:
        from store import Refusal
        try:
            rev.send("work.read", dict(target=pair, kind="report", ref="count-report-v1"))
        except Refusal as error:
            assert error.code == "denied"
        else:
            raise AssertionError("Revoked read admitted")
    print(f"{binding}: original work, process/session recovery, cancellation variants, key collision, capability and revocation passed")


def pump(left, right, stop, drop=None):
    streams = {}
    with selectors.DefaultSelector() as selector:
        for source, target in ((left, right), (right, left)):
            descriptor = source.stdout.fileno()
            selector.register(descriptor, selectors.EVENT_READ)
            streams[descriptor] = (target, bytearray())
        until = time.monotonic() + 2
        while not stop():
            assert time.monotonic() < until, "peer conversation timed out"
            for key, _ in selector.select(0.01):
                target, buffer = streams[key.fd]
                part = os.read(key.fd, 65536)
                if not part:
                    for proc in (left, right):
                        if proc.poll() is not None:
                            raise EOFError(proc.stderr.read().decode())
                    raise EOFError("Peer closed")
                buffer.extend(part)
                while len(buffer) >= 4:
                    size = struct.unpack(">I", buffer[:4])[0]
                    if len(buffer) < size + 4:
                        break
                    raw = bytes(buffer[4:size + 4])
                    del buffer[:size + 4]
                    msg = json.loads(raw)
                    if not (drop and drop(msg)):
                        target.stdin.write(frame(raw))
                        target.stdin.flush()
            if drop and drop(None):
                return


def terminate(*peers):
    for participant in peers:
        participant.stdin.close()
    for participant in peers:
        participant.wait(timeout=1)
        participant.stdout.close()
        participant.stderr.close()


def delegation_trace(root, cancel_successor=False):
    root.mkdir()
    A, B, C = identity("A", "11-A"), identity("B", "12-B"), identity("C", "13-C")
    a_b = context(A, B, "ab", "grant-ab", offer=PEER_OPS, want=PEER_OPS)
    a_c = context(A, C, "ac", "grant-ac", offer=PEER_OPS, want=PEER_OPS)
    b_a = context(B, A, "ab", "grant-ab", offer=PEER_OPS, want=PEER_OPS)
    c_a = context(C, A, "ac", "grant-ac", offer=PEER_OPS, want=PEER_OPS)
    authority = Store(root / "authority.db", initial_authority)
    with authority.transaction() as auth:
        auth.update(clockMs=0, grants={"grant-ab": grant(b_a, PEER_OPS), "grant-ac": grant(c_a, PEER_OPS)})
    a_path, b_path, c_path = (root / f"{name}.db" for name in ("A", "B", "C"))
    alpha, beta, gamma = (Store(path, initial_local) for path in (a_path, b_path, c_path))

    def member(executor, assignment):
        label = executor.lower()
        delegate = dict(requestId=f"r-{label}", root="root", parent="root", lineage=[dict(agent="A", order="root")],
                        operation="count-operation", assignment=assignment, goalRef="goal-v1", grantRef=f"grant-a{label}",
                        grantVersion="1", expiresAt="1970-01-01T00:00:09Z", budgetRef=f"reservation-{label}",
                        redelegate=False, context={"ref": "words", "version": "1"})
        return dict(executor=executor, pair=f"a{label}", scope="count-text", units=1, unit="synthetic",
                    text="café  tea\nleaf mint", delegate=delegate)

    def decide(action, payload):
        with alpha.transaction() as local, authority.transaction() as auth:
            return operate(local, auth, a_b, action, payload)

    op = decide("open", dict(ceiling=1, unit="synthetic", member=member("B", "1")))
    do = {"operation": op, "assignment": "1"}
    sent = decide("submit", do)
    seen = []
    left, right = agent_process(root, a_path, a_b, "A-first"), agent_process(root, b_path, b_a, "B-first")

    def drop(msg):
        if msg and msg["type"] == "work.receipt":
            seen.append(msg["body"])
        return bool(seen)

    pump(left, right, lambda: False, drop=drop)
    terminate(left, right)
    assert next(row for row in read(alpha)["outbox"] if row["id"] == sent)["state"] == "sent"
    assert seen[0]["stage"] == "accepted"
    left, right = agent_process(root, a_path, a_b, "A-recover"), agent_process(root, b_path, b_a, "B-recover")
    pump(left, right, lambda: bool(read(alpha)["received"]))
    assert read(alpha)["received"][-1]["body"]["orderId"] == seen[0]["orderId"]
    from store import Refusal
    try:
        decide("replace", dict(do, revision=1, round="1", member=member("C", "2")))
    except Refusal as error:
        assert error.code == "conflict"
    else:
        raise AssertionError("A assigned before proof")
    decide("freeze", dict(do, revision=1))
    pump(left, right, lambda: read(alpha)["received"][-1]["type"] == "work.report")
    assert read(alpha)["received"][-1]["body"]["state"] == "unsent"
    with beta.transaction() as ledger:
        ledger["commands"].append(dict(action="release", operation=op))
    for _ in range(5):
        time.sleep(0.006)
    assert not read(authority)["effects"]
    terminate(left, right)
    assign = dict(do, revision=2, round="1", member=member("C", "2"))
    decide("replace", assign)
    try:
        decide("replace", assign)
    except Refusal as error:
        assert error.code == "conflict"
    else:
        raise AssertionError("Second assignment won")
    if cancel_successor:
        assert decide("cancel-root", {"operation": op}) == "pending"
    left, right = agent_process(root, a_path, a_c, "A-assign"), agent_process(root, c_path, c_a, "C-assign")
    pump(left, right, lambda: any(row["type"] == "assign.receipt" for row in read(alpha)["received"]))
    if cancel_successor:
        pump(left, right, lambda: read(authority)["operations"][op]["members"]["2"].get("settled"))
        assert decide("cancel-root", {"operation": op}) == "pending"
        c_slots = next(iter(read(gamma)["slots"].values()))
        assert c_slots["r-c"].get("tombstone") and "order" not in c_slots["r-c"]
        try:
            decide("submit", {"operation": op, "assignment": "2"})
        except Refusal as error:
            assert error.code == "conflict"
        else:
            raise AssertionError("Late assignment receipt reopened a cancelled root")
        terminate(left, right)
        left, right = agent_process(root, a_path, a_b, "A-stop"), agent_process(root, b_path, b_a, "B-stop")
        pump(left, right, lambda: any(row["pair"] == "ab" and row["type"] == "cancel.receipt"
                                      for row in read(alpha)["received"]))
        assert decide("cancel-root", {"operation": op}) == "pending"
        pump(left, right, lambda: read(authority)["operations"][op]["members"]["1"].get("settled"))
        assert decide("cancel-root", {"operation": op}) == "stopped"
        assert not read(authority)["effects"]
        terminate(left, right)
        print("peer pipes: committed successor included in root stop, late assignment receipt could not release it, pending until both peers proved stop")
        return
    decide("submit", {"operation": op, "assignment": "2"})
    pump(left, right, lambda: read(alpha)["received"][-1]["body"].get("requestId") == "r-c"
         and read(alpha)["received"][-1]["type"] == "work.receipt")
    assert not read(authority)["effects"]
    with gamma.transaction() as ledger:
        ledger["commands"].append(dict(action="release", operation=op))
    pump(left, right, lambda: any(effect.get("disclosure") for effect in read(authority)["effects"].values()))
    # The effect authority is committed before status/result delivery.
    with alpha.transaction() as ledger:
        from coordinator import queue
        queue(ledger, "ac", "work.status", {"requestId": "r-c"})
    pump(left, right, lambda: read(alpha)["received"][-1]["body"].get("stage") == "completed")
    pair = {key: read(alpha)["received"][-1]["body"][key] for key in ("requestId", "orderId")}
    with alpha.transaction() as ledger:
        queue(ledger, "ac", "work.result.get", pair)
    pump(left, right, lambda: read(alpha)["received"][-1]["type"] == "work.result")
    with alpha.transaction() as ledger:
        result = ledger["received"][-1]["body"]
        queue(ledger, "ac", "work.read", dict(target=pair, kind="report", ref=result["resultRef"]))
    pump(left, right, lambda: read(alpha)["received"][-1]["type"] == "work.content")
    assert read(alpha)["received"][-1]["body"]["content"] == {"text": "Word count: 4."}
    effects = read(authority)["effects"]
    assert len(effects) == 1 and next(iter(effects.values()))["executor"] == "C"
    assert read(authority)["operations"][op]["spent"] == 1
    terminate(left, right)
    print("peer pipes: three separate Agent ledgers, lost-receipt recovery, early replacement rejected, verified freeze, single successor and effect passed")


def credit_trace(root, binding):
    root.mkdir()
    cfg = context(AGENT, HOST, binding=binding, allocator="fixture", offer=APP_OPS,
                  maxBytes=256, windowBytes=256, pauseIngress=True)
    path = root / "agent.db"
    local = Store(path, initial_local)
    auth = Store(root / "authority.db", initial_authority)
    with auth.transaction() as state:
        state.update(clockMs=0, grants={"grant-count": grant(cfg, APP_OPS)})
    transport = ProbePipe(root, path, cfg, "credit") if binding == "pipe" else ProbeQueue(local, auth, cfg)
    conn = Frames(transport)
    conn.handshake(APP_OPS)
    man = manifest(text="café")
    message_id = conn.send("input.prepare", man, padded=256)
    assert message_id == "h4"
    assert conn.expect("ack")["body"] == {"through": "4", "creditBytes": 0}
    with local.transaction() as state:
        state["commands"].append({"action": "ingress", "paused": False})
    if binding == "queue":
        transport.session.tick()
    assert conn.expect("ack")["body"] == {"through": "4", "creditBytes": 256}
    conn.expect("input.prepared")
    conn.send("chat.send", request(man))
    conn.expect("work.receipt")
    conn.send("ack", dict(through="999", creditBytes=256)) if binding == "pipe" else None
    if binding == "pipe":
        assert transport.process.wait(timeout=1) == 2 and transport.process.stdout.read() == b""
    else:
        from store import Refusal
        try:
            conn.send("ack", dict(through="999", creditBytes=256))
        except Refusal as error:
            assert error.code == "invalid"
        else:
            raise AssertionError("Forged watermark was accepted")
    transport.close()
    print(f"{binding}: 256-byte UTF-8 occupied window, same-watermark credit restoration, forged ACK rejection passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.scratch) as directory:
        root = Path(directory)
        probe_trace(root / "pipe", "pipe")
        probe_trace(root / "queue", "queue")
        credit_trace(root / "credit-pipe", "pipe")
        credit_trace(root / "credit-queue", "queue")
        delegation_trace(root / "peers")
        delegation_trace(root / "peer-cancel", cancel_successor=True)


if __name__ == "__main__":
    main()
