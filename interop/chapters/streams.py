"""Run the PAP monitoring chapter over the local two-process fixture."""

from copy import deepcopy
from dataclasses import dataclass, field
from queue import SimpleQueue

from .wire import Peer, exchange

OPERATION = "monitor.read"
VERSION = {"monitor": 1}
RUN = "shared-run"
PAIRS = [{"agent": "agent-a", "run": RUN}, {"agent": "agent-b", "run": RUN}]
A = PAIRS[0]
B = PAIRS[1]
QUEUE_LIMIT = 2


def node(identifier, kind, state, parent=None):
    result = {"id": identifier, "kind": kind, "state": state}
    if parent is not None:
        result["parent"] = parent
    return result


def edge(origin, destination, kind):
    return {"from": origin, "to": destination, "kind": kind}


def event(identifier, origin, destination, kind, ordinal):
    return {"id": identifier, **edge(origin, destination, kind), "ordinal": str(ordinal)}


def correlated(message, kind, request_id):
    assert message["type"] == kind, message
    assert message.get("replyTo") == request_id, message
    return message["body"]


def request(peer, kind, body, expected):
    request_id = peer.send(kind, body)
    return correlated(peer.recv(), expected, request_id)


def subscribe(peer, pair, subscription):
    return request(
        peer, "monitor.subscribe",
        {**pair, "subscription": subscription, "after": "0"}, "monitor.snapshot",
    )


def graph(nodes, edges):
    indexed = {item["id"]: item for item in nodes}
    if len(indexed) != len(nodes):
        raise ValueError("duplicate node")
    for identifier in indexed:
        ancestors = {identifier}
        parent = indexed[identifier].get("parent")
        while parent is not None:
            if parent in ancestors or parent not in indexed:
                raise ValueError("invalid parent forest")
            ancestors.add(parent)
            parent = indexed[parent].get("parent")
    links = {(item["from"], item["to"], item["kind"]) for item in edges}
    if len(links) != len(edges) or any(a not in indexed or b not in indexed for a, b, _ in links):
        raise ValueError("invalid topology endpoints")
    return indexed


@dataclass
class Projection:
    """The Host's installed baseline and its presentation ledger."""

    binding: tuple
    key: dict
    revision: str
    nodes: dict
    edges: list
    applied: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    live: bool = True

    @classmethod
    def install(cls, peer, key, snapshot):
        assert set(snapshot) == {*key, "revision", "nodes", "edges"}
        assert all(snapshot[field] == value for field, value in key.items())
        return cls((peer.channel, peer.epoch), key, snapshot["revision"],
                   graph(snapshot["nodes"], snapshot["edges"]), snapshot["edges"])

    def accept(self, message):
        body = message["body"]
        if not self.live or (message["channel"], message["epoch"]) != self.binding:
            return "retired"
        if any(body.get(field) != value for field, value in self.key.items()):
            return "foreign"
        if message["type"] == "monitor.gap":
            assert body == {**self.key, "code": "gap"}
            self.live = False
            return "gap"

        assert message["type"] == "monitor.delta"
        required = {*self.key, "base", "revision", "upsert", "remove", "edges", "events"}
        if set(body) != required:
            return "invalid"
        revision = body["revision"]
        if revision in self.applied:
            if self.applied[revision] == body:
                return "duplicate"
            self.live = False
            return "conflict"
        if body["base"] != self.revision or int(revision) <= int(self.revision):
            self.live = False
            return "gap"

        candidate = dict(self.nodes)
        try:
            changed = {item["id"]: item for item in body["upsert"]}
            removed = set(body["remove"])
            if len(changed) != len(body["upsert"]) or len(removed) != len(body["remove"]):
                raise ValueError("duplicate node change")
            if changed.keys() & removed:
                raise ValueError("overlapping node changes")
            for identifier in removed:
                candidate.pop(identifier, None)
            candidate.update(changed)
            graph(list(candidate.values()), body["edges"])

            seen = {item["id"]: item for item in self.events}
            last_ordinal = int(self.events[-1]["ordinal"]) if self.events else 0
            new_events = []
            for item in body["events"]:
                if item["from"] not in candidate or item["to"] not in candidate:
                    raise ValueError("invalid event endpoints")
                if item["id"] in seen:
                    if seen[item["id"]] != item:
                        raise ValueError("conflicting event")
                    continue
                if int(item["ordinal"]) <= last_ordinal:
                    raise ValueError("out-of-order event")
                last_ordinal = int(item["ordinal"])
                seen[item["id"]] = item
                new_events.append(item)
        except ValueError:
            return "invalid"

        self.nodes = candidate
        self.edges = body["edges"]
        self.revision = revision
        self.applied[revision] = body
        self.events.extend(new_events)
        return "applied"


