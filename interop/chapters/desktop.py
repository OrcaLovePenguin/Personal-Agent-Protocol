"""Isolated presentation and problem-reporting interoperability evidence."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from .wire import Peer, exchange


PRESENTATION = ["artifact.propose", "presentation.actions", "presentation.status"]
VERSIONS = {"artifact": 2, "lightScore": 1}
DESKTOP = "desktop-fixture"


def expect(message, kind, body):
    assert message["type"] == kind, message
    assert message["body"] == body, message
    return message["body"]


def proposal(offer, identifier):
    return {"offerId": offer["offerId"], "proposalId": identifier}


def known_scene(scene):
    """Whether every member of a submitted scene is one this Host renders."""
    return (
        set(scene) == {"datasets", "nodes"}
        and all(set(node) == {"id", "kind", "bindings"} for node in scene["nodes"])
        and all(set(binding) == {"property", "recordId", "fieldId"}
                for node in scene["nodes"] for binding in node["bindings"])
    )


def expired(utc_time):
    return datetime.fromisoformat(utc_time.replace("Z", "+00:00")) <= datetime.now(timezone.utc)


def make_artifact(create):
    artifact = {
        "version": 2,
        "scene": {
            "datasets": [],
            "nodes": [{
                "id": "progress", "kind": "bar",
                "bindings": [{"property": "width", "recordId": "row", "fieldId": "progress"}],
            }],
        },
    }
    if create:
        artifact["module"] = {
            "id": "task", "name": "Task", "tags": [],
            "fields": [{"id": "progress", "name": "Progress", "type": "integer"}],
        }
        artifact["records"] = [{"id": "row", "values": {"progress": 40}}]
    else:
        artifact["moduleRef"] = {"moduleId": "task", "proposalId": "create"}
    return artifact


class Desktop:
    def __init__(self, peer, database):
        self.peer = peer
        self.database = database
        self.presenter = "A"
        self.epoch = 1
        self.offers = {}
        self.action_log = []

    def select(self, presenter):
        self.presenter = presenter
        self.epoch += 1

    def offer(self, identifier, **grant):
        assert self.presenter == "A"
        assert self.peer.supports("presentation.offer")
        body = {
            "offerId": identifier, "desktopId": DESKTOP,
            "desktopEpoch": str(self.epoch), "expiresAt": "2099-01-01T00:00:00Z", **grant,
        }
        self.offers[identifier] = (self.epoch, self.peer.channel, self.peer.epoch, body)
        self.peer.send("presentation.offer", body)

    def error(self, message, code):
        self.peer.reply(message, "error", {"code": code})

    def receive_proposal(self, operation):
        message = self.peer.recv()
        assert message["type"] == operation
        body = message["body"]
        assert self.peer.accepts(operation)
        if "artifact" in body and not known_scene(body["artifact"]["scene"]):
            self.error(message, "invalid")
            return None
        binding = self.offers.get(body["offerId"])
        current_scope = (self.epoch, self.peer.channel, self.peer.epoch)
        if self.presenter != "A" or binding is None or binding[:3] != current_scope:
            self.error(message, "denied")
            return None
        if expired(binding[3]["expiresAt"]):
            self.error(message, "conflict")
            return None
        assert not self.database.execute(
            "SELECT 1 FROM receipts WHERE id = ? OR offer = ?",
            (body["proposalId"], body["offerId"]),
        ).fetchone()
        return message, body, binding[3]

    def save(self, body, kind, evidence):
        self.database.execute(
            "INSERT INTO receipts VALUES (?, ?, ?, ?)",
            (body["proposalId"], body["offerId"], kind, json.dumps(evidence)),
        )

    def store_artifact(self):
        message, body, grant = self.receive_proposal("artifact.propose")
        artifact = body["artifact"]
        assert self.peer.accepts("artifact.propose", versions={"artifact": 2})
        assert artifact["version"] == grant["artifactVersion"] == 2
        identifier = body["proposalId"]
        create = "module" in artifact
        evidence = {**proposal(body, identifier), "stored": True, "presentation": "unknown"}
        with self.database:
            self.save(body, "artifact.status", evidence)
            if create:
                assert set(artifact) == {"version", "scene", "module", "records"}
                module = artifact["module"]
                records = artifact["records"]
                self.database.execute(
                    "INSERT INTO modules VALUES (?, ?, ?, ?)",
                    (module["id"], identifier, json.dumps(module), json.dumps(records)),
                )
            else:
                assert set(artifact) == {"version", "scene", "moduleRef"}
                ref = artifact["moduleRef"]
                key, schema, values = self.database.execute(
                    "SELECT id, schema, records FROM modules WHERE id = ? AND creator = ?",
                    (ref["moduleId"], ref["proposalId"]),
                ).fetchone()
                module, records = json.loads(schema), json.loads(values)
                assert module["id"] == key
            assert resolve_progress(module, records, artifact["scene"]) == 40
            self.database.execute(
                "INSERT INTO views VALUES (?, ?, ?)",
                (identifier, module["id"], json.dumps(artifact["scene"])),
            )
        # This fixture has no native visibility observer. Storage is positive;
        # absence of native evidence is represented by the partial status.
        self.peer.reply(message, "artifact.status", evidence)

    def status(self):
        message = self.peer.recv()
        assert message["type"] == "presentation.status"
        assert self.peer.accepts("presentation.status")
        body = message["body"]
        evidence = self.database.execute(
            "SELECT kind, evidence FROM receipts WHERE id = ? AND offer = ?",
            (body["proposalId"], body["offerId"]),
        ).fetchone()
        if evidence:
            kind, encoded = evidence
            self.peer.reply(message, kind, json.loads(encoded))
        else:
            self.error(message, "unknown")

    def run_actions(self):
        message, body, grant = self.receive_proposal("presentation.actions")
        assert self.peer.accepts("presentation.actions", versions={"lightScore": 1})
        assert grant["lightScoreVersion"] == 1
        targets = {target["id"]: target for target in grant["targets"]}
        actions = body["actions"]
        assert len(actions) == 3
        assert all(action["op"] in targets[action["target"]]["ops"] for action in actions)
        bound_epoch = self.epoch
        # Reserve the identity before the first local effect.
        with self.database:
            self.save(body, "pending", {})
        completed = 0
        for action in actions:
            if self.presenter != "A" or self.epoch != bound_epoch:
                break
            self.action_log.append(targets[action["target"]]["ref"])
            completed += 1
            if completed == 1:
                self.select("B")
        receipt = {
            **proposal(body, body["proposalId"]), "result": "interrupted",
            "completed": completed, "total": len(actions),
        }
        with self.database:
            self.database.execute(
                "UPDATE receipts SET kind = ?, evidence = ? WHERE id = ?",
                ("presentation.receipt", json.dumps(receipt), body["proposalId"]),
            )
        # Status supplies the retained evidence after the active presenter changes.
        self.error(message, "denied")


def resolve_progress(module, records, scene):
    assert scene["datasets"] == []
    node, = scene["nodes"]
    binding, = node["bindings"]
    assert node["kind"] == "bar" and binding["property"] == "width"
    field = next(field for field in module["fields"] if field["id"] == binding["fieldId"])
    record = next(record for record in records if record["id"] == binding["recordId"])
    progress = record["values"][field["id"]]
    assert field["type"] == "integer" and type(progress) is int and 0 <= progress <= 100
    return progress


def presentation_host(peer: Peer):
    peer.open(PRESENTATION, ["presentation.offer"], VERSIONS)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "desktop.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE receipts (id PRIMARY KEY, offer UNIQUE, kind, evidence);
                CREATE TABLE modules (id PRIMARY KEY, creator, schema, records);
                CREATE TABLE views (id PRIMARY KEY, module, scene);
            """)
            desktop = Desktop(peer, db)
            desktop.offer("create-offer", artifactVersion=2)
            desktop.store_artifact()
            desktop.offer("expired-offer", artifactVersion=2, expiresAt="2001-01-01T00:00:00Z")
            assert desktop.receive_proposal("artifact.propose") is None
            desktop.offer("view-offer", artifactVersion=2)
            for _ in range(2):  # An unknown scene member, then an unknown node member.
                assert desktop.receive_proposal("artifact.propose") is None
            desktop.store_artifact()
        with closing(sqlite3.connect(path)) as reopened:
            desktop.database = reopened
            schema, stored_records = reopened.execute("SELECT schema, records FROM modules").fetchone()
            assert reopened.execute("SELECT COUNT(*) FROM modules").fetchone() == (1,)
            scenes = reopened.execute("SELECT scene FROM views WHERE module = 'task' ORDER BY id").fetchall()
            assert len(scenes) == 2
            records = json.loads(stored_records)
            records[0]["values"]["progress"] = 70
            with reopened:
                reopened.execute("UPDATE modules SET records = ?", (json.dumps(records),))
            updated_records = json.loads(reopened.execute("SELECT records FROM modules").fetchone()[0])
            resolved = [resolve_progress(json.loads(schema), updated_records, json.loads(scene)) for scene, in scenes]
            assert resolved == [70, 70]
            desktop.status()
            desktop.status()
            # Declared local action fixture. No native view is used or claimed.
            view = {"kind": "view", "proposalId": "reference"}
            node = {"kind": "node", "proposalId": "reference", "nodeId": "progress"}
            desktop.offer("actions-offer", lightScoreVersion=1, targets=[
                {"id": "v", "ops": ["point"], "ref": view, "revision": "2"},
                {"id": "n", "parent": "v", "ops": ["point"], "ref": node, "revision": "2"},
            ])
            desktop.run_actions()
            desktop.select("A")
            assert desktop.epoch == 3
            assert desktop.receive_proposal("presentation.actions") is None
            desktop.status()
            desktop.status()
            desktop.status()
            assert desktop.action_log == [node]
            return {
                "durable_views": len(scenes), "values_after_edit": resolved,
                "desktop_epoch_after_handback": desktop.epoch,
                "fixture_action_commits": len(desktop.action_log),
            }


