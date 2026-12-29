"""Check the PAP draft's worked recovery trace offline.

Run python3 -m verification.walkthrough PATH for the pinned walkthrough Markdown.
The synthetic binding and grant are fixture assumptions. This checks one trace
against abstract work obligations. It does not run a worker or prove protocol
correctness, transport authentication, or durable ledger behavior.
"""

import argparse
from collections.abc import Iterable
import json
import re
from dataclasses import dataclass, field
from pathlib import Path


def main() -> int:
    """Read a trusted local Markdown path and print concise trace evidence."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("markdown", type=Path)
    args = parser.parse_args()
    try:
        evidence = check_markdown(args.markdown.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        parser.exit(1, f"walkthrough: {error}\n")
    print(json.dumps(evidence, indent=2))
    return 0


def check_markdown(markdown: str, *, grants=None) -> dict:
    """Check the JSONL recovery projection using the supplied fixture grants."""
    trace = _read_trace(markdown)
    fixture_grants = _FIXTURE_GRANTS if grants is None else grants
    checker = _TraceCheck(fixture_grants)
    for line, payload in trace:
        try:
            envelope = _decode(payload)
            checker.observe(_Message.parse(envelope, _fixture_sender(envelope), len(payload)))
        except ValueError as error:
            raise ValueError(f"line {line}: {error}") from error
    return checker.evidence()


def check_credit_frames(frames: Iterable[tuple[str, bytes]], *, binding: str) -> list[int]:
    """Validate one synthetic channel's byte credit using trusted sender directions.

    Use a length-prefixed complete frame for the pipe binding and envelope bytes
    for the in-process binding. Return the encoded envelope size of each frame.
    Operation admission and delivery are separate from this byte check.
    """
    _require(binding in {"pipe", "in-process"}, "unsupported fixture binding")
    channel = None
    sizes = []
    for side, frame in frames:
        payload = frame
        if binding == "pipe":
            size = int.from_bytes(frame[:4], "big")
            _require(len(frame) >= 4 and size > 0 and size == len(frame) - 4, "invalid pipe frame length")
            payload = frame[4:]
        message = _Message.parse(_decode(payload), side, len(payload))
        if channel is None:
            channel = _Channel(message.channel, message.epoch)
        _require((message.channel, message.epoch) == (channel.channel, channel.epoch),
                 "channel or epoch changed in credit fixture")
        _check_frame(channel, message)
        if message.type == "hello":
            channel.hello[side] = message.body
        sizes.append(len(payload))
    _require(channel is not None and len(channel.hello) == 2, "incomplete credit fixture negotiation")
    return sizes


_FIXTURE_GRANTS = frozenset({
    "input.prepare", "chat.send", "work.submit", "work.status",
    "work.result.get", "work.read",
})
_RESPONSE_TYPES = {
    "ready": {"sync"},
    "input.prepared": {"input.prepare"},
    "work.receipt": {"chat.send", "sync"},
    "work.result": {"work.result.get"},
    "work.content": {"work.read"},
}
_CONTROL_TYPES = {"hello", "sync", "ready", "ack"}
_CREDIT_EXEMPT = _CONTROL_TYPES | {
    "revoke", "work.cancel", "cancel.receipt", "chat.stop", "chat.stopped",
    "call.interrupt", "call.interrupted", "call.end", "call.ended", "error",
}
_BOOTSTRAP_BYTES = 4096
_HOST_REQUESTS = {"input.prepare", "chat.send", "work.result.get", "work.read"}


def _read_trace(markdown):
    marker = None
    for line, content in enumerate(markdown.split("\n"), 1):
        content = content.removesuffix("\r")
        match = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", content)
        if marker is None:
            if match:
                fence, info = match.groups()
                marker = (fence, info.strip().lower() == "jsonl")
        elif match and match[1][0] == marker[0][0] and len(match[1]) >= len(marker[0]) and not match[2].strip():
            marker = None
        elif marker[1] and content.strip():
            yield line, content.encode("utf-8")
    if marker is not None and marker[1]:
        raise ValueError("unclosed JSONL fence")


def _decode(payload):
    try:
        return json.loads(
            payload.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant,
        )
    except ValueError as error:
        raise ValueError(f"invalid JSON envelope: {error}") from error


def _fixture_sender(envelope):
    """Recover sender metadata only for the draft's printed walkthrough."""
    _require(isinstance(envelope, dict), "expected object")
    identifier = _opaque(envelope.get("id"))
    _require(identifier[0] in ("a", "h"), "walkthrough sender IDs start with a or h")
    return identifier[0]


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, f"duplicate member {key}")
        result[key] = value
    return result


def _invalid_constant(name):
    raise ValueError(f"invalid JSON constant {name}")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _shape(value, keys, optional=()):
    _require(isinstance(value, dict), "expected object")
    _require(set(keys) <= value.keys() <= (set(keys) | set(optional)), f"unexpected object fields, expected {sorted(keys)}")
    return value


