"""Local PAP v0.1.0 chapter fixtures over anonymous pipes."""

from collections import deque
from contextvars import ContextVar
import multiprocessing
from multiprocessing.connection import wait
from multiprocessing.reduction import DupFd
import os
import time
import traceback
from uuid import uuid4

from ..host.pap_wire import (
    ACK_MS, BOOT, CONTROL, FRAME_MS, PHASE_MS, STALL_MS, SYNC_BYTES, SYNC_PAGES,
    VERSIONS, WINDOW, Clock, Failure as WireError, Pipe, check_page, decimal,
    decode, encode, envelope, identifier, id_list, object_shape, require,
    revoke_shape, safe_integer, ERROR_CODES,
)


ROLES = {"host": "app", "agent": "agent"}
RESERVED = {"hello", "sync", "ready", "ack"}
SYNC_ARRAYS = ("revocations", "stops", "queries", "cursors")
EXCHANGE_TIMEOUT = 15
MAX_FRAMES = 2048
# The Agent's persistent generation for this pair starts anywhere, not at 1.
FIRST_EPOCH = 8
trace_collector = ContextVar("trace_collector", default=None)


def _other(role):
    return "agent" if role == "host" else "host"


def _hello(body, role):
    require(
        object_shape(body, ("role", "offer", "want", "maxBytes", "windowBytes"), ("versions",))
        and body["role"] == ROLES[role]
        and all(id_list(body[key]) and len(set(body[key])) == len(body[key]) for key in ("offer", "want"))
        and safe_integer(body["maxBytes"], 1, BOOT)
        and safe_integer(body["windowBytes"], body["maxBytes"], WINDOW)
        and object_shape(body.get("versions", {}), (), VERSIONS)
        and all(safe_integer(version, 1) for version in body.get("versions", {}).values()),
        "invalid hello or endpoint role",
    )


def _reserved_body(kind, body):
    if kind == "revoke":
        require(revoke_shape(body), "invalid revocation")
    if kind == "error":
        require(
            object_shape(body, ("code",), ("ref",))
            and identifier(body["code"]) and body["code"] in ERROR_CODES
            and ("ref" not in body or identifier(body["ref"])),
            "invalid error",
        )


