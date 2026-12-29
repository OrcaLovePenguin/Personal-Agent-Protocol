"""Controlled checks for the revised draft. Uses real, separate Agent processes."""
import argparse
import base64
import subprocess
import sys
import tempfile
from pathlib import Path

from ancestor import order_key
from check import (AGENT, APP_OPS, HERE, HOST, Frames, ProbePipe, agent_process, context,
                   grant, identity, manifest, pump, read, request, terminate)
from coordinator import operate, queue
from shape import OPERATIONS
from store import Refusal, Store, initial_authority, initial_local


def check_privacy(root):
    root.mkdir()
    cfg = context(AGENT, HOST, allocator="fixture", offer=APP_OPS)
    local = Store(root / "agent.db", initial_local)
    authority = Store(root / "authority.db", initial_authority)
    with authority.transaction() as data:
        data.update(clockMs=0, grants={"grant-count": grant(cfg, APP_OPS)})
    conn = Frames(ProbePipe(root, root / "agent.db", cfg, "proof"))
    conn.handshake(APP_OPS)
    reserved = manifest("retained", "red green blue")
    conn.send("input.prepare", reserved)
    conn.expect("input.prepared")
    conn.send("work.cancel", {"requestId": "retained", "cancelId": "s-retained"})
    conn.expect("cancel.receipt")
    conn.send("chat.send", request(reserved))
    assert conn.expect("cancel.receipt")["body"]["cancelId"] == "s-retained"
    conn.send("chat.send", dict(request(reserved), inputVersion="2"))
    conn.expect("error", "unknown")
    # Model retention loss independently of the wire, preserving the tombstone.
    with local.transaction() as data:
        next(iter(data["slots"].values()))["retained"]["manifests"].clear()
    conn.send("chat.send", request(reserved))
    conn.expect("error", "unknown")
    conn.send("input.prepare", reserved)
    assert conn.expect("cancel.receipt")["body"]["cancelId"] == "s-retained"
    conn.send("chat.send", request(reserved))
    conn.expect("error", "unknown")
    conn.send("work.status", {"requestId": "retained"})
    assert conn.expect("cancel.receipt")["body"]["cancelId"] == "s-retained"
    conn.link.close()
    with authority.transaction() as data:
        caller = data["grants"]["grant-count"]["directions"][HOST["principal"]]
        caller["input.prepare"].append("hidden-scope")
        caller["work.submit"].append("hidden-scope")
        caller["chat.send"].append("hidden-scope")
    conn = Frames(ProbePipe(root, root / "agent.db", dict(cfg, scope="hidden-scope"), "seed-hidden"))
    conn.handshake(APP_OPS)
    conn.send("input.prepare", manifest("hidden"))
    conn.expect("input.prepared")
    conn.link.close()
    conn = Frames(ProbePipe(root, root / "agent.db", cfg, "privacy"))
    conn.handshake([kind for kind in APP_OPS if kind != "work.submit"])
    before = read(local)["slots"]
    for identifier in ("hidden", "absent"):
        conn.send("work.cancel", {"requestId": identifier, "cancelId": f"try-{identifier}"})
        conn.expect("error", "unknown")
    for identifier in ("retained", "absent"):
        conn.send("chat.send", request(manifest(identifier)))
        conn.expect("error", "unknown")
    conn.link.close()
    assert read(local)["slots"] == before
    print("intent: retained exact work proof returned stop, lost or mismatched proof returned unknown; hidden and absent cancellation matched without writes")


