"""Exercise the frozen Agent's coordinator and executors over anonymous pipes."""
import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep

from relay import Action, PipeDirection, Trace

OPERATION = "count-operation"
REPORT = "Word count: 4."


def digest(data):
    return sha256(data).hexdigest()


def write_json(path, data):
    with path.open("x", encoding="utf-8") as target:
        json.dump(data, target, sort_keys=True, indent=2, ensure_ascii=False)
        target.write("\n")


def check_manifest(agent):
    manifest = agent / "SHA256SUMS"
    entries = {}
    for row in manifest.read_text().splitlines():
        expected, name = row.split(maxsplit=1)
        actual = digest((agent / name).read_bytes())
        if actual != expected:
            raise ValueError(f"frozen manifest mismatch in {name}")
        entries[name] = actual
    return {
        "agentManifestSha256": digest(manifest.read_bytes()),
        "agentFiles": entries,
        "relaySha256": digest(Path(__file__).with_name("relay.py").read_bytes()),
        "runnerSha256": digest(Path(__file__).read_bytes()),
    }


class ObservationMissing(Exception):
    pass


class Case:
    def __init__(self, root, agent, hashes, name):
        self.agent = agent
        self.name = name
        self.trace = Trace(root / name, case=name, binding="pipe",
                           fixtureClockMs=0, runtime=platform.python_version(),
                           operatingSystem=platform.system(), hashes=hashes)
        self.path = self.trace.path
        self.fixture = self.path / "fixture"
        self.assertions = []
        self.limits = []
        self.launches = 0
        self.commands = 0
        self.links = 0
        self.wire = []
        self.equipment = []
        self.snapshots = []
        self.evidence = {}

    def check(self, name, expected, observed, required=False):
        self.assertions.append(dict(name=name, expected=expected, observed=observed,
                                    verdict="pass" if expected == observed else "fail"))
        if required and expected != observed:
            raise ObservationMissing(name)
        return observed

    def limit(self, name, reason):
        self.limits.append(dict(name=name, reason=reason, verdict="unverified"))

    def start(self):
        result = self.control("fixture.py", self.fixture)
        self.check("fixture_initialized", 0, result.returncode, required=True)
        self.snapshot("initial")

    def arguments(self, script, *args):
        return [sys.executable, "-B", str(self.agent / script), *map(str, args)]

    def public_arguments(self, script, args):
        return ["python3", "-B", f"agent/{script}", *[
            str(arg.relative_to(self.path)) if isinstance(arg, Path) else str(arg)
            for arg in args
        ]]

    def control(self, script, *args):
        self.commands += 1
        stem = f"control-{self.commands:03}"
        command = self.arguments(script, *args)
        self.trace.record("control", command=self.public_arguments(script, args),
                          stdout=f"{stem}.stdout", stderr=f"{stem}.stderr")
        result = subprocess.run(command, cwd=self.path, capture_output=True, timeout=4)
        (self.path / f"{stem}.stdout").write_bytes(result.stdout)
        (self.path / f"{stem}.stderr").write_bytes(result.stderr)
        self.trace.record("control-exit", control=self.commands, status=result.returncode)
        return result

    def coordinate(self, action, fixture_name, expect=0, label=None):
        result = self.control("agent.py", "coordinate", "--state", self.fixture / "A.db",
                              "--authority", self.fixture / "authority.db", "--context",
                              self.fixture / "AB.json", action, self.fixture / f"{fixture_name}.json")
        self.check(label or action, expect, result.returncode, required=True)
        if expect == 2:
            self.check(f"{label or action}_reason", "Local operation refused (conflict)",
                       result.stderr.decode().strip())
        return result.stdout.decode().strip()

    def send(self, other, typ, body, label):
        path = self.path / f"{label}.json"
        write_json(path, body)
        result = self.control("agent.py", "send", "--state", self.fixture / "A.db",
                              "--pair", f"pair-A{other}", typ, path)
        self.check(f"{label}_queued", 0, result.returncode, required=True)

    def release(self, identity):
        result = self.control("agent.py", "release", "--state", self.fixture / f"{identity}.db",
                              OPERATION)
        self.check(f"{identity}_release_queued", 0, result.returncode, required=True)
        self.wait(f"{identity}_release_consumed", lambda: OPERATION in self.ledger(identity)["released"])

    def serve(self, identity, pair, label):
        args = ("serve", "--state", self.fixture / f"{identity}.db", "--authority",
                self.fixture / "authority.db", "--context", self.fixture / f"{pair}.json")
        stderr_path = self.path / f"{label}-{identity}.stderr"
        with stderr_path.open("xb") as stderr:
            proc = subprocess.Popen(self.arguments("agent.py", *args), stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=stderr, cwd=self.path)
        self.launches += 1
        self.trace.record("launch", identity=identity, pair=pair, binding=label,
                          command=self.public_arguments("agent.py", args), pid=proc.pid,
                          stderr=stderr_path.name)
        return proc

    @contextmanager
    def link(self, letter, intercept=None):
        self.links += 1
        label = f"A{letter}-{self.links}"
        a = self.serve("A", f"A{letter}", label)
        b = self.serve(letter, f"{letter}A", label)
        self.check(f"{label}_distinct_live_processes", True,
                   a.pid != b.pid and a.poll() is None and b.poll() is None,
                   required=True)
        stop = Event()
        threads = []

        def policy(frame):
            envelope = json.loads(frame.payload)
            self.wire.append((frame, envelope))
            return intercept(frame, envelope, stop) if intercept else Action()

        def pump(direction):
            try:
                direction.pump()
            except Exception as exc:
                self.equipment.append(f"relay {label}: {type(exc).__name__}")
                stop.set()

        for sender, receiver, direction in ((a, b, f"A>{letter}"), (b, a, f"{letter}>A")):
            route = PipeDirection(self.trace, direction, label, os.dup(sender.stdout.fileno()),
                                  os.dup(receiver.stdin.fileno()), stop, monotonic() + 12, policy)
            thread = Thread(target=pump, args=(route,), daemon=True)
            threads.append(thread)
            thread.start()
        for proc in (a, b):
            proc.stdin.close()
            proc.stdout.close()
        try:
            yield label
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=2)
                if thread.is_alive():
                    self.equipment.append(f"relay {label}: did not stop")
            for identity, proc in (("A", a), (letter, b)):
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1)
                self.trace.record("process-exit", identity=identity, binding=label,
                                  status=proc.returncode, pid=proc.pid)

    def raw_state(self, identity):
        database = self.fixture / f"{identity}.db"
        with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=1)) as conn:
            return conn.execute("SELECT state FROM ledger WHERE id=1").fetchone()[0].encode("utf-8")

    def ledger(self, identity):
        return json.loads(self.raw_state(identity))

    def authority(self):
        return self.ledger("authority")

    def operation(self):
        return self.authority()["operations"].get(OPERATION, {})

    def member(self, assignment):
        return self.operation().get("members", {}).get(assignment, {})

    def snapshot(self, stage):
        for identity in ("A", "B", "C", "authority"):
            raw = self.raw_state(identity)
            file = f"{stage}-{identity}.json"
            with (self.path / file).open("xb") as stream:
                stream.write(raw)
            self.snapshots.append(dict(identity=identity, stage=stage, file=file,
                                       bytes=len(raw), sha256=digest(raw)))

    def wait(self, name, condition, timeout=2):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            observed = condition()
            if observed:
                return observed
            sleep(0.008)
        self.check(name, "observed within operator window", "no observation", required=True)

    def frame(self, label, direction, typ, predicate=lambda _body: True):
        def find():
            return next(((frame, envelope) for frame, envelope in tuple(self.wire)
                         if frame.binding == label and frame.direction == direction
                         and envelope["type"] == typ and predicate(envelope["body"])), None)
        return self.wait(f"{label}_{direction}_{typ}", find)

    def capture_body(self, label, direction, typ, name=None, predicate=lambda _body: True):
        frame, envelope = self.frame(label, direction, typ, predicate)
        self.evidence[name or f"{label}_{direction}_{typ}"] = {"frame": frame.index,
                                                             "binding": label}
        return envelope

    def records(self, letter, kind):
        return [item["body"] for item in self.ledger("A")["received"]
                if item["pair"] == f"pair-A{letter}" and item["type"] == kind]

    def received(self, letter, kind, predicate=lambda _body: True):
        return self.wait(f"{letter}_{kind}_consumed",
                         lambda: next((row for row in self.records(letter, kind) if predicate(row)), None))

    def slots(self, letter):
        return {request: slot for scope in self.ledger(letter)["slots"].values()
                for request, slot in scope.items()}

    def order(self, letter):
        return self.slots(letter).get(f"request-{letter}", {}).get("order", {})

    def counts(self):
        auth = self.authority()
        return dict(orders={peer: int(bool(self.order(peer))) for peer in ("B", "C")},
                    invocations={peer: self.order(peer).get("invocations", 0) for peer in ("B", "C")},
                    effects=len(auth["effects"]),
                    charges=sum("cost" in row for row in auth["effects"].values()),
                    spent=self.operation().get("spent", 0),
                    members=sorted(self.operation().get("members", {})))

    def correlate(self, name, request, reply):
        self.check(f"{name}_reply_to", request["id"], reply.get("replyTo"))
        self.check(f"{name}_same_channel", request["channel"], reply["channel"])

    def finish(self):
        events = [json.loads(line) for line in (self.path / "events.jsonl").read_text().splitlines()]
        captures = {row["frame"]: row for row in events if row["event"] == "capture"}
        for row in captures.values():
            raw = (self.path / row["file"]).read_bytes()
            if len(raw) != row["rawBytes"] or digest(raw) != row["sha256"]:
                self.equipment.append("capture hash or length mismatch")
            if row["complete"] and (len(raw) != row["length"] + 4
                                    or int.from_bytes(raw[:4], "big") != row["length"]):
                self.equipment.append("complete capture framing mismatch")
        for row in events:
            if row["event"] == "disposition" and row["action"] == "forward":
                if row["bytesWritten"] != captures[row["frame"]]["rawBytes"]:
                    self.equipment.append("forward length mismatch")
        if self.equipment:
            verdict = "equipment-error"
        elif any(row["verdict"] == "fail" for row in self.assertions):
            verdict = "fail"
        elif self.limits:
            verdict = "unverified"
        else:
            verdict = "pass"
        counts = self.counts() if (self.fixture / "authority.db").exists() else {}
        wire = dict(complete=sum(row["complete"] for row in captures.values()),
                    incomplete=sum(not row["complete"] for row in captures.values()),
                    bytes=sum(row["rawBytes"] for row in captures.values()),
                    drops=sum(row["event"] == "disposition" and row["action"] == "drop" for row in events),
                    holds=sum(row["event"] == "disposition" and row["action"] == "hold" for row in events),
                    writes=sum(row["event"] == "disposition" and row["action"] == "forward" for row in events))
        observed = dict(assertions=self.assertions, unverified=self.limits, evidence=self.evidence,
                        snapshots=self.snapshots, equipment=self.equipment, counts=counts,
                        wire=wire, processLaunches=self.launches, processLinks=self.links)
        self.trace.finish(expected=self.name, observed=observed, verdict=verdict)
        return dict(case=self.name, verdict=verdict, counts=counts, wire=wire,
                    processLaunches=self.launches, processLinks=self.links,
                    passed=sum(row["verdict"] == "pass" for row in self.assertions),
                    failed=[row["name"] for row in self.assertions if row["verdict"] == "fail"],
                    unverified=self.limits, equipment=self.equipment,
                    resultSha256=digest((self.path / "result.json").read_bytes()),
                    traceSha256=digest((self.path / "events.jsonl").read_bytes()))


