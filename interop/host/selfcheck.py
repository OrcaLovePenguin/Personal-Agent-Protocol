"""Controlled Host checks. Wire fragments inject faults and observations, with no Agent worker."""

import argparse
import base64
from contextlib import contextmanager
import copy
from pathlib import Path
import queue
import sqlite3
import struct
import subprocess
import sys
import threading
import unittest

from pap_host import FIXTURE, Host, Journal, authority_reader, run_in_process, validate_fixture
from pap_wire import BOOT, CONTROL, Clock, Failure, InProcess, Pipe, Session, decode, encode, envelope


HERE = Path(__file__).resolve().parent
ROOT = None


def frame(raw):
    if isinstance(raw, dict):
        raw = encode(raw)
    return struct.pack(">I", len(raw)) + raw


def incoming(kind, seq, body, *, epoch=1, channel=None, reply=None):
    msg = {
        "v": 1, "channel": channel or f"c{epoch}", "epoch": str(epoch), "seq": str(seq),
        "type": kind, "id": f"a{seq}", "body": body,
    }
    if reply is not None:
        msg["replyTo"] = reply
    return msg


def hello(operations=None, **overrides):
    body = {
        "role": "agent", "offer": FIXTURE["operations"] if operations is None else operations,
        "want": [], "maxBytes": 4096, "windowBytes": 8192,
    }
    body.update(overrides)
    return body


def page(sync="agent-round", number=1, last=True, **entries):
    return {"syncId": sync, "page": str(number), "last": last,
            "revocations": [], "stops": [], "queries": [], "cursors": [], **entries}


