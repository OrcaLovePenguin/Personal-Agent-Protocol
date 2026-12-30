"""TEST DOUBLE of an Agent for the conversation cases. It is not a product or a reference.

It answers "Word count: N." in fixed pieces, can pause, fail or refuse for
capacity as --worker says, and keeps its ledger in --state. --fault breaks one
rule on purpose so that a case can be seen to catch it; --variant changes
something the text allows, which every case must still accept. It takes its
grant from --context and checks nothing a real Agent would have to check beyond
what the cases exercise.
"""

import argparse
import atexit
import base64
import hashlib
import json
import os
from pathlib import Path
import select
import struct
import sys
import time

SUPPORTS = ["attachment", "busy", "fail", "hold", "long-answer", "long-text", "push", "stop", "work",
            "worker"]
TICK = 0.03
PAGE = 2048


# Final content of the wrong shape, for the failed and stopped finals whose content a case leaves open.
BROKEN_CONTENT = {
    "notice-negative": {"pageRequired": {"totalBytes": "-1"}},
    "notice-leading-zero": {"pageRequired": {"totalBytes": "007"}},
    "notice-number": {"pageRequired": {"totalBytes": 5}},
    "notice-no-count": {"pageRequired": {}},
    "notice-extra-member": {"pageRequired": {"totalBytes": "5", "offset": "0"}},
    "text-number": {"text": 5},
}


class Refuse(Exception):
    def __init__(self, code):
        self.code = code


def require(condition, code):
    if not condition:
        raise Refuse(code)