def check_pages(root):
    root.mkdir()
    cfg = context(AGENT, HOST, allocator="fixture", offer=APP_OPS)
    local = Store(root / "agent.db", initial_local)
    authority = Store(root / "authority.db", initial_authority)
    with authority.transaction() as data:
        data.update(clockMs=0, grants={"grant-count": grant(cfg, APP_OPS)})
    conn = Frames(ProbePipe(root, root / "agent.db", cfg, "first"))
    conn.handshake(APP_OPS)
    man = manifest()
    conn.send("input.prepare", man)
    conn.expect("input.prepared")
    conn.send("chat.send", request(man))
    conn.expect("work.receipt")
    target = dict(requestId="req-count", orderId="ord-count")
    report = dict(target=target, kind="report", ref="count-report-v1")

    def page_read(offset):
        payload = dict(report, page={"offset": str(offset), "limitBytes": 8})
        conn.send("work.read", payload)

    # Confirm durable completion by exiting the connection and letting the work settle on restart.
    conn.link.close()
    conn = Frames(ProbePipe(root, root / "agent.db", cfg, "settle"))
    conn.handshake(APP_OPS, target)
    import time
    for _ in range(100):
        if next(iter(read(local)["slots"].values()))["req-count"]["order"]["stage"] == "completed":
            break
        time.sleep(0.005)
    page_read(0)
    first = conn.expect("work.content")["body"]["page"]
    page_read(first["nextOffset"])
    second = conn.expect("work.content")["body"]["page"]
    assert base64.b64decode(first["bytes"]) + base64.b64decode(second["bytes"]) == b'{"text":"Word co'
    with authority.transaction() as data:
        data["grants"]["grant-count"]["reportProjection"] = {HOST["principal"]: "redacted"}
    page_read(second["nextOffset"])
    conn.expect("error", "unknown")
    conn.link.close()
    conn = Frames(ProbePipe(root, root / "agent.db", cfg, "reauthorized"))
    conn.handshake(APP_OPS)
    page_read(first["nextOffset"])
    conn.expect("error", "gap")
    offset, total, payload = "0", None, b""
    while offset != total:
        page_read(offset)
        packet = conn.expect("work.content")["body"]["page"]
        assert packet["offset"] == offset
        payload += base64.b64decode(packet["bytes"])
        total, offset = packet["totalBytes"], packet["nextOffset"]
    assert total == first["totalBytes"] and payload == b'{"text":"[data omitted]"}'
    conn.link.close()
    print("paging: equal-length policy change retired the stream; new epoch rejected a continuation and reconstructed the authorized projection at offset zero")