@dataclass
class Source:
    pair: dict
    nodes: dict
    edges: list
    revision: int = 1
    subscription: dict | None = None
    pending: list = field(default_factory=list)
    highest_pending: int = 0
    overflowed: bool = False

    def snapshot(self):
        return {**self.pair, "revision": str(self.revision),
                "nodes": list(self.nodes.values()), "edges": self.edges}

    def commit(self, upsert, remove, edges, events):
        """Capture a bounded delivery record while committing native work."""
        base = str(self.revision)
        for identifier in remove:
            del self.nodes[identifier]
        self.nodes.update({item["id"]: item for item in upsert})
        self.edges = edges
        self.revision += 1
        if self.subscription is None or self.overflowed:
            return
        if len(self.pending) == QUEUE_LIMIT:
            self.pending.clear()
            self.overflowed = True
            return
        self.pending.append({
            **self.subscription, "base": base, "revision": str(self.revision),
            "upsert": upsert, "remove": remove, "edges": edges, "events": events,
        })
        self.highest_pending = max(self.highest_pending, len(self.pending))

    def attach(self, message, peer):
        assert not self.pending and self.subscription is None
        self.overflowed = False
        self.subscription = {**self.pair, "subscription": message["body"]["subscription"]}
        peer.reply(message, "monitor.snapshot", {**self.subscription, **self.snapshot()})

    def flush(self, peer):
        if self.overflowed:
            assert self.subscription is not None
            peer.send("monitor.gap", {**self.subscription, "code": "gap"})
            self.subscription = None
        else:
            for delta in self.pending:
                peer.send("monitor.delta", delta)
            self.pending.clear()


def incoming(peer, kind, keys):
    message = peer.recv()
    assert peer.accepts(OPERATION, versions=VERSION)
    assert message["type"] == kind and set(message["body"]) == set(keys), message
    return message


def discover(peer, sources, granted):
    message = incoming(peer, "monitor.discover", ())
    visible = [source.pair for source in sources if source.pair["agent"] in granted]
    peer.reply(message, "monitor.sources", {"sources": visible})


def read(peer, sources, granted, kind):
    fields = ("agent", "run")
    if kind == "monitor.subscribe":
        fields += ("subscription", "after")
    message = incoming(peer, kind, fields)
    body = message["body"]
    source = None
    if body["agent"] in granted:
        source = next(
            (item for item in sources if item.pair == {key: body[key] for key in ("agent", "run")}),
            None,
        )
    if source is None:
        peer.reply(message, "error", {"code": "denied"})
    elif kind == "monitor.snapshot.get":
        peer.reply(message, "monitor.snapshot", source.snapshot())
    else:
        assert body["after"] == "0"
        source.attach(message, peer)
    return source