class Peer:
    """One endpoint's local binding, negotiation, and framed I/O."""

    def __init__(self, role, descriptors):
        self.role = role
        self.pid = os.getpid()
        self._links = deque(descriptors)
        self._pipe = None
        self._clock = Clock(lambda: None)
        self._hello_body = None
        self._generation = 0
        self._accepted_epoch = 0
        self._trace = []

    def _reset(self):
        require(bool(self._links), "fresh binding budget exhausted")
        self._pipe = Pipe(*self._links.popleft())
        self._generation += 1
        self.channel = self.epoch = None
        self._ready = False
        self._peer_hello = None
        self._out_seq = self._in_seq = self._watermark = 0
        self._sent_ids, self._received_ids = set(), set()
        self._debt = {}
        self._stall = None
        self._credit = 0
        self._inbox = deque()
        self._queued_bytes = 0

    def disconnect(self):
        """Retire this data path without replaying or fabricating a receipt."""
        if self._pipe is not None:
            os.close(self._pipe.inbound)
            os.close(self._pipe.outbound)
            self._pipe = None
        self._ready = False

    def _close(self):
        self.disconnect()
        for inbound, outbound in self._links:
            os.close(inbound)
            os.close(outbound)
        self._links.clear()

    def _guard(self):
        require(self._pipe is not None, "binding retired")
        require(not self._debt or self._stall() > 0, "ACK progress stalled")

    def _timebox(self, milliseconds, phase=None):
        operation = self._clock.deadline(milliseconds)

        def remaining():
            bounds = [operation()]
            if phase is not None:
                bounds.append(phase())
            if self._debt:
                bounds.append(self._stall())
            return min(bounds)

        return remaining

    def _record(self, direction, raw):
        require(len(self._trace) < MAX_FRAMES, "frame evidence limit exceeded")
        self._trace.append(dict(role=self.role, pid=self.pid, direction=direction,
                                bytes=len(raw), wire=raw.decode("utf-8"), frame=envelope(raw)))

    def _send_frame(self, kind, body, reply_to=None, deadline=None):
        self._guard()
        _reserved_body(kind, body)
        if reply_to is not None:
            require(reply_to in self._received_ids, "reply is not bound to this epoch")
        if kind not in CONTROL:
            waiting = self._timebox(STALL_MS, deadline)
        while True:
            sequence = self._out_seq + 1
            msg = dict(v=1, channel=self.channel, epoch=self.epoch, seq=str(sequence),
                       id=f"{self.role}-{self.epoch}-{sequence}", type=kind, body=body)
            if reply_to is not None:
                msg["replyTo"] = reply_to
            raw = encode(msg)
            envelope(raw)
            cap = BOOT if kind == "hello" else self._peer_hello["maxBytes"]
            require(len(raw) <= cap, "outbound frame exceeds negotiated cap")
            if kind in CONTROL or len(raw) <= self._credit:
                break
            incoming = self._receive_frame(waiting)
            if incoming is not None:
                self._inbox.append(incoming)
                if incoming[0]["type"] not in CONTROL:
                    self._ack(waiting)
        self._pipe.send(raw, self._timebox(FRAME_MS, deadline), self._guard)
        self._out_seq = sequence
        self._sent_ids.add(msg["id"])
        if kind not in CONTROL:
            if not self._debt:
                self._stall = self._clock.deadline(STALL_MS)
            self._debt[sequence] = len(raw)
            self._credit -= len(raw)
        self._record("out", raw)
        return msg["id"]

    def _ack(self, deadline=None):
        self._send_frame("ack", dict(
            through=str(self._in_seq), creditBytes=WINDOW - self._queued_bytes,
        ), deadline=self._timebox(ACK_MS, deadline))

    def _apply_ack(self, body):
        require(
            object_shape(body, ("through", "creditBytes"))
            and decimal(body["through"])
            and int(body["through"]) <= self._out_seq
            and safe_integer(body["creditBytes"], 0, self._peer_hello["windowBytes"]),
            "invalid ACK watermark or credit",
        )
        watermark = int(body["through"])
        if watermark < self._watermark:
            return
        self._debt = {seq: size for seq, size in self._debt.items() if seq > watermark}
        credit = max(0, body["creditBytes"] - sum(self._debt.values()))
        if watermark > self._watermark or credit > self._credit:
            self._stall = self._clock.deadline(STALL_MS)
        self._credit, self._watermark = credit, watermark

    def _receive_frame(self, deadline):
        self._guard()
        raw = self._pipe.receive(BOOT, deadline, self._guard, self._clock)
        msg = envelope(raw)
        kind, body = msg["type"], msg["body"]
        if self._peer_hello is None:
            require(kind == "hello" and "replyTo" not in msg, "missing first hello")
            _hello(body, _other(self.role))
            if self.role == "host":
                require(int(msg["epoch"]) > self._accepted_epoch, "stale accepting epoch")
                self._accepted_epoch = int(msg["epoch"])
                self.channel, self.epoch = msg["channel"], msg["epoch"]
            self._peer_hello = body
            self._credit = body["windowBytes"]
        else:
            require(kind != "hello", "unexpected hello")
        require(
            (msg["channel"], msg["epoch"], msg["seq"]) ==
            (self.channel, self.epoch, str(self._in_seq + 1))
            and msg["id"] not in self._received_ids,
            "stale channel, sequence gap or duplicate ID",
        )
        require("replyTo" not in msg or msg["replyTo"] in self._sent_ids,
                "reply has no request in this epoch")
        self._in_seq += 1
        self._received_ids.add(msg["id"])
        self._record("in", raw)
        _reserved_body(kind, body)
        if kind == "ack":
            require("replyTo" not in msg, "unexpected ACK correlation")
            self._apply_ack(body)
            return None
        if kind == "revoke":
            require("replyTo" not in msg, "unexpected revocation correlation")
            require(self._on_revoke is not None, "no endpoint grant invalidation handler")
            self._on_revoke(body)
            self._ack(deadline)
            return None
        if kind not in CONTROL:
            self._queued_bytes += len(raw)
            require(self._queued_bytes <= WINDOW, "data ingress exceeds negotiated budget")
        return msg, len(raw)

    def _next(self, deadline):
        while not self._inbox:
            incoming = self._receive_frame(deadline)
            if incoming is not None:
                self._inbox.append(incoming)
        message, size = self._inbox.popleft()
        if message["type"] not in CONTROL:
            self._queued_bytes -= size
            self._ack(deadline)
        return message

    def open(self, offer, want, versions, *, sync_pages=(), on_reconcile=None,
             on_sync_effect=None, on_revoke=None):
        require(self._hello_body is None, "peer already opened")
        self._hello_body = decode(encode(dict(role=ROLES[self.role], offer=offer, want=want,
                                               versions=versions, maxBytes=BOOT, windowBytes=WINDOW)))
        _hello(self._hello_body, self.role)
        return self._open(sync_pages, on_reconcile, on_sync_effect, on_revoke)

    def reconnect(self, *, sync_pages=(), on_reconcile=None, on_sync_effect=None, on_revoke=None):
        require(self._hello_body is not None, "peer never opened")
        self._finish()
        self.disconnect()
        return self._open(sync_pages, on_reconcile, on_sync_effect, on_revoke)

    def _open(self, pages, on_reconcile, on_sync_effect, on_revoke):
        try:
            self._reset()
            self._on_revoke = on_revoke
            deadline = self._timebox(PHASE_MS)
            # Synthetic pairing elects Host as the dialer and Agent as acceptor.
            if self.role == "agent":
                self.channel, self.epoch = uuid4().hex, str(FIRST_EPOCH + self._generation - 1)
                self._send_frame("hello", self._hello_body, deadline=deadline)
                self._next(deadline)
            else:
                self._next(deadline)
                self._send_frame("hello", self._hello_body, deadline=deadline)
            replies = self._reconcile(pages, on_reconcile, on_sync_effect)
            self._ready = True
            return replies
        except Exception:
            self.disconnect()
            raise

    def _reconcile(self, pages, on_reconcile, on_sync_effect):
        deadline = self._timebox(PHASE_MS)
        pages = list(pages) or [{}]
        require(len(pages) <= SYNC_PAGES, "outgoing sync exceeds page limit")
        sync_id = uuid4().hex
        pending = {}
        outgoing_bytes = 0
        for index, arrays in enumerate(pages, 1):
            require(object_shape(arrays, (), SYNC_ARRAYS), "invalid outgoing sync arrays")
            page = dict(syncId=sync_id, page=str(index), last=index == len(pages))
            page.update({key: arrays.get(key, []) for key in SYNC_ARRAYS})
            check_page(page)
            final = self._send_frame("sync", page, deadline=deadline)
            outgoing_bytes += self._trace[-1]["bytes"]
            require(outgoing_bytes <= SYNC_BYTES, "outgoing sync exceeds byte limit")
            if any(page[key] for key in SYNC_ARRAYS[1:]):
                pending[final] = None

        remote_round, remote_complete, remote_ready = None, False, False
        entries, remote_pages, remote_bytes = [], 0, 0
        while not (remote_complete and remote_ready):
            msg = self._next(deadline)
            kind, body, reply = msg["type"], msg["body"], msg.get("replyTo")
            if kind == "sync":
                require(not remote_complete and reply is None, "unexpected sync page")
                check_page(body)
                remote_pages += 1
                # The immutable inbound payload is also the evidence byte count.
                remote_bytes += next(frame["bytes"] for frame in reversed(self._trace)
                                     if frame["frame"]["id"] == msg["id"])
                require(remote_pages <= SYNC_PAGES and remote_bytes <= SYNC_BYTES,
                        "incoming sync exceeds bounds")
                if remote_round is None:
                    remote_round = body["syncId"]
                require(body["syncId"] == remote_round and body["page"] == str(remote_pages),
                        "noncontiguous sync round")
                if body["revocations"]:
                    require(on_sync_effect is not None, "no sync revocation authority handler")
                if on_sync_effect is not None:
                    for array in ("revocations", "stops"):
                        for entry in body[array]:
                            on_sync_effect(entry, array)
                for array in SYNC_ARRAYS[1:]:
                    entries.extend((entry, array, msg["id"]) for entry in body[array])
                if body["last"]:
                    remote_complete = True
                    for entry, array, ident in entries:
                        response = ("error", {"code": "denied"})
                        if on_reconcile is not None:
                            response = on_reconcile(entry, array)
                        response_kind, response_body = response
                        require(response_kind not in RESERVED, "invalid reconciliation response")
                        self._send_frame(response_kind, response_body, ident, deadline)
                    self._send_frame("ready", {"syncId": remote_round}, msg["id"], deadline)
            elif kind == "ready":
                require(
                    not remote_ready and reply == final and body == {"syncId": sync_id}
                    and all(response is not None for response in pending.values()),
                    "unexpected or premature ready",
                )
                remote_ready = True
            else:
                require(reply in pending and pending[reply] is None, "unexpected sync response")
                pending[reply] = msg
        return list(pending.values())

    def _supports(self, operation, wants, offers, versions):
        require(self._peer_hello is not None, "operation checked before negotiation")
        advertised = (self._hello_body.get("versions", {}), self._peer_hello.get("versions", {}))
        return (
            operation in wants and operation in offers
            and all(all(actual.get(key) == value for actual in advertised)
                    for key, value in (versions or {}).items())
        )

    def supports(self, operation, *, versions=None):
        """Whether the local endpoint negotiated this outgoing operation."""
        require(self._ready, "channel is not ready")
        return self._supports(operation, self._hello_body["want"], self._peer_hello["offer"], versions)

    def accepts(self, operation, *, versions=None):
        """Whether the local endpoint negotiated this incoming operation."""
        require(self._ready, "channel is not ready")
        return self._supports(operation, self._peer_hello["want"], self._hello_body["offer"], versions)

    def send(self, kind, body, reply_to=None):
        try:
            require(self._ready and kind not in RESERVED, "application send outside ready state")
            return self._send_frame(kind, body, reply_to)
        except Exception:
            self.disconnect()
            raise

    def recv(self):
        try:
            require(self._ready, "application receive outside ready state")
            msg = self._next(self._timebox(2000))
            require(msg["type"] not in RESERVED, "unexpected handshake frame after ready")
            return msg
        except Exception:
            self.disconnect()
            raise

    def request(self, kind, body):
        ident = self.send(kind, body)
        reply = self.recv()
        if reply.get("replyTo") != ident:
            self.disconnect()
            raise WireError("unexpected uncorrelated response")
        return reply

    def reply(self, message, kind, body):
        require((message["channel"], message["epoch"]) == (self.channel, self.epoch),
                "application response refers to retired epoch")
        return self.send(kind, body, message["id"])

    def _finish(self):
        while self._pipe is not None and self._debt:
            require(not self._inbox, "endpoint left unconsumed data")
            incoming = self._receive_frame(self._timebox(STALL_MS))
            require(incoming is None, "endpoint left unconsumed application message")


