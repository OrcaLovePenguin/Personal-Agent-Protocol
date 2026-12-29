"""Run the PAP voice fixture with anonymous per-source PCM datagram sockets."""

from dataclasses import dataclass, field, replace
from functools import partial
import os
import socket
import struct
import time
from uuid import uuid4

from .wire import Peer, WireError, exchange


HOST = "fixture-host"
AGENT = "fixture-agent"
PAIR = "fixture-voice-pair"
DESTINATION = "launcher-local-pcm"
POLICY = "fixture-policy-1"
MEDIA_EPOCH = "1"
RATE = 16_000
FRAME_SAMPLES = RATE // 100
FRAME = struct.Struct(f"<{FRAME_SAMPLES}h")
TEXT_OPERATIONS = ["input.prepare", "chat.send"]


def token():
    return uuid4().hex


@dataclass(frozen=True)
class Consent:
    ref: str
    call: str
    expires: float
    initiator: str = HOST
    recipient: str = AGENT
    pair: str = PAIR
    direction: str = "liveDialogue"
    destination: str = DESTINATION
    policy: str = POLICY
    epoch: str = MEDIA_EPOCH

    @property
    def body(self):
        return {"callId": self.call, "mediaEpoch": self.epoch}

    def description(self, role, destination=DESTINATION):
        return (
            "v=0\r\n"
            "o=- 0 0 IN IP4 127.0.0.1\r\n"
            "s=PAP local PCM fixture\r\n"
            "c=IN IP4 127.0.0.1\r\n"
            "t=0 0\r\n"
            "m=audio 9 PAP-LOCAL-PCM 96\r\n"
            "a=rtpmap:96 L16/16000/1\r\n"
            f"a=x-pap-fixture:{role} {destination}\r\n"
        )

    def invite(self, *, ref=None, call=None, destination=DESTINATION):
        return {
            "callId": self.call if call is None else call,
            "mediaEpoch": self.epoch,
            "target": self.recipient,
            "purpose": self.direction,
            "consentRef": self.ref if ref is None else ref,
            "offer": self.description("offer", destination),
        }

    def valid(self):
        return (
            self.initiator == HOST and self.recipient == AGENT
            and self.pair == PAIR and self.policy == POLICY
            and self.direction == "liveDialogue" and self.destination == DESTINATION
            and self.epoch == MEDIA_EPOCH and time.monotonic() < self.expires
        )


@dataclass(frozen=True)
class Provenance:
    sender: str
    pair: str
    call: str
    epoch: str
    direction: str
    source: str | None


@dataclass(frozen=True)
class Unit:
    provenance: Provenance
    pcm: bytes


@dataclass(frozen=True)
class Port:
    channel: socket.socket
    provenance: Provenance

    def send(self, number):
        # The datagram has samples only. Source identity comes from its descriptor.
        pcm = FRAME.pack(*(
            ((index * 97 + number * 53) % 997) - 498
            for index in range(FRAME_SAMPLES)
        ))
        self.channel.settimeout(1)
        assert self.channel.send(pcm) == FRAME.size

    def receive(self):
        self.channel.settimeout(1)
        pcm = self.channel.recv(FRAME.size + 1)
        assert len(pcm) == FRAME.size
        return Unit(self.provenance, pcm)