def _opaque(value):
    _require(isinstance(value, str) and bool(value), "expected opaque identifier")
    return value


def _decimal(value):
    _require(isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]*", value), "expected decimal string")
    return int(value)


def _size(value):
    _require(type(value) is int and 0 <= value <= (1 << 53) - 1, "expected safe JSON integer")
    return value


@dataclass(frozen=True)
class _Message:
    channel: str
    epoch: int
    seq: int
    id: str
    side: str
    type: str
    body: dict
    reply_to: str | None
    encoded_size: int

    @classmethod
    def parse(cls, envelope, side, encoded_size):
        _shape(envelope, ("v", "channel", "epoch", "seq", "id", "type", "body"), ("replyTo",))
        _require(type(envelope["v"]) is int and envelope["v"] == 1, "expected wire version 1")
        identifier = _opaque(envelope["id"])
        _require(side in ("a", "h"), "unknown trusted fixture direction")
        _require(isinstance(envelope["body"], dict), "expected message body object")
        return cls(
            _opaque(envelope["channel"]), _decimal(envelope["epoch"]), _decimal(envelope["seq"]),
            identifier, side, _opaque(envelope["type"]), envelope["body"],
            _opaque(envelope["replyTo"]) if "replyTo" in envelope else None, encoded_size,
        )


@dataclass
class _Channel:
    channel: str
    epoch: int
    sent: dict = field(default_factory=lambda: {"a": 0, "h": 0})
    messages: dict = field(default_factory=dict)
    hello: dict = field(default_factory=dict)
    sync: dict = field(default_factory=dict)
    ready: set = field(default_factory=set)
    recovery_page: str | None = None
    recovered: bool = False
    credit: dict = field(default_factory=lambda: {"a": _Credit(), "h": _Credit()})


@dataclass
class _Credit:
    through: int = 0
    advertised: int | None = None
    outstanding: dict[int, int] = field(default_factory=dict)

    def available(self, window: int) -> int:
        advertised = window if self.advertised is None else self.advertised
        return max(0, advertised - sum(self.outstanding.values()))

    def acknowledge(self, through: int, credit: int) -> None:
        if through < self.through:
            return
        self.through = through
        self.advertised = credit
        self.outstanding = {sequence: size for sequence, size in self.outstanding.items() if sequence > through}


def _check_frame(channel: _Channel, message: _Message) -> None:
    side = message.side
    peer = "a" if side == "h" else "h"
    _require(message.seq == channel.sent[side] + 1, "noncontiguous directional sequence")
    if message.type == "hello":
        _require(message.seq == 1 and side not in channel.hello, "hello must start its direction")
        _require(0 < message.encoded_size <= _BOOTSTRAP_BYTES, "envelope exceeds bootstrap limit")
        maximum = _size(message.body.get("maxBytes"))
        window = _size(message.body.get("windowBytes"))
        _require(0 < maximum <= window, "hello maxBytes must be positive and fit within windowBytes")
    else:
        _require(len(channel.hello) == 2, "envelope before negotiation")
        _require(message.encoded_size <= channel.hello[peer]["maxBytes"], "envelope exceeds peer maxBytes")
        if message.type == "ack":
            _apply_ack(channel, message, peer)
        if message.type not in _CREDIT_EXEMPT:
            credit = channel.credit[side]
            _require(message.encoded_size <= credit.available(channel.hello[peer]["windowBytes"]),
                     "envelope exceeds available byte credit")
            credit.outstanding[message.seq] = message.encoded_size
    channel.sent[side] = message.seq


def _apply_ack(channel: _Channel, message: _Message, peer: str) -> None:
    body = _shape(message.body, ("through", "creditBytes"))
    through = _decimal(body["through"])
    _require(through <= channel.sent[peer], "ack beyond highest sequence sent")
    credit = _size(body["creditBytes"])
    _require(credit <= channel.hello[message.side]["windowBytes"], "ack exceeds advertised capacity")
    channel.credit[peer].acknowledge(through, credit)


@dataclass
class _Work:
    prepared: tuple | None = None
    prepared_text: str | None = None
    preparation_confirmed: bool = False
    submission_id: str | None = None
    receipt_lost: _Message | None = None
    original_order: str | None = None
    recovered_order: str | None = None
    revision: int | None = None
    result_ref: str | None = None
    report_text: str | None = None


