"""Controlled Host checks. Wire fragments inject faults and observations, with no Agent worker."""

import argparse
from contextlib import contextmanager
import copy
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
import unittest

from pap_host import FIXTURE, Host, Journal, authority_reader, run_in_process, validate_fixture
from pap_wire import BOOT, Clock, Failure, InProcess, Pipe, Session, decode, encode, envelope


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
