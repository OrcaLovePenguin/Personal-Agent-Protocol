"""Multi-attachment input, formal work results and same-order follow-up."""
import base64
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .wire import Peer, WireError, exchange


OPERATIONS = [
    "input.prepare", "transfer.open", "transfer.part", "transfer.commit",
    "transfer.status", "chat.send", "work.submit", "work.status",
    "work.result.get", "work.read", "work.followup", "work.followup.status",
]

WORK_INPUT = {"requestId": "compare", "inputRef": "compare-input", "inputVersion": "1"}
QUESTION_INPUT = {"requestId": "details", "inputRef": "details-input", "inputVersion": "1"}

# The Host owns the two source objects. The Agent receives them over PAP.
SOURCES = {
    "monday": "Monday dispatch\n北館|4\n南館|3\n".encode(),
    "tuesday": "Tuesday dispatch\n北館|8\n南館|2\n".encode(),
}
PROMPT = "請比較兩日的出貨總量並引用來源。 Compare shipment totals by day."
QUESTION = "Which site contributed the most to the increase? 請引用原始資料。"


def request(peer, operation, body, expected):
    reply = peer.request(operation, body)
    assert reply["type"] == expected, reply
    return reply["body"]


def expect_error(peer, operation, body, code):
    result = request(peer, operation, body, "error")
    assert result == {"code": code}, result
    return result


def transfer_key(name):
    return {"requestId": WORK_INPUT["requestId"], "transferId": name}


def part(name, offset, data):
    return {**transfer_key(name), "offset": str(offset),
            "bytes": base64.b64encode(data).decode("ascii")}


def read(peer, target, kind, ref, **scope):
    body = {"target": target, "kind": kind, "ref": ref, **scope}
    answer = request(peer, "work.read", body, "work.content")
    assert answer == {**body, "content": answer["content"]}
    return answer["content"]


def lose_reply(peer, operation, body):
    old = peer.channel, peer.epoch
    peer.send(operation, body)
    try:
        received = peer.recv()
    except WireError:
        peer.reconnect()
    else:
        raise AssertionError(f"Unexpected reply on failed binding: {received}")
    assert (peer.channel, peer.epoch) != old


def input_host(peer: Peer) -> dict:
    return host(peer, "transfer")


def work_host(peer: Peer) -> dict:
    return host(peer, "work")


def followup_host(peer: Peer) -> dict:
    return host(peer, "followup")


