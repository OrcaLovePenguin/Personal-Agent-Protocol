"""TEST DOUBLE of a Host for the conversation cases. It is not a product or a reference.

It carries out the user actions of --actions, keeps a journal in --state and
records what it would have shown. --fault breaks one rule on purpose so that a
case can be seen to catch it; --variant changes something the text allows,
which every case must still accept.
"""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import time

SUPPORTS = ["attachment", "conversation", "long-text", "stop", "work"]
INLINE = 2000  # Longer sentences go as a transfer.
TEXT_MEDIA = "text/plain; charset=utf-8"


class Closed(Exception):
    pass


class Host:
    def __init__(self, state, context, actions, fault, variant):
        self.path, self.context, self.fault, self.variant = state / "journal.json", context, fault, variant
        self.actions = json.loads(actions.read_text())
        self.restarted = self.path.exists()
        self.journal = json.loads(self.path.read_text()) if self.restarted else {"records": {}}
        self.records = self.journal["records"]
        self.input, self.output = sys.stdin.buffer, sys.stdout.buffer
        self.sent, self.channel, self.epoch = 0, None, None
        self.buffers = {}  # requestId -> pieces and pages received on this channel

    def save(self):
        staged = self.path.with_suffix(".new")
        staged.write_text(json.dumps(self.journal))
        os.replace(staged, self.path)

    def send(self, kind, body, reply=None):
        self.save()  # What is about to be sent is on disk first.
        self.sent += 1
        message = {"v": 1, "channel": self.channel, "epoch": self.epoch, "seq": str(self.sent),
                   "id": f"host-{self.sent}", "type": kind, "body": body}
        if reply:
            message["replyTo"] = reply
        raw = json.dumps(message, separators=(",", ":")).encode()
        self.output.write(struct.pack(">I", len(raw)) + raw)
        self.output.flush()
        return message["id"]

    def read(self):
        header = self.input.read(4)
        if len(header) < 4:
            raise Closed
        message = json.loads(self.input.read(struct.unpack(">I", header)[0]))
        self.channel, self.epoch = message["channel"], message["epoch"]
        if message["type"] not in ("hello", "ack"):
            self.send("ack", {"through": message["seq"], "creditBytes": self.context["windowBytes"]})
        return message

    def leave(self):
        """Close the channel without reading what is on its way."""
        self.save()
        os.close(self.output.fileno())
        while self.input.read(65536):
            pass
        os._exit(0)

    def receive(self):
        """Read one message and record what it shows; return it for whoever is waiting."""
        message = self.read()
        kind, body = message["type"], message["body"]
        handler = getattr(self, "on_" + kind.replace(".", "_"), None)
        if handler and body.get("requestId") in self.records:
            handler(body, self.records[body["requestId"]])
            self.save()
        return message

    def until(self, *kinds):
        while True:
            message = self.receive()
            if message["type"] in kinds:
                return message

    def open(self):
        self.until("hello")
        operations = self.context["operations"]
        self.send("hello", {"role": "app", "offer": [], "want": operations,
                            "maxBytes": self.context["maxBytes"], "windowBytes": self.context["windowBytes"]})
        unresolved = [one for one in self.records.values()
                      if self.restarted and one["sent"] and one["state"] is None and "order" not in one]
        if self.variant == "direct-page":  # It holds the terminal notice and will read from the start.
            unresolved = [one for one in unresolved if "total" not in one]
        if self.fault == "no-lookup-after-restart":
            unresolved = []
        queries = [] if self.variant == "lookup-direct" else [
            {"type": "chat.status", "body": {"requestId": one["requestId"]}} for one in unresolved]
        pages = queries or [None]
        for number, query in enumerate(pages, 1):
            last_page = self.send("sync", {"syncId": "host-round", "page": str(number), "last": number == len(pages),
                                           "revocations": [], "stops": [], "queries": [query] if query else [],
                                           "cursors": []})
        peer = self.until("sync")
        self.send("ready", {"syncId": peer["body"]["syncId"]}, peer["id"])
        self.until("ready")
        if self.variant == "lookup-direct":
            for one in unresolved:
                self.send("chat.status", {"requestId": one["requestId"]})
        if self.fault == "resends-after-restart":
            for one in unresolved:
                self.send("chat.send", one["keys"])

    def run(self):
        self.open()
        for action in self.actions:
            getattr(self, "do_" + action["do"])(action)
        while True:
            self.receive()

    # User actions

    def record(self, handle):
        request = "req-" + handle
        return self.records.setdefault(request, {
            "requestId": request, "sent": False, "accepted": False, "state": None, "answers": [],
            "partials": [], "keys": {"requestId": request, "inputRef": "text-" + handle, "inputVersion": "1"}})

    def prepare(self, record, intent, text, attachments=()):
        handle, record["uploads"] = record["requestId"], []
        content, listed = {"text": text}, []
        if len(text.encode()) > INLINE:
            content = {"transferId": "long-" + handle}
            record["uploads"].append([content["transferId"], text, TEXT_MEDIA])
        if self.fault == "drops-second-attachment":
            attachments = attachments[:1]
        for number, one in enumerate(attachments, 1):
            listed.append({"transferId": f"file-{number}-{handle}", "kind": "attachment"})
            record["uploads"].append([listed[-1]["transferId"], one, "text/plain"])
        self.send("input.prepare", dict(record["keys"], intent=intent, content=content, attachments=listed))
        self.until("input.prepared")

    def do_submit(self, action):
        record = self.record(action["request"])
        self.prepare(record, "work", action["text"])
        record["sent"] = True
        self.send("chat.send", record["keys"])
        self.until("work.receipt")

    def do_say(self, action):
        record = self.record(action["request"])
        self.prepare(record, "reply", action["text"], action.get("attachments", []))
        self.upload(record)
        self.submit(record)

    def do_resume(self, action):
        record = self.record(action["request"])
        self.upload(record, resume=True)
        self.submit(record)

    def submit(self, record):
        record["sent"] = True
        self.send("chat.send", record["keys"])
        if self.fault == "closes-after-send":
            self.leave()
        if self.variant == "extra-status":
            self.send("chat.status", {"requestId": record["requestId"]})
        message = self.until("chat.accepted", "chat.final", "error")
        if message["type"] != "error":
            return
        if self.fault == "shows-accepted-on-busy":
            record["accepted"] = True
            self.save()
        if self.fault == "new-request-after-busy":
            self.do_say({"request": "again", "text": "red green blue"})
        if self.variant == "resend-after-busy":
            for _ in range(3):
                time.sleep(0.3)
                self.send("chat.send", record["keys"])
                self.until("error")

    def upload(self, record, resume=False):
        size = 700 if self.variant == "small-chunks" else 2048
        for identifier, text, media in record["uploads"]:
            raw, key = text.encode(), {"requestId": record["requestId"], "transferId": identifier}
            if self.fault == "corrupts-bytes":
                raw = raw[:-1] + b"?"
            offset = 0
            if resume and self.fault != "no-status-before-resume":
                self.send("transfer.status", key)
                offset = int(self.until("transfer.receipt")["body"]["nextOffset"])
                if self.fault == "ignores-resume-offset":
                    offset, size = 0, 1000
            if not resume:
                self.send("transfer.open", dict(
                    key, manifestRef=record["keys"]["inputRef"], inputVersion="1", totalBytes=str(len(raw)),
                    mediaType=media, sha256=hashlib.sha256(raw).hexdigest()))
                self.until("transfer.receipt")
                if self.variant == "early-send":
                    self.send("chat.send", record["keys"])
                    self.until("error")
            for start in range(offset, len(raw), size):
                self.send("transfer.part", dict(key, offset=str(start),
                                                bytes=base64.b64encode(raw[start:start + size]).decode()))
                self.until("transfer.receipt")
            self.send("transfer.commit", key)
            self.until("transfer.receipt")
        record["uploads"] = []

    def do_stop(self, action):
        record = self.record(action["request"])
        self.send("chat.stop", {"requestId": record["requestId"], "stopId": "stop-" + action["request"]})
        if self.fault == "closes-after-stop":
            record["state"] = record["state"] or "stopped"  # Shown before it is acknowledged.
            self.leave()
        self.until("chat.stopped")
        if self.variant == "lookup-after-stop":
            for _ in range(5):
                self.send("chat.status", {"requestId": record["requestId"]})
                if self.until("chat.final", "error")["type"] == "chat.final":
                    break
                time.sleep(0.05)
        if self.fault == "stop-cancels-work":
            self.send("work.cancel", {"requestId": "req-j", "cancelId": "cancel-j"})

    def do_show(self, action):
        """Read a long answer that has a terminal notice but no content yet."""
        record = self.record(action["request"])
        request = record["requestId"]
        while "total" not in record:
            self.receive()
        data = bytearray()
        offset = record.get("offset", 0) if self.fault == "resumes-old-offset" else 0
        while offset < record["total"]:
            limit = self.context["maxBytes"] if self.variant == "large-page" else 1024
            self.send("chat.status", {"requestId": request, "page": {"offset": str(offset), "limitBytes": limit}})
            page = self.until_page(request)
            data += base64.b64decode(page["bytes"])
            offset = record["offset"] = int(page["nextOffset"])
            if self.fault == "shows-truncated":
                break
        self.complete(record, "completed", data.decode())
        self.save()

    def until_page(self, request):
        while True:
            message = self.receive()
            body = message["body"]
            if body.get("requestId") == request and "page" in body:
                if self.variant == "large-page":
                    self.require_longest(message)
                return body["page"]

    def require_longest(self, message):
        """A Host may hold its peer to the longest prefix: one more byte adds at most 5 to the envelope."""
        page = message["body"]["page"]
        size = len(json.dumps(message, separators=(",", ":")))
        if int(page["nextOffset"]) < int(page["totalBytes"]) and size + 5 <= self.context["maxBytes"]:
            raise SystemExit(f"a page shorter than the envelope allows: {size} bytes")

    # What arrives about a reply

    def on_chat_accepted(self, body, record):
        record["accepted"] = True

    def on_chat_delta(self, body, record):
        if record["state"]:
            if self.fault == "appends-late-delta" and record["answers"]:
                record["answers"] = [record["answers"][0] + body["text"]]
            return
        pieces = self.buffers.setdefault(record["requestId"], {})
        index = int(body["index"])
        if self.fault == "appends-duplicates":
            pieces[len(pieces) + 1] = body["text"]
        elif self.fault == "appends-over-gap" or index not in pieces:
            pieces[index] = body["text"]
        contiguous = []
        while len(contiguous) + 1 in pieces:
            contiguous.append(pieces[len(contiguous) + 1])
        if self.fault == "appends-over-gap":
            contiguous = [pieces[one] for one in sorted(pieces)]
        elif index > len(contiguous) and self.fault != "no-lookup-on-gap":
            self.send("chat.status", {"requestId": record["requestId"]})
            if self.fault == "resends-on-gap":
                self.send("chat.send", record["keys"])
        shown = "".join(contiguous)
        if self.fault == "shows-partial-as-complete":
            self.complete(record, "completed", shown)
        elif shown and self.variant != "no-partials" and shown not in record["partials"]:
            record["partials"].append(shown)

    def on_chat_final(self, body, record):
        if "page" in body:
            return
        record["accepted"] = True
        state = body["state"]
        if "pageRequired" in body:
            record["total"] = int(body["pageRequired"]["totalBytes"])
            return
        if self.fault == "waits-for-deltas" and body["lastIndex"] == "0" or self.fault == "drops-answer":
            return
        if self.fault == "shows-partial-as-complete" and record["state"]:
            return
        if state == "completed":
            self.complete(record, state, body["text"])
        else:
            record["state"] = state
            if state == "failed" and self.fault == "failed-shown-completed":
                self.complete(record, "completed", body["text"])
            if state == "failed" and self.fault == "resends-failed":
                self.send("chat.send", record["keys"])

    def on_chat_stopped(self, body, record):
        if body["state"] == "stopped" or self.fault == "marks-stopped":
            record["state"] = "stopped"
            if self.fault == "marks-stopped":
                record["answers"] = []

    def on_work_receipt(self, body, record):
        record["order"] = body["orderId"]

    def on_error(self, body, record):
        pass

    def complete(self, record, state, text):
        record["state"] = state
        record["answers"] = [text]


def records(state):
    journal = json.loads((state / "journal.json").read_text())["records"]
    return {"requests": [
        {"requestId": one["requestId"], "accepted": one["accepted"], "answers": one["answers"],
         "partials": one["partials"], "state": one["state"],
         "orders": [one["order"]] if "order" in one else [], "cancel": None}
        for one in journal.values()]}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fault")
    parser.add_argument("--variant")
    parser.add_argument("verb", choices=("describe", "run", "records"))
    for name in ("--state", "--context", "--trust", "--actions"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.verb == "describe":
        print(json.dumps({"supports": SUPPORTS}))
    elif args.verb == "records":
        print(json.dumps(records(args.state)))
    else:
        context = json.loads(args.context.read_text())
        try:
            Host(args.state, context, args.actions, args.fault, args.variant).run()
        except (Closed, BrokenPipeError):
            pass


if __name__ == "__main__":
    main()