@dataclass
class Gate:
    consent: Consent
    ports: dict
    active: bool = False
    local_ready: set = field(default_factory=set)
    remote_ready: set = field(default_factory=set)
    current: tuple | None = None
    sources: dict = field(default_factory=dict)
    fenced: set = field(default_factory=set)
    buffered: list = field(default_factory=list)
    rendered_samples: dict = field(default_factory=dict)

    def ready(self, direction):
        return (
            self.active and self.consent.valid()
            and direction in self.local_ready and direction in self.remote_ready
        )

    def declare(self, body):
        assert self.active and call_fields(body) == self.consent.body
        assert set(body) == {"callId", "mediaEpoch", "turnId", "revision", "state"}
        turn, revision = body["turnId"], body["revision"]
        state = body["state"]
        states = ("listening", "preparing", "speaking", "yielding", "ended")
        assert turn and state in states and str(int(revision)) == revision
        if self.current and self.current[0] == turn:
            _, old_revision, old_state = self.current
            assert old_state != "ended"
            if revision == old_revision:
                assert states.index(state) > states.index(old_state)
            else:
                assert int(revision) > int(old_revision)
                self.fence((turn, old_revision))
        else:
            assert revision == "1"
            if self.current:
                self.fence(self.current[:2])
        self.current = (turn, revision, state)
        if state in {"yielding", "ended"}:
            self.fence((turn, revision))

    def bind(self, body):
        if not self.active or call_fields(body) != self.consent.body:
            return False
        if set(body) != {"callId", "mediaEpoch", "turnId", "revision", "sourceId"}:
            return False
        speaking = (body["turnId"], body["revision"], "speaking")
        key = speaking[:2]
        claimed = body["sourceId"]
        if (
            self.current != speaking or key in self.fenced or key in self.sources
            or not claimed or claimed in self.sources.values()
        ):
            return False
        self.sources[key] = claimed
        return True

    def output_allowed(self, unit):
        if not self.ready("output") or not self.current or self.current[2] != "speaking":
            return False
        key = self.current[:2]
        source = self.sources.get(key)
        return bool(
            key not in self.fenced and source
            and unit.provenance == Provenance(
                AGENT, self.consent.pair, self.consent.call, self.consent.epoch,
                "output", source,
            )
        )

    def enqueue(self, unit):
        if not self.output_allowed(unit):
            return False
        self.buffered.append(unit)
        return True

    def render(self, unit):
        if not self.output_allowed(unit):
            return None
        samples = FRAME.unpack(unit.pcm)
        assert any(samples)
        source = unit.provenance.source
        self.rendered_samples[source] = self.rendered_samples.get(source, 0) + len(samples)
        return time.monotonic_ns()

    def fence(self, key):
        self.fenced.add(key)
        source = self.sources.get(key)
        self.buffered = [unit for unit in self.buffered if unit.provenance.source != source]

    def close(self):
        self.active = False
        self.buffered.clear()
        self.sources.clear()
        self.fenced.clear()
        self.current = None
        self.local_ready.clear()
        self.remote_ready.clear()
        for port in self.ports.values():
            port.channel.close()

    def played(self, turn, revision, source):
        return {
            **self.consent.body, "turnId": turn, "revision": revision, "sourceId": source,
            "playedMs": self.rendered_samples[source] * 1000 // RATE,
        }


def call_fields(body):
    return {"callId": body.get("callId"), "mediaEpoch": body.get("mediaEpoch")}


def receive(peer, kind, expected=None):
    message = peer.recv()
    assert message["type"] == kind, (kind, message["type"])
    if expected is not None:
        assert message["body"] == expected
    return message


def request(peer, kind, body, reply, expected):
    message = peer.request(kind, body)
    assert (message["type"], message["body"]) == (reply, expected)


def say_text(peer):
    key = {"requestId": token(), "inputRef": token(), "inputVersion": "1"}
    preparation = {**key, "intent": "reply", "content": {"text": "Keep the note short."}, "attachments": []}
    request(peer, "input.prepare", preparation, "input.prepared", key)
    request(peer, "chat.send", key, "chat.accepted", key)
    return key["requestId"]


def accept_text(peer):
    prepare = receive(peer, "input.prepare")
    body = prepare["body"]
    assert peer.accepts("input.prepare") and peer.accepts("chat.send")
    assert set(body) == {"requestId", "inputRef", "inputVersion", "intent", "content", "attachments"}
    assert body["intent"] == "reply" and body["attachments"] == []
    assert set(body["content"]) == {"text"} and body["content"]["text"]
    key = {name: body[name] for name in ("requestId", "inputRef", "inputVersion")}
    peer.reply(prepare, "input.prepared", key)
    message = receive(peer, "chat.send", key)
    peer.reply(message, "chat.accepted", key)
    return key["requestId"]


def readiness(peer, gate, direction):
    body = {**gate.consent.body, "direction": direction}
    peer.send("call.ready", body)
    gate.local_ready.add(direction)
    assert not gate.ready(direction)
    receive(peer, "call.ready", body)
    gate.remote_ready.add(direction)
    assert gate.ready(direction)


def interrupt_body(consent, turn, revision):
    return {**consent.body, "turnId": turn, "revision": revision, "interruptId": token()}


def send_turn(peer, gate, turn, revision, state):
    body = {**gate.consent.body, "turnId": turn, "revision": revision, "state": state}
    gate.declare(body)
    peer.send("call.turn", body)


def send_output(peer, gate, turn, revision, port):
    body = {
        **gate.consent.body, "turnId": turn, "revision": revision, "sourceId": port.provenance.source,
    }
    assert gate.bind(body)
    peer.send("call.output", body)


def consume_turn(peer, gate, state):
    body = receive(peer, "call.turn")["body"]
    assert body["state"] == state
    gate.declare(body)
    return body["turnId"], body["revision"]


def consume_output(peer, gate):
    body = receive(peer, "call.output")["body"]
    assert gate.bind(body)
    return body["sourceId"]