def lose(kind, direction, predicate=lambda _body: True):
    def policy(frame, envelope, _stop):
        if frame.direction == direction and envelope["type"] == kind and predicate(envelope["body"]):
            return Action(copies=0, close=True)
        return Action()
    return policy


def wait_gate(case, entered, release, kind, direction):
    def policy(frame, envelope, stop):
        if frame.direction == direction and envelope["type"] == kind:
            case.trace.disposition(frame, "hold", reason="operator-gate")
            entered.set()
            deadline = monotonic() + 1
            while not release.is_set() and not stop.is_set() and monotonic() < deadline:
                release.wait(0.01)
            case.trace.disposition(frame, "release" if release.is_set() else "hold-ended")
        return Action()
    return policy


def accepted(case, link, letter):
    sent = case.capture_body(link, f"A>{letter}", "work.delegate")
    reply = case.capture_body(link, f"{letter}>A", "work.receipt")
    case.correlate(f"{letter}_accepted", sent, reply)
    body = case.received(letter, "work.receipt")
    order = case.order(letter)
    case.check(f"{letter}_accepted_order", order["id"], body["orderId"])
    case.check(f"{letter}_accepted_stage", "accepted", body["stage"])
    case.check(f"{letter}_accepted_binding_identity", letter, order["config"]["local"]["principal"])
    case.check(f"{letter}_accepted_grant", f"grant-A{letter}", order["config"]["grantRef"])
    return body