class Peers:
    def __init__(self, root):
        self.root = root
        root.mkdir()
        self.authority = Store(root / "authority.db", initial_authority)
        self.peers = {label: identity(label, f"1{index}-{label}") for index, label in enumerate("ABCS", 1)}
        self.paths = {label: root / f"{label}.db" for label in self.peers}
        self.stores = {label: Store(path, initial_local) for label, path in self.paths.items()}
        self.contexts = {}
        self.launches = 0

    def enroll(self, parent, executor, redelegation=False):
        a, b = self.peers[parent], self.peers[executor]
        name = parent + executor
        pair, ref = f"pair-{name}", f"grant-{name}"
        ops = list(OPERATIONS)
        one = context(a, b, pair, ref, offer=ops, want=ops, manualWorker=True)
        two = context(b, a, pair, ref, offer=ops, want=ops, manualWorker=True)
        self.contexts[parent, executor], self.contexts[executor, parent] = one, two
        with self.authority.transaction() as state:
            state["clockMs"] = 0
            state["grants"][ref] = dict(grant(two, ops, reverse=ops), redelegate=redelegation)

    def pair(self, parent, executor):
        self.launches += 1
        return tuple(agent_process(self.root, self.paths[who], self.contexts[who, other],
                                   f"run-{self.launches}-{who}") for who, other in ((parent, executor), (executor, parent)))

    def decision(self, parent, peer, action, obj):
        with self.stores[parent].transaction() as local, self.authority.transaction() as auth:
            return operate(local, auth, self.contexts[parent, peer], action, obj)

    def member(self, operation, parent, executor, lineage, redelegate=False):
        link = self.contexts[parent, executor]
        return dict(executor=executor, pair=link["pair"], scope="count-text", unit="synthetic", units=1,
                    text="aster café fern\nmaple", delegate=dict(requestId="r-" + operation,
                    root=lineage[0]["order"], parent=lineage[-1]["order"], lineage=lineage, assignment="1",
                    operation=operation, goalRef="counting", grantRef=link["grantRef"], grantVersion="1",
                    expiresAt="1970-01-01T00:00:09Z", budgetRef=f"budget-{operation}", redelegate=redelegate,
                    context={"ref": "synthetic-text", "version": "1"}))

    def open(self, operation, parent, executor, lineage, redelegate=False):
        member = self.member(operation, parent, executor, lineage, redelegate)
        self.decision(parent, executor, "open", dict(ceiling=1, unit="synthetic", member=member))
        self.decision(parent, executor, "submit", dict(operation=operation, assignment="1"))

    def admit(self, operation, parent, executor):
        link = self.pair(parent, executor)
        pump(*link, lambda: any(record["type"] == "work.receipt" and record["body"]["requestId"] == "r-" + operation
                                for record in read(self.stores[parent])["received"]))
        admitted = next(record["body"]["orderId"] for record in read(self.stores[parent])["received"]
                        if record["type"] == "work.receipt" and record["body"]["requestId"] == "r-" + operation)
        return link, admitted

    def command(self, who, operation, action, crash=False):
        argv = [sys.executable, "-B", str(HERE / "agent.py"), "worker", "--state", str(self.paths[who]), operation, action]
        if crash:
            argv.append("--crash-after-authority")
        return subprocess.check_output(argv, text=True).strip()

    def control(self, link, who, operation, action, expected="recorded"):
        control = self.command(who, operation, action)
        events = lambda: [event for event in read(self.stores[who])["events"] if event.get("controlId") == control]
        pump(*link, lambda: bool(events()))
        assert events()[-1]["state"] == expected, events()

    def send(self, who, other, kind, obj):
        with self.stores[who].transaction() as local:
            return queue(local, self.contexts[who, other]["pair"], kind, obj)

    def query(self, link, who, other, kind, obj):
        identifier = self.send(who, other, kind, obj)
        responses = lambda: [row for row in read(self.stores[who])["received"] if row["original"] == identifier]
        pump(*link, lambda: bool(responses()))
        return responses()[-1]

    def effects(self):
        return read(self.authority)["effects"]


