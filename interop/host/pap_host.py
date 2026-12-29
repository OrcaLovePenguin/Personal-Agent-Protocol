"""Synthetic PAP Host CLI. The authenticated Agent supplies all work outcomes."""

import argparse
import base64
import binascii
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys

from pap_wire import (
    BOOT, WINDOW, SYNC_PAGES, OPERATIONS, ERROR_CODES, Clock, DeadlineExpired,
    Failure, InProcess, Pipe, Refusal, Session, decode, decimal, encode, id_list,
    identifier, object_shape, require, revoke_shape, safe_integer, target_shape,
)

VERSION = "0.2.0"
FIXTURE = {
    "host": {"principal": "desk-host", "endpoint": "01-host", "device": "desk-device", "role": "app"},
    "agent": {"principal": "count-agent", "endpoint": "02-agent", "device": "count-device", "role": "agent"},
    "pair": "pair-count",
    "grantRef": "grant-count",
    "grantVersion": "1",
    "scope": "count-text",
    "operations": ["input.prepare", "chat.send", "work.submit", "work.status", "work.result.get", "work.read"],
    "expiresMs": 10000,
    "binding": "pipes",
    "maxBytes": BOOT,
    "windowBytes": WINDOW,
}
STAGES = {"accepted", "running", "waiting", "unknown", "completed", "failed", "cancelled"}
TERMINAL = {"completed", "failed", "cancelled"}
RESULTS = {"success", "failure", "unknown", "cancelled"}
CANCEL_STATES = {"pending", "stopped", "alreadyTerminal"}
RESPONSE_MS = 800
MAX_CONTENT = 65536
LIMIT_BYTES = 1024


def load_json(path):
    try:
        return decode(Path(path).read_bytes())
    except OSError:
        raise Failure("cannot read local JSON input") from None


def validate_fixture(fixture):
    required = (
        "host", "agent", "pair", "grantRef", "grantVersion", "scope", "operations",
        "expiresMs", "binding", "maxBytes", "windowBytes",
    )
    require(
        object_shape(fixture, required, ("verifiedRemote", "priorGrantVersions", "notBeforeMs"))
        and all(identifier(fixture[key]) for key in ("pair", "grantRef", "scope", "binding"))
        and decimal(fixture["grantVersion"])
        and safe_integer(fixture.get("notBeforeMs", 0))
        and safe_integer(fixture["expiresMs"], fixture.get("notBeforeMs", 0) + 1)
        and id_list(fixture["operations"])
        and len(set(fixture["operations"])) == len(fixture["operations"])
        and safe_integer(fixture["maxBytes"], 1, BOOT)
        and safe_integer(fixture["windowBytes"], fixture["maxBytes"], WINDOW)
        and type(fixture.get("priorGrantVersions", [])) is list
        and all(decimal(version) for version in fixture.get("priorGrantVersions", [])),
        "invalid trusted fixture",
    )
    for side, role in (("host", "app"), ("agent", "agent")):
        party = fixture[side]
        require(
            object_shape(party, ("principal", "endpoint", "device", "role"))
            and all(identifier(party[key]) for key in party) and party["role"] == role,
            "invalid verified fixture identity",
        )
    require(
        fixture.get("verifiedRemote", fixture["agent"]) == fixture["agent"],
        "unpaired remote endpoint",
    )
    require(
        fixture["host"]["endpoint"].encode("utf-8") < fixture["agent"]["endpoint"].encode("utf-8"),
        "unsupported topology: this Host uses the elected dialer path",
    )
    return fixture


def authority_reader(path):
    last_time = -1
    seen_revocations = set()

    def read():
        nonlocal last_time
        if path is None:
            return None
        value = load_json(path)
        require(
            object_shape(value, ("nowMs", "revoked"))
            and safe_integer(value["nowMs"]) and value["nowMs"] >= last_time
            and type(value["revoked"]) is list
            and all(revoke_shape(item) for item in value["revoked"]),
            "invalid trusted clock or revocation state",
        )
        revocations = {(item["grantRef"], item["grantVersion"]) for item in value["revoked"]}
        require(seen_revocations <= revocations, "trusted authority lost revocation history")
        last_time = value["nowMs"]
        seen_revocations.update(revocations)
        return value

    return read