def host(peer: Peer):
    peer.open([], [OPERATION, "work.cancel"], VERSION)
    assert peer.supports(OPERATION, versions=VERSION)
    assert not peer.supports("work.cancel")
    assert request(peer, "monitor.discover", {}, "monitor.sources") == {"sources": PAIRS}
    for identifier in ("hidden-agent", "missing-agent"):
        assert request(
            peer, "monitor.snapshot.get", {"agent": identifier, "run": RUN}, "error",
        ) == {"code": "denied"}

    standalone = request(peer, "monitor.snapshot.get", A, "monitor.snapshot")
    first = subscribe(peer, A, "a-first")
    assert {key: value for key, value in first.items() if key != "subscription"} == standalone
    original = Projection.install(peer, {**A, "subscription": "a-first"}, first)
    assert original.edges and original.events == []

    first_delta = peer.recv()
    assert original.accept(first_delta) == "applied"
    assert original.accept(peer.recv()) == "duplicate"
    assert original.revision == "2" and "module" in original.nodes
    assert original.accept(peer.recv()) == "applied"
    assert original.revision == "3" and "module" not in original.nodes
    assert original.edges == standalone["edges"]
    old_events = original.events.copy()
    assert old_events == [
        event("receipt-a", "agent-a", "work-a", "received", 1),
        event("rollback-a", "work-a", "agent-a", "rolledBack", 2),
    ]

    before_invalid = deepcopy(original)
    assert original.accept(peer.recv()) == "invalid"
    assert original == before_invalid
    assert original.accept(peer.recv()) == "gap"
    assert original.revision == "3" and original.events == old_events

    old_epoch = peer.epoch
    peer.reconnect()
    assert peer.epoch != old_epoch
    assert request(peer, "monitor.discover", {}, "monitor.sources") == {"sources": PAIRS}
    recovered_body = subscribe(peer, A, "a-recovered")
    recovered = Projection.install(peer, {**A, "subscription": "a-recovered"}, recovered_body)
    assert recovered.revision == "7" and recovered.events == []
    assert recovered.nodes["work-a"]["state"] == "completed"
    assert recovered.accept(first_delta) == "retired"

    # Detach as soon as the presenter changes, while an old delivery is in flight.
    recovered.live = False
    b_key = {**B, "subscription": "b-current"}
    b_request = peer.send("monitor.subscribe", {**b_key, "after": "0"})
    late = peer.recv()
    assert late["type"] == "monitor.delta" and late["body"]["subscription"] == "a-recovered"
    assert recovered.accept(late) == "retired" and recovered.revision == "7"
    unsubscribe_a = peer.send("monitor.unsubscribe", recovered.key)
    b_snapshot = correlated(peer.recv(), "monitor.snapshot", b_request)
    current = Projection.install(peer, b_key, b_snapshot)
    assert current.accept(late) == "foreign" and current.events == []
    assert set(current.nodes) == {"agent-b", "worker-b", "work-b"}
    assert current.edges and current.revision == "1"
    assert current.accept(peer.recv()) == "applied"
    assert current.events == [event("execution-b", "worker-b", "work-b", "executed", 1)]
    assert correlated(peer.recv(), "monitor.unsubscribed", unsubscribe_a) == recovered.key

    current.live = False
    for _ in range(2):
        assert request(peer, "monitor.unsubscribe", b_key, "monitor.unsubscribed") == b_key
    final = request(peer, "monitor.snapshot.get", B, "monitor.snapshot")
    assert final["revision"] == "3" and "events" not in final
    assert next(item for item in final["nodes"] if item["id"] == "work-b")["state"] == "completed"
    return {
        "discovered": PAIRS, "unauthorized_reads": 2, "cancel_negotiated": False,
        "initial_revision": first["revision"], "pre_gap_revision": original.revision,
        "accepted_a_events": old_events, "duplicate_deliveries_ignored": 1,
        "invalid_graph_left_baseline_unchanged": True, "gap_observed": True,
        "recovered_revision": recovered.revision, "recovered_events": recovered.events,
        "prior_epoch_frame_rejected": True, "detached_source_delta_rejected": True,
        "accepted_b_events": current.events, "post_unsubscribe_revision": final["revision"],
    }


