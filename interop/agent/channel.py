"""Duplex PAP session shared by the pipe and ordered queue bindings."""
import json
import time
from collections import deque
from domain import dispatch, permitted, run_jobs, select
from shape import ASSIGN, EXEMPT, OPERATIONS, RESPONSES, body, envelope
from store import Refusal, auth_current, encode, linked_key, require, token

BOOTSTRAP = 4096
MAX_SYNC_BYTES = 16384
MAX_SYNC_PAGES = 8
HELLO_MS = 500
RECONCILE_MS = 500
STALL_MS = 500


def now_ms():
    return time.monotonic_ns() // 1_000_000


class Session:
    def __init__(self, cfg, local_store, authority, send, clock=now_ms):
        self.cfg, self.local, self.auth, self.send, self.clock = cfg, local_store, authority, send, clock
        self.phase = "hello"
        self.closed = False
        self.deadline = clock() + HELLO_MS
        self.channel, self.epoch = None, None
        self.in_seq = self.out_seq = self.watermark = self.credit = self.used = self.sync_size = 0
        self.ids = set()
        self.sent_data = {}
        self.out_control, self.out_data, self.ingress = deque(), deque(), deque()
        self.pending = {}
        self.sync_in, self.reconcile_ids = [], set()
        self.sync_sent = self.local_ready = self.peer_ready = False
        self.stall = None
        self.synced = set()
        self.max_bytes = cfg.get("maxBytes", BOOTSTRAP)
        self.window = cfg.get("windowBytes", 8192)
        self.peer_cap, self.peer_window = BOOTSTRAP, 0
        self.offers = cfg.get("offer", list(OPERATIONS))
        self.wants = cfg.get("want", [])
        self.peer_offer, self.peer_want = [], []
        self.prefix = cfg.get("messagePrefix", "a")
        self.epoch_key = json.dumps([linked_key(cfg), cfg["binding"]])
        self.paused = cfg.get("pauseIngress", False)
        with self.auth.transaction() as auth:
            require(auth_current(cfg, auth), "denied")
        one = cfg["local"]["endpoint"].encode()
        two = cfg["peer"]["endpoint"].encode()
        require(one != two and cfg["local"]["role"] == "agent", "denied")
        require(cfg["direction"] == ("dial" if one < two else "accept"), "denied")
        require(1 <= self.max_bytes <= BOOTSTRAP and self.window >= self.max_bytes, "invalid")
        if one > two:
            with self.local.transaction() as local:
                previous = local["epochs"].get(self.epoch_key)
                generation = 1 + (int(previous["epoch"]) if previous else 0)
                self.channel = f"c{generation}" if cfg.get("allocator") == "fixture" else token("c-")
                self.epoch = str(generation)
                local["epochs"][self.epoch_key] = dict(channel=self.channel, epoch=self.epoch)
            self.hello()

    @property
    def ready(self):
        return self.local_ready and self.peer_ready and not self.reconcile_ids and not self.closed

    def active(self, local, auth):
        require(auth_current(self.cfg, auth), "denied")
        require(local["epochs"].get(self.epoch_key) == dict(channel=self.channel, epoch=self.epoch), "gap")

    def hello(self):
        hello = dict(role="agent", offer=self.offers, want=self.wants, maxBytes=self.max_bytes, windowBytes=self.window)
        self.enqueue("hello", hello)

    def record(self, item, sequence=None):
        kind, payload, reply, _, _ = item
        sequence = sequence or self.out_seq + 1
        result = dict(v=1, channel=self.channel, epoch=self.epoch, seq=str(sequence),
                      id=f"{self.prefix}{sequence}", type=kind)
        if reply is not None:
            result["replyTo"] = reply
        result["body"] = payload
        return result

    def wire(self, item):
        return encode(self.record(item))

    def enqueue(self, kind, payload, reply=None, descriptor=None, key=None):
        item = (kind, payload, reply, descriptor, key)
        target = self.out_control if kind in EXEMPT and kind != "ready" else self.out_data
        if target is self.out_control:
            require(len(target) < 16 and sum(len(self.wire(x)) for x in target) + len(self.wire(item)) <= 65536, "busy")
        else:
            require(len(target) < 64, "busy")
        target.append(item)

    def refusal(self, ref, code, ordered=False):
        if ordered:
            require(len(self.out_data) < 64, "busy")
            self.out_data.append(("error", {"code": code}, ref, None, None))
        else:
            self.enqueue("error", {"code": code}, ref)

    def fits(self, kind, payload, reply):
        return len(self.wire((kind, payload, reply, None, None))) <= self.peer_cap

    def flush(self):
        while self.out_control or self.out_data:
            queue = self.out_control or self.out_data
            item = queue[0]
            kind, payload, reply, descriptor, key = item
            raw = self.wire(item)
            cap = BOOTSTRAP if kind == "hello" else self.peer_cap
            if len(raw) > cap:
                queue.popleft()
                require(reply is not None and kind not in ("error", "ready"), "unsupported")
                queue.appendleft(("error", {"code": "unsupported"}, reply, None, None))
                continue
            if kind not in EXEMPT and len(raw) > self.available():
                self.stall = self.stall if self.stall is not None else self.clock()
                return
            if kind != "hello":
                with self.local.transaction() as local, self.auth.transaction() as auth:
                    self.active(local, auth)
                    if descriptor:
                        permitted_kind = descriptor["type"]
                        require(permitted(self.cfg, auth, permitted_kind, outgoing=reply is None or kind == "sync"), "denied")
                    if key is not None:
                        row = next(row for row in local["outbox"] if row["id"] == key)
                        row["state"] = "sent"
                        if kind == "work.delegate":
                            data = row["body"]
                            op = auth["operations"][data["operation"]]
                            member = op["members"][data["assignment"]]
                            require(member["delegate"] == data and member["pair"] == self.cfg["pair"]
                                    and op["coordinator"] == self.cfg["local"]["principal"]
                                    and member["executor"] == self.cfg["peer"]["principal"], "denied")
                            if (op["cancelled"] or member.get("stopped")
                                    or member.get("round") or op["current"] != data["assignment"]):
                                row["state"] = "fenced"
                                queue.popleft()
                                continue
                            member["submissionSent"] = True
                # Outgoing mutation is durable before trace-visible bytes.
            msg = self.record(item)
            with self.local.transaction() as local, self.auth.transaction() as auth:
                self.active(local, auth)
                if kind == "work.delegate" and reply is None:
                    operation = auth["operations"][payload["operation"]]
                    member = operation["members"][payload["assignment"]]
                    if operation["cancelled"] or member.get("round") or member.get("stopped"):
                        queue.popleft()
                        continue
                self.send(raw)
            self.out_seq += 1
            if kind not in EXEMPT:
                self.sent_data[self.out_seq] = len(raw)
                self.stall = self.stall if self.stall is not None else self.clock()
            if descriptor and (reply is None or kind == "sync"):
                self.pending[msg["id"]] = (descriptor, key)
                if kind == "sync":
                    self.reconcile_ids.add(msg["id"])
            if kind == "sync" and payload["last"]:
                self.sync_sent = True
                self.sync_out = (msg["id"], payload["syncId"])
            if kind == "ready":
                self.local_ready = True
            queue.popleft()

    def available(self):
        return max(0, self.credit - sum(self.sent_data.values()))

    def ack(self):
        self.enqueue("ack", dict(through=str(self.in_seq), creditBytes=self.window - self.used))

    def start_sync(self):
        self.phase = "sync"
        self.deadline = self.clock() + RECONCILE_MS
        sync_id = token("s-")
        entries = []
        with self.local.transaction() as local, self.auth.transaction() as auth:
            for row in local["outbox"]:
                if row["pair"] != self.cfg["pair"] or row["state"] != "sent":
                    continue
                kind, obj = recover(row)
                if kind and self.outgoing(kind, auth):
                    if row["id"] not in self.synced:
                        entries.append((kind, obj, row["id"]))
                        self.synced.add(row["id"])
        pages = entries or [(None, None, None)]
        require(len(pages) <= MAX_SYNC_PAGES, "busy")
        total = 0
        for i, (kind, obj, key) in enumerate(pages, 1):
            page = dict(syncId=sync_id, page=str(i), last=i == len(pages), revocations=[], stops=[], queries=[], cursors=[])
            entry = None
            if kind:
                entry = {"type": kind, "body": obj}
                page["stops" if kind == "work.cancel" else "queries"].append(entry)
            total += len(self.wire(("sync", page, None, None, None)))
            require(total <= MAX_SYNC_BYTES, "busy")
            self.enqueue("sync", page, descriptor=entry, key=key)

    def outgoing(self, kind, auth):
        return kind in self.wants and kind in self.peer_offer and bool(permitted(self.cfg, auth, kind, outgoing=True))

    def incoming(self, kind, auth):
        require(kind in self.offers and kind in self.peer_want and kind in OPERATIONS, "unsupported")
        require(bool(permitted(self.cfg, auth, kind)), "denied")

    def accept_hello(self, msg):
        require(self.phase == "hello" and msg["type"] == "hello" and "replyTo" not in msg)
        require(msg["body"]["role"] == self.cfg["peer"]["role"], "denied")
        if self.channel is None:
            self.channel, self.epoch = msg["channel"], msg["epoch"]
            with self.local.transaction() as local:
                old = local["epochs"].get(self.epoch_key)
                require(old is None or int(self.epoch) > int(old["epoch"]), "gap")
                local["epochs"][self.epoch_key] = dict(channel=self.channel, epoch=self.epoch)
            self.hello()
        values = msg["body"]
        self.peer_offer, self.peer_want = values["offer"], values["want"]
        self.peer_cap, self.peer_window = values["maxBytes"], values["windowBytes"]
        self.credit = self.peer_window
        self.start_sync()

    def revoke(self, obj):
        with self.auth.transaction() as auth:
            grant = auth["grants"].get(obj["grantRef"])
            require(grant is not None and grant["version"] == obj["grantVersion"]
                    and grant.get("authority") == self.cfg["peer"]["principal"]
                    and grant["pair"] == self.cfg["pair"], "denied")
            version = [obj["grantRef"], obj["grantVersion"]]
            if version not in auth["revoked"]:
                auth["revoked"].append(version)

    def accept_sync(self, msg, size):
        require(self.phase == "sync" and "replyTo" not in msg)
        obj = msg["body"]
        require(not self.sync_in or not self.sync_in[-1][0]["body"]["last"])
        require(int(obj["page"]) == len(self.sync_in) + 1 <= MAX_SYNC_PAGES, "gap")
        if self.sync_in:
            require(obj["syncId"] == self.sync_in[0][0]["body"]["syncId"], "gap")
        self.sync_size += size
        require(self.sync_size <= MAX_SYNC_BYTES, "busy")
        for revocation in obj["revocations"]:
            self.revoke(revocation)
        entry = None
        for section in ("stops", "queries", "cursors"):
            if obj[section]:
                entry = obj[section][0]
                allowed = {
                    "stops": {"work.cancel"},
                    "queries": {"work.status", "work.assign.status", "input.status", "chat.status",
                                "work.result.get", "work.read", "work.evidence.get"},
                    "cursors": set(),
                }
                entry["section"] = section
                if entry["type"] not in allowed[section]:
                    entry["result"] = ("error", {"code": "unsupported"})
                elif section == "stops":
                    entry["result"] = self.call(entry["type"], entry["body"], msg["id"])
        self.sync_in.append((msg, entry))
        if obj["last"]:
            for page_msg, entry in self.sync_in:
                if entry:
                    page_ref = page_msg["id"]
                    kind, answer = entry.get("result") or self.call(entry["type"], entry["body"], page_ref)
                    if kind == "error":
                        self.refusal(page_ref, answer["code"], ordered=True)
                    else:
                        self.out_data.append((kind, answer, page_ref, entry, None))
            self.enqueue("ready", {"syncId": obj["syncId"]}, msg["id"])

    def call(self, kind, obj, ref):
        try:
            body(kind, obj)
            with self.local.transaction() as local, self.auth.transaction() as auth:
                self.active(local, auth)
                self.incoming(kind, auth)
                if kind == "chat.send":
                    slot = local["slots"].get(linked_key(self.cfg), {}).get(obj.get("requestId"), {})
                    if slot.get("kind") == "work" or slot.get("tombstone"):
                        self.incoming("work.submit", auth)
                return dispatch(local, auth, self.cfg, kind, obj, lambda typ, payload: self.fits(typ, payload, ref))
        except Refusal as exc:
            return "error", {"code": exc.code}

    def operation(self, msg):
        kind, obj, identifier = msg["type"], msg["body"], msg["id"]
        if not self.ready and not (self.local_ready and self.peer_ready) and kind not in (
            "work.cancel", "work.status", "work.assign.status", "input.status"):
            self.refusal(identifier, "invalid")
            return
        answer_kind, answer = self.call(kind, obj, identifier)
        if answer_kind == "error":
            self.refusal(identifier, answer["code"])
        else:
            self.enqueue(answer_kind, answer, identifier, {"type": kind, "body": obj})

    def response(self, msg):
        ref = msg["replyTo"]
        require(ref in self.pending)
        descriptor, key = self.pending[ref]
        kind, obj = msg["type"], msg["body"]
        require(kind == "error" or kind in RESPONSES.get(descriptor["type"], ()))
        body(kind, obj)
        verify_response(descriptor, kind, obj)
        with self.local.transaction() as local, self.auth.transaction() as auth:
            self.active(local, auth)
            require(self.outgoing(descriptor["type"], auth), "denied")
            row = next(x for x in local["outbox"] if x["id"] == key)
            if kind == "work.report":
                operation = auth["operations"].get(obj["operation"])
                member = operation and operation["members"].get(obj["assignment"])
                require(operation and operation["coordinator"] == self.cfg["local"]["principal"]
                        and member and member["executor"] == self.cfg["peer"]["principal"]
                        and member["pair"] == self.cfg["pair"] and member.get("round") == obj["round"]
                        and member.get("report") == obj, "conflict")
                member["verifiedReport"] = True
            if kind == "work.receipt":
                prior = [record["body"] for record in local["received"]
                         if record["pair"] == self.cfg["pair"] and record["type"] == kind
                         and record["body"]["requestId"] == obj["requestId"]]
                for old in prior:
                    require(old["orderId"] == obj["orderId"], "conflict")
                    if old["revision"] == obj["revision"]:
                        require(old == obj, "conflict")
            if kind == "cancel.receipt" and obj["state"] != "pending":
                for operation in auth["operations"].values():
                    if operation["coordinator"] == self.cfg["local"]["principal"] and operation["cancelled"]:
                        for member in operation["members"].values():
                            if (member["pair"] == self.cfg["pair"] and member["delegate"]["requestId"] == obj["requestId"]
                                    and obj["cancelId"] == member.get("rootCancelId")):
                                member["settled"] = True
            row["state"] = "unresolved" if kind == "error" else "confirmed"
            local["received"].append(dict(pair=self.cfg["pair"], type=kind, body=obj, original=row["id"]))
        del self.pending[ref]
        self.reconcile_ids.discard(ref)

    def receive(self, raw):
        require(not self.closed)
        require(0 < len(raw) <= (BOOTSTRAP if self.phase == "hello" else self.max_bytes))
        msg = envelope(raw)
        require(msg["seq"] == str(self.in_seq + 1) and msg["id"] not in self.ids, "gap")
        if self.channel is not None:
            require((msg["channel"], msg["epoch"]) == (self.channel, self.epoch), "gap")
            with self.local.transaction() as local, self.auth.transaction() as auth:
                self.active(local, auth)
        self.in_seq += 1
        self.ids.add(msg["id"])
        kind = msg["type"]
        if self.phase == "hello":
            body(kind, msg["body"])
            self.accept_hello(msg)
        elif kind in ("hello", "ack", "sync", "ready", "revoke"):
            body(kind, msg["body"])
            obj = msg["body"]
            if kind == "ack":
                require("replyTo" not in msg)
                watermark = int(obj["through"])
                require(watermark <= self.out_seq and obj["creditBytes"] <= self.peer_window)
                if watermark >= self.watermark:
                    old_watermark, old_available = self.watermark, self.available()
                    self.watermark, self.credit = watermark, obj["creditBytes"]
                    self.sent_data = {seq: size for seq, size in self.sent_data.items() if seq > watermark}
                    if watermark > old_watermark or self.available() > old_available:
                        self.stall = self.clock() if self.sent_data or self.out_data else None
            elif kind == "sync":
                self.accept_sync(msg, len(raw))
            elif kind == "ready":
                require(self.phase == "sync" and self.sync_sent and not self.peer_ready)
                require((msg.get("replyTo"), obj["syncId"]) == self.sync_out and not self.reconcile_ids)
                self.peer_ready = True
            elif kind == "revoke":
                require("replyTo" not in msg)
                self.revoke(obj)
                self.ack()
            else:
                raise Refusal("invalid")
        elif kind in EXEMPT:
            if "replyTo" in msg:
                self.response(msg)
            elif kind == "error":
                body(kind, msg["body"])
                raise Refusal(msg["body"]["code"])
            else:
                self.operation(msg)
        else:
            self.used += len(raw)
            require(self.used <= self.window, "busy")
            self.ingress.append((msg, len(raw)))
            if self.paused:
                self.ack()
            else:
                self.drain()
        self.flush()

    def drain(self):
        while self.ingress:
            msg, size = self.ingress.popleft()
            self.used -= size
            self.ack()
            if "replyTo" in msg:
                self.response(msg)
            else:
                self.operation(msg)

    def tick(self):
        current = self.clock()
        if self.ready:
            self.phase = "ready"
        require(self.ready or current < self.deadline, "gap")
        require(self.stall is None or current - self.stall < STALL_MS, "busy")
        commands = []
        with self.local.transaction() as local, self.auth.transaction() as auth:
            if self.channel is not None:
                self.active(local, auth)
            commands = local["commands"]
            local["commands"] = []
            for op in commands:
                if op["action"] == "release":
                    if op["operation"] not in local["released"]:
                        local["released"].append(op["operation"])
                if op["action"] == "ingress":
                    self.paused = op["paused"]
            run_jobs(local, auth, self.cfg if self.ready else None, current)
            if self.ready:
                for row in local["outbox"]:
                    if row["pair"] == self.cfg["pair"] and row["state"] == "queued" and row["id"] not in self.synced:
                        kind, obj = row["type"], row["body"]
                        if self.outgoing(kind, auth):
                            self.enqueue(kind, obj, descriptor={"type": kind, "body": obj}, key=row["id"])
                            self.synced.add(row["id"])
        if not self.paused:
            self.drain()
        self.flush()
        if not self.sent_data and not self.out_data:
            self.stall = None