def freeze(case, link):
    case.coordinate("freeze", "freeze-B")
    sent = case.capture_body(link, "A>B", "work.freeze")
    reply = case.capture_body(link, "B>A", "work.report")
    case.correlate("freeze", sent, reply)
    body = case.received("B", "work.report")
    case.check("freeze_same_round", sent["body"]["round"], body["round"])
    case.check("freeze_executor", "B", body["executor"])
    case.check("freeze_shared_proof", body, case.member("1").get("report"))
    case.check("freeze_verified_by_A", True, case.member("1").get("verifiedReport"))
    return body


def evidence_pair(case, letter):
    effect = next(iter(case.authority()["effects"].values()))
    key = {field: effect[field] for field in ("operation", "assignment", "executor", "attempt")}
    case.send(letter, "work.evidence.get", dict(key, kind="effect"), "evidence-effect")
    case.send(letter, "work.evidence.get", dict(key, kind="cost", costRef=effect["cost"]["costRef"]),
              "evidence-cost")
    return effect


def verify_evidence(case, letter, link, effect):
    for kind, item in (("effect", effect["evidence"]), ("cost", effect["cost"])):
        wire = case.capture_body(link, f"{letter}>A", f"{kind}.receipt", f"{kind}_receipt")
        case.check(f"{kind}_wire_matches_authority", item, wire["body"])
        case.check(f"{kind}_consumed_by_A", item, case.received(letter, f"{kind}.receipt"))
        request = next((msg for frame, msg in tuple(case.wire)
                        if frame.binding == link and frame.direction == f"A>{letter}"
                        and msg["id"] == wire.get("replyTo")), None)
        case.check(f"{kind}_related_to_real_request", True, request is not None)
    case.check("distinct_proof_references", True,
               effect["evidence"]["proofRef"] != effect["cost"]["proofRef"])
    case.check("charge_has_exact_reference", True, bool(effect["cost"]["costRef"]))
    case.check("effect_outcome", "done", effect["evidence"]["outcome"])