def receive_offer(peer, expected):
    message = peer.recv()
    assert message["type"] == "presentation.offer"
    offer = message["body"]
    assert offer["offerId"] == expected and offer["desktopId"] == DESKTOP
    return offer


def presentation_agent(peer: Peer):
    peer.open(["presentation.offer"], PRESENTATION, VERSIONS)
    assert all(peer.supports(operation) for operation in PRESENTATION)
    def store(offer, identifier, create):
        key = proposal(offer, identifier)
        evidence = {**key, "stored": True, "presentation": "unknown"}
        expect(peer.request("artifact.propose", {**key, "artifact": make_artifact(create)}),
               "artifact.status", evidence)
        return key, evidence

    store(receive_offer(peer, "create-offer"), "create", True)
    stale = proposal(receive_offer(peer, "expired-offer"), "late")
    expect(peer.request("artifact.propose", {**stale, "artifact": make_artifact(False)}),
           "error", {"code": "conflict"})
    offer = receive_offer(peer, "view-offer")
    scripted, clickable = make_artifact(False), make_artifact(False)
    scripted["scene"]["script"] = "run()"
    clickable["scene"]["nodes"][0]["onclick"] = "run()"
    for identifier, artifact in (("scripted", scripted), ("clickable", clickable)):
        expect(peer.request("artifact.propose", {**proposal(offer, identifier), "artifact": artifact}),
               "error", {"code": "invalid"})
    key, evidence = store(offer, "reference", False)
    for _ in range(2):
        expect(peer.request("presentation.status", key), "artifact.status", evidence)
    offer = receive_offer(peer, "actions-offer")
    target = next(target for target in offer["targets"] if target["ref"] == {
        "kind": "node", "proposalId": "reference", "nodeId": "progress",
    })
    original = proposal(offer, "sequence")
    actions = [{"op": "point", "target": target["id"]}] * 3
    expect(peer.request("presentation.actions", {**original, "actions": actions}),
           "error", {"code": "denied"})
    expect(peer.request("presentation.actions", {**proposal(offer, "stale"), "actions": actions}),
           "error", {"code": "denied"})
    receipt = {**original, "result": "interrupted", "completed": 1, "total": 3}
    for _ in range(2):
        expect(peer.request("presentation.status", original), "presentation.receipt", receipt)
    expect(peer.request("presentation.status", {**original, "offerId": "view-offer"}),
           "error", {"code": "unknown"})
    return {"storage_recovered": True, "presentation": "unknown", "fixture_action_receipt": receipt}


