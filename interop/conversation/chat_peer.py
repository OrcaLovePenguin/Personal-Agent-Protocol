"""Play the other side of one conversation case against a program under test.

This is the work-path peer (../work_path/peer.py) with what a conversation
needs added here: streamed reply parts, paged reads of a long reply, uploads in
parts of the sender's choosing, and records about answers. The work-path files
are imported unchanged.
"""

import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "work_path"))
import peer as base
from peer import Fail, NotTested, Timeout, canonical, check, check_arrived, compact

TEXT_MEDIA = "text/plain; charset=utf-8"
# Set to push reply output with replyTo naming the submission; the text does not say which.
PUSH_REPLY_TO = "PAP_PUSH_REPLY_TO"
# core.md says to back off after busy and sets no number of attempts; the peer listens this long.
BUSY_SECONDS = 10
NO_RECORD = {"admissions": 0, "generations": 0, "orders": [], "executions": 0, "accepted": False,
             "answers": [], "partials": [], "state": None, "cancel": None}
# Records that only grow: what they already show against a case stays against it.
COUNTS, LISTS = ("admissions", "generations", "executions"), ("orders", "answers", "partials")
# A request with no listed expectation must show none of these.
TRACES = ("admissions", "generations", "orders", "executions", "answers", "partials")


def expand(value):
    """{"repeated": s, "times": n} stands for s written n times, to keep long texts readable."""
    if isinstance(value, dict):
        if value.keys() == {"repeated", "times"}:
            return value["repeated"] * value["times"]
        return {key: expand(one) for key, one in value.items()}
    return [expand(one) for one in value] if isinstance(value, list) else value


class Document:
    """The case file as peer.py reads it, with long texts written out."""

    def read_text(self):
        return json.dumps(expand(json.loads((HERE / "cases.json").read_text())))


class Memory(base.Memory):
    def __init__(self):
        super().__init__()
        self.submitted = {}  # requestId -> IDs of the chat.send messages the peer sent
        self.lookups = set()  # IDs of the peer's chat.status messages
        self.streams = {}  # requestId -> what the tested Agent has said so far
        self.sentences = {}  # requestId -> the first chat.send body the peer sent for it
        self.busy = {}  # chat.send body answered busy -> until when a repeat is answered too
        self.uploads = {}  # transferId -> bytes the peer has stored from a tested Host
        self.statused = set()  # transferIds a tested Host has asked about since a lost receipt

    def stream(self, request):
        return self.streams.setdefault(request, {"deltas": {}, "final": None, "stopped": False, "released": False})


def decimal(value, at_least=0):
    return isinstance(value, str) and value.isdecimal() and str(int(value)) == value and int(value) >= at_least