class _SpawnedFd:
    """A descriptor that reaches the child as a plain integer."""

    def __init__(self, fd):
        self.fd = fd

    def __reduce__(self):
        # DupFd must run while Process.start() pickles the arguments. Called
        # earlier it starts a shared listener that both children dial at once,
        # and Python 3.10 can refuse one of them.
        return _detach, (DupFd(self.fd),)


def _detach(duplicate):
    return duplicate.detach()


def _endpoint(role, callback, descriptors, report, synchronized):
    peer = Peer(role, descriptors)
    try:
        synchronized.wait(timeout=3)
        result = callback(peer)
        require(type(result) is dict, "endpoint result must be a JSON object")
        peer._finish()
        synchronized.wait(timeout=3)
        report.send_bytes(encode({"result": result, "trace": peer._trace, "pid": peer.pid}))
    except Exception:
        report.send_bytes(encode({"error": traceback.format_exc(), "pid": peer.pid}))
    finally:
        peer._close()
        report.close()


def _check_trace(outputs):
    sent = {}
    received = set()
    for role in ROLES:
        output = outputs[role]
        require(output["trace"], f"{role} did not participate in a PAP exchange")
        for event in output["trace"]:
            require(event["role"] == role and event["pid"] == output["pid"],
                    "frame evidence from the wrong process or role")
            key = (role, event["wire"])
            if event["direction"] == "out":
                require(key not in sent, "duplicate outbound frame")
                sent[key] = event
            else:
                key = (_other(role), event["wire"])
                require(key not in received, "duplicate inbound frame")
                received.add(key)
    require(received <= sent.keys(), "endpoint received bytes without an identical peer send")
    require(outputs["host"]["pid"] != outputs["agent"]["pid"], "endpoints share a process")
    return [event for output in outputs.values() for event in output["trace"]]