class Journal:
    def __init__(self, path, fixture):
        self.fixture = fixture
        self.path = str(path)
        self.lock = None
        self.db = None

    def __enter__(self):
        try:
            self.lock = open(self.path + ".lock", "a", encoding="utf-8")
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(self.path)
            self.db.execute("PRAGMA synchronous=FULL")
            with self.db:
                self.db.executescript("""
                    CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, state TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS pairing (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS epochs (binding TEXT PRIMARY KEY, epoch TEXT, channel TEXT);
                    CREATE TABLE IF NOT EXISTS revoked (grant TEXT, version TEXT, PRIMARY KEY(grant, version));
                """)
                binding = json.dumps(
                    {key: self.fixture[key] for key in ("pair", "host", "agent")}, sort_keys=True
                )
                self.db.execute("INSERT OR IGNORE INTO pairing VALUES ('origin', ?)", (binding,))
                require(
                    self.db.execute("SELECT value FROM pairing WHERE key='origin'").fetchone()[0] == binding,
                    "journal origin differs from the verified pairing",
                )
                if self.db.execute("PRAGMA user_version").fetchone()[0] == 0:
                    # Earlier journals may contain partial pages. They cannot cross epochs.
                    for record in self.records():
                        if "partial" in record:
                            record.pop("partial")
                            self.db.execute(
                                "UPDATE records SET state=? WHERE id=?",
                                (encode(record).decode("utf-8"), record["requestId"]),
                            )
                    self.db.execute("PRAGMA user_version=1")
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        if self.db is not None:
            self.db.close()
        if self.lock is not None:
            self.lock.close()

    def record(self, request):
        row = self.db.execute("SELECT state FROM records WHERE id=?", (request,)).fetchone()
        return json.loads(row[0]) if row else None

    def records(self):
        rows = self.db.execute("SELECT state FROM records ORDER BY rowid")
        return [json.loads(state) for (state,) in rows]

    def new_record(self, request):
        return {
            "requestId": request,
            "scope": self.fixture["scope"],
            "grantRef": self.fixture["grantRef"],
            "grantVersion": self.fixture["grantVersion"],
            "preparation": "none",
            "submission": "none",
            "cancellations": {},
        }

    def save(self, record):
        with self.db:
            self.db.execute(
                "INSERT INTO records VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET state=excluded.state",
                (record["requestId"], encode(record).decode("utf-8")),
            )

    def accept_epoch(self, epoch, channel):
        binding = self.fixture["binding"]
        with self.db:
            old = self.db.execute(
                "SELECT epoch, channel FROM epochs WHERE binding=?", (binding,)
            ).fetchone()
            require(
                old is None or (int(epoch) > int(old[0]) and channel != old[1]),
                "stale or reused accepting channel",
            )
            self.db.execute(
                "INSERT INTO epochs VALUES (?, ?, ?) ON CONFLICT(binding) DO UPDATE "
                "SET epoch=excluded.epoch, channel=excluded.channel", (binding, epoch, channel)
            )

    def revoke(self, entry):
        require(entry["grantRef"] == self.fixture["grantRef"], "revocation outside verified authority")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO revoked VALUES (?, ?)", (
                entry["grantRef"], entry["grantVersion"],
            ))

    def is_revoked(self):
        return self.db.execute(
            "SELECT 1 FROM revoked WHERE grant=? AND version=?",
            (self.fixture["grantRef"], self.fixture["grantVersion"]),
        ).fetchone() is not None

    def eligible(self, record):
        return (
            record["scope"] == self.fixture["scope"]
            and record["grantRef"] == self.fixture["grantRef"]
            and record["grantVersion"] in {
                self.fixture["grantVersion"], *self.fixture.get("priorGrantVersions", [])
            }
        )

    def summary(self):
        rows = []
        for record in self.records():
            if not self.eligible(record):
                continue
            row = {key: record[key] for key in ("requestId", "preparation", "submission")}
            if "receipt" in record:
                row["work"] = record["receipt"]
            row["cancellations"] = [
                {"target": cancel["target"], "receipt": cancel.get("receipt")}
                for cancel in record["cancellations"].values()
            ]
            if record.get("resultGrantVersion") == self.fixture["grantVersion"]:
                row["outcome"] = record["result"]["outcome"]
            rows.append(row)
        return rows