def replace_lost_receipts(case):
    with case.link("B", lose("work.receipt", "B>A")) as link:
        case.coordinate("open", "open")
        case.coordinate("submit", "submit-B")
        sent = case.capture_body(link, "A>B", "work.delegate")
        lost = case.capture_body(link, "B>A", "work.receipt", "lost-B-acceptance")
        case.correlate("first_B_acceptance", sent, lost)
    first_order = case.order("B")
    case.snapshot("lost-B-acceptance")
    case.check("B_order_durable_after_lost_acceptance", first_order["id"], lost["body"]["orderId"])
    case.check("A_has_no_B_acceptance", [], case.records("B", "work.receipt"))
    with case.link("B") as link:
        sync = case.capture_body(link, "A>B", "sync", "B-recover-request",
                                 lambda body: bool(body["queries"]))
        case.check("B_status_request_has_no_order", [{"type": "work.status", "body": {"requestId": "request-B"}}],
                   sync["body"]["queries"])
        recovered = case.capture_body(link, "B>A", "work.receipt", "B-recovered-acceptance")
        case.correlate("B_recovered_acceptance", sync, recovered)
        case.check("B_recovered_existing_order", first_order["id"],
                   case.received("B", "work.receipt")["orderId"])
        case.check("B_freeze_unsent", "unsent", freeze(case, link)["state"])
        case.snapshot("B-frozen")
        case.release("B")
        case.check("B_did_not_cross_effect_boundary", (0, 0), (case.order("B")["invocations"],
                                                              len(case.authority()["effects"])))
    case.coordinate("replace", "replace-B-with-C")
    case.check("frozen_membership_and_successor", ["1", "2"], sorted(case.operation()["members"]))
    case.check("current_successor", "2", case.operation()["current"])
    with case.link("C", lose("assign.receipt", "C>A")) as link:
        assigned = case.capture_body(link, "A>C", "work.assign")
        lost = case.capture_body(link, "C>A", "assign.receipt", "lost-C-assignment")
        case.correlate("first_C_assignment", assigned, lost)
    case.snapshot("lost-C-assignment")
    case.check("C_assignment_durable", assigned["body"], case.ledger("C")["assignments"][OPERATION]["2"])
    case.check("A_has_no_C_assignment_receipt", [], case.records("C", "assign.receipt"))
    with case.link("C") as link:
        sync = case.capture_body(link, "A>C", "sync", "C-recover-assignment",
                                 lambda body: bool(body["queries"]))
        case.check("C_status_query_recovers_exact_assignment",
                   [{"type": "work.assign.status", "body": lost["body"]}], sync["body"]["queries"])
        reply = case.capture_body(link, "C>A", "assign.receipt", "C-recovered-assignment")
        case.correlate("C_recovered_assignment", sync, reply)
        case.check("C_recovered_assignment_receipt", lost["body"], case.received("C", "assign.receipt"))
        case.coordinate("submit", "submit-C")
        accepted(case, link, "C")
        case.release("C")
        case.wait("C_completed", lambda: case.order("C").get("stage") == "completed")
        effect = evidence_pair(case, "C")
        verify_evidence(case, "C", link, effect)
        case.check("C_report", REPORT, case.order("C")["report"])
    with case.link("B"):
        case.wait("B_restart_reaches_ready", lambda: len(case.ledger("B")["epochs"]) > 0)
        case.release("B")
        case.check("B_still_has_no_dispatch", 0, case.order("B")["invocations"])
    case.check("single_dispatch_and_charge",
               dict(orders={"B": 1, "C": 1}, invocations={"B": 0, "C": 1},
                    effects=1, charges=1, spent=1, members=["1", "2"]), case.counts())
    case.limit("proof_resolved_in_independent_B_ledger",
               "B emits the authenticated report, but the proof is durable only in shared synthetic authority.")
    case.limit("explicit_fenced_B_send_rejection",
               "B consumed the release and did not call the effect boundary. The endpoint exposes no rejected send receipt or event.")


