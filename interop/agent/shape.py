"""Closed body and envelope validators for the supported PAP operations."""
import json
import re
from store import require

OPERATIONS = (
    "input.prepare", "input.status", "chat.send", "chat.status", "work.submit",
    "work.status", "work.cancel", "work.result.get", "work.read",
    "work.delegate", "work.freeze", "work.assign", "work.assign.status", "work.evidence.get",
    "effect.receipt", "cost.receipt",
)
EXEMPT = set("hello sync ready ack revoke work.cancel cancel.receipt chat.stop chat.stopped call.interrupt call.interrupted call.end call.ended error".split())
RESPONSES = {
    "input.prepare": ("input.prepared", "cancel.receipt"),
    "input.status": ("input.prepared",),
    "chat.send": ("work.receipt", "chat.accepted", "cancel.receipt"),
    "chat.status": ("chat.accepted", "chat.final"),
    "work.status": ("work.receipt", "cancel.receipt"),
    "work.cancel": ("cancel.receipt",),
    "work.result.get": ("work.result",),
    "work.read": ("work.content",),
    "work.delegate": ("work.receipt", "cancel.receipt"),
    "work.freeze": ("work.report",),
    "work.assign": ("assign.receipt",),
    "work.assign.status": ("assign.receipt",),
    "work.evidence.get": ("effect.receipt", "cost.receipt"),
}
STOP = {"cancelId"}
REQUEST = {"requestId"}
INPUT = REQUEST | {"inputRef", "inputVersion"}
PAIR = REQUEST | {"orderId"}
FREEZE = {"operation", "assignment", "round"}
ASSIGN = FREEZE | {"executor", "requestId"}
GRANT = {"grantRef", "grantVersion"}
ATTEMPT = {"operation", "assignment", "executor", "attempt"}
DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)\Z")
DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z\Z")
VERSIONS = set("artifact monitor storageTransfer storageSync storageRevision vaultSync interactiveView lightScore".split())
DEC_FIELDS = set("epoch seq inputVersion assignment round grantVersion revision version base page through after offset lastIndex replyToVersion".split())
TERMINAL = {"completed", "failed", "cancelled"}


def string(value):
    return type(value) is str and bool(value)


def decimal(value):
    return string(value) and bool(DECIMAL.fullmatch(value))


def integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 9007199254740991


def closed(value, required, optional=()):
    require(type(value) is dict and set(required) <= value.keys() <= set(required) | set(optional))


def fields(body, required, optional=(), structured=()):
    closed(body, required, optional)
    for key, value in body.items():
        if key not in structured:
            require(decimal(value) if key in DEC_FIELDS else string(value))


def unique_strings(value):
    require(type(value) is list and all(map(string, value)) and len(value) == len(set(value)))


def page(body):
    closed(body, {"offset", "limitBytes"})
    require(decimal(body["offset"]) and integer(body["limitBytes"], 1))