def verify_response(descriptor, kind, obj):
    if kind == "error":
        return
    original = descriptor["body"]
    if "requestId" in obj:
        require(obj["requestId"] == original.get("requestId"))
    elif "target" in original:
        require(all(obj.get(key) == original[key] for key in ("target", "kind", "ref")))
    if "orderId" in original and "orderId" in obj:
        require(obj["orderId"] == original["orderId"])
    if kind == "cancel.receipt" and descriptor["type"] == "work.cancel":
        require(obj["cancelId"] == original["cancelId"])
    if kind in ("input.prepared", "chat.accepted"):
        require(all(obj[key] == original[key] for key in ("inputRef", "inputVersion")))
    if kind == "assign.receipt":
        require(obj == select(original, ASSIGN))
    if kind == "work.report":
        require(all(obj[key] == original[key] for key in ("operation", "assignment", "round")))
    if kind in ("effect.receipt", "cost.receipt"):
        require(all(obj[key] == original[key] for key in ("operation", "assignment", "executor", "attempt")))


def recover(row):
    kind, payload = row["type"], row["body"]
    if kind in ("chat.send", "work.delegate"):
        return "work.status", {"requestId": payload["requestId"]}
    if kind == "work.assign":
        return "work.assign.status", select(payload, ASSIGN)
    if kind == "input.prepare":
        return "input.status", select(payload, {"requestId", "inputRef", "inputVersion"})
    if kind == "work.cancel":
        return kind, payload
    if kind in ("work.status", "work.assign.status", "work.result.get", "work.read", "work.evidence.get"):
        return kind, payload
    return None, None