def input_key(action):
    return {key: action[key] for key in ("requestId", "inputRef", "inputVersion")}


def work_target(record):
    values = {"requestId": record["requestId"]}
    if "receipt" in record:
        values["orderId"] = record["receipt"]["orderId"]
    return values


def validate_actions(actions):
    shapes = {
        "submit": (("requestId", "inputRef", "inputVersion", "text"), ("padTo",)),
        "submitPrepared": (("requestId",), ()),
        "inputStatus": (("requestId",), ()),
        "status": (("requestId",), ()),
        "cancel": (("requestId", "cancelId"), ()),
        "result": (("requestId",), ()),
        "read": (("requestId",), ("evidenceRef",)),
        "hold": (("ms",), ()),
    }
    require(type(actions) is list and len(actions) <= 100, "expected a bounded action list")
    for action in actions:
        require(
            type(action) is dict and type(action.get("action")) is str and action["action"] in shapes,
            "unknown local action",
        )
        keys, optional = shapes[action["action"]]
        require(object_shape(action, ("action", *keys), optional), "invalid local action fields")
        for key in action.keys() & {"requestId", "inputRef", "cancelId", "evidenceRef", "text"}:
            require(identifier(action[key]), "empty or invalid action string")
        if "inputVersion" in action:
            require(decimal(action["inputVersion"]), "invalid input version")
        if "ms" in action:
            require(safe_integer(action["ms"], 0, 500), "hold must be 0–500 ms")
        if "padTo" in action:
            require(safe_integer(action["padTo"], 1, BOOT), "invalid padding size")
    return actions