def read_input(port, gate):
    unit = port.receive()
    assert gate.ready("input")
    assert unit.provenance == Provenance(
        HOST, PAIR, gate.consent.call, gate.consent.epoch, "input", "microphone",
    )
    samples = FRAME.unpack(unit.pcm)
    assert any(samples)
    return len(samples)


def confirm_interrupt(peer, gate, known, interrupts, target):
    message = receive(peer, "call.interrupt")
    body = message["body"]
    assert set(body) == {"callId", "mediaEpoch", "turnId", "revision", "interruptId"}
    assert call_fields(body) == gate.consent.body and gate.active
    key = (body["turnId"], body["revision"])
    interrupt_id = body["interruptId"]
    assert interrupt_id
    previous = interrupts.get(interrupt_id)
    if previous is not None and previous != key:
        peer.reply(message, "error", {"code": "conflict"})
        return
    if key not in known:
        peer.reply(message, "error", {"code": "unknown"})
        return
    assert key == target
    interrupts[interrupt_id] = key
    gate.fence(key)
    assert key in gate.fenced
    peer.reply(message, "call.interrupted", body)


def authorized_output(gate, port, number):
    assert gate.output_allowed(Unit(port.provenance, b""))
    port.send(number)


def host(peer: Peer, *, consent, ports, stop):
    peer.open([], ["call.audio", *TEXT_OPERATIONS], {})
    assert peer.supports("call.audio")
    gate = Gate(consent, ports)
    for invalid in (
        consent.invite(ref=token(), call=token()),
        consent.invite(destination="unapproved-destination"),
    ):
        request(peer, "call.invite", invalid, "error", {"code": "denied"})
        assert not gate.ready("input") and not gate.ready("output")

    # The fixture dial supplies this fresh local consent, scoped by the launcher.
    request(peer, "call.invite", consent.invite(), "call.accept", {
        **consent.body, "answer": consent.description("answer"),
    })
    gate.active = True
    assert not gate.ready("input") and not gate.ready("output")
    readiness(peer, gate, "input")
    assert gate.ready("input") and not gate.ready("output")
    ports["input"].send(1)
    input_end = time.monotonic_ns()
    readiness(peer, gate, "output")

    a, preparing = consume_turn(peer, gate, "preparing")
    prepare_interrupt = interrupt_body(consent, a, preparing)
    gate.fence((a, preparing))
    request(peer, "call.interrupt", prepare_interrupt, "call.interrupted", prepare_interrupt)

    next_a, speaking = consume_turn(peer, gate, "speaking")
    assert next_a == a and int(speaking) > int(preparing)
    source_a = consume_output(peer, gate)
    for _ in range(2):
        assert gate.enqueue(ports["a"].receive())
    first_render = gate.render(gate.buffered.pop(0))
    assert first_render is not None
    pending = gate.buffered[0]
    text_request = say_text(peer)
    barge_in = time.monotonic_ns()
    gate.fence((a, speaking))
    assert not gate.buffered and gate.render(pending) is None
    muted = time.monotonic_ns()
    barge = interrupt_body(consent, a, speaking)
    request(peer, "call.interrupt", barge, "call.interrupted", barge)
    acknowledged = time.monotonic_ns()
    played_a = gate.played(a, speaking, source_a)
    assert played_a["playedMs"] == 10
    peer.send("call.played", played_a)

    b, revision_b = consume_turn(peer, gate, "speaking")
    assert b != a
    premature = ports["b"].receive()
    assert not gate.enqueue(premature)
    source_b = consume_output(peer, gate)
    assert not gate.buffered
    rejected = ["unannounced"]
    for label in ("a", "ambiguous", "wrong-peer", "wrong-pair", "wrong-call", "wrong-epoch", "wrong-direction"):
        assert not gate.enqueue(ports[label].receive()), label
        rejected.append("superseded" if label == "a" else label)
    assert gate.enqueue(ports["b"].receive())
    assert gate.render(gate.buffered.pop(0)) is not None

    request(peer, "call.interrupt", barge, "call.interrupted", barge)
    conflict = {**barge, "turnId": b, "revision": revision_b}
    request(peer, "call.interrupt", conflict, "error", {"code": "conflict"})
    unknown = interrupt_body(consent, b, "9")
    request(peer, "call.interrupt", unknown, "error", {"code": "unknown"})

    assert gate.enqueue(ports["b"].receive())
    assert gate.render(gate.buffered.pop(0)) is not None
    played_b = gate.played(b, revision_b, source_b)
    assert played_b["playedMs"] == 20
    peer.send("call.played", played_b)
    pending = ports["b"].receive()
    assert gate.enqueue(pending)
    prior_epoch = peer.epoch
    if stop == "revoked":
        gate.close()
        ended = {**consent.body, "reason": "revoked"}
        request(peer, "call.end", ended, "call.ended", ended)
    else:
        peer.disconnect()
        gate.close()
    assert not gate.buffered and gate.render(pending) is None
    assert not gate.ready("input") and not gate.ready("output")
    assert all(port.channel.fileno() == -1 for port in ports.values())

    peer.reconnect()
    assert peer.epoch != prior_epoch
    old = receive(peer, "call.output")
    assert call_fields(old["body"]) == consent.body and not gate.bind(old["body"])
    peer.reply(old, "error", {"code": "unknown"})
    fresh_text = say_text(peer)
    assert fresh_text != text_request
    assert not gate.ready("input") and not gate.ready("output")
    return {
        "pid": os.getpid(),
        "rejectedInvites": ["unrecognized-consent", "changed-destination"],
        "directionalReadiness": ["input-before-output"],
        "rejectedSources": rejected,
        "interruptedBeforeAck": True,
        "playedMs": [played_a["playedMs"], played_b["playedMs"]],
        "textRequests": [text_request, fresh_text],
        "stop": stop,
        "reconnectRejectedOldCall": True,
        "syntheticInputEndToFirstSinkMs": (first_render - input_end) / 1_000_000,
        "syntheticBargeInToGateCloseMs": (muted - barge_in) / 1_000_000,
        "syntheticBargeInToAckMs": (acknowledged - barge_in) / 1_000_000,
        "lastSinkSampleBeforeBargeInMs": (barge_in - first_render) / 1_000_000,
    }