def host(peer, loss):
    peer.open([], OPERATIONS, {})
    assert all(peer.supports(operation) for operation in OPERATIONS)
    manifest = {
        **WORK_INPUT, "intent": "work", "content": {"text": PROMPT},
        "attachments": [{"kind": "attachment", "transferId": name} for name in SOURCES],
    }
    assert request(peer, "input.prepare", manifest, "input.prepared") == WORK_INPUT
    for name, data in SOURCES.items():
        opened = {**transfer_key(name), "manifestRef": WORK_INPUT["inputRef"],
                  "inputVersion": WORK_INPUT["inputVersion"], "totalBytes": str(len(data)),
                  "mediaType": "text/plain; charset=utf-8",
                  "sha256": hashlib.sha256(data).hexdigest()}
        assert request(peer, "transfer.open", opened, "transfer.receipt") == {
            **transfer_key(name), "state": "receiving", "nextOffset": "0",
        }

    # Split inside the multibyte 北 in the first attachment.
    data = SOURCES["monday"]
    split = data.index("北".encode()) + 1
    first = part("monday", 0, data[:split])
    partial = {**transfer_key("monday"), "nextOffset": str(split), "state": "receiving"}
    if loss == "transfer":
        lose_reply(peer, "transfer.part", first)
    else:
        assert request(peer, "transfer.part", first, "transfer.receipt") == partial
    assert request(peer, "transfer.status", transfer_key("monday"), "transfer.receipt") == partial
    assert request(peer, "transfer.part", first, "transfer.receipt") == partial
    expect_error(peer, "transfer.part", part("monday", 0, b"x" * split), "conflict")
    expect_error(peer, "transfer.part", part("monday", split + 1, data[split + 1:]), "gap")
    expect_error(peer, "transfer.commit", transfer_key("monday"), "gap")
    expect_error(peer, "chat.send", WORK_INPUT, "gap")
    expect_error(peer, "work.status", {"requestId": WORK_INPUT["requestId"]}, "unknown")
    assert request(peer, "transfer.status", transfer_key("monday"), "transfer.receipt") == partial

    for name, offset in (("monday", split), ("tuesday", 0)):
        data = SOURCES[name]
        for start in range(offset, len(data), 6):
            receipt = request(peer, "transfer.part", part(name, start, data[start:start + 6]),
                              "transfer.receipt")
            assert receipt == {**transfer_key(name), "state": "receiving",
                               "nextOffset": str(min(start + 6, len(data)))}
        receipt = request(peer, "transfer.commit", transfer_key(name), "transfer.receipt")
        assert receipt == {**transfer_key(name), "state": "committed",
                           "nextOffset": str(len(data))}

    refuse_wrong_digest(peer, SOURCES["monday"])

    if loss == "work":
        lose_reply(peer, "chat.send", WORK_INPUT)
        work = request(peer, "work.status", {"requestId": WORK_INPUT["requestId"]}, "work.receipt")
    else:
        work = request(peer, "chat.send", WORK_INPUT, "work.receipt")
    # A repeat of the admitted submission returns the original receipt.
    assert request(peer, "chat.send", WORK_INPUT, "work.receipt") == work
    assert work == {"requestId": "compare", "orderId": "order-1", "revision": "2",
                    "stage": "completed", "cancelRequested": False}
    target = {field: work[field] for field in ("requestId", "orderId")}
    assert request(peer, "work.status", target, "work.receipt") == work
    result = request(peer, "work.result.get", target, "work.result")
    assert result == {**target, "revision": "2", "outcome": "success", "basis": "withoutWeb",
                      "resultRef": "order-1/report",
                      "evidenceRefs": ["order-1/source/monday", "order-1/source/tuesday"]}
    report = read(peer, target, "report", result["resultRef"])
    assert report == {"text": "Monday: 7 [order-1/source/monday]\n"
                              "Tuesday: 10 [order-1/source/tuesday]\nNet increase: 3."}
    for name, ref in zip(SOURCES, result["evidenceRefs"]):
        raw = SOURCES[name].decode()
        assert read(peer, target, "evidence", ref) == {
            "title": raw.splitlines()[0], "excerpt": raw,
        }

    manifest = {**QUESTION_INPUT, "intent": "followup",
                "content": {"text": QUESTION}, "attachments": []}
    assert request(peer, "input.prepare", manifest, "input.prepared") == QUESTION_INPUT
    followup = {**QUESTION_INPUT, "target": target}
    lookup = {"requestId": QUESTION_INPUT["requestId"], "target": target}
    if loss == "followup":
        lose_reply(peer, "work.followup", followup)
        answer = request(peer, "work.followup.status", lookup, "work.followup.receipt")
    else:
        answer = request(peer, "work.followup", followup, "work.followup.receipt")
    assert request(peer, "work.followup", followup, "work.followup.receipt") == answer
    assert answer == {**lookup, "revision": "2", "stage": "answered",
                      "answerRef": "order-1/answer/details"}
    content = read(peer, target, "answer", answer["answerRef"],
                   followupRequestId=QUESTION_INPUT["requestId"])
    assert content == {"text": "北館 increased by 4 [order-1/source/monday; order-1/source/tuesday]."}
    expect_error(peer, "work.read", {"target": target, "kind": "answer", "ref": answer["answerRef"],
                                   "followupRequestId": "unrelated"}, "unknown")

    absent = {"requestId": "absent", "orderId": "absent"}
    hidden = expect_error(peer, "work.result.get", target, "unknown")
    missing = expect_error(peer, "work.result.get", absent, "unknown")
    assert hidden == missing
    expect_error(peer, "work.read",
                 {"target": target, "kind": "report", "ref": result["resultRef"]}, "unknown")
    expect_error(peer, "work.followup.status", lookup, "unknown")
    return {"resumed_byte_offset": split, "work": work, "result": result, "report": report,
            "answer": content, "hidden_and_missing_result": hidden}