def no_available_proof(case):
    entered, release = Event(), Event()
    with case.link("B", wait_gate(case, entered, release, "work.report", "B>A")) as link:
        case.coordinate("open", "open")
        case.coordinate("submit", "submit-B")
        accepted(case, link, "B")
        case.coordinate("freeze", "freeze-B")
        case.wait("held_proof_captured", entered.is_set)
        sent = case.capture_body(link, "A>B", "work.freeze")
        reply = case.capture_body(link, "B>A", "work.report", "withheld-proof")
        case.correlate("withheld_proof", sent, reply)
        try:
            case.check("A_has_no_accepted_report", [], case.records("B", "work.report"))
            case.coordinate("replace", "replace-B-with-C", expect=2, label="replace_without_received_proof")
            op = case.operation()
            case.check("original_reservation_still_bound", ["1", 1, 1, 0],
                       [op["current"], op["ceiling"], op["members"]["1"]["units"], op["spent"]])
        finally:
            release.set()
        case.check("same_frozen_report_after_delivery", reply["body"], case.received("B", "work.report"))
        stale = json.loads((case.fixture / "replace-B-with-C.json").read_bytes())
        stale["revision"] -= 1
        stale["round"] = "0"
        write_json(case.fixture / "replace-stale.json", stale)
        case.coordinate("replace", "replace-stale", expect=2, label="replace_with_stale_operator_evidence")
        case.check("no_successor_or_dispatch", {"B": 0, "C": 0}, case.counts()["invocations"])
        case.check("only_original_member", ["1"], case.counts()["members"])
    case.limit("prior_round_report_delivered_and_rejected",
               "The endpoint permits only one native freeze round per assignment. The stale local replacement parameters are rejected, with no authenticated prior-round report emitted.")