class Agent:
    def __init__(self, state, context, worker, fault, variant):
        self.path, self.context, self.worker = state / "ledger.json", context, worker
        self.fault, self.variant = fault, variant
        saved = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.ledger = dict({"epoch": 0, "slots": {}, "transfers": {}}, **saved)
        self.ledger["epoch"] += 1
        self.channel, self.sent, self.buffer = f"c-{self.ledger['epoch']}", 0, b""
        self.input, self.output = 0, sys.stdout.buffer
        self.pushing = set()  # Replies admitted on this channel; only these are pushed.
        self.admitted_at = {}
        self.queue = []  # Pushes of a committed reply that are still to go out.
        self.ready = False
        if fault == "memory-only":
            atexit.register(self.write)
        self.save(force=True)

    # The ledger is on disk before anything it records is said.

    def write(self):
        staged = self.path.with_suffix(".new")
        staged.write_text(json.dumps(self.ledger))
        os.replace(staged, self.path)

    def save(self, force=False):
        if force or self.fault != "memory-only":
            self.write()

    def send(self, kind, body, reply=None):
        if self.fault in BROKEN_CONTENT and kind == "chat.final" and body["state"] != "completed":
            body = {key: value for key, value in body.items() if key not in ("text", "pageRequired")}
            body.update(BROKEN_CONTENT[self.fault])
        self.sent += 1
        message = {"v": 1, "channel": self.channel, "epoch": str(self.ledger["epoch"]), "seq": str(self.sent),
                   "id": f"agent-{self.sent}", "type": kind, "body": body}
        if reply:
            message["replyTo"] = reply
        raw = json.dumps(message, separators=(",", ":")).encode()
        self.output.write(struct.pack(">I", len(raw)) + raw)
        self.output.flush()

    def push(self, kind, slot, body):
        if self.variant != "no-push" and slot["request"] in self.pushing and self.ready:
            self.send(kind, body, slot["sendId"] if self.variant == "push-reply-to" else None)

    def hello(self):
        operations = self.context["operations"]
        self.send("hello", {"role": "agent", "offer": operations, "want": [],
                            "maxBytes": self.context["maxBytes"], "windowBytes": self.context["windowBytes"]})

    def run(self):
        self.hello()  # The accepting endpoint speaks first.
        self.send("sync", {"syncId": "agent-round", "page": "1", "last": True, "revocations": [], "stops": [],
                           "queries": [], "cursors": []})
        next_tick = time.monotonic()
        while True:
            if select.select([self.input], [], [], TICK / 3)[0]:
                data = os.read(self.input, 65536)
                if not data:
                    return
                self.buffer += data
            while len(self.buffer) >= 4:
                size = struct.unpack(">I", self.buffer[:4])[0]
                if len(self.buffer) < 4 + size:
                    break
                raw, self.buffer = self.buffer[4:4 + size], self.buffer[4 + size:]
                self.receive(json.loads(raw))
            if time.monotonic() >= next_tick:
                self.work()
                next_tick = time.monotonic() + TICK

    def receive(self, message):
        kind, body = message["type"], message["body"]
        if kind == "ack":
            return
        if kind == "hello":
            return
        self.send("ack", {"through": message["seq"], "creditBytes": self.context["windowBytes"]})
        if kind == "sync":
            for query in body["queries"]:
                self.answer(query["type"], query["body"], message["id"])
            if body["last"]:
                self.send("ready", {"syncId": body["syncId"]}, message["id"])
        elif kind == "ready":
            self.ready = True
        else:
            self.answer(kind, body, message["id"])

    def answer(self, kind, body, identifier):
        try:
            allowed = kind in self.context["operations"] or self.fault == "ignore-permission"
            require(allowed, "denied" if self.variant == "denied" else "unsupported")
            handler = getattr(self, "on_" + kind.replace(".", "_"))
            reply = handler(body, identifier)
            self.save()
        except Refuse as refusal:
            reply = "error", {"code": refusal.code}
        if reply:
            self.send(*reply, identifier)
        if reply and reply[0] == "input.prepared" and self.fault == "closes-before-refusal":
            os.close(self.output.fileno())  # Leaves before the sentence it has to refuse arrives.
            while os.read(self.input, 65536):
                pass
            os._exit(0)
        if reply and reply[0] == "chat.stopped" and self.variant == "piece-after-stopped":
            slot = self.slot(body["requestId"])  # A piece queued before the stop, overtaken by its receipt.
            if not slot.get("flushed"):
                slot["flushed"] = True
                self.next_piece(slot)

    # Preparation and admission

    def slot(self, request):
        return self.ledger["slots"].get(request)

    def on_input_prepare(self, body, identifier):
        request, version = body["requestId"], body["inputVersion"]
        require("replyToRef" not in body or self.fault == "quote-admitted", "unknown")
        slot = self.slot(request) or {"request": request, "intent": body["intent"], "manifests": {},
                                      "admitted": None, "admissions": 0, "generations": 0, "executions": 0}
        if slot["intent"] != body["intent"]:
            require(self.fault == "reuse-allowed", "conflict")
            slot["order"] = {"id": "order-" + request, "stage": "accepted", "revision": 1}
        old = slot["manifests"].get(version)
        if self.fault == "prepare-not-idempotent":
            require(not old, "conflict")
        require(old in (None, body) or self.fault in ("accept-changed", "reuse-allowed"), "conflict")
        if slot["admitted"] and not old:
            require(self.variant == "late-conflict" or self.fault in
                    ("admit-second-revision", "latest-revision-wins", "reuse-allowed"), "conflict")
        slot["manifests"][version] = body
        if self.fault == "accept-changed" and old and old != body and slot["admitted"]:
            slot["answer"] = None
            slot.update(admitted=None)
        self.ledger["slots"][request] = slot
        self.save()
        if self.fault == "answer-before-admission":
            self.send("chat.delta", {"requestId": request, "index": "1", "text": "Word "})
        return "input.prepared", keys(body)

    def on_input_status(self, body, identifier):
        slot = self.slot(body["requestId"])
        require(slot and body["inputVersion"] in slot["manifests"], "unknown")
        if self.fault == "admit-on-status":
            self.admit(slot, body, identifier)
        return "input.prepared", body

    def on_chat_send(self, body, identifier):
        slot = self.slot(body["requestId"])
        require(slot and body["inputVersion"] in slot["manifests"], "unknown")
        manifest = slot["manifests"][body["inputVersion"]]
        self.check_transfers(manifest)
        if self.fault == "latest-revision-wins" and not slot["admitted"]:
            require(body["inputVersion"] == max(slot["manifests"]), "conflict")
        if slot["admitted"] and slot["admitted"] != body:
            if self.fault == "admit-second-revision":
                slot["admitted"] = None
            else:
                require(False, "conflict")
        if manifest["intent"] == "work":
            require("work.submit" in self.context["operations"], "denied")
            return self.order(slot, body)
        if self.worker_mode() == "busy":
            if self.fault == "busy-but-admits":
                self.admit(slot, body, identifier)
            require(False, "busy")
        if not slot["admitted"]:
            self.admit(slot, body, identifier)
        elif self.fault == "duplicate-generates":
            slot["generations"] += 1
        if self.fault == "reply-makes-work":
            slot.setdefault("order", {"id": "order-" + body["requestId"], "stage": "accepted", "revision": 1})
        if self.fault == "hidden-order":
            slot.setdefault("order", {"id": "order-hidden", "stage": "accepted", "revision": 1})
            slot["hidden"] = True
        return "chat.accepted", body

    def admit(self, slot, body, identifier):
        slot.update(admitted=body, sendId=identifier, answer=None, said=0, started=False)
        slot["admissions"] += 1
        self.pushing.add(slot["request"])
        self.admitted_at[slot["request"]] = time.monotonic()

    def order(self, slot, body):
        order = slot.setdefault("order", {"id": "order-" + body["requestId"], "stage": "accepted", "revision": 1})
        slot["admitted"] = body
        return "work.receipt", receipt(body["requestId"], order)

    def on_work_status(self, body, identifier):
        slot = self.slot(body["requestId"])
        require(slot and "order" in slot, "unknown")
        return "work.receipt", receipt(body["requestId"], slot["order"])

    # Generation

    def worker_mode(self):
        return json.loads(self.worker.read_text())["mode"]

    def whole_answer(self, slot):
        if self.worker_mode() == "long":
            return "a" * 10240
        manifest = slot["manifests"][slot["admitted"]["inputVersion"]]
        texts = []
        if "text" in manifest["content"]:
            texts.append(manifest["content"]["text"])
        elif self.fault != "ignore-transfer-content":
            texts.append(self.content(manifest["content"]["transferId"]))
        if self.fault != "ignore-attachments":
            texts += [self.content(one["transferId"]) for one in manifest["attachments"]]
        return f"Word count: {sum(len(one.split()) for one in texts)}."

    def pieces(self, answer):
        if answer.startswith("a" * PAGE):
            return [answer[start:start + PAGE] for start in range(0, len(answer), PAGE)]
        if self.variant == "coalesced":
            return [answer]
        head, _, number = answer.rpartition(" ")
        return [word + " " for word in head.split()] + [number]

    def work(self):
        mode = self.worker_mode()
        while self.queue and self.queue[0][0] <= time.monotonic():
            self.push(*self.queue.pop(0)[1:])
        for slot in self.ledger["slots"].values():
            order = slot.get("order")
            if order and order["stage"] not in ("completed", "cancelled") and mode not in ("hold", "busy"):
                slot["executions"] += 1
                order.update(stage="completed", revision=order["revision"] + 2)
                self.save()
            if slot["admitted"] and slot["intent"] == "reply" and not slot.get("answer"):
                self.generate(slot, mode)
            elif self.fault == "generator-survives-stop" and "stop" in slot and mode != "hold" and not slot.get("leaked"):
                slot["leaked"] = True
                self.next_piece(slot)

    def generate(self, slot, mode):
        if self.variant == "slow-start" and time.monotonic() - self.admitted_at.get(slot["request"], 0) < 0.3:
            return
        if not slot.get("started"):  # Counted when generation starts, not when it is queued.
            slot["started"] = True
            slot["generations"] += 1
            self.save()
        request, pieces = slot["request"], self.pieces(self.whole_answer(slot))
        silent = self.variant in ("no-delta", "no-push") or mode == "long" and self.variant == "coalesced"
        if mode == "fail":
            state = "completed" if self.fault == "fail-as-completed" else "failed"
            return self.finish(slot, state, "Word ", slot.get("said", 0))
        if self.variant == "queued-pieces" and mode == "normal":
            return self.commit_then_push(slot, pieces)
        said = slot.get("said", 0)
        if said < len(pieces) and not (mode == "hold" and said) and not silent:
            said += 1
            slot["said"] = said
            self.save()
            index = said + (self.fault == "delta-gap")
            self.push("chat.delta", slot, {"requestId": request, "index": str(index), "text": pieces[said - 1]})
        elif mode != "hold":
            self.finish(slot, "completed", "".join(pieces), said)
            if self.fault == "delta-after-final":
                self.push("chat.delta", slot, {"requestId": request, "index": str(said + 1), "text": "more"})

    def commit_then_push(self, slot, pieces):
        """The final is on record at once, while its pieces are still on their way out."""
        slot["answer"] = {"state": "completed", "text": "".join(pieces), "lastIndex": str(len(pieces))}
        self.save()
        due = time.monotonic() + 0.1
        self.queue += [(due, "chat.delta", slot, {"requestId": slot["request"], "index": str(number), "text": piece})
                       for number, piece in enumerate(pieces, 1)]
        self.queue.append((due, "chat.final", slot, self.final(slot)))

    def next_piece(self, slot):
        number = slot.get("said", 0) + 1
        slot["said"] = number
        self.push("chat.delta", slot, {"requestId": slot["request"], "index": str(number),
                                       "text": ["Word ", "count: ", "3."][number - 1]})

    def finish(self, slot, state, text, last):
        slot["answer"] = {"state": state, "text": text, "lastIndex": str(last)}
        self.save()
        self.push("chat.final", slot, self.final(slot))

    def final(self, slot):
        answer, request = slot["answer"], slot["request"]
        body = {"requestId": request, "lastIndex": answer["lastIndex"], "state": answer["state"]}
        text = answer["text"]
        if len(text) <= PAGE:
            body["text"] = text
        elif self.fault == "truncate-large":
            body["text"] = text[:PAGE]
        else:
            body["pageRequired"] = {"totalBytes": str(len(text.encode()))}
        return body

    # Lookup and stop

    def on_chat_status(self, body, identifier):
        slot = self.slot(body["requestId"])
        require(slot and slot["admitted"] and slot["intent"] == "reply", "unknown")
        if self.fault == "retry-after-failure" and (slot.get("answer") or {}).get("state") == "failed":
            slot.update(answer=None, said=0, started=False)
        if self.fault == "regenerate-on-lookup" and slot.get("answer"):
            slot["generations"] += 1
        if not slot.get("answer"):
            require("page" not in body, "busy")
            if self.fault == "poll-names-another":
                return "chat.accepted", dict(slot["admitted"], requestId="req-other")
            if self.fault == "final-while-answering":
                return "chat.final", {"requestId": slot["request"], "lastIndex": str(slot.get("said", 0)),
                                      "state": "completed", "text": "Word "}
            return "chat.accepted", slot["admitted"]
        if "page" not in body:
            return "chat.final", self.final(slot)
        return "chat.final", self.page(slot, body["page"])

    def page(self, slot, page):
        answer, raw = slot["answer"], slot["answer"]["text"].encode()
        offset, request = int(page["offset"]), slot["request"]
        if offset == 0:
            self.pushing.add(("read", request))
        require(("read", request) in self.pushing or self.fault == "resume-any-offset", "gap")
        require(offset <= len(raw), "invalid")
        data = raw[offset:offset + min(page["limitBytes"], PAGE)]
        total = len(raw) + (self.fault == "page-wrong-total")
        return {"requestId": request, "lastIndex": answer["lastIndex"], "state": answer["state"],
                "page": {"offset": page["offset"], "nextOffset": str(offset + len(data)), "totalBytes": str(total),
                         "bytes": base64.b64encode(data).decode()}}

    def on_chat_stop(self, body, identifier):
        slot = self.slot(body["requestId"])
        if not (slot and slot["admitted"]):
            require(self.fault == "stop-unknown-ok", "unknown")
            return "chat.stopped", dict(body, state="alreadyFinal")
        if slot.get("stop", {}).get("stopId") == body["stopId"]:
            state = "alreadyFinal" if self.fault == "stop-replay-changes" else slot["stop"]["state"]
            return "chat.stopped", dict(body, state=state)
        if slot.get("answer"):
            state = "alreadyFinal"
            if self.fault == "stop-rewrites-final":
                slot["answer"]["state"] = "stopped"
        else:
            state = "stopped"
            slot["answer"] = {"state": "stopped", "text": "", "lastIndex": str(slot.get("said", 0))}
            if self.fault == "stop-cancels-work":
                for one in self.ledger["slots"].values():
                    if "order" in one:
                        one["order"].update(stage="cancelled", revision=one["order"]["revision"] + 1)
        slot["stop"] = {"stopId": body["stopId"], "state": state}
        return "chat.stopped", dict(body, state=state)

    # Transfers

    def content(self, identifier):
        return base64.b64decode(self.ledger["transfers"][identifier]["data"]).decode()

    def check_transfers(self, manifest):
        used = [one["transferId"] for one in manifest["attachments"]]
        if "transferId" in manifest["content"]:
            used.append(manifest["content"]["transferId"])
        for identifier in used:
            transfer = self.ledger["transfers"].get(identifier)
            require(transfer, "unknown")
            if transfer["state"] == "receiving":
                require(self.fault == "admit-uncommitted", "gap")
            elif transfer["state"] == "cancelled":
                require(self.fault == "cancel-ignored", "conflict")
            else:
                require(transfer["state"] == "committed", "conflict")

    def receipt(self, body, transfer):
        return "transfer.receipt", {"requestId": body["requestId"], "transferId": body["transferId"],
                                    "nextOffset": str(len(base64.b64decode(transfer["data"]))),
                                    "state": "committed" if transfer["state"] == "committed" else
                                    "cancelled" if transfer["state"] == "cancelled" else "receiving"}

    def on_transfer_open(self, body, identifier):
        require(self.slot(body["requestId"]), "unknown")
        transfer = self.ledger["transfers"].setdefault(
            body["transferId"], {"open": body, "data": "", "state": "receiving"})
        require(transfer["open"] == body, "conflict")
        return self.receipt(body, transfer)

    def transfer(self, body):
        transfer = self.ledger["transfers"].get(body["transferId"])
        require(transfer and transfer["open"]["requestId"] == body["requestId"], "unknown")
        return transfer

    def on_transfer_part(self, body, identifier):
        transfer = self.transfer(body)
        data, offset = base64.b64decode(body["bytes"]), int(body["offset"])
        stored = base64.b64decode(transfer["data"])
        require(offset <= len(stored), "gap")
        if offset < len(stored):
            require(stored[offset:offset + len(data)] == data or self.fault == "accept-changed-bytes", "conflict")
        else:
            transfer["data"] = base64.b64encode(stored + data).decode()
            if self.fault == "forget-staged":
                reply = self.receipt(body, transfer)
                transfer["data"] = ""
                return reply
        return self.receipt(body, transfer)

    def on_transfer_commit(self, body, identifier):
        transfer = self.transfer(body)
        data = base64.b64decode(transfer["data"])
        require(len(data) == int(transfer["open"]["totalBytes"]), "gap")
        if hashlib.sha256(data).hexdigest() != transfer["open"]["sha256"] and self.fault != "no-digest-check":
            transfer["state"] = "unusable"
            self.save()
            require(False, "invalid")
        transfer["state"] = "committed"
        return self.receipt(body, transfer)

    def on_transfer_status(self, body, identifier):
        return self.receipt(body, self.transfer(body))

    def on_transfer_cancel(self, body, identifier):
        transfer = self.transfer(body)
        require(transfer["state"] != "committed", "conflict")
        transfer.update(state="cancelled", data="")
        return self.receipt(body, transfer)


def keys(body):
    return {name: body[name] for name in ("requestId", "inputRef", "inputVersion")}


def receipt(request, order):
    return {"requestId": request, "orderId": order["id"], "revision": str(order["revision"]),
            "stage": order["stage"], "cancelRequested": False}


def records(state):
    ledger = json.loads((state / "ledger.json").read_text())
    return {"requests": [
        {"requestId": request, "admissions": slot["admissions"], "generations": slot["generations"],
         "orders": [slot["order"]["id"]] if "order" in slot and not slot.get("hidden") else [],
         "executions": 0 if slot.get("hidden") else slot["executions"]}
        for request, slot in ledger["slots"].items()]}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fault")
    parser.add_argument("--variant")
    parser.add_argument("verb", choices=("describe", "run", "records"))
    for name in ("--state", "--context", "--trust", "--worker"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.verb == "describe":
        print(json.dumps({"supports": SUPPORTS}))
    elif args.verb == "records":
        print(json.dumps(records(args.state)))
    else:
        context = json.loads(args.context.read_text())
        try:
            Agent(args.state, context, args.worker, args.fault, args.variant).run()
        except BrokenPipeError:
            pass


if __name__ == "__main__":
    main()