@contextmanager
def launch(directory, actions, fixture=None, authority=None):
    directory.mkdir(parents=True, exist_ok=True)
    action_path = directory / "actions.json"
    log_path = directory / "stderr.jsonl"
    action_path.write_bytes(encode(actions))
    config_option = ["--fixture"]
    if fixture is not None:
        config_path = directory / "fixture.json"
        config_path.write_bytes(encode(fixture))
        config_option = ["--config", str(config_path)]
    if authority is not None:
        config_option += ["--authority", str(authority)]
    with log_path.open("wb") as diagnostics:
        process = subprocess.Popen(
            [sys.executable, "-B", str(HERE / "pap_host.py"), *config_option,
             "--journal", str(directory / "journal.sqlite"), "run", "--actions", str(action_path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostics, bufsize=0,
        )
        try:
            yield process, log_path
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=2)
            process.stdin.close()
            process.stdout.close()


def send(process, raw):
    process.stdin.write(frame(raw))


def take(process):
    clock = Clock(lambda: None)
    # Only the process stdout is read here. The harness supplies all injected bytes.
    transport = Pipe(process.stdout.fileno(), process.stdin.fileno())
    return transport.receive(BOOT, clock.deadline(400), lambda: None, clock)


def handshake(process, *, epoch=1, capabilities=None, wire_hello=None):
    send(process, incoming("hello", 1, wire_hello or hello(capabilities), epoch=epoch))
    host_hello, host_sync = (envelope(take(process)) for _ in range(2))
    assert host_hello["body"]["role"] == "app"
    assert host_sync["type"] == "sync"
    if not host_sync["body"]["last"] or host_sync["body"]["queries"] or host_sync["body"]["stops"]:
        return host_sync
    send(process, incoming("sync", 2, page(), epoch=epoch))
    host_ready = envelope(take(process))
    assert host_ready["type"] == "ready" and host_ready["replyTo"] == "a2"
    send(process, incoming("ready", 3, {"syncId": host_sync["body"]["syncId"]},
                           epoch=epoch, reply=host_sync["id"]))
    return host_sync


def respond(process, request, seq, kind, body, *, epoch=1):
    if request["type"] not in CONTROL:
        send(process, incoming("ack", seq, {"through": request["seq"], "creditBytes": 8192}, epoch=epoch))
        seq += 1
    send(process, incoming(kind, seq, body, epoch=epoch, reply=request["id"]))
    if kind not in CONTROL:
        ack = envelope(take(process))
        assert ack["type"] == "ack" and ack["body"]["through"] == str(seq)
    return seq + 1


def known_result(journal, request_id, order_id, report, evidence=()):
    """Seed verified prior local observations to isolate a read or recovery boundary."""
    work_pair = {"requestId": request_id, "orderId": order_id}
    row = journal.new_record(request_id)
    row["submission"] = "recorded"
    row["receipt"] = {**work_pair, "revision": "3", "stage": "completed", "cancelRequested": False}
    row["result"] = {**work_pair, "revision": "3", "outcome": "success", "basis": "withoutWeb",
                     "resultRef": report, "evidenceRefs": list(evidence)}
    row["resultGrantVersion"] = row["grantVersion"]
    journal.save(row)
    return work_pair


def content_page(read, data, end):
    start = int(read["page"]["offset"])
    return {
        "offset": str(start), "nextOffset": str(end), "totalBytes": str(len(data)),
        "bytes": base64.b64encode(data[start:end]).decode("ascii"),
    }


def events(path):
    return [decode(line) for line in path.read_bytes().splitlines()]


class HostChecks(unittest.TestCase):
    def directory(self):
        return ROOT / self._testMethodName

    def test_closed_envelope_and_utf8(self):
        raw = encode(incoming("hello", 1, hello()))
        for malformed in (
            raw.replace(b'"v":1', b'"v":1,"v":1'),
            raw.replace(b'"role":"agent"', b'"role":"agent","role":"app"'),
            raw.replace(b'"v":1', b'"v":true'),
            raw.replace(b'"seq":"1"', b'"seq":"01"'),
            raw.replace(b'"channel":"c1"', b'"channel":"\x80"'),
            raw.replace(b'"channel":"c1"', b'"channel":"\\ud800"'),
            raw.replace(b'"channel":"c1"', b'"channel":"c1","other":0'),
        ):
            with self.subTest(malformed=malformed), self.assertRaises(Failure):
                envelope(malformed)

    def test_pipe_invalid_length_rejected_before_payload(self):
        for length in (0, 4097):
            with launch(self.directory(), []) as (process, trace):
                process.stdin.write(struct.pack(">I", length))
                self.assertEqual(process.wait(timeout=1), 2)
                self.assertEqual(process.stdout.read(), b"")
                self.assertEqual(events(trace)[-1]["reason"], "invalid frame length")

    def test_pipe_started_frame_times_out(self):
        with launch(self.directory(), []) as (process, trace):
            process.stdin.write(b"\x00")
            self.assertEqual(process.wait(timeout=1), 2)
            self.assertEqual(process.stdout.read(), b"")
            self.assertIn("started frame", events(trace)[-1]["reason"])

    def test_bad_role_unpaired_and_reverse_direction_emit_no_bytes(self):
        for mode in ("role", "unpaired", "reverse"):
            fixture = copy.deepcopy(FIXTURE)
            if mode == "unpaired":
                fixture["verifiedRemote"] = {**fixture["agent"], "endpoint": "03-unpaired"}
            elif mode == "reverse":
                fixture["agent"]["endpoint"] = "00-agent"
            with self.subTest(mode=mode), launch(self.directory() / mode, [], fixture) as (process, _):
                if mode == "role":
                    send(process, incoming("hello", 1, hello(role="app")))
                self.assertEqual(process.wait(timeout=1), 2)
                self.assertEqual(process.stdout.read(), b"")

    def test_missing_work_submit_blocks_preparation(self):
        operations = [op for op in FIXTURE["operations"] if op != "work.submit"]
        action = {"action": "submit", "requestId": "r", "inputRef": "i", "inputVersion": "1", "text": "test"}
        with launch(self.directory(), [action]) as (process, trace):
            handshake(process, capabilities=operations)
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(process.stdout.read(), b"")
            self.assertIn({"event": "refusal", "action": "submit", "requestId": "r", "code": "unsupported"},
                          events(trace))
        with Journal(self.directory() / "journal.sqlite", FIXTURE) as journal:
            self.assertEqual(journal.records(), [])

    def test_process_exit_after_submission_preserves_only_original_lookup(self):
        fixture = copy.deepcopy(FIXTURE)
        action = {
            "action": "submit", "requestId": "alternate-r", "inputRef": "alternate-i",
            "inputVersion": "7", "text": "plum kiwi papaya pear melon",
        }
        with launch(self.directory(), [action], fixture) as (process, trace):
            handshake(process)
            sent = envelope(take(process))
            self.assertEqual(sent["body"]["content"]["text"], action["text"])
            send(process, incoming("ack", 4, {"through": sent["seq"], "creditBytes": 8192}))
            keys = {key: action[key] for key in ("requestId", "inputRef", "inputVersion")}
            send(process, incoming("input.prepared", 5, keys, reply=sent["id"]))
            ack, submit = (envelope(take(process)) for _ in range(2))
            self.assertEqual(ack["type"], "ack")
            self.assertEqual((submit["type"], submit["body"]), ("chat.send", keys))
            process.kill()
            process.wait(timeout=2)
            self.assertTrue(any(item.get("type") == "input.prepare" for item in events(trace)))
        with Journal(self.directory() / "journal.sqlite", fixture) as journal:
            state = journal.record("alternate-r")
            self.assertEqual((state["preparation"], state["submission"]), ("prepared", "uncertain"))
            self.assertNotIn("receipt", state)
        action2 = {**action, "requestId": "different-r"}
        with launch(self.directory(), [action2], fixture) as (process, trace):
            recovery = handshake(process, epoch=2)
            self.assertEqual(recovery["body"]["queries"], [
                {"type": "work.status", "body": {"requestId": "alternate-r"}},
            ])
            send(process, incoming("sync", 2, page(), epoch=2))
            self.assertEqual(envelope(take(process))["type"], "ready")
            send(process, incoming("error", 3, {"code": "unknown"}, epoch=2, reply=recovery["id"]))
            send(process, incoming("ready", 4, {"syncId": recovery["body"]["syncId"]},
                                   epoch=2, reply=recovery["id"]))
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(process.stdout.read(), b"")
            self.assertTrue(any(item.get("code") == "busy" for item in events(trace)))

    def test_interrupted_cancel_reconciliation_keeps_original_payload(self):
        fixture = {**FIXTURE, "operations": FIXTURE["operations"] + ["work.cancel"]}
        action = {"action": "cancel", "requestId": "r-early", "cancelId": "stop-original"}
        with launch(self.directory(), [action], fixture) as (process, _):
            handshake(process, capabilities=fixture["operations"])
            stop = envelope(take(process))
            self.assertEqual(stop["type"], "work.cancel")
            process.kill()
            process.wait(timeout=2)
        with launch(self.directory(), [], fixture) as (process, _):
            first = handshake(process, epoch=2, capabilities=fixture["operations"])
            second = envelope(take(process))
            self.assertEqual(first["body"]["stops"], [{"type": "work.cancel", "body": stop["body"]}])
            self.assertEqual(second["body"]["queries"], [
                {"type": "work.status", "body": {"requestId": "r-early"}},
            ])
            self.assertEqual((first["body"]["last"], second["body"]["last"]), (False, True))
            send(process, incoming("sync", 2, page(last=False), epoch=2))
            send(process, incoming("ready", 3, {"syncId": first["body"]["syncId"]},
                                   epoch=1, reply=second["id"]))
            self.assertEqual(process.wait(timeout=1), 2)
            self.assertEqual(process.stdout.read(), b"")

    def test_reconciliation_revocation_precedes_deferred_receipt(self):
        fixture = copy.deepcopy(FIXTURE)
        directory = self.directory()
        directory.mkdir()
        with Journal(directory / "journal.sqlite", fixture) as journal:
            record = journal.new_record("r")
            record["submission"] = "uncertain"
            journal.save(record)
        with launch(directory, [], fixture) as (process, trace):
            request = handshake(process)
            send(process, incoming("sync", 2, page(last=False)))
            send(process, incoming("work.receipt", 3, {
                "requestId": "r", "orderId": "w", "stage": "accepted", "revision": "1",
                "cancelRequested": False,
            }, reply=request["id"]))
            self.assertEqual(envelope(take(process))["type"], "ack")
            send(process, incoming("sync", 4, page(number=2, revocations=[
                {"grantRef": fixture["grantRef"], "grantVersion": fixture["grantVersion"]},
            ])))
            self.assertEqual(process.wait(timeout=1), 2)
            self.assertFalse(any(item.get("event") == "work.receipt" for item in events(trace)))
        with Journal(directory / "journal.sqlite", fixture) as journal:
            self.assertTrue(journal.is_revoked())
            self.assertNotIn("receipt", journal.record("r"))

    def test_credit_tracks_utf8_and_equal_watermark_releases(self):
        fixture = {**FIXTURE, "maxBytes": 256, "windowBytes": 256}
        clock = Clock(lambda: None)
        outbox, inbox = queue.Queue(16), queue.Queue(16)
        session = Session(InProcess(inbox, outbox), fixture, clock, lambda: None,
                          lambda *_: None, lambda *_: None, lambda *_: None)
        session.channel, session.epoch = "c1", "1"
        session.out_seq = 3
        session.peer_cap = session.peer_window = session.credit = 256
        body = {
            "requestId": "req-count", "inputRef": "text-count", "inputVersion": "1",
            "intent": "work", "content": {"text": "café"}, "attachments": [],
        }
        msg, raw = session._encode("input.prepare", body, None, None)
        self.assertEqual((msg["id"], len(raw)), ("h4", 213))
        session.send("input.prepare", body, pad=256)
        self.assertEqual(session.credit, 0)
        self.assertEqual(len(outbox.get_nowait()), 260)
        session._apply_ack({"through": "4", "creditBytes": 0})
        session._apply_ack({"through": "4", "creditBytes": 256})
        self.assertEqual(session.credit, 256)
        session._apply_ack({"through": "3", "creditBytes": 0})
        self.assertEqual(session.credit, 256)
        with self.assertRaises(Failure):
            session._apply_ack({"through": "5", "creditBytes": 256})

    def test_credit_and_reconciliation_phase_deadlines(self):
        fixture = {**FIXTURE, "maxBytes": 256, "windowBytes": 256}
        clock = Clock(lambda: None)
        pipe = InProcess(queue.Queue(16), queue.Queue(16))
        session = Session(pipe, fixture, clock, lambda: None,
                          lambda *_: None, lambda *_: None, lambda *_: None)
        session.channel, session.epoch, session.credit = "c1", "1", 0
        with self.assertRaisesRegex(Failure, "credit stalled"):
            session.send("work.status", {"requestId": "r"})
        with launch(self.directory(), []) as (process, trace):
            send(process, incoming("hello", 1, hello()))
            for _ in range(2):
                take(process)
            send(process, incoming("sync", 2, page(last=False)))
            self.assertEqual(process.wait(timeout=1), 2)
            self.assertEqual(process.stdout.read(), b"")
            self.assertEqual(events(trace)[-1]["event"], "closed")

    def test_inprocess_valid_control_and_missing_work_capability(self):
        directory = self.directory()
        directory.mkdir()
        fixture = validate_fixture({**FIXTURE, "binding": "queues"})
        inbound, outbound = queue.Queue(16), queue.Queue(16)
        offers = [op for op in fixture["operations"] if op != "work.submit"]
        inbound.put_nowait(frame(incoming("hello", 1, hello(offers))))
        inbound.put_nowait(frame(incoming("sync", 2, page())))

        # A driver responds only to the Host's negotiation, with no Agent application behavior.
        observed = []

        def control_exchange():
            for _ in range(3):
                observed.append(envelope(outbound.get(timeout=1)[4:]))
            sync = observed[1]
            inbound.put_nowait(frame(incoming("ready", 3, {"syncId": sync["body"]["syncId"]},
                                              reply=sync["id"])))

        driver = threading.Thread(target=control_exchange, daemon=True)
        driver.start()
        log = []
        run_in_process(fixture, directory / "journal.sqlite", inbound, outbound, [
            {"action": "submit", "requestId": "r", "inputRef": "i", "inputVersion": "1", "text": "café"},
        ], log.append)
        driver.join(timeout=1)
        self.assertEqual([item["type"] for item in observed], ["hello", "sync", "ready"])
        self.assertEqual(log[-1]["code"], "unsupported")
        self.assertTrue(outbound.empty())

    def test_late_cancel_and_early_stop_are_distinct_observations(self):
        directory = self.directory()
        directory.mkdir()
        fixture = {**FIXTURE, "operations": FIXTURE["operations"] + ["work.cancel"]}
        log = []
        with Journal(directory / "journal.sqlite", fixture) as journal:
            host = Host(journal, InProcess(queue.Queue(16), queue.Queue(16)), fixture,
                        authority_reader(None), log.append)
            host.session.offers = set(fixture["operations"])
            root = journal.new_record("root")
            journal.save(root)
            host.reply("work.status", {"requestId": "root"}, incoming("work.receipt", 1, {
                "requestId": "root", "orderId": "original", "revision": "3",
                "stage": "completed", "cancelRequested": False,
            }))
            body = {"requestId": "root", "orderId": "original", "cancelId": "late"}
            result = {"requestId": "root", "cancelId": "late", "state": "alreadyTerminal",
                      "terminalStage": "completed"}
            host.reply("work.cancel", body, incoming("cancel.receipt", 2, result))
            self.assertEqual(journal.record("root")["receipt"]["stage"], "completed")
            early = {"requestId": "early", "cancelId": "first"}
            journal.save(journal.new_record("early"))
            host.reply("work.cancel", early, incoming("cancel.receipt", 3, {**early, "state": "stopped"}))
            self.assertEqual(journal.record("early")["submission"], "stopped")
            self.assertNotIn("receipt", journal.record("early"))
            with self.assertRaises(Failure):
                host.reply("work.status", {"requestId": "root"}, incoming("work.receipt", 4, {
                    "requestId": "root", "orderId": "different", "revision": "4",
                    "stage": "completed", "cancelRequested": False,
                }))

    def test_result_and_read_require_exact_content_projection(self):
        directory = self.directory()
        directory.mkdir()
        fixture = copy.deepcopy(FIXTURE)
        log = []
        with Journal(directory / "journal.sqlite", fixture) as journal:
            host = Host(journal, InProcess(queue.Queue(16), queue.Queue(16)), fixture,
                        authority_reader(None), log.append)
            host.session.offers = set(fixture["operations"])
            journal.save(journal.new_record("r"))
            pair = {"requestId": "r", "orderId": "original"}
            host.reply("work.status", {"requestId": "r"}, incoming("work.receipt", 1, {
                **pair, "revision": "3", "stage": "completed", "cancelRequested": False,
            }))
            host.reply("work.result.get", pair, incoming("work.result", 2, {
                **pair, "revision": "3", "outcome": "success", "basis": "withoutWeb",
                "resultRef": "immutable-report", "evidenceRefs": [],
            }))
            request = {"target": pair, "kind": "report", "ref": "immutable-report"}
            payload = {"text": "A result observation supplied independently of the Host"}
            with self.assertRaisesRegex(Failure, "invalid content binding"):
                host.reply("work.read", request, incoming("work.content", 3, {
                    **request, "ref": "other-report", "content": payload,
                }))
            validated = host.reply("work.read", request, incoming("work.content", 4, {
                **request, "content": payload,
            }))
            self.assertEqual(validated[1]["content"], payload)
            self.assertFalse(any(item["event"] == "work.content" for item in log))
            host.revoke({"grantRef": fixture["grantRef"], "grantVersion": fixture["grantVersion"]})
            with self.assertRaisesRegex(Failure, "grant revoked"):
                host.reply("work.read", request, incoming("work.content", 5, {
                    **request, "content": payload,
                }))

    def test_pending_cancel_preserves_original_target_and_cannot_reopen(self):
        directory = self.directory()
        directory.mkdir()
        fixture = {**FIXTURE, "operations": FIXTURE["operations"] + ["work.cancel"]}
        with Journal(directory / "journal.sqlite", fixture) as journal:
            host = Host(journal, InProcess(queue.Queue(16), queue.Queue(16)), fixture,
                        authority_reader(None), lambda *_: None)
            host.session.offers = set(fixture["operations"])
            target = {"requestId": "r", "cancelId": "reserved"}
            row = journal.new_record("r")
            row["submission"] = "uncertain"
            row["cancellations"]["reserved"] = {"target": target}
            journal.save(row)
            host.reply("work.cancel", target, incoming("cancel.receipt", 1, {**target, "state": "pending"}))
            host.reply("work.status", {"requestId": "r"}, incoming("work.receipt", 2, {
                "requestId": "r", "orderId": "w", "revision": "2", "stage": "waiting",
                "cancelRequested": True,
            }))
            self.assertEqual(host.recovery_entries()[0], ("work.cancel", target))
            host.reply("work.cancel", target, incoming("cancel.receipt", 3, {**target, "state": "stopped"}))
            with self.assertRaisesRegex(Failure, "final cancellation receipt changed"):
                host.reply("work.cancel", target, incoming("cancel.receipt", 4, {
                    **target, "state": "pending",
                }))
            self.assertEqual(journal.record("r")["receipt"]["stage"], "waiting")

    def test_lost_prepare_requires_exact_confirmed_lookup_before_explicit_send(self):
        fixture = {**FIXTURE, "operations": FIXTURE["operations"] + ["input.status"]}
        directory = self.directory()
        keys = {"requestId": "r-lost-prepare", "inputRef": "i-lost-prepare", "inputVersion": "11"}
        submit = {"action": "submit", **keys, "text": "varying café fixture"}
        lookup = {"action": "inputStatus", "requestId": keys["requestId"]}
        send_prepared = {"action": "submitPrepared", "requestId": keys["requestId"]}

        with launch(directory, [submit], fixture) as (process, _):
            handshake(process, capabilities=fixture["operations"])
            prepare = envelope(take(process))
            self.assertEqual(prepare["type"], "input.prepare")
            self.assertEqual(prepare["body"]["content"]["text"], submit["text"])
            send(process, incoming("ack", 4, {"through": prepare["seq"], "creditBytes": 8192}))
            process.kill()
            process.wait(timeout=2)
        with launch(directory, [submit, lookup, send_prepared], fixture) as (process, trace):
            handshake(process, epoch=2, capabilities=fixture["operations"])
            outgoing = envelope(take(process))
            self.assertEqual((outgoing["type"], outgoing["body"]), ("input.status", keys))
            respond(process, outgoing, 4, "error", {"code": "unknown"}, epoch=2)
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(process.stdout.read(), b"")
            self.assertEqual([event["code"] for event in events(trace) if event["event"] == "refusal"],
                             ["busy", "unknown", "conflict"])
        with Journal(directory / "journal.sqlite", fixture) as journal:
            self.assertEqual(journal.record(keys["requestId"])["preparation"], "preparing")
        with launch(directory, [lookup, send_prepared], fixture) as (process, _):
            handshake(process, epoch=3, capabilities=fixture["operations"])
            outgoing = envelope(take(process))
            self.assertEqual((outgoing["type"], outgoing["body"]), ("input.status", keys))
            respond(process, outgoing, 4, "input.prepared", keys, epoch=3)
            outgoing = envelope(take(process))
            self.assertEqual((outgoing["type"], outgoing["body"]), ("chat.send", keys))
            process.kill()
            process.wait(timeout=2)
        with Journal(directory / "journal.sqlite", fixture) as journal:
            row = journal.record(keys["requestId"])
            self.assertEqual((row["preparation"], row["submission"]), ("prepared", "uncertain"))

    def test_late_send_unknown_requires_separate_stop_lookup(self):
        fixture = copy.deepcopy(FIXTURE)
        directory = self.directory()
        keys = {"requestId": "late-r", "inputRef": "late-i", "inputVersion": "1"}
        submit = {"action": "submit", **keys, "text": "late work fixture"}
        status = {"action": "status", "requestId": keys["requestId"]}
        for proof in (True, False):
            subdirectory = directory / ("retained" if proof else "missing")
            with self.subTest(proof=proof), launch(subdirectory, [submit, submit, status], fixture) as (process, trace):
                self.assertEqual(handshake(process)["body"]["queries"], [])
                prepare = envelope(take(process))
                self.assertEqual(prepare["type"], "input.prepare")
                seq = respond(process, prepare, 4, "input.prepared", keys)
                late = envelope(take(process))
                self.assertEqual((late["type"], late["body"]), ("chat.send", keys))
                stop = {"requestId": "late-r", "cancelId": "late-stop", "state": "stopped"}
                if proof:
                    seq = respond(process, late, seq, "cancel.receipt", stop)
                else:
                    seq = respond(process, late, seq, "error", {"code": "unknown"})
                lookup = envelope(take(process))
                self.assertEqual((lookup["type"], lookup["body"]), ("work.status", {"requestId": "late-r"}))
                respond(process, lookup, seq, "cancel.receipt", stop)
                self.assertEqual(process.wait(timeout=1), 0)
                self.assertEqual(process.stdout.read(), b"")
                observations = [(event["event"], event.get("code")) for event in events(trace)
                                if event["event"] in {"refusal", "cancel.receipt"}]
                expected = ([("cancel.receipt", None), ("refusal", "conflict"), ("cancel.receipt", None)]
                            if proof else
                            [("refusal", "unknown"), ("refusal", "busy"), ("cancel.receipt", None)])
                self.assertEqual(observations, expected)
            with Journal(subdirectory / "journal.sqlite", fixture) as journal:
                row = journal.record("late-r")
                self.assertEqual(row["submission"], "stopped")
                self.assertNotIn("receipt", row)

    def test_unconfirmed_early_stop_blocks_prepare_payload(self):
        fixture = {**FIXTURE, "operations": FIXTURE["operations"] + ["work.cancel"]}
        request = "r-unconfirmed-stop"
        stop = {"action": "cancel", "requestId": request, "cancelId": "first-stop"}
        submit = {
            "action": "submit", "requestId": request, "inputRef": "unreleased", "inputVersion": "1",
            "text": "payload must stay local",
        }
        with launch(self.directory(), [stop, submit], fixture) as (process, trace):
            handshake(process, capabilities=fixture["operations"])
            outgoing = envelope(take(process))
            self.assertEqual(outgoing["type"], "work.cancel")
            respond(process, outgoing, 4, "error", {"code": "unknown"})
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(process.stdout.read(), b"")
            self.assertEqual(events(trace)[-1], {
                "event": "refusal", "action": "submit", "requestId": request, "code": "busy",
            })
        with Journal(self.directory() / "journal.sqlite", fixture) as journal:
            row = journal.record(request)
            self.assertNotIn("manifest", row)
            self.assertEqual(row["cancellations"]["first-stop"]["target"],
                             {"requestId": request, "cancelId": "first-stop"})

    def test_preparation_returning_tombstone_cannot_authorize_send(self):
        request = "r-tombstoned"
        actions = [
            {"action": "submit", "requestId": request, "inputRef": "old-input",
             "inputVersion": "1", "text": "approved synthetic text"},
            {"action": "submitPrepared", "requestId": request},
            {"action": "status", "requestId": request},
        ]
        receipt = {"requestId": request, "cancelId": "original-stop", "state": "stopped"}
        with launch(self.directory(), actions) as (process, trace):
            handshake(process)
            outgoing = envelope(take(process))
            self.assertEqual(outgoing["type"], "input.prepare")
            seq = respond(process, outgoing, 4, "cancel.receipt", receipt)
            outgoing = envelope(take(process))
            self.assertEqual((outgoing["type"], outgoing["body"]), ("work.status", {"requestId": request}))
            respond(process, outgoing, seq, "cancel.receipt", receipt)
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(process.stdout.read(), b"")
            self.assertFalse(any(event.get("type") == "chat.send" for event in events(trace)))
        with Journal(self.directory() / "journal.sqlite", FIXTURE) as journal:
            row = journal.record(request)
            self.assertEqual((row["preparation"], row["submission"]), ("stopped", "stopped"))
            self.assertNotIn("receipt", row)

    def test_paged_read_restarts_at_zero_and_never_mixes_equal_length_projections(self):
        read_a = {"action": "read", "requestId": "a", "evidenceRef": "evidence-a"}
        read_b = {"action": "read", "requestId": "b"}
        first = {"title": "a", "excerpt": "é"}
        second = {"title": "b", "excerpt": "ø"}
        first_bytes, second_bytes = encode(first), encode(second)
        split = first_bytes.index("é".encode("utf-8")) + 1
        total = str(len(first_bytes))
        self.assertEqual(total, str(len(second_bytes)))
        fixture = copy.deepcopy(FIXTURE)
        for interruption in ("projection", "disconnect", "continuous"):
            directory = self.directory() / interruption
            directory.mkdir(parents=True)
            with Journal(directory / "journal.sqlite", fixture) as journal:
                pair_a = known_result(journal, "a", "ord-a", "report-a", ["evidence-a"])
                pair_b = known_result(journal, "b", "ord-b", "report-b")
            key_a = {"target": pair_a, "kind": "evidence", "ref": "evidence-a"}
            key_b = {"target": pair_b, "kind": "report", "ref": "report-b"}
            with self.subTest(interruption=interruption), launch(directory, [read_a, read_a, read_b], fixture) as (process, trace):
                handshake(process)
                request = envelope(take(process))
                self.assertEqual(request["body"], key_a)
                seq = respond(process, request, 4, "work.content", {**key_a, "pageRequired": {"totalBytes": total}})
                request = envelope(take(process))
                self.assertEqual(request["body"]["page"]["offset"], "0")
                seq = respond(process, request, seq, "work.content", {
                    **key_a, "page": content_page(request["body"], first_bytes, split),
                })
                request = envelope(take(process))
                self.assertEqual(request["body"]["page"]["offset"], str(split))
                if interruption == "disconnect":
                    process.kill()
                    process.wait(timeout=2)
                elif interruption == "continuous":
                    respond(process, request, seq, "work.content", {
                        **key_a, "page": content_page(request["body"], first_bytes, len(first_bytes)),
                    })
                    request = envelope(take(process))
                    self.assertEqual(request["body"], key_a)
                    self.assertEqual([item["body"]["content"] for item in events(trace)
                                      if item.get("event") == "work.content"], [first])
                    process.kill()
                    process.wait(timeout=2)
                else:
                    seq = respond(process, request, seq, "error", {"code": "unknown"})
                    request = envelope(take(process))
                    self.assertEqual(request["body"], key_b)
                    respond(process, request, seq, "work.content", {**key_b, "content": {"text": "Other order"}})
                    self.assertEqual(process.wait(timeout=1), 0)
                    self.assertEqual(
                        [item["body"]["content"] for item in events(trace) if item["event"] == "work.content"],
                        [{"text": "Other order"}],
                    )
            with Journal(directory / "journal.sqlite", fixture) as journal:
                self.assertNotIn("partial", journal.record("a"))
            if interruption == "continuous":
                continue
            with launch(directory, [read_a], fixture) as (process, trace):
                handshake(process, epoch=2)
                request = envelope(take(process))
                self.assertEqual(request["body"], key_a)
                seq = respond(process, request, 4, "work.content", {
                    **key_a, "pageRequired": {"totalBytes": total},
                }, epoch=2)
                request = envelope(take(process))
                self.assertEqual(request["body"]["page"]["offset"], "0")
                respond(process, request, seq, "work.content", {
                    **key_a, "page": content_page(request["body"], second_bytes, len(second_bytes)),
                }, epoch=2)
                self.assertEqual(process.wait(timeout=1), 0)
                self.assertEqual(
                    [item["body"]["content"] for item in events(trace) if item["event"] == "work.content"],
                    [second],
                )

    def test_legacy_journal_discards_pages_and_preserves_work_identity(self):
        directory = self.directory()
        directory.mkdir()
        state = directory / "journal.sqlite"
        with Journal(state, FIXTURE) as journal:
            known_result(journal, "r-kept", "w-kept", "report-kept")
            row = journal.record("r-kept")
            row["partial"] = {"bytes": base64.b64encode(b"invalid cross-channel data").decode("ascii")}
            journal.save(row)
        with sqlite3.connect(state) as connection:
            connection.execute("PRAGMA user_version=0")
        with Journal(state, FIXTURE) as journal:
            row = journal.record("r-kept")
            self.assertNotIn("partial", row)
            self.assertEqual((row["receipt"]["orderId"], row["result"]["resultRef"]),
                             ("w-kept", "report-kept"))

    def test_descriptor_refusal_invalidates_cached_projection_without_reopening_work(self):
        directory = self.directory()
        directory.mkdir()
        with Journal(directory / "journal.sqlite", FIXTURE) as journal:
            work_pair = known_result(journal, "r", "w", "report-known")
        plan = [{"action": "result", "requestId": "r"}, {"action": "read", "requestId": "r"}]
        with launch(directory, plan) as (process, trace):
            handshake(process)
            request = envelope(take(process))
            self.assertEqual((request["type"], request["body"]), ("work.result.get", work_pair))
            respond(process, request, 4, "error", {"code": "unknown"})
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(process.stdout.read(), b"")
            self.assertEqual([item["action"] for item in events(trace) if item["event"] == "refusal"],
                             ["result", "read"])
        with Journal(directory / "journal.sqlite", FIXTURE) as journal:
            self.assertNotIn("outcome", journal.summary()[0])
            self.assertEqual(journal.record("r")["receipt"]["stage"], "completed")
            self.assertEqual(journal.record("r")["result"]["resultRef"], "report-known")

    def test_lost_terminal_stop_reconciles_and_reads_two_original_work_pairs(self):
        fixture = {**FIXTURE, "operations": FIXTURE["operations"] + ["work.cancel"]}
        directory = self.directory()
        directory.mkdir()
        with Journal(directory / "journal.sqlite", fixture) as journal:
            pair_a = known_result(journal, "r-a", "w-a", "report-a")
            pair_b = known_result(journal, "r-b", "w-b", "report-b")
        stop = {"action": "cancel", "requestId": "r-a", "cancelId": "late-stop-a"}
        stop_target = {**pair_a, "cancelId": "late-stop-a"}
        with launch(directory, [stop], fixture) as (process, _):
            handshake(process, capabilities=fixture["operations"])
            outgoing = envelope(take(process))
            self.assertEqual((outgoing["type"], outgoing["body"]), ("work.cancel", stop_target))
            process.kill()
            process.wait(timeout=2)

        plan = [{"action": "result", "requestId": "r-a"}, {"action": "read", "requestId": "r-a"},
                {"action": "read", "requestId": "r-b"}]
        with launch(directory, plan, fixture) as (process, trace):
            stop_page = handshake(process, epoch=2, capabilities=fixture["operations"])
            status_page = envelope(take(process))
            self.assertEqual(stop_page["body"]["stops"], [{"type": "work.cancel", "body": stop_target}])
            self.assertEqual(status_page["body"]["queries"], [{"type": "work.status", "body": pair_a}])
            send(process, incoming("sync", 2, page(), epoch=2))
            self.assertEqual(envelope(take(process))["type"], "ready")
            terminal_stop = {"requestId": "r-a", "cancelId": "late-stop-a",
                             "state": "alreadyTerminal", "terminalStage": "completed"}
            seq = respond(process, stop_page, 3, "cancel.receipt", terminal_stop, epoch=2)
            seq = respond(process, status_page, seq, "work.receipt", {
                **pair_a, "revision": "3", "stage": "completed", "cancelRequested": False,
            }, epoch=2)
            send(process, incoming("ready", seq, {"syncId": status_page["body"]["syncId"]},
                                   epoch=2, reply=status_page["id"]))
            outgoing = envelope(take(process))
            self.assertEqual((outgoing["type"], outgoing["body"]), ("work.result.get", pair_a))
            seq = respond(process, outgoing, seq + 1, "work.result", {
                **pair_a, "revision": "3", "outcome": "success", "basis": "withoutWeb",
                "resultRef": "report-a", "evidenceRefs": [],
            }, epoch=2)
            for pair, ref in ((pair_a, "report-a"), (pair_b, "report-b")):
                outgoing = envelope(take(process))
                key = {"target": pair, "kind": "report", "ref": ref}
                self.assertEqual((outgoing["type"], outgoing["body"]), ("work.read", key))
                seq = respond(process, outgoing, seq, "work.content", {
                    **key, "content": {"text": ref},
                }, epoch=2)
            self.assertEqual(process.wait(timeout=1), 0)
            observed = [event["body"]["content"]["text"] for event in events(trace)
                        if event["event"] == "work.content"]
            self.assertEqual(observed, ["report-a", "report-b"])
        with Journal(directory / "journal.sqlite", fixture) as journal:
            row = journal.record("r-a")
            self.assertEqual(row["receipt"]["stage"], "completed")
            self.assertEqual(row["cancellations"]["late-stop-a"]["receipt"], terminal_stop)

    def test_trusted_revocation_mid_page_discards_partial_without_report_event(self):
        directory = self.directory()
        directory.mkdir()
        authority = directory / "authority.json"
        authority.write_bytes(encode({"nowMs": 20, "revoked": []}))
        with Journal(directory / "journal.sqlite", FIXTURE) as journal:
            pair = known_result(journal, "r", "w", "report")
        with launch(directory, [{"action": "read", "requestId": "r"}], authority=authority) as (process, trace):
            handshake(process)
            key = {"target": pair, "kind": "report", "ref": "report"}
            data = encode({"text": "revocation boundary"})
            read = envelope(take(process))
            seq = respond(process, read, 4, "work.content", {
                **key, "pageRequired": {"totalBytes": str(len(data))},
            })
            read = envelope(take(process))
            seq = respond(process, read, seq, "work.content", {
                **key, "page": content_page(read["body"], data, 9),
            })
            read = envelope(take(process))
            self.assertEqual(read["body"]["page"]["offset"], "9")
            updated = directory / "authority.next"
            updated.write_bytes(encode({"nowMs": 40, "revoked": [
                {"grantRef": "grant-count", "grantVersion": "1"},
            ]}))
            updated.replace(authority)
            try:
                send(process, incoming("work.content", seq, {
                    **key, "page": content_page(read["body"], data, len(data)),
                }, reply=read["id"]))
            except BrokenPipeError:
                pass
            self.assertEqual(process.wait(timeout=1), 2)
            self.assertFalse(any(item["event"] == "work.content" for item in events(trace)))
        with Journal(directory / "journal.sqlite", FIXTURE) as journal:
            self.assertTrue(journal.is_revoked())
            self.assertNotIn("partial", journal.record("r"))
            self.assertEqual(journal.record("r")["result"]["outcome"], "success")

    def test_clock_expiry_or_trusted_revocation_precedes_hello(self):
        for mode, state in (
            ("expired", {"nowMs": 10000, "revoked": []}),
            ("revoked", {"nowMs": 100, "revoked": [{"grantRef": "grant-count", "grantVersion": "1"}]}),
        ):
            path = self.directory() / mode
            path.mkdir(parents=True)
            authority = path / "authority.json"
            authority.write_bytes(encode(state))
            with self.subTest(mode=mode), launch(path, [], authority=authority) as (process, _):
                self.assertEqual(process.wait(timeout=1), 2)
                self.assertEqual(process.stdout.read(), b"")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", required=True, type=Path, help="new empty directory for check state")
    args = parser.parse_args()
    ROOT = args.scratch
    ROOT.mkdir(parents=True, exist_ok=False)
    unittest.main(argv=[sys.argv[0]], verbosity=2)