def body(kind, obj):
    if kind == "hello":
        closed(obj, {"role", "offer", "want", "maxBytes", "windowBytes"}, {"versions"})
        require(obj["role"] in ("agent", "app"))
        require(integer(obj["maxBytes"], 1) and integer(obj["windowBytes"], obj["maxBytes"]))
        unique_strings(obj["offer"])
        unique_strings(obj["want"])
        if "versions" in obj:
            closed(obj["versions"], (), VERSIONS)
            require(all(integer(value, 1) for value in obj["versions"].values()))
    elif kind == "sync":
        fields(obj, {"syncId", "page", "last", "revocations", "stops", "queries", "cursors"},
               structured={"last", "revocations", "stops", "queries", "cursors"})
        require(type(obj["last"]) is bool)
        for name in ("revocations", "stops", "queries", "cursors"):
            require(type(obj[name]) is list)
            for entry in obj[name]:
                if name == "revocations":
                    fields(entry, GRANT)
                else:
                    fields(entry, {"type", "body"}, structured={"body"})
                    require(type(entry["body"]) is dict)
        require(sum(len(obj[name]) for name in ("stops", "queries", "cursors")) <= 1)
    elif kind == "ready":
        fields(obj, {"syncId"})
    elif kind == "ack":
        fields(obj, {"through", "creditBytes"}, structured={"creditBytes"})
        require(integer(obj["creditBytes"]))
    elif kind == "revoke":
        fields(obj, GRANT)
    elif kind == "error":
        fields(obj, {"code"}, {"ref"})
        require(obj["code"] in ("invalid", "unsupported", "denied", "conflict", "unknown", "busy", "gap"))
    elif kind == "input.prepare":
        fields(obj, INPUT | {"intent", "content", "attachments"}, {"replyToRef", "replyToVersion"},
               {"content", "attachments"})
        require(obj["intent"] in ("work", "reply", "followup"))
        require(("replyToRef" in obj) == ("replyToVersion" in obj))
        content = obj["content"]
        closed(content, (), {"text", "transferId"})
        require(len(content) == 1)
        require(type(content.get("text")) is str if "text" in content else string(content["transferId"]))
        require(type(obj["attachments"]) is list)
        transfers = [content["transferId"]] if "transferId" in content else []
        for item in obj["attachments"]:
            fields(item, {"transferId", "kind"})
            require(item["kind"] in ("attachment", "screenshot"))
            transfers.append(item["transferId"])
        require(len(set(transfers)) == len(transfers))
        require(bool(content.get("text")) or bool(transfers))
    elif kind in ("input.status", "chat.send", "input.prepared", "chat.accepted"):
        fields(obj, INPUT)
    elif kind == "work.status":
        fields(obj, REQUEST, {"orderId"})
    elif kind == "work.cancel":
        fields(obj, REQUEST | STOP, {"orderId"})
    elif kind == "work.result.get":
        fields(obj, PAIR)
    elif kind in ("work.read", "work.content"):
        optional = {"followupRequestId", "page"} if kind == "work.read" else {"followupRequestId", "content", "page", "pageRequired"}
        fields(obj, {"target", "kind", "ref"}, optional, {"target", "page", "content", "pageRequired"})
        fields(obj["target"], PAIR)
        require(obj["kind"] in ("report", "evidence", "answer"))
        require(("followupRequestId" in obj) == (obj["kind"] == "answer"))
        if kind == "work.read" and "page" in obj:
            page(obj["page"])
        if kind == "work.content":
            require(sum(key in obj for key in ("content", "page", "pageRequired")) == 1)
            if "content" in obj:
                closed(obj["content"], {"text"})
                require(type(obj["content"]["text"]) is str)
            if "page" in obj:
                closed(obj["page"], {"offset", "nextOffset", "totalBytes", "bytes"})
                require(all(decimal(obj["page"][key]) for key in ("offset", "nextOffset", "totalBytes")))
                require(type(obj["page"]["bytes"]) is str)
            if "pageRequired" in obj:
                closed(obj["pageRequired"], {"totalBytes"})
                require(decimal(obj["pageRequired"]["totalBytes"]))
    elif kind == "chat.status":
        fields(obj, REQUEST, {"page"}, {"page"})
        if "page" in obj:
            page(obj["page"])
    elif kind == "chat.final":
        fields(obj, REQUEST | {"lastIndex", "state"}, {"text", "page", "pageRequired"},
               {"text", "page", "pageRequired"})
        require(obj["state"] in ("completed", "stopped", "failed"))
        require(sum(field in obj for field in ("text", "page", "pageRequired")) == 1)
        if "text" in obj:
            require(type(obj["text"]) is str)
        if "page" in obj:
            fields(obj["page"], {"offset", "nextOffset", "totalBytes", "bytes"},
                   structured={"nextOffset", "totalBytes", "bytes"})
            require(decimal(obj["page"]["nextOffset"]) and decimal(obj["page"]["totalBytes"])
                    and type(obj["page"]["bytes"]) is str)
        if "pageRequired" in obj:
            closed(obj["pageRequired"], {"totalBytes"})
            require(decimal(obj["pageRequired"]["totalBytes"]))
    elif kind == "cancel.receipt":
        fields(obj, REQUEST | STOP | {"state"}, {"terminalStage"})
        require(obj["state"] in ("pending", "stopped", "alreadyTerminal"))
        require(("terminalStage" in obj) == (obj["state"] == "alreadyTerminal"))
        if "terminalStage" in obj:
            require(obj["terminalStage"] in TERMINAL)
    elif kind == "work.receipt":
        fields(obj, PAIR | {"revision", "stage", "cancelRequested"}, structured={"cancelRequested"})
        require(obj["stage"] in TERMINAL | {"accepted", "running", "waiting", "unknown"})
        require(type(obj["cancelRequested"]) is bool and obj["revision"] != "0")
    elif kind == "work.result":
        fields(obj, PAIR | {"revision", "outcome", "evidenceRefs"}, {"resultRef", "basis", "reasonCode"}, {"evidenceRefs"})
        unique_strings(obj["evidenceRefs"])
        require(obj["outcome"] in ("success", "failure", "unknown", "cancelled"))
        require(("resultRef" in obj) == ("basis" in obj) == (obj["outcome"] == "success"))
        require("reasonCode" not in obj or obj["outcome"] == "failure")
        if obj["outcome"] == "success":
            require(obj["basis"] in ("web", "withoutWeb"))
            require(obj["basis"] != "web" or bool(obj["evidenceRefs"]))
        if obj["outcome"] == "unknown":
            require(not obj["evidenceRefs"])
    elif kind == "work.delegate":
        fields(obj, REQUEST | GRANT | {"root", "parent", "lineage", "operation", "assignment", "goalRef",
               "expiresAt", "budgetRef", "redelegate", "context"}, structured={"lineage", "redelegate", "context"})
        require(bool(DATE.fullmatch(obj["expiresAt"])) and type(obj["redelegate"]) is bool)
        require(type(obj["lineage"]) is list and bool(obj["lineage"]))
        for item in obj["lineage"]:
            fields(item, {"agent", "order"})
        require(obj["lineage"][0]["order"] == obj["root"] and obj["lineage"][-1]["order"] == obj["parent"])
        require(len({item["agent"] for item in obj["lineage"]}) == len(obj["lineage"]))
        fields(obj["context"], {"ref", "version"}, {"base", "deltaRef"})
        require(("base" in obj["context"]) == ("deltaRef" in obj["context"]))
    elif kind == "work.freeze":
        fields(obj, FREEZE)
    elif kind == "work.assign":
        fields(obj, ASSIGN | GRANT)
    elif kind in ("work.assign.status", "assign.receipt"):
        fields(obj, ASSIGN)
    elif kind == "work.report":
        fields(obj, FREEZE | {"executor", "state", "proofRef"})
        require(obj["state"] in ("unsent", "attempted", "unknown", "done"))
    elif kind == "work.evidence.get":
        fields(obj, ATTEMPT | {"kind"}, {"costRef"})
        require(obj["kind"] in ("effect", "cost") and ("costRef" in obj) == (obj["kind"] == "cost"))
    elif kind == "effect.receipt":
        fields(obj, ATTEMPT | {"proofRef", "outcome"})
        require(obj["outcome"] in ("done", "notExecuted", "unknown"))
    elif kind == "cost.receipt":
        fields(obj, ATTEMPT | {"proofRef", "costRef"})
    else:
        require(type(obj) is dict)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def envelope(raw):
    def reject_constant(_):
        require(False)

    result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
    fields(result, {"v", "channel", "epoch", "seq", "id", "type", "body"},
           {"replyTo"}, {"v", "body"})
    require(type(result["v"]) is int and result["v"] == 1, "unsupported")
    require(result["epoch"] != "0" and result["seq"] != "0")
    require(type(result["body"]) is dict)
    # Reject unpaired JSON Unicode escapes as well as invalid raw UTF-8.
    json.dumps(result, ensure_ascii=False).encode("utf-8")
    return result