def stop_before_successor(case):
    with case.link("B") as link:
        case.coordinate("open", "open")
        case.coordinate("submit", "submit-B")
        accepted(case, link, "B")
        case.check("B_freeze_unsent", "unsent", freeze(case, link)["state"])
    case.check("root_pending_with_B_offline", "pending", case.coordinate("cancel-root", "stop-root"))
    case.coordinate("replace", "replace-B-with-C", expect=2, label="successor_cannot_follow_root_stop")
    case.snapshot("root-pending")
    with case.link("B") as link:
        first = case.capture_body(link, "A>B", "work.cancel")
        case.received("B", "cancel.receipt")
        case.coordinate("cancel-root", "stop-root", label="root_stop_retry")
        final = case.received("B", "cancel.receipt", lambda body: body["state"] == "stopped")
        case.check("B_stop_exact_target", first["body"], {key: final[key] for key in first["body"]})
        case.check("root_stopped_after_B_closure", "stopped",
                   case.coordinate("cancel-root", "stop-root", label="read_root_settlement"))
    case.check("B_terminal_cancelled", "cancelled", case.order("B")["stage"])
    case.check("root_stop_prevented_C_effect_and_charge", [0, 0, 0],
               [case.counts()["orders"]["C"], len(case.authority()["effects"]), case.operation()["spent"]])


def stop_after_successor(case):
    with case.link("B") as link:
        case.coordinate("open", "open")
        case.coordinate("submit", "submit-B")
        accepted(case, link, "B")
        freeze(case, link)
    case.coordinate("replace", "replace-B-with-C")
    entered, release = Event(), Event()
    with case.link("C", wait_gate(case, entered, release, "assign.receipt", "C>A")) as link:
        case.wait("hold_C_assignment_receipt", entered.is_set)
        assign = case.capture_body(link, "A>C", "work.assign")
        ack = case.capture_body(link, "C>A", "assign.receipt", "C-delayed-assignment")
        case.correlate("C_delayed_assignment", assign, ack)
        try:
            case.check("C_receipt_not_consumed", [], case.records("C", "assign.receipt"))
            case.check("root_pending_after_successor_commit", "pending",
                       case.coordinate("cancel-root", "stop-root"))
        finally:
            release.set()
        case.check("late_assignment_receipt_consumed", ack["body"], case.received("C", "assign.receipt"))
        case.coordinate("submit", "submit-C", expect=2, label="late_receipt_cannot_release_work")
        cancel = case.capture_body(link, "A>C", "work.cancel")
        stopped = case.received("C", "cancel.receipt")
        case.check("C_exact_root_stop_and_tombstone", [assign["body"]["requestId"], cancel["body"]["cancelId"]],
                   [stopped["requestId"], case.slots("C")["request-C"]["tombstone"]])
        case.check("C_stopped", "stopped", stopped["state"])
        case.check("root_still_pending_with_B_offline", "pending",
                   case.coordinate("cancel-root", "stop-root", label="root_after_C_closure"))
        # Request the published immutable member through A's own typed interface.
        # This is a fresh endpoint-generated envelope exercising late arrival.
        case.send("C", "work.delegate", case.member("2")["delegate"], "C-late-exact-delegation")
        fenced = case.wait("C_late_native_outbox_fenced", lambda: next(
            (row for row in case.ledger("A")["outbox"] if row["pair"] == "pair-AC"
             and row["type"] == "work.delegate" and row["state"] == "fenced"), None))
        case.check("C_fenced_native_queued_body", case.member("2")["delegate"], fenced["body"])
        case.check("C_sender_fence_wrote_no_delegation_frame", 0, sum(
            frame.binding == link and frame.direction == "A>C" and msg["type"] == "work.delegate"
            for frame, msg in case.wire))
        case.check("C_late_work_no_order", {}, case.order("C"))
    with case.link("B") as link:
        case.capture_body(link, "A>B", "work.cancel")
        case.received("B", "cancel.receipt")
        case.coordinate("cancel-root", "stop-root", label="root_stop_retry_B")
        case.received("B", "cancel.receipt", lambda body: body["state"] == "stopped")
        case.check("root_stopped_after_both_closures", "stopped",
                   case.coordinate("cancel-root", "stop-root", label="root_after_both"))
    case.check("root_stop_after_commit_zero_effect_or_charge", [0, 0],
               [len(case.authority()["effects"]), case.operation()["spent"]])

    case.limit("post_tombstone_delivery_of_already_encoded_C_work",
               "A fenced the queued delegation before encoding. The paired pipe is ordered and exposes no supported way to place a genuine earlier work frame after a later stop with its binding and sequence valid.")


