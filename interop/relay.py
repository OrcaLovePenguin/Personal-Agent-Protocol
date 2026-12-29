"""Opaque byte transport and evidence for the synthetic PAP fixture."""

from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty
import select
from threading import Condition, Lock
from time import monotonic, monotonic_ns


BOOTSTRAP_BYTES = 4096
FRAME_MS = 250


@dataclass(frozen=True)
class Frame:
    index: int
    direction: str
    binding: str
    transport: str
    length: int | None
    raw: bytes

    @property
    def payload(self):
        return self.raw[4:] if self.transport == "pipe" else self.raw

    def observed_type(self):
        """Read an observation from a copy. The forwarding path uses raw bytes."""
        try:
            decoded = json.loads(self.payload)
        except (UnicodeError, ValueError, RecursionError):
            return None
        return decoded.get("type") if isinstance(decoded, dict) else None


class Trace:
    def __init__(self, path, **metadata):
        self.path = Path(path)
        self.path.mkdir()
        (self.path / "frames").mkdir()
        self._lock = Lock()
        self._start = monotonic_ns()
        self._frames = 0
        self._events = 0
        self._bytes = 0
        self._finished = False
        self.record("run", **metadata)

    def _append(self, event, **fields):
        if self._finished:
            raise RuntimeError("trace is closed")
        if self._events >= 40_000:
            raise RuntimeError("evidence event budget exhausted")
        self._events += 1
        row = {"index": self._events, "elapsedNs": monotonic_ns() - self._start,
               "event": event, **fields}
        with (self.path / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, sort_keys=True) + "\n")

    def record(self, event, **fields):
        with self._lock:
            self._append(event, **fields)

    def capture(self, *, direction, binding, transport, length, raw, complete):
        with self._lock:
            if self._frames >= 10_000 or self._bytes + len(raw) > 40 * 1024 * 1024:
                raise RuntimeError("evidence byte or frame budget exhausted")
            if self._finished:
                raise RuntimeError("trace is closed")
            self._frames += 1
            self._bytes += len(raw)
            path = f"frames/{self._frames:06}.bin"
            with (self.path / path).open("xb") as stream:
                stream.write(raw)
            self._append(
                "capture", frame=self._frames, direction=direction, binding=binding,
                transport=transport, length=length, rawBytes=len(raw), complete=complete,
                sha256=sha256(raw).hexdigest(), file=path,
            )
            return Frame(self._frames, direction, binding, transport, length, raw)

    def disposition(self, frame, action, **fields):
        self.record(
            "disposition", frame=frame.index, direction=frame.direction,
            binding=frame.binding, action=action, **fields,
        )

    def finish(self, *, expected, observed, verdict):
        if verdict not in {"pass", "fail", "unverified", "equipment-error"}:
            raise ValueError("invalid evidence verdict")
        with self._lock:
            with (self.path / "result.json").open("x", encoding="utf-8") as stream:
                json.dump({"expected": expected, "observed": observed, "verdict": verdict},
                          stream, indent=2, sort_keys=True)
                stream.write("\n")
            self._finished = True


@dataclass(frozen=True)
class Action:
    """An operator-selected transport perturbation. Copy counts include the original."""

    copies: int = 1
    delay_ms: int = 0
    close: bool = False
    partial_bytes: int = 0
    stall_ms: int = 0
    earlier_frame: Frame | None = None

    def __post_init__(self):
        if self.copies not in (0, 1, 2) or not 0 <= self.delay_ms <= 2000:
            raise ValueError("invalid bounded relay action")
        if not 0 <= self.partial_bytes <= BOOTSTRAP_BYTES or not 0 <= self.stall_ms <= 2000:
            raise ValueError("invalid bounded partial delivery action")
        if bool(self.partial_bytes) != bool(self.stall_ms):
            raise ValueError("partial delivery needs a bounded stall")


def forward(_frame):
    return Action()


class Halt(Exception):
    def __init__(self, reason, raw=b""):
        super().__init__(reason)
        self.raw = raw


def _read(fd, count, deadline, stop):
    parts = bytearray()
    while len(parts) < count:
        left = deadline - monotonic()
        if stop.is_set() or left <= 0:
            reason = "stopped" if stop.is_set() else "read-timeout"
            raise Halt(reason, bytes(parts))
        if not select.select([fd], [], [], min(left, 0.05))[0]:
            continue
        part = os.read(fd, count - len(parts))
        if not part:
            raise Halt("eof", bytes(parts))
        parts.extend(part)
    return bytes(parts)


def _write(fd, raw, deadline, stop):
    sent = 0
    while sent < len(raw):
        left = deadline - monotonic()
        if stop.is_set() or left <= 0:
            reason = "stopped" if stop.is_set() else "write-timeout"
            raise Halt(reason, raw[:sent])
        if not select.select([], [fd], [], min(left, 0.05))[1]:
            continue
        try:
            sent += os.write(fd, raw[sent:])
        except BlockingIOError:
            continue
        except BrokenPipeError as exc:
            raise Halt("broken-pipe", raw[:sent]) from exc