def check_worker(root):
    peers = Peers(root)
    peers.enroll("A", "B")
    peers.open("worker", "A", "B", [dict(agent="A", order="root")])
    link, order = peers.admit("worker", "A", "B")
    peers.control(link, "B", "worker", "prepare")
    assert not peers.effects()
    peers.command("B", "worker", "send", crash=True)
    try:
        pump(*link, lambda: bool(peers.effects()))
    except EOFError:
        pass
    assert link[1].wait(timeout=1) == 73
    submitted = next(iter(peers.effects().values()))
    assert "report" not in submitted and "cost" not in submitted and submitted["evidence"]["outcome"] == "unknown"
    proof_ref = submitted["send"]["proofRef"]
    assert proof_ref not in read(peers.stores["B"])["proofs"]
    terminate(*link)

    link = peers.pair("A", "B")
    event = dict(operation="worker", assignment="1", executor="B", attempt=submitted["attempt"])
    receipt = peers.query(link, "A", "B", "work.evidence.get", dict(event, kind="effect"))
    assert receipt["body"]["outcome"] == "unknown"
    assert receipt["body"]["proofRef"] != proof_ref
    assert proof_ref in read(peers.stores["B"])["proofs"]
    work_pair = {"requestId": "r-worker", "orderId": order}
    assert peers.query(link, "A", "B", "work.status", work_pair)["body"]["stage"] == "unknown"
    assert peers.query(link, "A", "B", "work.cancel", dict(work_pair, cancelId="pending"))["body"]["state"] == "pending"
    # Run no-effect and late-charge in a fresh operation below; this cancel intentionally fences charge.
    peers.control(link, "B", "worker", "discard")
    peers.control(link, "B", "worker", "charge", "denied")
    stopped = peers.query(link, "A", "B", "work.cancel", dict(work_pair, cancelId="pending"))
    assert stopped["body"]["state"] == "stopped"
    assert len(peers.effects()) == 1
    terminate(*link)

    peers.open("late", "A", "B", [dict(agent="A", order="independent-root")])
    link, order = peers.admit("late", "A", "B")
    for step in ("prepare", "send", "discard"):
        peers.control(link, "B", "late", step)
    late = next(item for item in peers.effects().values() if item["operation"] == "late")
    key = dict(operation="late", assignment="1", executor="B", attempt=late["attempt"])
    # Lose the definitive effect reply after the local worker has recorded it.
    peers.send("A", "B", "work.evidence.get", dict(key, kind="effect"))
    dropped = []

    def drop(message):
        if message and message["type"] == "effect.receipt":
            dropped.append(message["body"])
        return bool(dropped)

    pump(*link, lambda: False, drop=drop)
    assert dropped[0]["outcome"] == "notExecuted"
    terminate(*link)
    link = peers.pair("A", "B")
    pump(*link, lambda: any(row.get("outcome") == "notExecuted"
                            for row in read(peers.stores["A"])["evidence"].values()))
    peers.control(link, "B", "late", "charge")
    peers.control(link, "B", "late", "charge")
    peers.control(link, "B", "late", "execute", "conflict")
    updated = peers.effects()[late["attempt"]]
    cost = updated["cost"]
    assert peers.query(link, "A", "B", "work.evidence.get", dict(key, kind="cost", costRef=cost["costRef"]))["body"] == cost
    peers.send("B", "A", "cost.receipt", cost)
    peers.send("B", "A", "cost.receipt", cost)
    freeze = dict(operation="late", assignment="1", revision=1)
    peers.decision("A", "B", "freeze", freeze)
    delivered = []

    def delay(message):
        if message and message["type"] == "cost.receipt" and "replyTo" not in message:
            delivered.append(message)
        if message and message["type"] == "work.report" and message["body"]["round"] == "1":
            assert message["body"]["state"] == "attempted"
            # Supersede the proof after B has sent it but before forwarding it to A.
            peers.decision("A", "B", "freeze", dict(freeze, revision=2, supersede=True))
        return False

    pump(*link, lambda: len(delivered) == 2
         and read(peers.authority)["operations"]["late"]["members"]["1"].get("report", {}).get("round") == "2",
         drop=delay)
    assert any(item.get("event") == "stale-receipt" for item in read(peers.stores["A"])["events"])
    stale = peers.query(link, "A", "B", "work.freeze", dict(operation="late", assignment="1", round="1"))
    assert stale["body"] == {"code": "conflict"}
    current = peers.query(link, "A", "B", "work.freeze", dict(operation="late", assignment="1", round="2"))
    assert current["body"]["state"] == "attempted"
    try:
        peers.decision("A", "B", "replace", dict(freeze, revision=3, round="2"))
    except Refusal as exc:
        assert exc.code == "conflict"
    else:
        raise AssertionError("An attempted no-effect operation became replaceable")
    registry = read(peers.stores["A"])["evidence"]
    assert sum(item.get("costRef") == cost["costRef"] for item in registry.values()) == 1
    assert read(peers.authority)["operations"]["late"]["spent"] == 1
    assert len(peers.effects()) == 2
    terminate(*link)
    print("worker: hard crash after durable send, distinct send/effect proofs, pending stop, no-effect recovery, one late charge, repeated/stale rounds and replay passed")


