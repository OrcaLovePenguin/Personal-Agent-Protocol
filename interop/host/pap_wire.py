"""Bounded PAP v1 framing and the Host side of the duplex control state machine."""

import json
import os
import queue
import select
import struct
import time
import uuid

BOOT = 4096
WINDOW = 8192
SYNC_PAGES = 8
SYNC_BYTES = 16384
PHASE_MS = 500
FRAME_MS = 250
ACK_MS = 50
STALL_MS = 500

CONTROL = {
    "hello", "sync", "ready", "ack", "revoke", "error", "work.cancel",
    "cancel.receipt", "chat.stop", "chat.stopped", "call.interrupt",
    "call.interrupted", "call.end", "call.ended",
}
OPERATIONS = (
    "input.prepare", "input.status", "chat.send", "work.submit", "work.status",
    "work.cancel", "work.result.get", "work.read",
)
VERSIONS = {
    "artifact", "monitor", "storageTransfer", "storageSync", "storageRevision",
    "vaultSync", "interactiveView", "lightScore",
}
ERROR_CODES = {"invalid", "unsupported", "denied", "conflict", "unknown", "busy", "gap"}


class Failure(Exception):
    """An unusable binding or a local precondition failure."""


class DeadlineExpired(Failure):
    pass


class Refusal(Exception):
    """A scoped refusal that does not retire a valid channel."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(condition, message):
    if not condition:
        raise Failure(message)


def object_shape(value, required=(), optional=()):
    return (
        type(value) is dict
        and set(required) <= value.keys()
        and value.keys() <= set(required) | set(optional)
    )


def identifier(value):
    return type(value) is str and bool(value)


def decimal(value):
    return (
        type(value) is str and bool(value) and value.isascii() and value.isdecimal()
        and (len(value) == 1 or value[0] != "0")
    )


def safe_integer(value, minimum=0, maximum=(2**53 - 1)):
    return type(value) is int and minimum <= value <= maximum


def id_list(value):
    return type(value) is list and all(identifier(item) for item in value)


def _object(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "duplicate JSON key")
        obj[key] = value
    return obj


def _non_json(_):
    raise Failure("non-JSON number")


def encode(value):
    try:
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise Failure("invalid JSON value") from None


def decode(raw):
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_non_json
        )
        encode(value)
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise Failure("invalid UTF-8 JSON frame") from None


def envelope(raw):
    msg = decode(raw)
    require(
        object_shape(msg, ("v", "channel", "epoch", "seq", "id", "type", "body"), ("replyTo",))
        and safe_integer(msg["v"], 1, 1)
        and all(identifier(msg[key]) for key in ("channel", "id", "type"))
        and all(decimal(msg[key]) for key in ("epoch", "seq"))
        and ("replyTo" not in msg or identifier(msg["replyTo"]))
        and type(msg["body"]) is dict,
        "invalid PAP v1 envelope",
    )
    return msg


def revoke_shape(body):
    return (
        object_shape(body, ("grantRef", "grantVersion"))
        and identifier(body["grantRef"]) and decimal(body["grantVersion"])
    )


def hello_shape(body, cap, window):
    return (
        object_shape(body, ("role", "offer", "want", "maxBytes", "windowBytes"), ("versions",))
        and body["role"] == "agent"
        and all(id_list(body[key]) and len(set(body[key])) == len(body[key]) for key in ("offer", "want"))
        and safe_integer(body["maxBytes"], 1, cap)
        and safe_integer(body["windowBytes"], body["maxBytes"], window)
        and object_shape(body.get("versions", {}), (), VERSIONS)
        and all(safe_integer(value, 1) for value in body.get("versions", {}).values())
    )


def target_shape(body, fields=(), optional=()):
    required = ("requestId", *fields)
    optional = tuple(optional)
    return (
        object_shape(body, required, optional)
        and all(identifier(body[key]) for key in required)
        and all(identifier(body[key]) for key in optional if key in body)
    )


def status_shape(body):
    return target_shape(body, optional=("orderId",))


def cancel_shape(body):
    return target_shape(body, ("cancelId",), ("orderId",))


def check_page(body):
    arrays = ("revocations", "stops", "queries", "cursors")
    require(
        object_shape(body, ("syncId", "page", "last", *arrays))
        and identifier(body["syncId"]) and decimal(body["page"])
        and type(body["last"]) is bool and all(type(body[key]) is list for key in arrays)
        and all(revoke_shape(entry) for entry in body["revocations"])
        and sum(len(body[key]) for key in arrays[1:]) <= 1,
        "invalid reconciliation page",
    )
    for key in arrays[1:]:
        for entry in body[key]:
            require(
                object_shape(entry, ("type", "body")) and identifier(entry["type"])
                and type(entry["body"]) is dict,
                "invalid reconciliation entry",
            )
            if key == "stops" and entry["type"] == "work.cancel":
                require(cancel_shape(entry["body"]), "invalid reconciliation cancellation")
            if key == "queries" and entry["type"] == "work.status":
                require(status_shape(entry["body"]), "invalid reconciliation status query")


class Clock:
    def __init__(self, authority_reader, initial_ms=0):
        self.authority_reader = authority_reader
        self.start = time.monotonic() * 1000
        self.initial_ms = initial_ms

    def authority(self):
        elapsed = time.monotonic() * 1000 - self.start
        state = self.authority_reader()
        return elapsed + self.initial_ms if state is None else state["nowMs"]

    def deadline(self, milliseconds):
        fixture_end = self.authority() + milliseconds
        wall_end = time.monotonic() * 1000 + milliseconds

        def remaining():
            return min(fixture_end - self.authority(), wall_end - time.monotonic() * 1000)

        return remaining


class Pipe:
    """One anonymous-pipe reader and writer. Diagnostics use another descriptor."""

    def __init__(self, inbound=0, outbound=1):
        self.inbound, self.outbound = inbound, outbound
        os.set_blocking(inbound, False)
        os.set_blocking(outbound, False)

    @staticmethod
    def _wait(descriptor, reading, deadline, guard):
        while True:
            guard()
            remaining = deadline()
            if remaining <= 0:
                raise DeadlineExpired("pipe deadline")
            seconds = min(remaining, 20) / 1000
            readable, writable, _ = select.select(
                [descriptor] if reading else [], [] if reading else [descriptor], [], seconds
            )
            if readable or writable:
                return

    def _read(self, length, deadline, guard):
        data = bytearray()
        while len(data) < length:
            self._wait(self.inbound, True, deadline, guard)
            try:
                block = os.read(self.inbound, length - len(data))
            except BlockingIOError:
                continue
            require(block, "pipe disconnected")
            data.extend(block)
        return bytes(data)

    def receive(self, cap, deadline, guard, clock):
        first = self._read(1, deadline, guard)
        frame_deadline = clock.deadline(FRAME_MS)

        def budget():
            return min(deadline(), frame_deadline())

        try:
            header = first + self._read(3, budget, guard)
            length = struct.unpack(">I", header)[0]
            require(0 < length <= cap, "invalid frame length")
            return self._read(length, budget, guard)
        except DeadlineExpired:
            raise Failure("started frame timed out") from None

    def send(self, raw, deadline, guard):
        pending = memoryview(struct.pack(">I", len(raw)) + raw)
        while pending:
            self._wait(self.outbound, False, deadline, guard)
            try:
                written = os.write(self.outbound, pending)
            except BlockingIOError:
                continue
            except BrokenPipeError:
                raise Failure("pipe disconnected") from None
            pending = pending[written:]


class InProcess:
    """Use two ordered queues carrying complete length-prefixed encoded frames."""

    def __init__(self, inbound, outbound):
        for channel in (inbound, outbound):
            require(0 < channel.maxsize <= 16, "ordered queues must be bounded to 1–16 frames")
        self.inbound, self.outbound = inbound, outbound

    @staticmethod
    def _transfer(operation, deadline, guard):
        while True:
            guard()
            remaining = deadline()
            if remaining <= 0:
                raise DeadlineExpired("queue deadline")
            try:
                return operation(min(remaining, 20) / 1000)
            except (queue.Empty, queue.Full):
                continue

    def receive(self, cap, deadline, guard, _clock):
        framed = self._transfer(lambda seconds: self.inbound.get(timeout=seconds), deadline, guard)
        require(framed is not None, "queue disconnected")
        require(type(framed) is bytes and len(framed) >= 4, "invalid queued frame")
        length = struct.unpack(">I", framed[:4])[0]
        require(0 < length <= cap and len(framed) == 4 + length, "invalid frame length")
        return framed[4:]

    def send(self, raw, deadline, guard):
        framed = struct.pack(">I", len(raw)) + raw
        self._transfer(lambda seconds: self.outbound.put(framed, timeout=seconds), deadline, guard)


class Session:
    def __init__(self, transport, fixture, clock, guard, on_epoch, on_revoke, trace):
        self.transport, self.fixture, self.clock = transport, fixture, clock
        self.guard, self.on_epoch, self.on_revoke, self.trace = guard, on_epoch, on_revoke, trace
        self.channel = self.epoch = None
        self.first_received = False
        self.out_seq = self.in_seq = self.watermark = 0
        self.seen_ids = set()
        self.debt = {}
        self.progress = None
        self.peer_cap = self.cap = fixture["maxBytes"]
        self.peer_window = self.window = fixture["windowBytes"]
        self.credit = 0
        self.wanted = [op for op in OPERATIONS if op in fixture["operations"]]
        self.offers = set()
        self.ready = False
        self.deadline = None

    def allowed(self, operation):
        self.guard()
        if operation not in self.wanted:
            raise Refusal("denied")
        if operation not in self.offers:
            raise Refusal("unsupported")

    def _check(self):
        self.guard()
        if self.progress is not None and self.debt:
            require(self.progress() > 0, "ACK watermark stalled")

    def _deadline(self, milliseconds):
        duration = self.clock.deadline(milliseconds)

        def remaining():
            times = [duration()]
            if self.deadline is not None:
                times.append(self.deadline())
            if self.progress is not None and self.debt:
                times.append(self.progress())
            return min(times)

        return remaining

    def _encode(self, kind, body, reply, pad):
        seq = self.out_seq + 1
        msg = {
            "v": 1, "channel": self.channel, "epoch": self.epoch, "seq": str(seq),
            "id": f"h{seq}", "type": kind, "body": body,
        }
        if reply is not None:
            msg["replyTo"] = reply
        raw = encode(msg)
        if pad is not None:
            if not safe_integer(pad, len(raw), self.peer_cap):
                raise Refusal("unsupported")
            raw += b" " * (pad - len(raw))
        if len(raw) > (BOOT if kind == "hello" else self.peer_cap):
            raise Refusal("unsupported")
        return msg, raw

    def size_check(self, kind, body, pad=None):
        self._encode(kind, body, None, pad)

    def send(self, kind, body, reply=None, pad=None, deadline=None):
        self._check()
        waiting = self._deadline(STALL_MS)
        msg, raw = self._encode(kind, body, reply, pad)
        while kind not in CONTROL and len(raw) > self.credit:
            require(waiting() > 0, "data credit stalled")
            prior = (self.watermark, self.credit)
            try:
                incoming = self.receive(waiting)
            except DeadlineExpired:
                raise Failure("data credit stalled") from None
            require(incoming is None, "unexpected domain message while waiting for credit")
            if self.watermark > prior[0] or self.credit > prior[1]:
                waiting = self._deadline(STALL_MS)
            msg, raw = self._encode(kind, body, reply, pad)
        self.transport.send(raw, deadline or self._deadline(FRAME_MS), self._check)
        self.out_seq += 1
        if kind not in CONTROL:
            if not self.debt:
                self.progress = self.clock.deadline(STALL_MS)
            self.debt[self.out_seq] = len(raw)
            self.credit -= len(raw)
        self.trace("out", msg, len(raw))
        return msg["id"]

    def _apply_ack(self, body):
        require(
            object_shape(body, ("through", "creditBytes")) and decimal(body["through"])
            and safe_integer(body["creditBytes"], 0, self.peer_window)
            and int(body["through"]) <= self.out_seq,
            "invalid ACK credit or watermark",
        )
        through = int(body["through"])
        if through < self.watermark:
            return
        prior_credit = self.credit
        self.debt = {seq: size for seq, size in self.debt.items() if seq > through}
        self.credit = max(0, body["creditBytes"] - sum(self.debt.values()))
        if through > self.watermark or self.credit > prior_credit:
            self.progress = self.clock.deadline(STALL_MS)
        self.watermark = through

    def receive(self, deadline):
        self._check()
        raw = self.transport.receive(
            self.cap if self.first_received else BOOT, deadline, self._check, self.clock
        )
        ack_deadline = self._deadline(ACK_MS)
        msg = envelope(raw)
        kind, body = msg["type"], msg["body"]
        if not self.first_received:
            require(
                kind == "hello" and "replyTo" not in msg and msg["seq"] == "1"
                and hello_shape(body, BOOT, WINDOW) and int(msg["epoch"]) > 0,
                "invalid first peer hello or verified role",
            )
            self.on_epoch(msg["epoch"], msg["channel"])
            self.channel, self.epoch = msg["channel"], msg["epoch"]
            self.peer_cap, self.peer_window = body["maxBytes"], body["windowBytes"]
            self.credit = self.peer_window
            self.offers = set(body["offer"])
            self.first_received = True
        else:
            require(kind != "hello", "unexpected hello")
        require(
            msg["channel"] == self.channel and msg["epoch"] == self.epoch
            and msg["seq"] == str(self.in_seq + 1) and msg["id"] not in self.seen_ids,
            "stale channel, sequence gap or duplicate ID",
        )
        require(len(self.seen_ids) < 10000, "channel envelope bound exceeded")
        self.guard()
        self.in_seq += 1
        self.seen_ids.add(msg["id"])
        # Keep incoming activity separate from application acceptance and storage.
        self.trace("in", msg, len(raw))
        if kind == "ack":
            require("replyTo" not in msg, "unexpected ACK correlation")
            self._apply_ack(body)
            return None
        if kind == "revoke":
            require("replyTo" not in msg and revoke_shape(body), "invalid revocation")
            self.on_revoke(body)
            self.guard()
            return None
        if kind not in CONTROL:
            require(len(raw) <= self.window, "data ingress exceeded")
            self.send("ack", {"through": str(self.in_seq), "creditBytes": self.window},
                      deadline=ack_deadline)
        return msg, len(raw)

    def open(self, choose_entries, apply_reply):
        self.deadline = self.clock.deadline(PHASE_MS)
        hello, _ = self.receive(self.deadline)
        require(hello["type"] == "hello", "missing peer hello")
        self.send("hello", {
            "role": "app", "offer": [], "want": self.wanted,
            "maxBytes": self.cap, "windowBytes": self.window,
        })
        self.deadline = self.clock.deadline(PHASE_MS)
        entries = choose_entries()
        require(len(entries) <= SYNC_PAGES, "local reconciliation page bound exceeded")
        round_id = "r-" + uuid.uuid4().hex[:12]
        pending = {}
        sync_byte_count = 0
        for index, entry in enumerate(entries or [None], 1):
            last = index == max(1, len(entries))
            page = {
                "syncId": round_id, "page": str(index), "last": last,
                "revocations": [], "stops": [], "queries": [], "cursors": [],
            }
            if entry is not None:
                operation, body = entry
                page["stops" if operation == "work.cancel" else "queries"].append(
                    {"type": operation, "body": body}
                )
            _, raw = self._encode("sync", page, None, None)
            sync_byte_count += len(raw)
            require(sync_byte_count <= SYNC_BYTES, "local reconciliation byte bound exceeded")
            final = self.send("sync", page)
            if entry is not None:
                pending[final] = entry

        remote_round = None
        remote_final = False
        remote_ready = False
        remote_pages = remote_bytes = 0
        negative_replies = []
        deferred_replies = []
        while not (remote_final and remote_ready and not pending):
            response = self.receive(self.deadline)
            if response is None:
                continue
            msg, raw_size = response
            kind, body = msg["type"], msg["body"]
            reply = msg.get("replyTo")
            if kind == "sync":
                require(reply is None and not remote_final, "unexpected reconciliation page")
                remote_pages += 1
                remote_bytes += raw_size
                require(
                    remote_pages <= SYNC_PAGES and remote_bytes <= SYNC_BYTES,
                    "remote reconciliation bound exceeded",
                )
                check_page(body)
                if remote_round is None:
                    remote_round = body["syncId"]
                require(
                    body["syncId"] == remote_round and body["page"] == str(remote_pages),
                    "noncontiguous reconciliation",
                )
                for invalidation in body["revocations"]:
                    self.on_revoke(invalidation)
                    self.guard()
                if body["stops"] or body["queries"] or body["cursors"]:
                    # This Host advertises no serving operations and has no inbound grant.
                    negative_replies.append(msg["id"])
                if body["last"]:
                    remote_final = True
                    for operation, request, deferred in deferred_replies:
                        apply_reply(operation, request, deferred)
                    deferred_replies.clear()
                    for page_id in negative_replies:
                        self.send("error", {"code": "denied"}, page_id)
                    self.send("ready", {"syncId": remote_round}, msg["id"])
            elif kind == "ready":
                require(
                    not remote_ready and reply == final and not pending
                    and body == {"syncId": round_id},
                    "unexpected or premature ready",
                )
                remote_ready = True
            elif reply in pending:
                operation, request = pending.pop(reply)
                if remote_final:
                    apply_reply(operation, request, msg)
                else:
                    deferred_replies.append((operation, request, msg))
            else:
                raise Failure("unexpected reconciliation response")
        self.deadline = None
        self.ready = True

    def request(self, operation, body, timeout_ms, pad=None):
        require(self.ready, "request before channel readiness")
        self.allowed(operation)
        request_id = self.send(operation, body, pad=pad)
        deadline = self._deadline(timeout_ms)
        while True:
            response = self.receive(deadline)
            if response is None:
                continue
            msg, _ = response
            if msg.get("replyTo") == request_id:
                return msg
            raise Failure("uncorrelated response")

    def settle(self):
        """Finish any outstanding transport acknowledgements before voluntary closure."""
        while self.debt:
            try:
                incoming = self.receive(self._deadline(STALL_MS))
            except DeadlineExpired:
                raise Failure("ACK watermark stalled") from None
            require(incoming is None, "unexpected domain message during transport settlement")