class Host:
    def __init__(self, journal, transport, fixture, reader, emit, initial_ms=0):
        self.journal, self.fixture, self.reader, self.emit = journal, fixture, reader, emit
        self.clock = Clock(reader, initial_ms)
        self.retired_reads = set()
        self.session = Session(
            transport, fixture, self.clock, self.guard, journal.accept_epoch, self.revoke, self.trace,
        )

    def trace(self, direction, message, count):
        event = {
            "event": "wire", "direction": direction, "type": message["type"], "bytes": count,
            "channel": message["channel"], "epoch": message["epoch"], "seq": message["seq"],
            "id": message["id"],
        }
        if "replyTo" in message:
            event["replyTo"] = message["replyTo"]
        self.emit(event)

    def revoke(self, invalidation):
        self.journal.revoke(invalidation)
        self.emit({"event": "revocation", "version": invalidation["grantVersion"]})

    def guard(self):
        now = self.clock.authority()
        state = self.reader()
        if state is not None:
            current = {
                "grantRef": self.fixture["grantRef"], "grantVersion": self.fixture["grantVersion"],
            }
            if current in state["revoked"] and not self.journal.is_revoked():
                self.revoke(current)
        require(not self.journal.is_revoked(), "fixture grant revoked")
        require(
            self.fixture.get("notBeforeMs", 0) <= now < self.fixture["expiresMs"],
            "fixture grant is outside its validity interval",
        )

    def get_record(self, request, *, allow_absent=False):
        record = self.journal.record(request)
        if record is None and allow_absent:
            return self.journal.new_record(request)
        if record is None or not self.journal.eligible(record):
            raise Refusal("unknown")
        return record

    def _error(self, message):
        if message["type"] == "error":
            body = message["body"]
            require(
                object_shape(body, ("code",), ("ref",)) and identifier(body["code"])
                and body["code"] in ERROR_CODES
                and ("ref" not in body or (body["code"] != "unknown" and identifier(body["ref"]))),
                "invalid error response",
            )
            raise Refusal(body["code"])

    def reply(self, operation, request, message):
        self.session.allowed(operation)
        try:
            self._error(message)
        except Refusal as refusal:
            if operation == "work.result.get" and refusal.code in {"unknown", "denied", "unsupported"}:
                record = self.get_record(request["requestId"])
                if "resultGrantVersion" in record:
                    record.pop("resultGrantVersion")
                    self.guard()
                    self.journal.save(record)
            raise
        kind, body = message["type"], message["body"]
        request_id = request.get("requestId", request.get("target", {}).get("requestId"))
        record = self.get_record(request_id)
        if operation in {"input.prepare", "input.status"} and kind == "input.prepared":
            require(body == input_key(request), "prepared input binding mismatch")
            record["preparation"] = "prepared"
        elif operation in {"chat.send", "work.status"} and kind == "work.receipt":
            applied = self._save_work(record, request, body)
            if not applied:
                self.emit({"event": "olderReceiptIgnored", "requestId": request_id})
                return None
        elif operation in {"input.prepare", "chat.send", "work.status", "work.cancel"} and kind == "cancel.receipt":
            self._save_cancel(record, operation, request, body)
        elif operation == "work.result.get" and kind == "work.result":
            self._save_result(record, request, body)
        elif operation == "work.read" and kind == "work.content":
            self._read_content(request, body)
            self.guard()
            return kind, body
        else:
            raise Failure("invalid domain response type")
        self.guard()
        self.journal.save(record)
        self.emit({"event": kind, "body": body})
        return kind, body

    @staticmethod
    def _save_work(record, request, body):
        require(
            object_shape(body, ("requestId", "orderId", "revision", "stage", "cancelRequested"))
            and body["requestId"] == request["requestId"] and identifier(body["orderId"])
            and ("orderId" not in request or request["orderId"] == body["orderId"])
            and decimal(body["revision"]) and int(body["revision"]) > 0
            and identifier(body["stage"]) and body["stage"] in STAGES
            and type(body["cancelRequested"]) is bool,
            "invalid work receipt or work pair",
        )
        prior = record.get("receipt")
        if prior is not None:
            require(prior["orderId"] == body["orderId"], "durable work identity changed")
            if int(body["revision"]) < int(prior["revision"]):
                return False
            if body["revision"] == prior["revision"]:
                require(body == prior, "conflicting snapshot at current revision")
                return True
            require(
                (prior["stage"] not in TERMINAL or body["stage"] == prior["stage"])
                and (not prior["cancelRequested"] or body["cancelRequested"])
                and (prior["stage"] not in {"running", "waiting"} or body["stage"] != "accepted"),
                "work snapshot reopened a terminal stage or cleared a stop",
            )
        require(record["submission"] != "stopped", "work receipt contradicts verified tombstone")
        record["receipt"], record["submission"] = body, "recorded"
        return True

    @staticmethod
    def _save_cancel(record, operation, request, body):
        require(
            object_shape(body, ("requestId", "cancelId", "state"), ("terminalStage",))
            and body["requestId"] == request["requestId"]
            and identifier(body["cancelId"]) and identifier(body["state"]) and body["state"] in CANCEL_STATES
            and ("terminalStage" in body) == (body["state"] == "alreadyTerminal"),
            "invalid cancellation receipt",
        )
        if "terminalStage" in body:
            require(
                identifier(body["terminalStage"]) and body["terminalStage"] in TERMINAL,
                "invalid terminal cancellation stage",
            )
        cancel_id = body["cancelId"]
        if operation == "work.cancel":
            require(cancel_id == request["cancelId"], "cancellation ID changed")
        else:
            require(
                body["state"] == "stopped" and "orderId" not in request and "receipt" not in record,
                "non-tombstone reply to a preparation or work lookup",
            )
            record["submission"] = "stopped"
            if operation == "input.prepare":
                record["preparation"] = "stopped"
        cancel = record["cancellations"].setdefault(cancel_id, {"target": None})
        prior = cancel.get("receipt")
        require(
            prior is None or prior["state"] == "pending" or prior == body,
            "final cancellation receipt changed",
        )
        existing = record.get("receipt", {}).get("stage")
        if body["state"] == "alreadyTerminal" and existing in TERMINAL:
            require(body["terminalStage"] == existing, "contradictory terminal cancellation stage")
        if body["state"] == "stopped":
            require(existing not in {"completed", "failed"}, "stop contradicts terminal work")
            if existing is None and record["submission"] == "none":
                record["submission"] = "stopped"
        cancel["receipt"] = body

    def _save_result(self, record, request, body):
        require(
            object_shape(body, ("requestId", "orderId", "revision", "outcome", "evidenceRefs"),
                         ("resultRef", "basis", "reasonCode"))
            and {key: body[key] for key in request} == request
            and decimal(body["revision"]) and int(body["revision"]) > 0
            and identifier(body["outcome"]) and body["outcome"] in RESULTS
            and id_list(body["evidenceRefs"]),
            "invalid formal result or work pair",
        )
        outcome = body["outcome"]
        if outcome == "success":
            require(
                identifier(body.get("basis")) and body["basis"] in {"web", "withoutWeb"}
                and identifier(body.get("resultRef")) and "reasonCode" not in body
                and (body["basis"] != "web" or bool(body["evidenceRefs"])), "invalid success descriptor",
            )
        else:
            require(
                "resultRef" not in body and "basis" not in body
                and ("reasonCode" not in body or (outcome == "failure" and identifier(body["reasonCode"])))
                and (outcome != "unknown" or not body["evidenceRefs"]), "invalid outcome descriptor",
            )
        prior = record.get("result")
        if prior is not None and prior["outcome"] != "unknown":
            immutable = ("revision", "outcome", "resultRef", "basis")
            require(all(prior.get(key) == body.get(key) for key in immutable), "formal outcome changed")
        observed = record.get("receipt", {}).get("stage")
        if observed in TERMINAL:
            expected = {"completed": "success", "failed": "failure", "cancelled": "cancelled"}
            require(outcome == expected[observed], "formal result contradicts terminal receipt")
        record["result"] = body
        record["resultGrantVersion"] = self.fixture["grantVersion"]

    @staticmethod
    def _check_content(kind, value):
        if kind == "report":
            require(object_shape(value, ("text",)) and type(value["text"]) is str, "invalid report text")
        else:
            require(
                object_shape(value, ("title", "excerpt"), ("address",))
                and all(type(value[key]) is str for key in value), "invalid evidence text",
            )

    def _read_content(self, request, body):
        key = {name: request[name] for name in ("target", "kind", "ref")}
        fields = ("content", "pageRequired", "page")
        require(
            object_shape(body, key, fields) and all(body[name] == value for name, value in key.items())
            and len(body.keys() & set(fields)) == 1, "invalid content binding or response shape",
        )
        if "content" in body:
            require("page" not in request, "full response to a paged read")
            self._check_content(request["kind"], body["content"])
        elif "pageRequired" in body:
            require(
                "page" not in request and object_shape(body["pageRequired"], ("totalBytes",))
                and decimal(body["pageRequired"]["totalBytes"]), "invalid paging descriptor",
            )
        else:
            page = body["page"]
            require(
                "page" in request and object_shape(page, ("offset", "nextOffset", "totalBytes", "bytes"))
                and all(decimal(page[key]) for key in ("offset", "nextOffset", "totalBytes"))
                and page["offset"] == request["page"]["offset"] and type(page["bytes"]) is str,
                "invalid content page",
            )
            try:
                raw = base64.b64decode(page["bytes"], validate=True)
            except (ValueError, binascii.Error):
                raise Failure("invalid content page Base64") from None
            require(
                base64.b64encode(raw).decode("ascii") == page["bytes"]
                and int(page["nextOffset"]) == int(page["offset"]) + len(raw)
                and int(page["nextOffset"]) <= int(page["totalBytes"])
                and len(raw) <= request["page"]["limitBytes"]
                and (bool(raw) or page["offset"] == page["totalBytes"]),
                "noncontiguous content page",
            )

    def reconcile_reply(self, operation, body, message):
        try:
            self.reply(operation, body, message)
        except Refusal as refusal:
            self.emit({"event": "refusal", "operation": operation, "code": refusal.code,
                       "requestId": body["requestId"], "phase": "reconciliation"})

    def recovery_entries(self):
        stops, queries = [], []
        for record in self.journal.records():
            if not self.journal.eligible(record):
                continue
            uncertain_cancel = [
                cancel["target"] for cancel in record["cancellations"].values()
                if cancel["target"] and cancel.get("receipt", {}).get("state") in {None, "pending"}
            ]
            if "work.cancel" in self.session.offers and "work.cancel" in self.session.wanted:
                stops.extend(("work.cancel", target) for target in uncertain_cancel)
            if (record["submission"] == "uncertain" or uncertain_cancel) and (
                "work.status" in self.session.offers and "work.status" in self.session.wanted
            ):
                queries.append(("work.status", work_target(record)))
        entries = stops + queries
        # Keep excess entries durable and frozen. The operator can query or repeat them explicitly.
        if len(entries) > SYNC_PAGES:
            self.emit({"event": "reconciliationDeferred", "entries": len(entries) - SYNC_PAGES})
        return entries[:SYNC_PAGES]

    def ask(self, operation, body, pad=None):
        return self.reply(operation, body, self.session.request(operation, body, RESPONSE_MS, pad))

    def ensure_submission_available(self):
        for record in self.journal.records():
            if record["scope"] == self.fixture["scope"] and record["submission"] == "uncertain":
                raise Refusal("busy")

    def prepare(self, action):
        for operation in ("input.prepare", "chat.send", "work.submit"):
            self.session.allowed(operation)
        self.ensure_submission_available()
        keys = input_key(action)
        manifest = {**keys, "intent": "work", "content": {"text": action["text"]}, "attachments": []}
        pad = action.get("padTo")
        self.session.size_check("input.prepare", manifest, pad)
        record = self.get_record(keys["requestId"], allow_absent=True)
        if record["submission"] != "none":
            raise Refusal("conflict")
        if record["cancellations"]:
            raise Refusal("busy")
        if record.get("manifest", manifest) != manifest:
            raise Refusal("conflict")
        if record["preparation"] == "preparing":
            raise Refusal("busy")
        if record["preparation"] != "prepared":
            record["manifest"], record["preparation"] = manifest, "preparing"
            self.guard()
            self.journal.save(record)
            kind, _ = self.ask("input.prepare", manifest, pad)
            if kind == "cancel.receipt":
                return
        self.submit_prepared(keys["requestId"])

    def submit_prepared(self, request_id):
        for operation in ("chat.send", "work.submit"):
            self.session.allowed(operation)
        self.ensure_submission_available()
        record = self.get_record(request_id)
        if record["preparation"] != "prepared" or record["submission"] != "none":
            raise Refusal("conflict")
        if record["cancellations"]:
            raise Refusal("busy")
        require(
            record["grantVersion"] == self.fixture["grantVersion"],
            "prepared input needs its original verified submission grant",
        )
        body = input_key(record["manifest"])
        self.session.size_check("chat.send", body)
        record["submission"] = "uncertain"
        self.guard()
        self.journal.save(record)
        self.ask("chat.send", body)

    def cancel(self, action):
        self.session.allowed("work.cancel")
        request_id, cancel_id = action["requestId"], action["cancelId"]
        record = self.get_record(request_id, allow_absent=True)
        root = record["cancellations"].get(cancel_id, {})
        target = root.get("target")
        if target is None:
            # A stop later observed through status stored the ID without assigning a new target.
            target = {**work_target(record), "cancelId": cancel_id}
        self.session.size_check("work.cancel", target)
        root["target"] = target
        record["cancellations"][cancel_id] = root
        self.guard()
        self.journal.save(record)
        self.ask("work.cancel", target)

    def read(self, record, action):
        self.session.allowed("work.read")
        result = record.get("result")
        if result is None or record.get("resultGrantVersion") != self.fixture["grantVersion"]:
            raise Refusal("unknown")
        if "evidenceRef" in action:
            ref = action["evidenceRef"]
            if ref not in result["evidenceRefs"]:
                raise Refusal("unknown")
            kind = "evidence"
        else:
            if result["outcome"] != "success":
                raise Refusal("unknown")
            kind, ref = "report", result["resultRef"]
        query = {"target": work_target(record), "kind": kind, "ref": ref}
        key = (record["requestId"], query["target"]["orderId"], kind, ref)
        if key in self.retired_reads:
            raise Refusal("gap")
        _, body = self.ask("work.read", query)
        if "content" in body:
            self.guard()
            self.emit({"event": "work.content", "body": body})
            return
        total = int(body["pageRequired"]["totalBytes"])
        if not 0 < total <= MAX_CONTENT:
            raise Refusal("unsupported")

        data = bytearray()
        try:
            while len(data) < total:
                page = {"offset": str(len(data)), "limitBytes": LIMIT_BYTES}
                try:
                    _, body = self.ask("work.read", {**query, "page": page})
                except Refusal as refusal:
                    if refusal.code in {"unknown", "denied", "gap"}:
                        self.retired_reads.add(key)
                    raise
                parsed = body["page"]
                require(int(parsed["totalBytes"]) == total, "content total changed during paging")
                data.extend(base64.b64decode(parsed["bytes"]))
            value = decode(data)
        finally:
            data.clear()
        self._check_content(kind, value)
        self.guard()
        self.emit({"event": "work.content", "body": {**query, "content": value}})

    def execute(self, action):
        kind = action["action"]
        if kind == "hold":
            timeout = self.session._deadline(action["ms"])
            while timeout() > 0:
                try:
                    response = self.session.receive(timeout)
                except DeadlineExpired:
                    self.session._check()
                    break
                require(response is None, "unexpected unsolicited message while idle")
        elif kind == "submit":
            self.prepare(action)
        elif kind == "submitPrepared":
            self.submit_prepared(action["requestId"])
        elif kind == "cancel":
            self.cancel(action)
        else:
            record = self.get_record(action["requestId"])
            if kind == "inputStatus":
                if "manifest" not in record:
                    raise Refusal("unknown")
                self.ask("input.status", input_key(record["manifest"]))
            elif kind == "status":
                self.ask("work.status", work_target(record))
            elif "receipt" not in record:
                raise Refusal("unknown")
            elif kind == "result":
                self.ask("work.result.get", work_target(record))
            elif kind == "read":
                self.read(record, action)

    def run(self, actions):
        self.guard()
        self.session.open(self.recovery_entries, self.reconcile_reply)
        self.emit({"event": "ready"})
        for action in actions:
            try:
                self.execute(action)
            except Refusal as refusal:
                self.emit({"event": "refusal", "action": action["action"], "code": refusal.code,
                           "requestId": action.get("requestId")})
        self.session.settle()
        self.guard()