def check_ancestor(root, mode):
    peers = Peers(root)
    peers.enroll("A", "B", redelegation=True)
    peers.enroll("B", "C")
    peers.enroll("A", "S")
    lineage = [dict(agent="A", order="root-a")]
    peers.open("a-root", "A", "B", lineage, redelegate=True)
    upstream, child = peers.admit("a-root", "A", "B")
    terminate(*upstream)
    peers.open("b-child", "B", "C", [*lineage, dict(agent="B", order=child)])
    link, _ = peers.admit("b-child", "B", "C")
    peers.control(link, "C", "b-child", "prepare")
    if mode == "send-first":
        peers.control(link, "C", "b-child", "send")
        assert len(peers.effects()) == 1
    if mode == "outage":
        with peers.authority.transaction() as auth:
            auth["orders"][order_key("A", "root-a")]["reachable"] = False
    elif mode == "branch":
        # This fences issuer B's order, not issuer A's root.
        assert peers.decision("B", "C", "cancel-root", {"operation": "b-child"}) == "pending"
    else:
        assert peers.decision("A", "B", "cancel-root", {"operation": "a-root"}) == "pending"

    # Intentionally do not forward any stop notice to C once an ancestor commits stop.
    cycles = ("send", "charge", "publish") if mode != "send-first" else ("execute", "charge", "publish")
    import time
    for step in cycles:
        control = peers.command("C", "b-child", step)
        for _ in range(150):
            events = [row for row in read(peers.stores["C"])["events"] if row.get("controlId") == control]
            if events:
                break
            time.sleep(0.005)
        assert events and events[-1]["state"] == ("busy" if mode == "outage" else "denied"), events
    c_slots = next(iter(read(peers.stores["C"])["slots"].values()))
    assert not c_slots["r-b-child"]["order"]["cancelRequested"]
    if mode == "send-first":
        record = next(iter(peers.effects().values()))
        assert record.get("send") and record["evidence"]["outcome"] == "unknown"
        assert not {"cost", "report", "disclosure"} & record.keys()
    else:
        assert not peers.effects()
    terminate(*link)
    if mode == "stop-first":
        upstream = peers.pair("A", "B")
        pump(*upstream, lambda: any(row["type"] == "cancel.receipt" and row["body"]["state"] == "pending"
                                    for row in read(peers.stores["A"])["received"]))
        terminate(*upstream)
        downstream = peers.pair("B", "C")
        pump(*downstream, lambda: any(row["type"] == "cancel.receipt" for row in read(peers.stores["B"])["received"]))
        terminate(*downstream)
        for _ in range(4):
            result = peers.decision("A", "B", "cancel-root", {"operation": "a-root"})
            if result == "stopped":
                break
            upstream = peers.pair("A", "B")
            pump(*upstream, lambda: any(row["type"] == "work.cancel" and row["state"] == "confirmed"
                                        for row in read(peers.stores["A"])["outbox"][-1:]))
            terminate(*upstream)
            if not read(peers.authority)["operations"]["b-child"]["members"]["1"].get("settled"):
                downstream = peers.pair("B", "C")
                pump(*downstream, lambda: read(peers.authority)["operations"]["b-child"]["members"]["1"].get("settled"))
                terminate(*downstream)
        assert peers.decision("A", "B", "cancel-root", {"operation": "a-root"}) == "stopped"
        assert not peers.effects()
    if mode == "branch":
        peers.open("sibling", "A", "S", lineage)
        other, _ = peers.admit("sibling", "A", "S")
        for step in ("prepare", "send", "execute", "charge", "publish"):
            peers.control(other, "S", "sibling", step)
        assert next(iter(peers.effects().values()))["report"] == "Word count: 4."
        terminate(*other)
    print(f"ancestry ({mode}): separate coordinators and real Agent processes enforced the shared effect boundary")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    args.scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.scratch) as folder:
        root = Path(folder)
        check_privacy(root / "privacy")
        check_pages(root / "pages")
        check_worker(root / "worker")
        for mode in ("stop-first", "send-first", "outage", "branch"):
            check_ancestor(root / mode, mode)


if __name__ == "__main__":
    main()