class Connection(base.Connection):
    abandoned = False  # A step left the program waiting; the next restart does not expect tidiness.
    tested_submission = None

    their_max = None  # The tested side's maxBytes, from its hello.
    said = 0  # seq of the peer's last message other than an ack.
    closed_first = False  # The tested side ended the channel while the peer's end was open.

    def check_hello(self, theirs):
        super().check_hello(theirs)
        self.their_max = theirs.get("maxBytes")

    def input_closed(self):
        return self.link.process.stdin.closed if isinstance(self.link, base.Pipes) else False

    def send(self, kind, body, reply=None, corrupt={}):
        if self.input_closed():
            return None  # Nothing reaches a program whose input the peer has ended.
        identifier = super().send(kind, body, reply, corrupt)
        if kind != "ack":
            self.said = self.sent
        if kind == "chat.send":
            self.memory.submitted.setdefault(body["requestId"], set()).add(identifier)
            self.memory.sentences.setdefault(body["requestId"], body)
        if kind == "chat.status":
            self.memory.lookups.add(identifier)
        if self.mine == "agent":
            self.remember_reply(kind, body, reply)
        return identifier

    def remember_reply(self, kind, body, reply):
        """Keep what an unpaged chat.status gets from here on, as the reply changes state."""
        if kind == "chat.accepted":
            self.remember_status(kind, body)
        if kind == "chat.stopped" and body["state"] == "stopped":
            # The stop commits this final before it is acknowledged. Its text is not settled.
            pieces = len(self.memory.stream(body["requestId"])["deltas"])
            self.remember_status("chat.final", {"requestId": body["requestId"], "lastIndex": str(pieces),
                                                "state": "stopped", "text": ""})
        if kind == "error" and body["code"] == "busy":
            for label, identifier in self.labels.items():
                asked, sentence = self.asked.get(label, (None, None))
                if identifier == reply and asked == "chat.send":
                    self.memory.busy[canonical(sentence)] = time.monotonic() + BUSY_SECONDS

    def remember_status(self, kind, body):
        self.memory.answers["chat.status", canonical({"requestId": body["requestId"]})] = (kind, body)

    def send_sync(self, queries):
        super().send_sync(queries)
        self.memory.lookups.update(self.labels[one["as"]] for one in queries if one["type"] == "chat.status")

    def settle(self):
        if not self.abandoned:
            super().settle()

    def finish(self):
        super().finish()
        # A busy, a stop acknowledgment and the like need no ACK, so a Host that left
        # first may never have read them, and what it did not do afterwards shows nothing.
        if self.tested == "host":
            self.check_delivered("Host")

    def expect_refusal(self, codes, retires=False, reply=None):
        super().expect_refusal(codes, retires, reply)
        self.check_delivered("Agent")  # A channel that ended early refuses nothing.

    def check_delivered(self, role):
        if self.closed_first and self.acked < self.said:
            raise NotTested(f"the {role} ended the channel before it acknowledged the last message sent to it")

    # What a tested Agent says about a reply, in whatever order it arrives.

    def next_message(self, seconds=base.WAIT_SECONDS):
        """Check and take in pushed reply output here; answers to a lookup go on to the step."""
        while True:
            message = super().next_message(seconds)
            if message == b"" and not self.input_closed():
                self.closed_first = True
            if message and self.tested == "host" and message["type"] == "chat.send":
                until = self.memory.busy.get(canonical(message["body"]))
                if until:  # The same sentence again after busy: allowed, and answered the same way.
                    if time.monotonic() < until:
                        self.send("error", {"code": "busy"}, message["id"])
                    elif not self.input_closed():
                        return None  # Listened long enough; the case goes on.
                    continue
            if not message or self.tested != "agent":
                return message
            if message["type"] == "chat.stopped" and message["body"].get("state") == "stopped":
                self.memory.stream(message["body"].get("requestId"))["stopped"] = True
            if message["type"] not in ("chat.delta", "chat.final"):
                return message
            if message.get("replyTo") in self.memory.lookups:
                if "page" not in message["body"]:
                    self.check_final(message["body"], pushed=False)
                return message
            self.check_pushed(message)

    def check_pushed(self, message):
        kind, body = message["type"], message["body"]
        request = body.get("requestId")
        check(request in self.memory.submitted, f"{kind}: reply output for a sentence that was never submitted")
        check(message.get("replyTo") in (None, *self.memory.submitted[request]), f"{kind}: wrong replyTo")
        if kind == "chat.final":
            return self.check_final(body, pushed=True)
        check(body.keys() == {"requestId", "index", "text"} and decimal(body["index"], 1)
              and isinstance(body["text"], str), f"bad chat.delta: {compact(body)}")
        stream, index = self.memory.stream(request), int(body["index"])
        if index in stream["deltas"]:
            check(stream["deltas"][index] == body["text"], f"two texts for delta {index}")
            return
        check(not stream["released"], "a delta first produced after the stop: the generator is still running")
        if not stream["stopped"]:  # What may still arrive after a stop is not settled.
            final = stream["final"]
            # Pieces already queued may follow a final that a lookup returned first.
            check(not final or index <= int(final["lastIndex"]), f"delta {index} is beyond the final's lastIndex")
            check(index == len(stream["deltas"]) + 1, f"delta {index} follows delta {len(stream['deltas'])}")
        stream["deltas"][index] = body["text"]

    def check_final(self, body, pushed):
        content = body.keys() - {"requestId", "lastIndex", "state"}
        check(len(body) == 4 and content in ({"text"}, {"pageRequired"}) and decimal(body["lastIndex"])
              and body["state"] in ("completed", "stopped", "failed"), f"bad chat.final: {compact(body)}")
        # A case may leave the content open, never its shape. input.md:66-69: text is a string,
        # pageRequired holds totalBytes alone. Its trace (input.md:203) writes that count as a
        # decimal string, whose canonical form is core.md:24. The page variant is read_page's.
        notice = body.get("pageRequired")
        check(isinstance(body["text"], str) if "text" in body else
              isinstance(notice, dict) and notice.keys() == {"totalBytes"} and decimal(notice["totalBytes"]),
              f"bad chat.final content: {compact(body)[:200]}")
        stream = self.memory.stream(body["requestId"])
        check(not stream["stopped"] or body["state"] == "stopped", "another final state after the stop")
        sent, last = len(stream["deltas"]), int(body["lastIndex"])
        if body["state"] != "stopped":  # What a stopped final counts is not settled.
            check(last >= sent and (not pushed or last == sent), f"lastIndex {last} after {sent} delta(s)")
        first = stream["final"]
        if not first:
            stream["final"] = body
            return
        check((body["state"], body["lastIndex"]) == (first["state"], first["lastIndex"]),
              "the final changed its state or lastIndex")
        sizes = {int(one["pageRequired"]["totalBytes"]) if "pageRequired" in one
                 else len(one["text"].encode()) for one in (first, body)}
        check(len(sizes) == 1 and ("text" not in body or "text" not in first or body["text"] == first["text"]),
              "the final changed its content")

    # Step kinds that only a conversation needs.

    def play(self, step):
        if not self.memory.applies(step):
            return
        for name in ("stream", "pages", "upload", "oneOf", "seal"):
            if name in step:
                getattr(self, f"play_{name.lower()}")(step)
                break
        else:
            if "retryOn" in step and self.mine == "host":
                self.poll_past(step)
            super().play(step)
        self.abandoned = step.get("abandon", False)

    def poll_past(self, step):
        """Ask again while the Agent answers that the reply is still being generated."""
        deadline = time.monotonic() + base.WAIT_SECONDS
        while time.monotonic() < deadline:
            message = self.expect()
            if message["type"] != step["retryOn"] or message.get("replyTo") != self.labels[step["re"]]:
                self.held = message
                return
            sentence = self.memory.sentences[self.requests[step["re"]][1]["requestId"]]
            self.variables.match(sentence, message["body"], step["retryOn"])
            time.sleep(0.05)
            self.labels[step["re"]] = self.send(*self.requests[step["re"]])
        raise Timeout(f"still {step['retryOn']}: the reply never finished")

    def play_stream(self, step):
        """One whole reply: the peer says it in parts, or waits until a tested Agent has."""
        plan = self.variables.fill(step["stream"])
        request, state, text = plan["request"], plan.get("state", "completed"), plan["text"]
        if self.mine == "host":
            if plan.get("noFinal"):
                return  # Only the mirror gets here: nothing to wait for.
            deadline = time.monotonic() + base.WAIT_SECONDS
            while not self.memory.stream(request)["final"]:
                check_arrived(time.monotonic() < deadline, "timed out waiting for the pushed final")
                message = self.next_message(base.QUIET_SECONDS)
                check(message != b"", "channel closed before the final")
                check(not message, f"expected reply output, got {message and message['type']}")
            final = self.memory.streams[request]["final"]
            check(final["state"] == state, f"final state {final['state']}, expected {state}")
            if state == "completed":
                said = final.get("text")
                if said is None:
                    said = int(final["pageRequired"]["totalBytes"])
                    text = len(text.encode())
                check(said == text, "the final does not carry the expected answer")
            return
        reply = self.tested_submission if os.environ.get(PUSH_REPLY_TO) else None
        parts = plan.get("parts", [])
        for index, part in enumerate(parts, 1):
            if index in plan.get("omit", []):
                continue
            for _ in range(2 if index in plan.get("repeat", []) else 1):
                self.send("chat.delta", {"requestId": request, "index": str(index), "text": part}, reply)
        final = {"requestId": request, "lastIndex": str(len(parts)), "state": state}
        if plan.get("paged"):
            final["pageRequired"] = {"totalBytes": str(len(text.encode()))}
        else:
            final["text"] = text
        self.memory.answers["chat.status", canonical({"requestId": request})] = ("chat.final", final)
        if not plan.get("noFinal"):
            self.send("chat.final", final, reply)
            if "late" in plan:  # The Host has to ignore a piece that follows the final.
                self.send("chat.delta", {"requestId": request, "index": str(len(parts) + 1), "text": plan["late"]}, reply)

    def play_seal(self, step):
        """Let queued pieces arrive; a piece first seen after this comes from a live generator."""
        if self.mine == "host":
            self.expect_silence(base.QUIET_SECONDS)
            self.memory.stream(self.variables.fill(step["seal"]))["released"] = True

    def play_receive(self, step):
        super().play_receive(step)
        if self.tested == "host" and step["type"] == "chat.send" and "as" in step:
            self.tested_submission = self.labels.get(step["as"])

    def play_pages(self, step):
        """Read, or serve, a long reply page by page from offset zero."""
        plan = self.variables.fill(step["pages"])
        request, whole = plan["request"], plan["text"].encode()
        limit, count = plan.get("limit", 1024), plan.get("count")
        offset = done = 0
        while (count is None or done < count) and (offset < len(whole) or not done):
            if self.mine == "host":
                offset = self.read_page(request, whole, offset, limit)
            else:
                offset = self.serve_page(request, whole, offset, plan.get("lastIndex", "0"), plan.get("state", "completed"))
            done += 1
        if plan.get("dropNext"):
            if self.mine == "agent":
                self.page_request(request, offset)  # Never answered.
            else:  # Only the mirror gets here: ask once more.
                self.send("chat.status", {"requestId": request, "page": {"offset": str(offset), "limitBytes": limit}})

    def read_page(self, request, whole, offset, limit):
        sent = self.send("chat.status", {"requestId": request, "page": {"offset": str(offset), "limitBytes": limit}})
        message = self.expect("chat.final")
        body, stream = message["body"], self.memory.stream(request)
        check(message.get("replyTo") == sent, "chat.final: wrong or missing replyTo")
        final = stream["final"] or body  # Only the mirror reads pages without having seen the final.
        check(body.keys() == {"requestId", "lastIndex", "state", "page"}
              and (body["requestId"], body["lastIndex"], body["state"])
              == (request, final["lastIndex"], final["state"]), f"page disagrees with the final: {compact(body)[:200]}")
        page = body["page"]
        data = base64.b64decode(page.get("bytes", ""), validate=True)
        expected = whole[offset:offset + limit]
        check(page.keys() == {"offset", "nextOffset", "totalBytes", "bytes"}
              and (page["offset"], page["totalBytes"]) == (str(offset), str(len(whole)))
              and data == expected and page["nextOffset"] == str(offset + len(data)),
              f"wrong page at offset {offset}: {len(data)} byte(s), nextOffset {page.get('nextOffset')}")
        return offset + len(data)

    def page_request(self, request, offset):
        """Take a tested Host's next page request; other read-only questions are answered."""
        while True:
            message = self.expect()
            if message["type"] == "chat.status" and "page" in message["body"]:
                break
            check(self.answer_if_extra(message), f"expected a paged chat.status, got {message['type']}")
        body = message["body"]
        page = body["page"]
        check(body.keys() == {"requestId", "page"} and body["requestId"] == request
              and page.keys() == {"offset", "limitBytes"} and type(page["limitBytes"]) is int
              and page["limitBytes"] > 0, f"bad paged chat.status: {compact(body)}")
        check(page["offset"] == str(offset), f"page requested at offset {page['offset']}, expected {offset}")
        return message

    def serve_page(self, request, whole, offset, last, state):
        message = self.page_request(request, offset)
        # input.md: the longest prefix that fits limitBytes and the whole encoded envelope.
        room = min(self.fixture["maxBytes"], self.their_max or self.fixture["maxBytes"])
        size = min(message["body"]["page"]["limitBytes"], len(whole) - offset, room)
        while True:
            data = whole[offset:offset + size]
            page = {"offset": str(offset), "nextOffset": str(offset + size), "totalBytes": str(len(whole)),
                    "bytes": base64.b64encode(data).decode()}
            body = {"requestId": request, "lastIndex": last, "state": state, "page": page}
            if len(self.envelope("chat.final", body, message["id"])) <= room:
                break
            size -= 1
            check(size > 0, f"maxBytes {room} leaves no room for a page")
        self.send("chat.final", body, message["id"])
        return offset + size

    def envelope(self, kind, body, reply):
        """The bytes the next send() puts on the wire."""
        return compact({"v": 1, "channel": self.channel, "epoch": self.epoch, "seq": str(self.sent + 1),
                        "id": f"peer-{self.sent + 1}", "type": kind, "body": body, "replyTo": reply})

    def play_upload(self, step):
        """Move whole transfers: the peer sends them, or takes a Host's in any part sizes."""
        plan = self.variables.fill(step["upload"])
        if self.mine == "host":
            for item in plan["items"]:
                self.send_transfer(plan, item)
        else:
            self.take_transfers(plan)

    def send_transfer(self, plan, item):
        raw, key = item["content"].encode(), {"requestId": plan["request"], "transferId": item["id"]}
        receipt = lambda offset, state: dict(key, nextOffset=str(offset), state=state)
        start = 0
        if plan.get("resume"):  # Only the mirror resumes here: ask where the Agent got to.
            sent = self.send("transfer.status", key)
            message = self.expect("transfer.receipt")
            check(message.get("replyTo") == sent, "transfer.receipt: wrong or missing replyTo")
            start = int(message["body"]["nextOffset"])
        else:
            self.ask_transfer("transfer.open", dict(
                key, manifestRef=plan["inputRef"], inputVersion=plan["version"], totalBytes=str(len(raw)),
                mediaType=item["mediaType"], sha256=hashlib.sha256(raw).hexdigest()), receipt(0, "receiving"))
        for offset in range(start, len(raw), 2048):
            chunk = raw[offset:offset + 2048]
            part = dict(key, offset=str(offset), bytes=base64.b64encode(chunk).decode())
            if plan.get("loseFirstReceipt"):
                self.send("transfer.part", part)
                return
            self.ask_transfer("transfer.part", part, receipt(offset + len(chunk), "receiving"))
        self.ask_transfer("transfer.commit", key, receipt(len(raw), "committed"))

    def ask_transfer(self, kind, body, expected):
        sent = self.send(kind, body)
        message = self.expect("transfer.receipt")
        check(message.get("replyTo") == sent, "transfer.receipt: wrong or missing replyTo")
        check(message["body"] == expected, f"transfer.receipt {compact(message['body'])}, expected {compact(expected)}")

    def take_transfers(self, plan):
        items = {item["id"]: item for item in plan["items"]}
        stored = self.memory.uploads
        deadline = time.monotonic() + base.WAIT_SECONDS
        while not all(stored.get(one, {}).get("state") == "committed" for one in items):
            check_arrived(time.monotonic() < deadline, "timed out waiting for the transfers to be committed")
            message = self.expect()
            kind, body = message["type"], message["body"]
            if kind == "chat.send":  # Early admission is the Agent's to refuse; the Host may then go on.
                self.send("error", {"code": "gap"}, message["id"])
                continue
            if not kind.startswith("transfer."):
                check(self.answer_if_extra(message), f"expected a transfer message, got {kind}")
                continue
            item = items.get(body.get("transferId"))
            check(item and body.get("requestId") == plan["request"], f"{kind} for an unprepared transfer")
            raw, one = item["content"].encode(), stored.get(item["id"])
            check(self.ready_sent or kind == "transfer.status", f"{kind} arrived before ready")
            if kind == "transfer.open":
                check(body == {"requestId": plan["request"], "transferId": item["id"], "manifestRef": plan["inputRef"],
                               "inputVersion": plan["version"], "totalBytes": str(len(raw)),
                               "mediaType": body.get("mediaType"), "sha256": hashlib.sha256(raw).hexdigest()}
                      and (item["mediaType"] != TEXT_MEDIA or body["mediaType"] == TEXT_MEDIA),
                      f"transfer.open does not describe the content: {compact(body)}")
                one = stored.setdefault(item["id"], {"next": 0, "state": "receiving", "request": plan["request"],
                                                    "parts": {}})
            check(one, f"{kind} before transfer.open")
            if kind == "transfer.part":
                offset, data = int(body["offset"]), base64.b64decode(body["bytes"], validate=True)
                check(not plan.get("resume") or item["id"] in self.memory.statused,
                      "a part was sent after a lost receipt without transfer.status first")
                check(data and offset <= one["next"] and raw[offset:offset + len(data)] == data,
                      f"transfer.part at {offset} leaves a hole or changes bytes")
                check(offset == one["next"] or one["parts"].get(offset) == len(data),
                      f"transfer.part at {offset} rewrites stored bytes with another boundary")
                one["parts"][offset] = len(data)
                one["next"] = max(one["next"], offset + len(data))
                if plan.get("loseFirstReceipt"):
                    self.remember_transfer(item["id"], one)
                    return
            if kind == "transfer.commit":
                check(one["next"] == len(raw), "commit before all bytes were sent")
                one["state"] = "committed"
            if kind == "transfer.status":
                self.memory.statused.add(item["id"])
            check(kind != "transfer.cancel", "the transfer was cancelled")
            self.send("transfer.receipt", self.remember_transfer(item["id"], one), message["id"])

    def remember_transfer(self, identifier, one):
        key = {"requestId": one["request"], "transferId": identifier}
        receipt = dict(key, nextOffset=str(one["next"]), state=one["state"])
        self.memory.answers["transfer.status", canonical(key)] = ("transfer.receipt", receipt)
        return receipt

    def answer_extra(self, kind, body, reply):
        super().answer_extra(kind, body, reply)
        if kind == "transfer.status":
            self.memory.statused.add(body.get("transferId"))

    def play_oneof(self, step):
        """The text allows either of two replies; a later step may depend on which came."""
        if self.mine == "agent":
            chosen = step["oneOf"][0]
            self.send(chosen["type"], self.variables.fill(chosen["body"]), self.labels[step["re"]])
            return
        message = self.expect()
        check(message.get("replyTo") == self.labels[step["re"]], f"{message['type']}: wrong or missing replyTo")
        for number, choice in enumerate(step["oneOf"]):
            if message["type"] == choice["type"] and (message["type"] != "error"
                                                      or message["body"].get("code") == choice["body"]["code"]):
                self.variables.match(choice["body"], message["body"], choice["type"],
                                     optional=choice.get("optional", ()))
                if number:
                    self.memory.skipped.add(step["skips"])
                return
        raise Fail(f"unexpected {message['type']} {compact(message['body'])}")