def refuse_wrong_digest(peer, data):
    """A complete transfer whose bytes miss the declared SHA-256 never commits."""
    prepared = {"requestId": "damaged", "inputRef": "damaged-input", "inputVersion": "1"}
    manifest = {**prepared, "intent": "work", "content": {"text": PROMPT},
                "attachments": [{"kind": "attachment", "transferId": "damaged"}]}
    assert request(peer, "input.prepare", manifest, "input.prepared") == prepared
    key = {"requestId": "damaged", "transferId": "damaged"}
    opened = {**key, "manifestRef": "damaged-input", "inputVersion": "1",
              "totalBytes": str(len(data)), "mediaType": "text/plain; charset=utf-8",
              "sha256": "0" * 64}
    request(peer, "transfer.open", opened, "transfer.receipt")
    body = {**key, "offset": "0", "bytes": base64.b64encode(data).decode("ascii")}
    request(peer, "transfer.part", body, "transfer.receipt")
    expect_error(peer, "transfer.commit", key, "invalid")


def compute_report(attachments, order_id):
    evidence = {}
    tables = {}
    report_lines = []
    for name, data in attachments:
        source = data.decode("utf-8")
        title, *rows = source.splitlines()
        by_location = {}
        for row in rows:
            location, amount = row.split("|")
            by_location[location] = int(amount)
        tables[name] = by_location
        ref = f"{order_id}/source/{name}"
        evidence[ref] = {"title": title, "excerpt": source}
        report_lines.append(f"{title.split()[0]}: {sum(by_location.values())} [{ref}]")
    earlier, later = tables.values()
    report_lines.append(f"Net increase: {sum(later.values()) - sum(earlier.values())}.")
    return {"text": "\n".join(report_lines)}, evidence, tables


def save(path, state):
    staging = path.with_suffix(".new")
    staging.write_text(json.dumps(state), encoding="utf-8")
    staging.replace(path)


def input_agent(peer: Peer) -> dict:
    return agent(peer, "transfer")


def work_agent(peer: Peer) -> dict:
    return agent(peer, "work")


def followup_agent(peer: Peer) -> dict:
    return agent(peer, "followup")


def agent(peer, loss):
    peer.open(OPERATIONS, [], {})
    with TemporaryDirectory(prefix="pap-report-") as directory:
        return serve(peer, Path(directory) / "ledger.json", loss)


def serve(peer, path, loss):
    state = {"manifests": {}, "transfers": {}, "orders": {}, "questions": {},
             "work_runs": 0, "answer_runs": 0}
    visible = True
    dropped = None
    while True:
        msg = peer.recv()
        operation, body = msg["type"], msg["body"]
        assert peer.accepts(operation), operation
        if operation in ("chat.send", "work.followup"):
            assert visible
            if operation == "chat.send":
                assert peer.accepts("work.submit")
            outcome = admit(state, path, operation, body)
        else:
            outcome = apply(state, visible, operation, body)
        save(path, state)

        drop_part = loss == "transfer" and operation == "transfer.part"
        drop_work = loss == "work" and outcome[0] == "work.receipt" and operation == "chat.send"
        drop_question = loss == "followup" and outcome[0] == "work.followup.receipt"
        if dropped is None and (drop_part or drop_work or drop_question):
            # Close the real channel after commit, before the receipt can reach the Host.
            assert outcome[0] != "error", outcome
            dropped = outcome[0]
            peer.disconnect()
            peer.reconnect()
            # Forget the ledger in memory. Only what was saved serves the new binding.
            state = None
            state = json.loads(path.read_text(encoding="utf-8"))
        else:
            peer.reply(msg, *outcome)

        if operation == "work.read" and body.get("followupRequestId") == "unrelated":
            # The fixture's grant schedule narrows object visibility after the answer checks.
            visible = False
        if not visible and operation == "work.followup.status":
            assert outcome == error("unknown")
            return {"orders": len(state["orders"]), "work_runs": state["work_runs"],
                    "questions": len(state["questions"]), "answer_runs": state["answer_runs"],
                    "withheld_receipt_at_disconnect": dropped,
                    "committed_attachment_bytes": {
                        name: len(bytes.fromhex(record["data"]))
                        for name, record in state["transfers"].items()
                        if record["state"] == "committed"
                    }}


def error(code):
    return "error", {"code": code}