def stop_with_inflight_delegation(case):
    with case.link("B") as link:
        case.coordinate("open", "open")
        case.coordinate("submit", "submit-B")
        accepted(case, link, "B")
        freeze(case, link)
    case.coordinate("replace", "replace-B-with-C")
    entered, release = Event(), Event()
    with case.link("C", wait_gate(case, entered, release, "work.delegate", "A>C")) as link:
        case.received("C", "assign.receipt")
        case.coordinate("submit", "submit-C")
        case.wait("hold_C_delegation", entered.is_set)
        sent = case.capture_body(link, "A>C", "work.delegate", "C-inflight-delegation")
        try:
            case.check("C_no_order_before_wire_delivery", {}, case.order("C"))
            case.check("root_stopped_before_C_receives_delegation", "pending",
                       case.coordinate("cancel-root", "stop-root"))
            case.check("effect_boundary_C_is_fenced", True, case.member("2").get("stopped"))
        finally:
            release.set()
        refusal = case.capture_body(link, "C>A", "error", "C-inflight-delegation-refusal")
        case.correlate("C_inflight_receiver_refusal", sent, refusal)
        case.check("C_refused_inflight_order", "conflict", refusal["body"]["code"])
        receipt = case.received("C", "cancel.receipt")
        case.check("C_stop_follows_original_wire_order", "stopped", receipt["state"])
        case.check("C_has_matching_tombstone", receipt["cancelId"],
                   case.slots("C")["request-C"]["tombstone"])
        case.check("C_has_no_admitted_order", {}, case.order("C"))
    with case.link("B") as link:
        case.capture_body(link, "A>B", "work.cancel")
        case.received("B", "cancel.receipt")
        case.coordinate("cancel-root", "stop-root", label="root_stop_retry_B")
        case.received("B", "cancel.receipt", lambda body: body["state"] == "stopped")
        case.check("root_stopped_after_both_closures", "stopped",
                   case.coordinate("cancel-root", "stop-root", label="root_after_both"))
    case.check("inflight_work_committed_no_effect_or_charge", [0, 0],
               [case.counts()["effects"], case.counts()["charges"]])


def stop_only_old_child(case):
    with case.link("B") as link:
        case.coordinate("open", "open")
        case.coordinate("submit", "submit-B")
        accepted(case, link, "B")
        freeze(case, link)
        case.coordinate("replace", "replace-B-with-C")
        target = {"requestId": "request-B", "cancelId": "old-child-only"}
        case.send("B", "work.cancel", target, "stop-only-B")
        case.received("B", "cancel.receipt")
        case.wait("old_child_order_cancelled", lambda: case.order("B").get("stage") == "cancelled")
        case.send("B", "work.cancel", target, "stop-only-B-retry")
        case.check("old_B_stop_settled", "stopped",
                   case.received("B", "cancel.receipt", lambda body: body["state"] == "stopped")["state"])
        case.check("C_not_stopped", False, case.member("2").get("stopped", False))
    with case.link("C") as link:
        case.received("C", "assign.receipt")
        case.coordinate("submit", "submit-C")
        accepted(case, link, "C")
        case.release("C")
        case.wait("C_completed_under_its_grant", lambda: case.order("C").get("stage") == "completed")
    case.check("only_C_executed", {"B": 0, "C": 1}, case.counts()["invocations"])
    case.check("one_effect_and_charge", [1, 1], [case.counts()["effects"], case.counts()["charges"]])
    case.check("root_remained_active", False, case.operation()["cancelled"])