class Case(base.Case):
    def __init__(self, case, fixture, tested, command, workspace):
        super().__init__(case, fixture, tested, command, workspace)
        removed = case.get("without", [])
        self.fixture["operations"] = [one for one in self.fixture["operations"] if one not in removed]
        self.context.write_text(json.dumps(self.fixture))

    def run(self):
        try:
            super().run()
        except Timeout as silence:
            # Silence alone is no verdict, but the records may already show what the case forbids.
            try:
                self.check_records(ended=False)
            except Fail as shown:
                raise Fail(f"{silence}; meanwhile {shown}") from None
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass  # No readable records, so nothing is shown either way.
            raise

    def check_records(self, ended=True):
        """Read the tested program's own records; nothing here is derived from the wire.

        Before the case has ended only what cannot be taken back is judged."""
        done = subprocess.run(self.adapter("records"), capture_output=True, timeout=base.WAIT_SECONDS)
        check(done.returncode == 0, f"records command failed: {done.stderr.decode()[-300:]}")
        entries = {}
        for entry in json.loads(done.stdout)["requests"]:
            check(entry["requestId"] not in entries, f"records: {entry['requestId']} is listed twice")
            entries[entry["requestId"]] = entry
        wanted = dict({"$request": self.case["records"][self.tested]},
                      **self.case.get("others", {}).get(self.tested, {}))
        for name, expected in wanted.items():
            request = self.variables.get(name)
            if not ended and request is None:
                return  # Nobody has named this request yet, so no record can be told apart.
            entry = dict(NO_RECORD, **entries.pop(request, {}))
            for member, value in expected.items():
                if ended:
                    self.check_member(f"records[{name}].{member}", value, entry[member])
                else:
                    self.check_shown(f"records[{name}].{member}", member, value, entry[member])
        for entry in entries.values():
            check(not any(entry.get(name) for name in TRACES),
                  f"records: another request has an admission, work or answer: {compact(entry)[:300]}")

    def check_shown(self, where, member, expected, actual):
        if member in COUNTS:
            most = max(expected["oneOf"]) if isinstance(expected, dict) else expected
            check(actual <= most, f"{where}: expected at most {most}, got {actual}")
        elif member in LISTS and isinstance(expected, list):
            expected = [self.variables.get(one, one) if isinstance(one, str) else one for one in expected]
            check(len(actual) <= len(expected) and all(one in expected for one in actual),
                  f"{where}: shows what the case never allows: {compact(actual)[:200]}")
        elif member in LISTS:
            self.check_member(where, expected, actual)

    def check_member(self, where, expected, actual):
        if isinstance(expected, dict) and "oneOf" in expected:
            check(actual in expected["oneOf"], f"{where}: expected one of {expected['oneOf']}, got {actual!r}")
        elif isinstance(expected, dict) and "prefixesOf" in expected:
            check(all(expected["prefixesOf"].startswith(one) for one in actual),
                  f"{where}: unfinished text shown that is not the start of the answer: {actual}")
        else:
            self.variables.match(expected, actual, where)


base.CASES = Document()
base.Memory, base.Connection, base.Case = Memory, Connection, Case
# chat.stop and chat.stopped consume no data credit (core.md, flow control).
base.NO_CREDIT |= {"chat.stop", "chat.stopped"}

def main():
    """peer.py's command line, with the push setting named in a Host's result line."""
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output):
            status = base.main()
    except SystemExit:
        print(output.getvalue(), end="")
        raise
    line = output.getvalue().rstrip()
    if "host" in sys.argv:
        setting = "with" if os.environ.get(PUSH_REPLY_TO) else "without"
        line += f" [reply output pushed {setting} replyTo; {PUSH_REPLY_TO} sets it]"
    print(line)
    return status


if __name__ == "__main__":
    sys.exit(main())