def receipt(transfer, body):
    return "transfer.receipt", {
        "requestId": body["requestId"], "transferId": body["transferId"],
        "nextOffset": str(len(bytes.fromhex(transfer["data"]))), "state": transfer["state"],
    }


def apply(state, visible, operation, body):
    request_id = body.get("requestId")
    if operation == "input.prepare":
        known = state["manifests"].get(request_id)
        if known is not None and known != body:
            return error("conflict")
        state["manifests"][request_id] = body
        return "input.prepared", {key: body[key] for key in WORK_INPUT}

    if operation.startswith("transfer."):
        return transfer_operation(state, operation, body)

    # The pair retains lookup operation authority after object visibility narrows.
    target = body.get("target", body)
    order = state["orders"].get(target["requestId"])
    if not visible or order is None:
        return error("unknown")
    pair = {key: order["receipt"][key] for key in ("requestId", "orderId")}
    if target.get("orderId", pair["orderId"]) != pair["orderId"]:
        return error("unknown")
    if operation == "work.status":
        return "work.receipt", order["receipt"]
    if operation == "work.result.get":
        return "work.result", order["result"]
    if operation == "work.followup.status":
        question = state["questions"].get(request_id)
        if question and question["receipt"]["target"] == pair:
            return "work.followup.receipt", question["receipt"]
        return error("unknown")
    assert operation == "work.read", operation
    ref, kind = body["ref"], body["kind"]
    if kind == "report":
        content = order["report"] if ref == order["result"]["resultRef"] else None
    elif kind == "evidence":
        content = order["evidence"].get(ref)
    else:
        assert kind == "answer"
        question = state["questions"].get(body["followupRequestId"])
        content = None
        if question and question["receipt"]["target"] == pair and ref == question["receipt"]["answerRef"]:
            content = question["answer"]
    if content is None:
        return error("unknown")
    return "work.content", {**body, "content": content}


def transfer_operation(state, operation, body):
    transfer_id = body["transferId"]
    transfer = state["transfers"].get(transfer_id)
    if operation == "transfer.open":
        manifest = state["manifests"].get(body["requestId"])
        if not manifest or manifest["inputRef"] != body["manifestRef"]:
            return error("unknown")
        listed = [part["transferId"] for part in manifest["attachments"]]
        if body["inputVersion"] != manifest["inputVersion"] or transfer_id not in listed:
            return error("conflict")
        if transfer is None:
            transfer = {"open": body, "data": "", "chunks": {}, "state": "receiving"}
            state["transfers"][transfer_id] = transfer
        elif transfer["open"] != body:
            return error("conflict")
        return receipt(transfer, body)

    if transfer is None or transfer["open"]["requestId"] != body["requestId"]:
        return error("unknown")
    data = bytes.fromhex(transfer["data"])
    total = int(transfer["open"]["totalBytes"])
    if operation == "transfer.part":
        chunk = base64.b64decode(body["bytes"], validate=True)
        offset = int(body["offset"])
        if offset < len(data):
            if transfer["chunks"].get(body["offset"]) != chunk.hex():
                return error("conflict")
        elif offset > len(data):
            return error("gap")
        elif transfer["state"] != "receiving" or not chunk or offset + len(chunk) > total:
            return error("invalid")
        else:
            transfer["chunks"][body["offset"]] = chunk.hex()
            transfer["data"] = (data + chunk).hex()
    elif operation == "transfer.commit":
        if len(data) < total:
            return error("gap")
        if hashlib.sha256(data).hexdigest() != transfer["open"]["sha256"]:
            transfer["state"] = "unusable"
            return error("invalid")
        transfer["state"] = "committed"
    return receipt(transfer, body)