def run_in_process(fixture, journal, inbound, outbound, actions, emit, authority=None, initial_ms=0):
    """Run one authenticated fixture channel in the caller's thread."""
    fixture = validate_fixture(fixture)
    actions = validate_actions(actions)
    with Journal(journal, fixture) as store:
        host = Host(store, InProcess(inbound, outbound), fixture, authority_reader(authority), emit, initial_ms)
        host.run(actions)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    config = parser.add_mutually_exclusive_group(required=True)
    config.add_argument("--fixture", action="store_true", help="use the supplied word-count grant")
    config.add_argument("--config", type=Path, help="trusted launcher fixture JSON")
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--authority", type=Path, help="driver-managed fixture time and revocation JSON")
    parser.add_argument("--start-ms", type=int, default=0)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--actions", required=True, type=Path)
    sub.add_parser("inspect")
    args = parser.parse_args(argv)

    def emit(event):
        print(encode(event).decode("utf-8"), file=sys.stderr, flush=True)

    try:
        fixture = validate_fixture(FIXTURE if args.fixture else load_json(args.config))
        require(safe_integer(args.start_ms), "invalid fixture time")
        with Journal(args.journal, fixture) as store:
            if args.command == "run":
                host = Host(store, Pipe(), fixture, authority_reader(args.authority), emit, args.start_ms)
                host.run(validate_actions(load_json(args.actions)))
            else:
                clock = Clock(authority_reader(args.authority), args.start_ms)
                require(
                    fixture.get("notBeforeMs", 0) <= clock.authority() < fixture["expiresMs"]
                    and not store.is_revoked(), "no current fixture authority",
                )
                state = authority_reader(args.authority)()
                require(
                    state is None or {"grantRef": fixture["grantRef"], "grantVersion": fixture["grantVersion"]}
                    not in state["revoked"], "fixture grant revoked",
                )
                print(encode({"implementation": VERSION, "records": store.summary()}).decode("utf-8"))
        return 0
    except (Failure, OSError, sqlite3.Error) as error:
        message = str(error) if isinstance(error, Failure) else "local transport or journal failure"
        emit({"event": "closed", "reason": message})
        return 2


if __name__ == "__main__":
    sys.exit(main())
