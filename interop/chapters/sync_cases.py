"""Executable storage and custody-control evidence for PAP #12."""

import base64
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .wire import Peer, WireError, exchange

PAIR = "pair-synthetic"
SOURCE = "library-a"
DESTINATION = "library-b"
TARGET = {"pairId": PAIR, "storeId": SOURCE, "moduleId": "notes", "objectId": "sheet"}
INITIAL = {"writerId": "writer-a", "revision": "1"}
DIVERGED = {"writerId": "writer-a", "revision": "2"}
DATA = b"synthetic note\n"
EDIT = b"disconnected synthetic edit\n"
OPERATIONS = [
    "storage.stage.inline", "storage.copy", "storage.change",
    "storage.status", "storage.read", "vault.use", "vault.change", "vault.status",
]
VERSIONS = {"storageTransfer": 1, "storageSync": 1, "vaultSync": 1}


def operation(name):
    return {"pairId": PAIR, "operationId": name}


def object_version(version):
    return {"target": TARGET, "version": version}


def encode(data):
    return base64.b64encode(data).decode("ascii")


def stream(binding, transfer_id, data):
    return {
        "binding": binding,
        "transferId": transfer_id,
        "totalBytes": str(len(data)),
        "encodedLength": str(len(encode(data))),
        "mediaType": "application/octet-stream",
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def stage_body(apply, data):
    binding = {
        "operation": apply["operation"], "object": apply["object"],
        "sourceId": SOURCE, "destinationId": apply["destinationId"],
    }
    return {"stream": stream(binding, apply["transferId"], data), "bytes": encode(data)}


def expect(peer, request_type, body, response_type, expected):
    assert peer.supports(request_type)
    response = peer.request(request_type, body)
    assert response["type"] == response_type, response
    assert response["body"] == expected, response


def host(peer: Peer):
    peer.open([], OPERATIONS, VERSIONS)
    with TemporaryDirectory() as directory:
        original = Path(directory) / "original"
        original.write_bytes(DATA)
        copy = {
            "operation": operation("copy"), "object": object_version(INITIAL),
            "destinationId": DESTINATION, "transferId": "stream-copy",
        }
        receipt = {key: copy[key] for key in ("operation", "object", "destinationId")}
        saved = {"operation": copy["operation"], "state": "saved", "receipt": receipt}
        stage = stage_body(copy, original.read_bytes())
        damaged = {**stage, "stream": {**stage["stream"], "sha256": "0" * 64}}
        expect(peer, "storage.stage.inline", damaged, "error", {"code": "invalid"})
        expect(
            peer, "storage.stage.inline", stage, "storage.stage.receipt",
            {"operation": copy["operation"], "transferId": copy["transferId"],
             "nextOffset": str(len(DATA)), "state": "staged"},
        )
        status = {"operation": copy["operation"]}
        expect(peer, "storage.status", status, "error", {"code": "unknown"})
        assert peer.supports("storage.copy", versions={"storageTransfer": 1})
        try:
            peer.request("storage.copy", copy)
        except WireError:
            assert original.read_bytes() == DATA
            # An edit based on no shared head remains separate from the saved revision.
            local_edit = Path(directory) / "disconnected-edit"
            local_edit.write_bytes(EDIT)
        else:
            raise AssertionError("the original apply unexpectedly received a response")

        peer.reconnect()
        expect(peer, "storage.status", status, "storage.outcome", saved)
        expect(peer, "storage.status", status, "storage.outcome", saved)
        # Deliberate duplicate probe after reconciliation.
        expect(peer, "storage.copy", copy, "storage.outcome", saved)
        changed = {**copy, "transferId": "stream-conflicting"}
        expect(peer, "storage.copy", changed, "error", {"code": "conflict"})

        assert peer.supports("storage.change", versions={"storageTransfer": 1, "storageSync": 1})
        change = {
            "operation": operation("diverged"), "object": object_version(DIVERGED),
            "destinationId": DESTINATION, "transferId": "stream-edit",
            "kind": "put", "syncVersion": 1, "base": [],
        }
        edit_stage = stage_body(change, local_edit.read_bytes())
        expect(
            peer, "storage.stage.inline", edit_stage, "storage.stage.receipt",
            {"operation": change["operation"], "transferId": change["transferId"],
             "nextOffset": str(len(EDIT)), "state": "staged"},
        )
        conflict = {"operation": change["operation"], "state": "conflict", "heads": [INITIAL]}
        expect(peer, "storage.change", change, "storage.outcome", conflict)
        expect(peer, "storage.status", {"operation": change["operation"]}, "storage.outcome", conflict)
        assert local_edit.read_bytes() == EDIT

        read = {"operation": operation("read"), "receipt": receipt, "mode": "inline"}
        wrong_receipt = {**receipt, "object": object_version(DIVERGED)}
        expect(peer, "storage.read", {**read, "receipt": wrong_receipt}, "error", {"code": "denied"})
        assert peer.supports("storage.read", versions={"storageTransfer": 1})
        result = peer.request("storage.read", read)
        assert result["type"] == "storage.read.result", result
        assert set(result["body"]) == {"receipt", "stream", "bytes"}
        assert result["body"]["receipt"] == receipt
        received = base64.b64decode(result["body"]["bytes"], validate=True)
        binding = {
            "operation": read["operation"], "object": copy["object"],
            "sourceId": DESTINATION, "destinationId": SOURCE,
        }
        assert result["body"]["stream"] == stream(binding, "stream-read", received)
        assert received == original.read_bytes() == DATA

        item = {"pairId": PAIR, "itemId": "synthetic-item"}
        action = {"operation": operation("proxy"), "item": item, "actionId": "check-access"}
        denied = {**action, "item": {**item, "itemId": "storage-only-item"}}
        expect(peer, "vault.use", denied, "error", {"code": "denied"})
        completed = {"operation": action["operation"], "state": "completed"}
        expect(peer, "vault.use", action, "vault.use.outcome", completed)
        query = {"operation": action["operation"], "kind": "use"}
        expect(peer, "vault.status", query, "vault.use.outcome", completed)
        expect(peer, "vault.use", action, "vault.use.outcome", completed)
        vault_change = {
            "operation": action["operation"], "object": {"item": item, "version": INITIAL},
            "destinationId": DESTINATION, "kind": "put", "base": [], "deliveryId": "opaque-delivery",
        }
        expect(peer, "vault.change", vault_change, "error", {"code": "denied"})
        expect(peer, "vault.status", {**query, "kind": "change"}, "error", {"code": "denied"})
        assert original.read_bytes() == DATA and local_edit.read_bytes() == EDIT
        return {
            "savedReceipt": receipt, "originalBytesRetained": len(DATA),
            "conflictingBytesRetained": len(EDIT), "readbackSha256": hashlib.sha256(received).hexdigest(),
            "lostApplyResponse": True, "vaultProxyOutcome": completed,
        }


def handle_stage(db, body):
    descriptor = body["stream"]
    binding = descriptor["binding"]
    assert binding["sourceId"] == SOURCE and binding["destinationId"] == DESTINATION
    assert binding["object"]["target"] == TARGET and binding["operation"]["pairId"] == PAIR
    try:
        data = base64.b64decode(body["bytes"], validate=True)
    except ValueError:
        return "error", {"code": "invalid"}
    transfer_id = descriptor["transferId"]
    if stage_body({**binding, "transferId": transfer_id}, data) != body:
        return "error", {"code": "invalid"}
    operation_id = binding["operation"]["operationId"]
    existing = db.execute(
        "SELECT descriptor, data FROM staged WHERE transfer = ? OR operation = ?",
        (transfer_id, operation_id),
    ).fetchone()
    if existing is None:
        with db:
            db.execute(
                "INSERT INTO staged VALUES (?, ?, ?, ?)",
                (transfer_id, operation_id, json.dumps(descriptor, sort_keys=True), data),
            )
    elif (json.loads(existing[0]), existing[1]) != (descriptor, data):
        return "error", {"code": "conflict"}
    return "storage.stage.receipt", {
        "operation": binding["operation"], "transferId": transfer_id,
        "nextOffset": str(len(data)), "state": "staged",
    }


def handle_apply(db, kind, body):
    op = body["operation"]
    operation_id = op["operationId"]
    prior = db.execute(
        "SELECT kind, request, outcome FROM applies WHERE operation = ?", (operation_id,),
    ).fetchone()
    if prior is not None:
        if prior[0] != kind or json.loads(prior[1]) != body:
            return "error", {"code": "conflict"}
        return "storage.outcome", json.loads(prior[2])

    staged = db.execute(
        "SELECT descriptor, data FROM staged WHERE transfer = ? AND operation = ?",
        (body["transferId"], operation_id),
    ).fetchone()
    if staged is None:
        return "error", {"code": "unknown"}
    descriptor, data = staged
    binding = {
        "operation": op, "object": body["object"], "destinationId": body["destinationId"],
        "sourceId": SOURCE,
    }
    if json.loads(descriptor)["binding"] != binding:
        return "error", {"code": "conflict"}
    assert body["destinationId"] == DESTINATION and body["object"]["target"] == TARGET
    heads = [json.loads(row[0]) for row in db.execute("SELECT version FROM versions")]
    receipt = {key: body[key] for key in ("operation", "object", "destinationId")}
    outcome = {"operation": op}
    if kind == "storage.change":
        assert body["kind"] == "put" and body["syncVersion"] == 1
        assert set(body) == {"kind", "syncVersion", "base", "transferId", *receipt}
    else:
        assert set(body) == {"transferId", *receipt}

    with db:
        if kind == "storage.change" and heads != body["base"]:
            outcome.update(state="conflict", heads=heads)
        elif kind == "storage.copy" and heads:
            outcome.update(state="rejected", code="conflict")
        else:
            db.execute(
                "INSERT INTO versions VALUES (?, ?, ?)",
                (operation_id, json.dumps(body["object"]["version"]), data),
            )
            outcome.update(state="saved", receipt=receipt)
        db.execute(
            "INSERT INTO applies VALUES (?, ?, ?, ?)",
            (operation_id, kind, json.dumps(body), json.dumps(outcome)),
        )
    return "storage.outcome", outcome


def handle_storage(db, kind, body):
    if kind == "storage.stage.inline":
        assert set(body) == {"stream", "bytes"}
        descriptor = body["stream"]
        binding = descriptor["binding"]
        if binding["operation"]["pairId"] != PAIR or binding["destinationId"] != DESTINATION:
            return "error", {"code": "denied"}
        return handle_stage(db, body)

    op = body["operation"]
    if set(op) != {"pairId", "operationId"} or op["pairId"] != PAIR:
        return "error", {"code": "denied"}
    if kind in ("storage.copy", "storage.change"):
        if body["destinationId"] != DESTINATION or body["object"]["target"] != TARGET:
            return "error", {"code": "denied"}
        return handle_apply(db, kind, body)
    if kind == "storage.status":
        assert set(body) == {"operation"}
        row = db.execute(
            "SELECT outcome FROM applies WHERE operation = ?", (op["operationId"],),
        ).fetchone()
        return ("storage.outcome", json.loads(row[0])) if row else ("error", {"code": "unknown"})

    assert kind == "storage.read" and body["mode"] == "inline"
    assert set(body) == {"operation", "receipt", "mode"}
    receipt = body["receipt"]
    copy_id = receipt["operation"]["operationId"]
    row = db.execute(
        "SELECT outcome, data FROM applies JOIN versions USING (operation) WHERE operation = ?",
        (copy_id,),
    ).fetchone()
    if row is None or json.loads(row[0])["receipt"] != receipt or copy_id != "copy":
        return "error", {"code": "denied"}
    binding = {
        "operation": op, "object": receipt["object"], "sourceId": DESTINATION, "destinationId": SOURCE,
    }
    return "storage.read.result", {
        "receipt": receipt, "stream": stream(binding, "stream-read", row[1]), "bytes": encode(row[1]),
    }


def handle_vault(kind, body, admitted):
    """admitted holds one request body for each action the Agent ran."""
    op = body["operation"]
    if op["pairId"] != PAIR or kind == "vault.change":
        return "error", {"code": "denied"}
    prior = next((action for action in admitted if action["operation"] == op), None)
    if kind == "vault.status":
        assert set(body) == {"operation", "kind"}
        if body["kind"] != "use":
            return "error", {"code": "denied"}
        if prior is None:
            return "error", {"code": "unknown"}
    else:
        assert kind == "vault.use" and set(body) == {"operation", "item", "actionId"}
        if body["item"] != {"pairId": PAIR, "itemId": "synthetic-item"} or body["actionId"] != "check-access":
            return "error", {"code": "denied"}
        if prior is None:
            # Run the synthetic scoped action. No credential exists.
            admitted.append(body)
        elif prior != body:
            return "error", {"code": "conflict"}
    return "vault.use.outcome", {"operation": op, "state": "completed"}


def agent(peer: Peer):
    peer.open(OPERATIONS, [], VERSIONS)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "storage.sqlite3"
        db = sqlite3.connect(path)
        try:
            db.executescript("""
                CREATE TABLE staged (transfer TEXT PRIMARY KEY, operation TEXT UNIQUE,
                                     descriptor TEXT, data BLOB);
                CREATE TABLE versions (operation TEXT PRIMARY KEY, version TEXT, data BLOB);
                CREATE TABLE applies (operation TEXT PRIMARY KEY, kind TEXT, request TEXT, outcome TEXT);
            """)
            for kind in (
                "storage.stage.inline", "storage.stage.inline", "storage.status", "storage.copy",
            ):
                frame = peer.recv()
                assert frame["type"] == kind
                assert peer.accepts(kind, versions={"storageTransfer": 1})
                reply, body = handle_storage(db, kind, frame["body"])
                if kind == "storage.copy":
                    assert reply == "storage.outcome" and body["state"] == "saved"
                    break
                peer.reply(frame, reply, body)

            db.close()
            peer.disconnect()
            db = sqlite3.connect(path)
            peer.reconnect()
            admitted = []
            for kind in (
                "storage.status", "storage.status", "storage.copy", "storage.copy",
                "storage.stage.inline", "storage.change", "storage.status", "storage.read", "storage.read",
                "vault.use", "vault.use", "vault.status", "vault.use", "vault.change", "vault.status",
            ):
                frame = peer.recv()
                assert frame["type"] == kind
                versions = {"vaultSync": 1} if kind.startswith("vault.") else {"storageTransfer": 1}
                if kind == "storage.change":
                    versions["storageSync"] = 1
                assert peer.accepts(kind, versions=versions)
                if kind.startswith("storage."):
                    reply, body = handle_storage(db, kind, frame["body"])
                else:
                    reply, body = handle_vault(kind, frame["body"], admitted)
                peer.reply(frame, reply, body)
            copies = db.execute("SELECT operation, data FROM versions").fetchall()
            decisions = dict(db.execute("SELECT operation, outcome FROM applies"))
            assert copies == [("copy", DATA)]
            assert set(decisions) == {"copy", "diverged"}
            states = [json.loads(decision)["state"] for decision in decisions.values()]
            assert json.loads(decisions["copy"])["state"] == "saved"
            assert json.loads(decisions["diverged"])["state"] == "conflict"
            rejected_stage = db.execute("SELECT data FROM staged WHERE operation = 'diverged'").fetchone()
            assert rejected_stage == (EDIT,)
            assert [action["operation"] for action in admitted] == [operation("proxy")]
            return {
                "savedVersions": len(copies), "appliedSaves": states.count("saved"),
                "conflictDecisions": states.count("conflict"),
                "reopenedDatabase": True, "vaultActionAdmissions": len(admitted),
            }
        finally:
            db.close()


def run():
    sender, receiver, trace = exchange(host, agent)
    assert len({event["pid"] for event in trace}) == 2
    sent = [event["frame"] for event in trace if event["direction"] == "out"]
    copies = [frame for frame in sent if frame["type"] == "storage.copy"]
    assert len(copies) == 3
    original = copies[0]
    resumed_requests = [
        frame for frame in sent
        if frame["type"] in OPERATIONS and frame["epoch"] != original["epoch"]
    ]
    first_status = resumed_requests[0]
    assert first_status["type"] == "storage.status"
    assert first_status["body"] == {"operation": original["body"]["operation"]}
    assert first_status["channel"] != original["channel"]
    assert not any(
        frame.get("replyTo") == original["id"] and frame["epoch"] == original["epoch"]
        for frame in sent
    )
    vault_replies = [frame for frame in sent if frame["type"] == "vault.use.outcome"]
    assert len(vault_replies) == 3
    assert all(set(frame["body"]) == {"operation", "state"} for frame in vault_replies)
    return {"host": sender, "agent": receiver, "trace": trace}