class Reports:
    def __init__(self, peer, database):
        self.peer = peer
        self.database = database
        self.epoch = 1
        self.presenter = "A"
        self.authority = None
        self.binding = None
        self.pending = {}
        self.draft = None
        self.confirmation = None

    def grant(self):
        assert self.presenter == "A" and self.peer.accepts("report.propose")
        self.binding = self.current_scope()
        self.authority = f"authority-{self.epoch}"
        self.peer.send("report.authority", {
            "authorityId": self.authority, "desktopId": DESKTOP, "desktopEpoch": str(self.epoch),
        })

    def current_scope(self):
        return self.presenter, self.epoch, self.peer.channel, self.peer.epoch

    def select(self, presenter):
        self.pending.clear()
        self.confirmation = None
        self.authority = None
        self.binding = None
        self.epoch += 1
        self.presenter = presenter

    def receive(self):
        message = self.peer.recv()
        assert message["type"] == "report.propose"
        body = message["body"]
        if (set(body) != {"proposalId", "authorityId", "category", "text"}
                or not all(isinstance(value, str) for value in body.values())
                or not body["proposalId"] or not body["authorityId"]
                or body["category"] not in {"problem", "suggestion", "other"}):
            self.peer.reply(message, "error", {"code": "invalid"})
            return
        if (self.presenter != "A" or self.binding != self.current_scope()
                or self.authority != body["authorityId"]
                or not self.peer.accepts("report.propose")):
            self.peer.reply(message, "error", {"code": "denied"})
            return
        identifier = body["proposalId"]
        admitted = self.database.execute(
            "SELECT authority FROM proposals WHERE id = ?", (identifier,),
        ).fetchone()
        if admitted is not None and self.pending.get(identifier) != body:
            self.peer.reply(message, "error", {"code": "conflict"})
            return
        if admitted is None:
            if self.draft is not None:
                self.peer.reply(message, "error", {"code": "busy"})
                return
            with self.database:
                self.database.execute("INSERT INTO proposals VALUES (?, ?)", (identifier, self.authority))
            self.pending[identifier] = body
        self.peer.reply(message, "report.draft.receipt", {"proposalId": identifier, "state": "proposed"})

    def accept_locally(self, identifier):
        body = self.pending.get(identifier)
        if (body is None or self.authority != body["authorityId"]
                or self.binding != self.current_scope() or self.draft is not None):
            return False
        self.draft = (1, "local-recipient-fixture", body["category"], body["text"])
        return True

    def confirm_locally(self):
        assert self.draft is not None
        self.confirmation = self.draft
        return self.confirmation

    def edit_locally(self, text):
        revision, recipient, category, _ = self.draft
        self.draft = (revision + 1, recipient, category, text)
        self.confirmation = None

    def permits_submission(self, token):
        return token is not None and token == self.confirmation == self.draft