class PipeDirection:
    """One anonymous pipe direction. Run its pump separately from its peer."""

    def __init__(self, trace, direction, binding, source_fd, sink_fd, stop,
                 deadline, policy=forward):
        self.trace = trace
        self.direction = direction
        self.binding = binding
        self.source_fd = source_fd
        self.sink_fd = sink_fd
        self.stop = stop
        self.deadline = deadline
        self.policy = policy

    def _capture(self, raw, length, complete):
        return self.trace.capture(
            direction=self.direction, binding=self.binding, transport="pipe",
            length=length, raw=raw, complete=complete,
        )

    def _frame(self):
        first = _read(self.source_fd, 1, self.deadline, self.stop)
        finish = min(self.deadline, monotonic() + FRAME_MS / 1000)
        prefix = first
        length = None
        try:
            prefix += _read(self.source_fd, 3, finish, self.stop)
            length = int.from_bytes(prefix, "big")
            if not 0 < length <= BOOTSTRAP_BYTES:
                raise Halt("length-out-of-bounds")
            body = _read(self.source_fd, length, finish, self.stop)
        except Halt as exc:
            frame = self._capture(prefix + exc.raw, length, False)
            self.trace.disposition(frame, "rejected", reason=str(exc))
            raise
        return self._capture(prefix + body, length, True)

    def pump(self):
        """Own and close the passed file descriptors, including on failure."""
        try:
            os.set_blocking(self.sink_fd, False)
            while True:
                frame = self._frame()
                action = self.policy(frame)
                if action.earlier_frame is not None:
                    original = action.earlier_frame
                    if (original.transport != "pipe" or original.direction != self.direction
                            or original.binding == self.binding):
                        raise ValueError("invalid source for previous-binding delivery")
                    _write(self.sink_fd, original.raw, self.deadline, self.stop)
                    self.trace.disposition(original, "late-delivery",
                                           destinationBinding=self.binding, bytesWritten=len(original.raw))
                if action.partial_bytes:
                    if action.partial_bytes >= len(frame.raw):
                        raise ValueError("partial delivery needs an incomplete frame")
                    _write(self.sink_fd, frame.raw[:action.partial_bytes], self.deadline, self.stop)
                    self.trace.disposition(frame, "partial-forward", bytesWritten=action.partial_bytes,
                                           stallMs=action.stall_ms)
                    self.stop.wait(action.stall_ms / 1000)
                    self.trace.disposition(frame, "drop-remainder",
                                           bytesDropped=len(frame.raw) - action.partial_bytes)
                    raise Halt("operator-partial-cut")
                if action.delay_ms:
                    self.trace.disposition(frame, "delay", milliseconds=action.delay_ms)
                    self.stop.wait(action.delay_ms / 1000)
                if not action.copies:
                    self.trace.disposition(frame, "drop")
                for copy in range(1, action.copies + 1):
                    try:
                        _write(self.sink_fd, frame.raw, self.deadline, self.stop)
                    except Halt as exc:
                        self.trace.disposition(frame, "write-incomplete", copy=copy,
                                               bytesWritten=len(exc.raw), reason=str(exc))
                        raise
                    self.trace.disposition(frame, "forward", copy=copy,
                                           bytesWritten=len(frame.raw))
                if action.close:
                    self.stop.set()
                    raise Halt("operator-close")
        except Halt as exc:
            self.trace.record("pipe-close", direction=self.direction,
                              binding=self.binding, reason=str(exc))
            return str(exc)
        finally:
            os.close(self.source_fd)
            os.close(self.sink_fd)


class QueueDirection:
    """One FIFO for an in-process direction. Entries retain length and exact bytes."""

    def __init__(self, trace, direction, binding, stop, policy=forward, capacity=128):
        self.trace = trace
        self.direction = direction
        self.binding = binding
        self.stop = stop
        self.policy = policy
        if not 0 < capacity <= 128:
            raise ValueError("invalid queue capacity")
        self._capacity = capacity
        self._entries = deque()
        self._ready = Condition()
        self._send_lock = Lock()

    def send(self, length, payload, *, timeout):
        if not isinstance(payload, bytes):
            raise TypeError("queue payload must be immutable bytes")
        with self._send_lock:
            if self.stop.is_set():
                raise Halt("stopped")
            bounded = 0 < len(payload) <= BOOTSTRAP_BYTES
            complete = bounded and length == len(payload)
            frame = self.trace.capture(
                direction=self.direction, binding=self.binding, transport="queue",
                length=length, raw=payload[:BOOTSTRAP_BYTES], complete=complete,
            )
            if not complete:
                reason = "length-mismatch" if bounded else "length-out-of-bounds"
                self.trace.disposition(frame, "rejected", reason=reason,
                                       suppliedBytes=len(payload))
                self.stop.set()
                raise Halt(reason)
            action = self.policy(frame)
            if action.delay_ms:
                self.trace.disposition(frame, "delay", milliseconds=action.delay_ms)
                self.stop.wait(action.delay_ms / 1000)
            if not action.copies:
                self.trace.disposition(frame, "drop")
            deadline = monotonic() + timeout
            for copy in range(1, action.copies + 1):
                if self.stop.is_set():
                    raise Halt("stopped")
                with self._ready:
                    if not self._ready.wait_for(lambda: len(self._entries) < self._capacity,
                                                timeout=max(0, deadline - monotonic())):
                        self.trace.disposition(frame, "queue-full", copy=copy)
                        self.stop.set()
                        raise Halt("equipment-queue-full")
                    if self.stop.is_set():
                        raise Halt("stopped")
                    self.trace.disposition(frame, "enqueue", copy=copy, bytesQueued=len(payload))
                    self._entries.append((frame, copy))
                    self._ready.notify_all()
            if action.close:
                self.stop.set()
                self.trace.record("queue-close", direction=self.direction,
                                  binding=self.binding, reason="operator-close")

    def receive(self, *, timeout):
        with self._ready:
            if not self._ready.wait_for(lambda: self.stop.is_set() or self._entries,
                                        timeout=timeout):
                raise Empty()
            if self.stop.is_set() and not self._entries:
                raise Halt("stopped")
            frame, copy = self._entries.popleft()
            self._ready.notify_all()
            if self.stop.is_set():
                self.trace.disposition(frame, "discard-on-close", copy=copy)
                raise Halt("stopped")
            self.trace.disposition(frame, "dequeue", copy=copy, bytesRead=len(frame.raw))
            return frame.length, frame.raw