def agent(peer: Peer):
    peer.open([OPERATION], [], VERSION)
    a_edges = [edge("agent-a", "work-a", "delegates")]
    a = Source(A, graph([
        node("agent-a", "agent", "running"),
        node("work-a", "work", "waiting", "agent-a"),
    ], a_edges), a_edges)
    b_edges = [edge("agent-b", "worker-b", "delegates"), edge("worker-b", "work-b", "delegates")]
    b = Source(B, graph([
        node("agent-b", "agent", "running"),
        node("worker-b", "agent", "running", "agent-b"),
        node("work-b", "work", "waiting", "worker-b"),
    ], b_edges), b_edges)
    hidden = Source({"agent": "hidden-agent", "run": RUN}, {}, [])
    sources = (a, b, hidden)
    # This fixture grant belongs to the Host process on the launcher-bound channel.
    granted = {"agent-a", "agent-b"}

    discover(peer, sources, granted)
    assert read(peer, sources, granted, "monitor.snapshot.get") is None
    assert read(peer, sources, granted, "monitor.snapshot.get") is None
    assert read(peer, sources, granted, "monitor.snapshot.get") is a
    assert read(peer, sources, granted, "monitor.subscribe") is a

    mailbox = SimpleQueue()
    mailbox.put("synthetic input")
    received = mailbox.get_nowait()
    a.commit([
        node("work-a", "work", "running", "agent-a"),
        node("module", "module", "running", "work-a"),
    ], [], [*a_edges, edge("work-a", "module", "uses")], [
        event("receipt-a", "agent-a", "work-a", "received", 1),
    ])
    duplicate = a.pending[0]
    a.flush(peer)
    peer.send("monitor.delta", duplicate)

    staging = [received]
    staging.pop()
    assert not staging
    a.commit([node("work-a", "work", "waiting", "agent-a")], ["module"], a_edges, [
        event("rollback-a", "work-a", "agent-a", "rolledBack", 2),
    ])
    a.flush(peer)

    # Deliberate wire fault: this candidate would make the root its own child.
    peer.send("monitor.delta", {
        **a.subscription, "base": "3", "revision": "4",
        "upsert": [node("agent-a", "agent", "running", "agent-a")],
        "remove": [], "edges": a_edges, "events": [],
    })

    # Pause delivery and finish the work before giving the stream a chance to drain.
    # This producer never calls Peer or waits for a reader while it captures work.
    a.commit([node("work-a", "work", "running", "agent-a")], [], a_edges, [])
    count = len(received.split())
    assert count == 2
    a.commit([node("work-a", "work", "waiting", "agent-a")], [], a_edges, [
        event("execution-a", "work-a", "agent-a", "executed", 3),
    ])
    a.commit([node("work-a", "work", "running", "agent-a")], [], a_edges, [])
    a.commit([node("work-a", "work", "completed", "agent-a")], [], a_edges, [])
    assert a.revision == 7 and a.overflowed and not a.pending
    work_at_gap = a.revision
    queued_peak = a.highest_pending
    a.flush(peer)

    peer.reconnect()
    discover(peer, sources, granted)
    assert read(peer, sources, granted, "monitor.subscribe") is a
    mailbox.put("synthetic follow-up")
    assert mailbox.get_nowait() == "synthetic follow-up"
    a.commit([node("work-a", "work", "running", "agent-a")], [], a_edges, [
        event("late-a", "agent-a", "work-a", "received", 4),
    ])
    a.flush(peer)

    assert read(peer, sources, granted, "monitor.subscribe") is b
    word_count = len("another synthetic input".split())
    assert word_count == 3
    b.commit([node("work-b", "work", "running", "worker-b")], [], b_edges, [
        event("execution-b", "worker-b", "work-b", "executed", 1),
    ])
    b.flush(peer)

    unsubscribe = incoming(peer, "monitor.unsubscribe", ("agent", "run", "subscription"))
    assert unsubscribe["body"] == a.subscription
    a_closed = a.subscription
    a.subscription = None
    peer.reply(unsubscribe, "monitor.unsubscribed", a_closed)
    b_closed = b.subscription
    for _ in range(2):
        unsubscribe = incoming(peer, "monitor.unsubscribe", ("agent", "run", "subscription"))
        assert unsubscribe["body"] == b_closed
        b.subscription = None
        peer.reply(unsubscribe, "monitor.unsubscribed", b_closed)

    assert a.subscription is None and b.subscription is None
    b.commit([node("work-b", "work", "completed", "worker-b")], [], b_edges, [])
    assert not b.pending
    assert read(peer, sources, granted, "monitor.snapshot.get") is b
    return {
        "source_revisions": {"agent-a": a.revision, "agent-b": b.revision},
        "producer_queue_bound": QUEUE_LIMIT, "producer_queue_peak": queued_peak,
        "work_revision_at_overflow_recovery": work_at_gap, "subscribers_at_final_commit": 0,
        "synthetic_word_count": word_count, "staged_items_after_rollback": len(staging),
    }


def run():
    host_result, agent_result, trace = exchange(host, agent)
    assert len({record["pid"] for record in trace}) == 2
    return {"host": host_result, "agent": agent_result, "trace": trace}