def reporting_host(peer: Peer):
    peer.open(["report.propose"], [], {})
    with TemporaryDirectory() as directory:
        path = Path(directory) / "report.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE proposals (id PRIMARY KEY, authority)")
            reports = Reports(peer, db)
            reports.grant()
            reports.receive()  # Closed body rejects the submission fields.
            assert reports.draft is None and not reports.pending
            reports.receive()  # Admit an inert suggestion.
            reports.receive()  # Exact duplicate does not open the editor.
            assert list(reports.pending) == ["first"] and reports.draft is None
            reports.select("B")
            assert not reports.accept_locally("first")
            reports.select("A")
        with closing(sqlite3.connect(path)) as reopened:
            reports.database = reopened
            reports.grant()
            reports.receive()  # Old authority after A → B → A.
            reports.receive()  # Retired ID under fresh authority after journal reopen.
            assert reports.draft is None and not reports.pending
            reports.receive()  # Fresh authority and fresh ID.
            assert reports.draft is None
            assert reports.accept_locally("fresh")
            token = reports.confirm_locally()
            assert reports.permits_submission(token)
            reports.edit_locally("User-edited draft.")
            assert not reports.permits_submission(token)
            assert reports.draft[-1] == "User-edited draft."
            reports.receive()  # An open draft prevents replacement by another proposal.
            assert reports.draft[-1] == "User-edited draft."
            second_token = reports.confirm_locally()
            reports.select("B")
            assert not reports.permits_submission(second_token)
            assert reports.draft[-1] == "User-edited draft."
            reports.draft = None  # Explicit local cancellation.
            assert reopened.execute("SELECT id FROM proposals ORDER BY id").fetchall() == [("first",), ("fresh",)]
            return {
                "stale_suggestion_opened": False, "edit_invalidated_confirmation": True,
                "switch_invalidated_confirmation": True, "local_cancellation": True,
            }


def receive_authority(peer, epoch):
    message = peer.recv()
    assert message["type"] == "report.authority"
    authority = message["body"]
    assert authority["desktopId"] == DESKTOP and authority["desktopEpoch"] == epoch
    return authority["authorityId"]


def reporting_agent(peer: Peer):
    peer.open([], ["report.propose"], {})
    assert peer.supports("report.propose") and not peer.supports("artifact.propose")
    original = {
        "proposalId": "first", "authorityId": receive_authority(peer, "1"),
        "category": "problem", "text": "The view did not reopen.",
    }
    expect(peer.request("report.propose", {**original, "recipient": "external", "send": True}),
           "error", {"code": "invalid"})
    for _ in range(2):
        expect(peer.request("report.propose", original),
               "report.draft.receipt", {"proposalId": "first", "state": "proposed"})
    authority = receive_authority(peer, "3")
    assert authority != original["authorityId"]
    expect(peer.request("report.propose", original), "error", {"code": "denied"})
    expect(peer.request("report.propose", {**original, "authorityId": authority}),
           "error", {"code": "conflict"})
    fresh = {**original, "authorityId": authority, "proposalId": "fresh"}
    expect(peer.request("report.propose", fresh), "report.draft.receipt",
           {"proposalId": "fresh", "state": "proposed"})
    expect(peer.request("report.propose", {**fresh, "proposalId": "later"}),
           "error", {"code": "busy"})
    return {"stale_authority": "denied", "retired_id": "conflict", "fresh_offer": "proposed"}


def run():
    result = {}
    for name, host, agent in [
        ("presentation", presentation_host, presentation_agent),
        ("reporting", reporting_host, reporting_agent),
    ]:
        host_result, agent_result, trace = exchange(host, agent)
        assert trace
        result[name] = {"host": host_result, "agent": agent_result, "trace_events": len(trace)}
    return result