class _TraceCheck:
    def __init__(self, grants):
        self.grants = grants
        self.channels = []
        self.work = _Work()

    def observe(self, message):
        channel = self._channel_for(message)
        reply = self._admit_envelope(channel, message)
        if message.type in _CONTROL_TYPES:
            self._control(channel, message, reply)
        elif message.type in _HOST_REQUESTS:
            self._request(channel, message)
        else:
            self._response(channel, message, reply)
        channel.messages[message.id] = message

    def evidence(self):
        work = self.work
        _require(len(self.channels) == 2 and work.report_text is not None, "incomplete two-channel recovery trace")
        return {
            "channels": [c.channel for c in self.channels],
            "submissionEnvelopes": 1,
            "requestId": work.prepared[0],
            "droppedReceipt": work.receipt_lost.id,
            "orderId": work.recovered_order,
            "resultRef": work.result_ref,
            "report": work.report_text,
        }

    def _channel_for(self, message):
        active = self.channels[-1] if self.channels else None
        if active is not None and message.channel == active.channel:
            _require(message.epoch == active.epoch, "epoch mismatch on active channel")
            return active
        _require(
            len(self.channels) < 2 and message.type == "hello" and message.side == "a"
            and all(c.channel != message.channel for c in self.channels),
            "unexpected channel or retired epoch",
        )
        if active is not None:
            _require(message.epoch == active.epoch + 1, "replacement epoch did not advance")
            lost = self.work.receipt_lost
            _require(lost is not None and active.sent["a"] == lost.seq, "drop must close original channel at first receipt")
        new = _Channel(message.channel, message.epoch)
        self.channels.append(new)
        return new

    def _admit_envelope(self, channel, message):
        _require(message.id not in channel.messages, "duplicate envelope ID on channel")
        _check_frame(channel, message)
        if message.type not in _RESPONSE_TYPES:
            _require(message.reply_to is None, "unexpected replyTo")
            return None
        reply = channel.messages.get(message.reply_to)
        _require(
            reply is not None and reply.side != message.side and reply.type in _RESPONSE_TYPES[message.type],
            "replyTo must reference an earlier opposite-direction request on this channel",
        )
        return reply

    def _control(self, channel, message, reply):
        if message.type == "hello":
            self._hello(channel, message)
        elif message.type == "sync":
            self._sync(channel, message)
        elif message.type == "ready":
            self._ready(channel, message, reply)
        else:
            self._ack(channel, message)

    def _hello(self, channel, message):
        body = _shape(message.body, ("role", "offer", "want", "maxBytes", "windowBytes"))
        _require(body["role"] == {"a": "agent", "h": "app"}[message.side], "role disagrees with fixture")
        _require(message.side == "a" or "a" in channel.hello, "dialer hello preceded accepting hello")
        for key in ("offer", "want"):
            operations = body[key]
            _require(isinstance(operations, list), f"{key} must be an array")
            _require(len({_opaque(op) for op in operations}) == len(operations), f"duplicate {key} operation")
        channel.hello[message.side] = body

    def _sync(self, channel, message):
        body = _shape(message.body, ("syncId", "page", "last", "revocations", "stops", "queries", "cursors"))
        _require(len(channel.hello) == 2 and message.side not in channel.sync, "sync requires both hellos and one page per side")
        _opaque(body["syncId"])
        _require(body["page"] == "1" and body["last"] is True, "expected final single sync page")
        _require(all(body[key] == [] for key in ("revocations", "stops", "cursors")), "unexpected recovery authority change or entry")
        if len(self.channels) == 2 and message.side == "h":
            self._operation_allowed(channel, "work.status")
            expected_query = {"type": "work.status", "body": {"requestId": self.work.prepared[0]}}
            _require(body["queries"] == [expected_query], "lost receipt requires request-only status recovery")
            channel.recovery_page = message.id
        else:
            _require(body["queries"] == [], "unexpected sync query")
        channel.sync[message.side] = message

    def _ready(self, channel, message, reply):
        body = _shape(message.body, ("syncId",))
        _require(len(channel.sync) == 2 and message.side not in channel.ready, "ready requires both sync pages")
        _require(reply is channel.sync[reply.side] and body["syncId"] == reply.body["syncId"], "ready did not bind to the peer's current sync")
        if reply.id == channel.recovery_page:
            _require(channel.recovered, "ready preceded status reconciliation")
        channel.ready.add(message.side)

    def _ack(self, channel, message):
        through = _decimal(message.body["through"])
        lost = self.work.receipt_lost
        if lost is not None and channel.channel == lost.channel and message.side == "h":
            _require(through < lost.seq, "ack claims delivery of the dropped receipt")

    def _operation_allowed(self, channel, operation):
        _require(
            operation in channel.hello["a"]["offer"] and operation in channel.hello["h"]["want"],
            f"operation not negotiated: {operation}",
        )
        _require(operation in self.grants, f"operation outside fixture grant: {operation}")

    def _request(self, channel, message):
        _require(message.side == "h" and channel.ready == {"a", "h"}, "Host request before duplex ready or wrong direction")
        self._operation_allowed(channel, message.type)
        body = message.body
        work = self.work
        if message.type == "input.prepare":
            _require(len(self.channels) == 1 and work.prepared is None, "only one original prepared input is allowed")
            _shape(body, ("requestId", "inputRef", "inputVersion", "intent", "content", "attachments"))
            _require(body["intent"] == "work" and body["attachments"] == [], "expected explicit inline work input")
            content = _shape(body["content"], ("text",))
            _require(isinstance(content["text"], str) and content["text"].strip(), "expected nonempty inline text")
            work.prepared = _input_identity(body)
            work.prepared_text = content["text"]
        elif message.type == "chat.send":
            self._operation_allowed(channel, "work.submit")
            _require(len(self.channels) == 1 and work.submission_id is None, "second dispatch or submission after reconnect")
            _shape(body, ("requestId", "inputRef", "inputVersion"))
            _require(work.preparation_confirmed and _input_identity(body) == work.prepared, "submission changed the prepared input")
            work.submission_id = message.id
        elif message.type == "work.result.get":
            _require(channel.recovered and work.recovered_order is not None, "result lookup without recovered order")
            _require(_target(body) == (work.prepared[0], work.recovered_order), "result lookup changed the work identity")
        else:
            _shape(body, ("target", "kind", "ref"))
            _require(
                work.result_ref is not None and _report_target(body) == (work.prepared[0], work.recovered_order, work.result_ref),
                "content read changed the authorized result reference",
            )

    def _response(self, channel, message, reply):
        _require(message.type in _RESPONSE_TYPES and message.side == "a", "unexpected response or direction in the successful trace")
        work = self.work
        body = message.body
        _require(channel.ready == {"a", "h"} or message.type == "work.receipt", "application response before ready")
        if message.type == "input.prepared":
            _shape(body, ("requestId", "inputRef", "inputVersion"))
            _require(_input_identity(body) == work.prepared, "prepared receipt changed the original input")
            work.preparation_confirmed = True
        elif message.type == "work.receipt":
            self._work_receipt(channel, message, reply)
        elif message.type == "work.result":
            self._formal_result(body, reply)
        else:
            self._report_content(body, reply)

    def _work_receipt(self, channel, message, reply):
        body = _shape(message.body, ("requestId", "orderId", "revision", "stage", "cancelRequested"))
        work = self.work
        _require(
            work.prepared is not None and body["requestId"] == work.prepared[0]
            and body["cancelRequested"] is False,
            "receipt changed the request or reported a cancellation",
        )
        order = _opaque(body["orderId"])
        revision = _decimal(body["revision"])
        if reply.type == "chat.send":
            _require(
                len(self.channels) == 1 and channel.ready == {"a", "h"} and reply.id == work.submission_id
                and body["stage"] == "accepted" and work.receipt_lost is None,
                "expected one first accepted receipt for the original submission",
            )
            work.original_order = order
            work.receipt_lost = message
        else:
            self._operation_allowed(channel, "work.status")
            _require(
                len(channel.sync) == 2 and reply.id == channel.recovery_page and work.receipt_lost is not None
                and "a" not in channel.ready and not channel.recovered,
                "recovery receipt did not answer the current sync query before ready",
            )
            _require(order == work.original_order and revision > work.revision and body["stage"] == "completed", "recovery did not advance the original order to completion")
            channel.recovered = True
            work.recovered_order = order
        work.revision = revision

    def _formal_result(self, body, reply):
        work = self.work
        _shape(body, ("requestId", "orderId", "revision", "outcome", "basis", "resultRef", "evidenceRefs"))
        _require(
            (body["requestId"], body["orderId"]) == _target(reply.body) and _decimal(body["revision"]) == work.revision,
            "formal result changed the work identity or revision",
        )
        _require(body["outcome"] == "success" and body["basis"] == "withoutWeb" and body["evidenceRefs"] == [], "expected the successful local worker result")
        _require(work.result_ref is None, "unexpected second formal result response")
        work.result_ref = _opaque(body["resultRef"])

    def _report_content(self, body, reply):
        work = self.work
        _shape(body, ("target", "kind", "ref", "content"))
        _require(_report_target(body) == _report_target(reply.body), "content response changed the reported result identity")
        expected = f"Word count: {len(work.prepared_text.split())}."
        text = _shape(body["content"], ("text",))["text"]
        _require(work.report_text is None and text == expected, "content is not the one expected local report")
        work.report_text = text


def _input_identity(body):
    return (_opaque(body["requestId"]), _opaque(body["inputRef"]), _decimal(body["inputVersion"]))


def _target(body):
    _shape(body, ("requestId", "orderId"))
    return (_opaque(body["requestId"]), _opaque(body["orderId"]))


def _report_target(body):
    _require(body["kind"] == "report", "expected report content kind")
    return (*_target(body["target"]), _opaque(body["ref"]))


if __name__ == "__main__":
    raise SystemExit(main())