def late_effect_and_charge(case):
    with case.link("B", lose("effect.receipt", "B>A")) as link:
        case.coordinate("open", "open")
        case.coordinate("submit", "submit-B")
        accepted(case, link, "B")
        case.release("B")
        case.wait("B_committed_real_effect", lambda: case.order("B").get("stage") == "completed")
        effect = next(iter(case.authority()["effects"].values()))
        key = {field: effect[field] for field in ("operation", "assignment", "executor", "attempt")}
        case.send("B", "work.evidence.get", dict(key, kind="effect"), "B-first-effect-evidence")
        case.capture_body(link, "B>A", "effect.receipt", "B-lost-effect-receipt")
    case.check("coordinator_has_no_effect_receipt_before_reconnect", [], case.records("B", "effect.receipt"))
    case.check("coordinator_has_no_cost_receipt_before_reconnect", [], case.records("B", "cost.receipt"))
    case.snapshot("B-effect-receipt-lost")
    with case.link("B") as link:
        case.check("report_after_send_is_done", "done", freeze(case, link)["state"])
        case.coordinate("replace", "replace-B-with-C", expect=2, label="do_not_replace_attempted_member")
        case.send("B", "work.evidence.get", dict(key, kind="cost", costRef=effect["cost"]["costRef"]),
                  "B-late-cost-evidence")
        verify_evidence(case, "B", link, effect)
        case.send("B", "work.evidence.get", dict(key, kind="effect"), "B-repeat-effect-evidence")
        case.send("B", "work.evidence.get", dict(key, kind="cost", costRef=effect["cost"]["costRef"]),
                  "B-repeat-cost-evidence")
        case.wait("duplicate_receipts_observed", lambda: len(case.records("B", "effect.receipt")) == 2
                  and len(case.records("B", "cost.receipt")) == 2)
        case.check("repeat_keeps_original_evidence", [effect["evidence"], effect["cost"]],
                   [case.records("B", "effect.receipt")[-1], case.records("B", "cost.receipt")[-1]])
    case.check("single_B_effect_and_charge_after_recovery",
               dict(orders={"B": 1, "C": 0}, invocations={"B": 1, "C": 0},
                    effects=1, charges=1, spent=1, members=["1"]), case.counts())
    case.limit("committed_send_with_uncertain_or_definitive_no_effect_outcome",
               "The native executor atomically records attempt, effect, cost, and units. A transport-lost receipt leaves A without PAP evidence and keeps the original member, but does not create provider uncertainty or a no-effect send.")
    case.limit("independent_late_provider_charge_creation",
               "The synthetic charge is read through a distinct PAP receipt only after reconnect. It is committed with the effect by the same authority transaction.")


CASES = {
    "replace-lost-receipts": replace_lost_receipts,
    "no-available-proof": no_available_proof,
    "stop-before-successor": stop_before_successor,
    "stop-after-successor": stop_after_successor,
    "stop-with-inflight-delegation": stop_with_inflight_delegation,
    "stop-only-old-child": stop_only_old_child,
    "late-effect-and-charge": late_effect_and_charge,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", type=Path, default=Path(__file__).with_name("agent"))
    parser.add_argument("--scratch", type=Path, required=True, help="new directory for first-attempt evidence")
    parser.add_argument("--case", action="append", choices=CASES, help="run named cases; default is all")
    options = parser.parse_args()
    agent = options.agent.resolve()
    hashes = check_manifest(agent)
    root = options.scratch.resolve()
    root.mkdir(mode=0o700, parents=True)
    reports = []
    for name in options.case or CASES:
        case = Case(root, agent, hashes, name)
        try:
            case.start()
            CASES[name](case)
        except ObservationMissing:
            pass
        except Exception as exc:
            case.equipment.append(f"{type(exc).__name__}: runner could not complete observation")
            import traceback
            with (case.path / "operator-error.txt").open("x") as raw_error:
                traceback.print_exc(file=raw_error)
        if (case.fixture / "authority.db").exists():
            case.snapshot("final")
        reports.append(case.finish())
    summary = dict(hashes=hashes, cases=reports,
                   verdicts={verdict: sum(row["verdict"] == verdict for row in reports)
                             for verdict in ("pass", "fail", "unverified", "equipment-error")})
    write_json(root / "summary.json", summary)
    print(json.dumps(summary["verdicts"], sort_keys=True))
    return 1 if summary["verdicts"]["fail"] or summary["verdicts"]["equipment-error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
