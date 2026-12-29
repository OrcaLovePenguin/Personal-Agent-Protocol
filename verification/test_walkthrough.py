"""Synthetic positive and negative traces for the offline walkthrough checker."""

import json
import unittest

from .walkthrough import check_markdown


class WalkthroughTest(unittest.TestCase):
    def test_recovers_original_order_without_second_submission(self):
        evidence = check_markdown(_markdown(_example()))
        self.assertEqual(evidence["submissionEnvelopes"], 1)
        self.assertEqual(evidence["droppedReceipt"], "a6")
        self.assertEqual(evidence["orderId"], "order-x")
        self.assertEqual(evidence["report"], "Word count: 2.")

    def test_rejects_different_recovered_order(self):
        trace = _example()
        _find(trace, "a9")["body"]["orderId"] = "order-y"
        with self.assertRaisesRegex(ValueError, "recovery did not advance the original order"):
            check_markdown(_markdown(trace))

    def test_rejects_ready_for_retired_epoch(self):
        trace = _example()
        _find(trace, "a10")["epoch"] = "4"
        with self.assertRaisesRegex(ValueError, "epoch mismatch"):
            check_markdown(_markdown(trace))

    def test_rejects_ready_referencing_old_sync(self):
        trace = _example()
        _find(trace, "a10")["replyTo"] = "h2"
        with self.assertRaisesRegex(ValueError, "earlier opposite-direction request"):
            check_markdown(_markdown(trace))

    def test_rejects_resend_after_reconnect(self):
        trace = _example()
        message = _find(trace, "h9")
        message.update(type="chat.send", body=_input())
        with self.assertRaisesRegex(ValueError, "second dispatch"):
            check_markdown(_markdown(trace))

    def test_rejects_work_without_grant(self):
        with self.assertRaisesRegex(ValueError, "outside fixture grant: work.submit"):
            check_markdown(_markdown(_example()), grants=set(_OPERATIONS) - {"work.submit"})

    def test_rejects_work_without_negotiated_capability(self):
        trace = _example()
        _find(trace, "a1")["body"]["offer"].remove("work.submit")
        with self.assertRaisesRegex(ValueError, "not negotiated: work.submit"):
            check_markdown(_markdown(trace))

    def test_rejects_wrong_content_reference_and_payload(self):
        for changes, message in (
            ({"ref": "other"}, "content response changed"),
            ({"content": {"text": "Word count: 5."}}, "expected local report"),
        ):
            with self.subTest(changes=changes):
                trace = _example()
                _find(trace, "a12")["body"].update(changes)
                with self.assertRaisesRegex(ValueError, message):
                    check_markdown(_markdown(trace))

    def test_rejects_using_order_id_host_never_received(self):
        trace = _example()
        _find(trace, "h7")["body"]["queries"][0]["body"]["orderId"] = "order-x"
        with self.assertRaisesRegex(ValueError, "request-only status recovery"):
            check_markdown(_markdown(trace))

    def test_ack_is_not_work_receipt(self):
        trace = _example()
        trace.remove(_find(trace, "a6"))
        with self.assertRaisesRegex(ValueError, "drop must close original channel at first receipt"):
            check_markdown(_markdown(trace))

    def test_rejects_directional_sequence_gap(self):
        trace = _example()
        _find(trace, "a10")["seq"] = "7"
        with self.assertRaisesRegex(ValueError, "noncontiguous directional sequence"):
            check_markdown(_markdown(trace))

    def test_rejects_duplicate_json_members(self):
        markdown = _markdown(_example()).replace('"v": 1', '"v": 1, "v": 1', 1)
        with self.assertRaisesRegex(ValueError, "duplicate member v"):
            check_markdown(markdown)


_OPERATIONS = (
    "input.prepare", "chat.send", "work.submit", "work.status", "work.result.get", "work.read",
)


def _find(messages, id):
    return next(message for message in messages if message["id"] == id)


def _markdown(messages):
    # Neither headings nor other fenced languages participate in the trace.
    return "# Unrelated heading\n\n```text\ninvalid JSON\n```\n\n```jsonl\n" + "\n".join(
        json.dumps(message) for message in messages
    ) + "\n```\n"


def _example():
    trace = []
    target = {"requestId": "request-x", "orderId": "order-x"}
    report = {"target": target, "kind": "report", "ref": "report-x"}

    def send(epoch, seq, id, kind, body, reply=None):
        envelope = dict(v=1, channel=f"channel-{epoch}", epoch=str(epoch), seq=str(seq), id=id, type=kind, body=body)
        if reply:
            envelope["replyTo"] = reply
        trace.append(envelope)

    send(4, 1, "a1", "hello", _hello("agent"))
    send(4, 1, "h1", "hello", _hello("app"))
    send(4, 2, "a2", "sync", _sync("initial-a"))
    send(4, 2, "h2", "sync", _sync("initial-h"))
    send(4, 3, "a3", "ready", {"syncId": "initial-h"}, "h2")
    send(4, 3, "h3", "ready", {"syncId": "initial-a"}, "a2")
    send(4, 4, "h4", "input.prepare", {**_input(), "intent": "work", "content": {"text": "two words"}, "attachments": []})
    send(4, 4, "a4", "input.prepared", _input(), "h4")
    send(4, 5, "h5", "chat.send", _input())
    send(4, 5, "a5", "ack", {"through": "5", "creditBytes": 8192})
    send(4, 6, "a6", "work.receipt", _receipt(target, "1", "accepted"), "h5")

    send(5, 1, "a7", "hello", _hello("agent"))
    send(5, 1, "h6", "hello", _hello("app"))
    send(5, 2, "a8", "sync", _sync("recover-a"))
    query = {"type": "work.status", "body": {"requestId": "request-x"}}
    send(5, 2, "h7", "sync", _sync("recover-h", query))
    send(5, 3, "h8", "ready", {"syncId": "recover-a"}, "a8")
    send(5, 3, "a9", "work.receipt", _receipt(target, "3", "completed"), "h7")
    send(5, 4, "a10", "ready", {"syncId": "recover-h"}, "h7")
    send(5, 4, "h9", "work.result.get", dict(target))
    send(5, 5, "a11", "work.result", {
        **target, "revision": "3", "outcome": "success", "basis": "withoutWeb",
        "resultRef": "report-x", "evidenceRefs": [],
    }, "h9")
    send(5, 5, "h10", "work.read", report)
    send(5, 6, "a12", "work.content", {**report, "content": {"text": "Word count: 2."}}, "h10")
    return trace


def _hello(role):
    return {
        "role": role, "offer": list(_OPERATIONS) if role == "agent" else [],
        "want": list(_OPERATIONS) if role == "app" else [], "maxBytes": 4096, "windowBytes": 8192,
    }


def _sync(id, query=None):
    return {
        "syncId": id, "page": "1", "last": True, "revocations": [], "stops": [],
        "queries": [query] if query else [], "cursors": [],
    }


def _input():
    return {"requestId": "request-x", "inputRef": "input-x", "inputVersion": "1"}


def _receipt(target, revision, stage):
    return {**target, "revision": revision, "stage": stage, "cancelRequested": False}


if __name__ == "__main__":
    unittest.main()