def agent(peer: Peer, *, consent, ports, stop):
    peer.open(["call.audio", *TEXT_OPERATIONS], [], {})
    assert peer.accepts("call.audio")
    gate = Gate(consent, ports)
    denied = 0
    while not gate.active:
        invite = receive(peer, "call.invite")
        if invite["body"] != consent.invite() or not consent.valid():
            peer.reply(invite, "error", {"code": "denied"})
            denied += 1
            assert denied <= 2
        else:
            assert denied == 2
            peer.reply(invite, "call.accept", {
                **consent.body, "answer": consent.description("answer"),
            })
            gate.active = True

    assert not gate.ready("input") and not gate.ready("output")
    readiness(peer, gate, "input")
    assert gate.ready("input") and not gate.ready("output")
    input_samples = read_input(ports["input"], gate)
    readiness(peer, gate, "output")

    a, b = token(), token()
    known = {(a, "1")}
    interrupts = {}
    send_turn(peer, gate, a, "1", "preparing")
    confirm_interrupt(peer, gate, known, interrupts, (a, "1"))
    send_turn(peer, gate, a, "2", "speaking")
    known.add((a, "2"))
    send_output(peer, gate, a, "2", ports["a"])
    for number in (2, 3):
        authorized_output(gate, ports["a"], number)
    text_request = accept_text(peer)
    confirm_interrupt(peer, gate, known, interrupts, (a, "2"))
    played_a = receive(peer, "call.played")["body"]
    assert played_a == {
        **consent.body, "turnId": a, "revision": "2", "sourceId": ports["a"].provenance.source,
        "playedMs": 10,
    }

    send_turn(peer, gate, b, "1", "speaking")
    known.add((b, "1"))
    ports["b"].send(4)  # Inject an otherwise authentic source before control registration.
    send_output(peer, gate, b, "1", ports["b"])
    probes = ("a", "ambiguous", "wrong-peer", "wrong-pair", "wrong-call", "wrong-epoch", "wrong-direction")
    for number, label in enumerate(probes, 5):
        ports[label].send(number)  # Inject test faults beyond the normal sender gate.
    authorized_output(gate, ports["b"], 12)
    confirm_interrupt(peer, gate, known, interrupts, (a, "2"))
    confirm_interrupt(peer, gate, known, interrupts, (b, "1"))
    confirm_interrupt(peer, gate, known, interrupts, (b, "9"))
    assert (b, "1") not in gate.fenced
    authorized_output(gate, ports["b"], 13)
    played_b = receive(peer, "call.played")["body"]
    assert played_b == {
        **consent.body, "turnId": b, "revision": "1", "sourceId": ports["b"].provenance.source,
        "playedMs": 20,
    }
    authorized_output(gate, ports["b"], 14)
    prior_epoch = peer.epoch
    if stop == "revoked":
        ended = {**consent.body, "reason": "revoked"}
        message = receive(peer, "call.end", ended)
        gate.close()
        peer.reply(message, "call.ended", ended)
    else:
        try:
            peer.recv()
        except WireError as error:
            assert str(error) == "pipe disconnected", str(error)
            gate.close()
        else:
            raise AssertionError("control connection remained usable")
    assert not gate.ready("input") and not gate.ready("output")
    assert all(port.channel.fileno() == -1 for port in ports.values())

    peer.reconnect()
    assert peer.epoch != prior_epoch
    request(peer, "call.output", {
        **consent.body, "turnId": b, "revision": "2", "sourceId": token(),
    }, "error", {"code": "unknown"})
    fresh_text = accept_text(peer)
    assert not peer.accepts("work.submit")
    return {
        "pid": os.getpid(),
        "playedMs": [played_a["playedMs"], played_b["playedMs"]],
        "inputSamples": input_samples,
        "textRequests": [text_request, fresh_text],
        "interruptedRevisions": len(interrupts),
        "stop": stop,
        "workAdmissions": 0,
    }