def admit(state, path, operation, body):
    request_id = body["requestId"]
    manifest = state["manifests"].get(request_id)
    if manifest is None or manifest["inputRef"] != body["inputRef"]:
        return error("unknown")
    if manifest["inputVersion"] != body["inputVersion"]:
        return error("conflict")
    attachments = []
    for part in manifest["attachments"]:
        transfer = state["transfers"].get(part["transferId"])
        if not transfer or transfer["open"]["requestId"] != request_id:
            return error("unknown")
        if transfer["open"]["inputVersion"] != body["inputVersion"]:
            return error("conflict")
        if transfer["state"] == "receiving":
            return error("gap")
        if transfer["state"] != "committed":
            return error("conflict")
        attachments.append((part["transferId"], bytes.fromhex(transfer["data"])))
    if operation == "chat.send":
        if manifest["intent"] != "work":
            return error("invalid")
        order = state["orders"].get(request_id)
        if order is None:
            order_id = f"order-{len(state['orders']) + 1}"
            if "Compare shipment totals by day" not in manifest["content"].get("text", ""):
                return error("invalid")
            pair = {"requestId": request_id, "orderId": order_id}
            state["orders"][request_id] = {
                "receipt": {**pair, "revision": "1", "stage": "accepted", "cancelRequested": False},
            }
            save(path, state)
            report, evidence, tables = compute_report(attachments, order_id)
            order = {
                "receipt": {**pair, "revision": "2", "stage": "completed", "cancelRequested": False},
                "result": {**pair, "revision": "2", "outcome": "success", "basis": "withoutWeb",
                           "resultRef": f"{order_id}/report", "evidenceRefs": list(evidence)},
                "report": report, "evidence": evidence, "tables": tables,
            }
            state["orders"][request_id] = order
            state["work_runs"] += 1
        return "work.receipt", order["receipt"]

    target = body["target"]
    order = state["orders"].get(target["requestId"])
    if order is None or order["receipt"]["orderId"] != target["orderId"]:
        return error("unknown")
    if manifest["intent"] != "followup":
        return error("invalid")
    question = state["questions"].get(request_id)
    if question is not None:
        if question["receipt"]["target"] != target:
            return error("conflict")
        return "work.followup.receipt", question["receipt"]
    if "Which site contributed the most" not in manifest["content"].get("text", ""):
        return error("invalid")
    state["questions"][request_id] = {
        "receipt": {"requestId": request_id, "target": target, "revision": "1", "stage": "pending"},
    }
    save(path, state)
    first, last = order["tables"].values()
    differences = {location: last[location] - amount for location, amount in first.items()}
    site = max(differences, key=differences.get)
    citations = "; ".join(order["result"]["evidenceRefs"])
    answer = {"text": f"{site} increased by {differences[site]} [{citations}]."}
    question = {
        "receipt": {"requestId": request_id, "target": target, "revision": "2", "stage": "answered",
                    "answerRef": f"{target['orderId']}/answer/{request_id}"},
        "answer": answer,
    }
    state["questions"][request_id] = question
    state["answer_runs"] += 1
    return "work.followup.receipt", question["receipt"]


def run() -> dict:
    results = {}
    for label, sender, receiver, dropped, recovery in (
        ("input", input_host, input_agent, "transfer.receipt", "transfer.status"),
        ("work", work_host, work_agent, "work.receipt", "work.status"),
        ("followup", followup_host, followup_agent, "work.followup.receipt",
         "work.followup.status"),
    ):
        host_result, agent_result, trace = exchange(sender, receiver)
        assert agent_result["orders"] == agent_result["work_runs"] == 1, agent_result
        assert agent_result["questions"] == agent_result["answer_runs"] == 1, agent_result
        assert agent_result["withheld_receipt_at_disconnect"] == dropped
        assert agent_result["committed_attachment_bytes"] == {
            name: len(data) for name, data in SOURCES.items()
        }
        assert len({event["pid"] for event in trace}) == 2
        requests = [
            event["frame"] for event in trace
            if event["role"] == "host" and event["direction"] == "out"
            and event["frame"]["type"] in OPERATIONS
        ]
        epochs = list(dict.fromkeys(frame["epoch"] for frame in requests))
        assert len(epochs) == 2, epochs
        recovered = next(frame for frame in requests if frame["epoch"] == epochs[1])
        assert recovered["type"] == recovery, recovered
        sends = [frame for frame in requests if frame["type"] == "chat.send"]
        # Refused while incomplete, admitted once, then repeated.
        assert len(sends) == 3 and all(frame["body"] == WORK_INPUT for frame in sends)
        assert len([frame for frame in requests if frame["type"] == "work.followup"]) == 2
        results[label] = {"host": host_result, "agent": agent_result, "frame_events": len(trace),
                          "epochs": epochs, "first_request_after_interruption": recovery}
    return results