def exchange(host, agent):
    """Run independent callbacks, with the driver observing only their evidence."""
    context = multiprocessing.get_context("spawn")
    synchronized = context.Barrier(len(ROLES))
    descriptors = {role: [] for role in ROLES}
    open_fds = []
    processes, reports, writers = {}, {}, []
    try:
        for _ in range(2):
            host_read, agent_write = os.pipe()
            agent_read, host_write = os.pipe()
            open_fds.extend((host_read, agent_write, agent_read, host_write))
            descriptors["host"].append((_SpawnedFd(host_read), _SpawnedFd(host_write)))
            descriptors["agent"].append((_SpawnedFd(agent_read), _SpawnedFd(agent_write)))
        for role, callback in (("host", host), ("agent", agent)):
            reader, writer = context.Pipe(duplex=False)
            reports[reader] = role
            writers.append(writer)
            process = context.Process(
                name=f"pap-{role}", target=_endpoint,
                args=(role, callback, descriptors[role], writer, synchronized),
            )
            process.start()
            processes[role] = process
        for writer in writers:
            writer.close()
        for descriptor in open_fds:
            os.close(descriptor)
        open_fds.clear()

        deadline = time.monotonic() + EXCHANGE_TIMEOUT
        outputs = {}
        while reports:
            ready = wait(reports, timeout=max(0, deadline - time.monotonic()))
            require(ready, "endpoint exchange timed out")
            for reader in ready:
                role = reports.pop(reader)
                try:
                    output = decode(reader.recv_bytes())
                except EOFError:
                    raise WireError(f"{role} exited without evidence") from None
                finally:
                    reader.close()
                require(output["pid"] == processes[role].pid, "unexpected evidence process")
                require("error" not in output, f"{role} failed:\n{output.get('error')}")
                outputs[role] = output
        for process in processes.values():
            process.join(timeout=max(0, deadline - time.monotonic()))
            require(process.exitcode == 0, f"{process.name} did not exit successfully")
        trace = _check_trace({role: outputs[role] for role in ROLES})
        collector = trace_collector.get()
        if collector is not None:
            collector.append(trace)
        return outputs["host"]["result"], outputs["agent"]["result"], trace
    finally:
        for descriptor in open_fds:
            os.close(descriptor)
        for writer in writers:
            writer.close()
        for reader in reports:
            reader.close()
        for process in processes.values():
            if process.is_alive():
                process.kill()
            process.join()
            process.close()