def make_ports(consent):
    a = Provenance(AGENT, PAIR, consent.call, consent.epoch, "output", token())
    b = replace(a, source=token())
    bindings = {
        "input": replace(a, sender=HOST, direction="input", source="microphone"),
        "a": a,
        "b": b,
        "ambiguous": replace(b, source=None),
        "wrong-peer": replace(b, sender="fixture-unpaired-agent"),
        "wrong-pair": replace(b, pair=token()),
        "wrong-call": replace(b, call=token()),
        "wrong-epoch": replace(b, epoch="2"),
        "wrong-direction": replace(b, direction="input"),
    }
    host_ports = {}
    agent_ports = {}
    for name, binding in bindings.items():
        host_sock, agent_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        host_ports[name] = Port(host_sock, binding)
        agent_ports[name] = Port(agent_sock, binding)
    return host_ports, agent_ports


def run_call(stop):
    consent = Consent(token(), token(), time.monotonic() + 60)
    host_ports, agent_ports = make_ports(consent)
    try:
        host_result, agent_result, trace = exchange(
            partial(host, consent=consent, ports=host_ports, stop=stop),
            partial(agent, consent=consent, ports=agent_ports, stop=stop),
        )
    finally:
        for ports in (host_ports, agent_ports):
            for port in ports.values():
                port.channel.close()
    assert host_result["pid"] != agent_result["pid"]
    assert host_result["playedMs"] == agent_result["playedMs"]
    assert host_result["textRequests"] == agent_result["textRequests"]
    assert agent_result["inputSamples"] == FRAME_SAMPLES
    app_out = [
        event["frame"] for event in trace
        if event["direction"] == "out" and event["frame"]["type"].startswith("call.")
    ]
    assert sum(frame["type"] == "call.accept" for frame in app_out) == 1
    latest_epoch = app_out[-1]["epoch"]
    after_reconnect = [frame["type"] for frame in app_out if frame["epoch"] == latest_epoch]
    assert after_reconnect == ["call.output"], after_reconnect
    return {"host": host_result, "agent": agent_result, "callControlSends": len(app_out)}


def text_host(peer: Peer):
    peer.open([], ["call.audio", *TEXT_OPERATIONS], {})
    assert not peer.supports("call.audio")
    # Force an out-of-contract probe to exercise the receiver's refusal.
    consent = Consent(token(), token(), time.monotonic() + 60)
    request(peer, "call.invite", consent.invite(), "error", {"code": "unsupported"})
    return {"pid": os.getpid(), "textRequest": say_text(peer)}


def text_agent(peer: Peer):
    peer.open(TEXT_OPERATIONS, [], {})
    assert not peer.accepts("call.audio")
    forced = receive(peer, "call.invite")
    peer.reply(forced, "error", {"code": "unsupported"})
    return {"pid": os.getpid(), "textRequest": accept_text(peer)}


def run():
    text_client, text_server, trace = exchange(text_host, text_agent)
    assert text_client["pid"] != text_server["pid"]
    assert text_client["textRequest"] == text_server["textRequest"]
    assert not any(event["frame"]["type"] == "call.accept" for event in trace)
    calls = [run_call(stop) for stop in ("revoked", "disconnected")]
    return {
        "binding": "launcher-paired anonymous UNIX datagram sockets with PCM samples",
        "authorizedCalls": calls,
        "textOnly": {
            "hostPid": text_client["pid"], "agentPid": text_server["pid"],
            "forcedInvite": "unsupported", "textAccepted": True, "mediaBytes": 0,
        },
        "sinkTiming": "monotonic software sink, two synthetic calls, no audible playback",
    }
