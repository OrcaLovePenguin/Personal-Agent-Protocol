"""Agent admission, execution, cancellation and coordinator decisions."""
import base64
from store import Refusal, auth_current, authority_time, encode, linked_key, require, token, utc_ms
from shape import ASSIGN, FREEZE, GRANT, INPUT, PAIR, TERMINAL, body


def select(obj, keys):
    return {key: obj[key] for key in keys}


def permitted(cfg, auth, kind, outgoing=False):
    principal = cfg["local" if outgoing else "peer"]["principal"]
    return auth["grants"][cfg["grantRef"]].get("directions", {}).get(principal, {}).get(kind, [])


def scoped(scopes, scope):
    return "*" in scopes or scope in scopes


def scope_for(cfg, auth, kind):
    scopes = permitted(cfg, auth, kind)
    chosen = cfg.get("scope")
    if chosen is not None and scoped(scopes, chosen):
        return chosen
    if len(scopes) == 1 and scopes[0] != "*":
        return scopes[0]
    return None


def change(order, stage):
    order["stage"] = stage
    order["revision"] += 1


def receipt(request, order):
    return dict(requestId=request, orderId=order["id"], revision=str(order["revision"]),
                stage=order["stage"], cancelRequested=order["cancelRequested"])


def cancel_receipt(stop):
    result = dict(requestId=stop["original"]["requestId"], cancelId=stop["original"]["cancelId"], state=stop["state"])
    if stop["state"] == "alreadyTerminal":
        result["terminalStage"] = stop["terminalStage"]
    return "cancel.receipt", result


def complete(order, outcome):
    order["result"] = dict(revision=str(order["revision"]), outcome=outcome, evidenceRefs=[])
    if outcome == "success":
        order["result"].update(basis="withoutWeb", resultRef=order["reportRef"])


def namespace(local, cfg):
    key = linked_key(cfg)
    return local["slots"].setdefault(key, {}), local["stops"].setdefault(key, {})


def visible(slot, cfg, auth, kind):
    return slot is not None and (scoped(permitted(cfg, auth, kind), slot["scope"])
                                 or slot["scope"] == "*" and bool(permitted(cfg, auth, kind)))


def verify_slot(slot, scope, kind, cfg, auth, operation):
    if slot:
        require(visible(slot, cfg, auth, operation), "unknown")
        require(slot["scope"] in (scope, "*") and slot.get("kind") in (None, kind), "conflict")


def lookup(slots, request, body, cfg, auth, operation):
    slot = slots.get(request)
    require(visible(slot, cfg, auth, operation), "unknown")
    if "orderId" in body:
        other = next((x for x in slots.values() if x.get("order", {}).get("id") == body["orderId"]), None)
        require(visible(other, cfg, auth, operation), "unknown")
        require(other is slot, "conflict")
    return slot


def new_order(local, cfg, slot, request, text, delegation=None):
    allocator = cfg.get("allocator", "opaque")
    if allocator == "fixture" and request == "req-count":
        order_id, report_ref = "ord-count", "count-report-v1"
    else:
        order_id, report_ref = token("w-"), token("r-")
    order = dict(id=order_id, reportRef=report_ref, stage="accepted", revision=1,
                 cancelRequested=False, invocations=0, text=text, delegated=delegation,
                 config=cfg, request=request)
    slot["order"] = order
    local["events"].append({"event": "accepted", "requestId": request})
    return order


def bound_member(cfg, auth, data, lookup_only=False):
    operation = auth["operations"].get(data["operation"])
    require(operation and operation["coordinator"] == cfg["peer"]["principal"], "unknown")
    member = operation["members"].get(data["assignment"])
    require(member and member["executor"] == cfg["local"]["principal"] and member["pair"] == cfg["pair"], "unknown")
    require(member["delegate"]["grantRef"] == cfg["grantRef"] and member["delegate"]["grantVersion"] == cfg["grantVersion"],
            "denied")
    if not lookup_only:
        require(authority_time(auth) < utc_ms(member["delegate"]["expiresAt"]), "denied")
    return operation, member


def process_delegation(local, auth, cfg, obj, slots, stops):
    require(cfg["peer"]["role"] == "agent", "denied")
    operation, member = bound_member(cfg, auth, obj)
    scope = member["scope"]
    require(scoped(permitted(cfg, auth, "work.delegate"), scope), "denied")
    lineage = obj["lineage"]
    require(lineage[-1]["agent"] == cfg["peer"]["principal"]
            and all(node["agent"] != cfg["local"]["principal"] for node in lineage))
    require(lineage == member["delegate"]["lineage"])
    require(obj["context"] == member["delegate"]["context"], "conflict")
    require("base" not in obj["context"] or member.get("contextBaseAvailable") is True, "gap")
    require(obj == member["delegate"], "conflict")
    require(not obj["redelegate"], "denied")
    request = obj["requestId"]
    slot = slots.get(request)
    verify_slot(slot, scope, "delegate", cfg, auth, "work.delegate")
    if slot and slot.get("tombstone"):
        require(slot.get("intent") in (None, obj), "conflict")
        slot.update(kind="delegate", intent=obj, scope=scope)
        return cancel_receipt(stops[slot["tombstone"]])
    if slot and "order" in slot:
        require(slot["intent"] == obj, "conflict")
        return "work.receipt", receipt(request, slot["order"])
    require(operation["current"] == obj["assignment"] and not operation["cancelled"]
            and not member.get("round") and not member.get("stopped"), "conflict")
    if obj["assignment"] != "1":
        require(local["assignments"].get(obj["operation"], {}).get(obj["assignment"]) == member["assignment"], "unknown")
    require(member["units"] <= operation["ceiling"], "denied")
    slot = slots.setdefault(request, {"kind": "delegate", "scope": scope, "intent": obj})
    order = new_order(local, cfg, slot, request, member["text"], obj)
    return "work.receipt", receipt(request, order)


def settle_stop(local, cfg, order):
    _, stops = namespace(local, cfg)
    for stop in stops.values():
        if stop["original"]["requestId"] != order["request"] or stop["state"] != "pending":
            continue
        if stop.get("wins") and order["stage"] == "cancelled":
            stop["state"] = "stopped"
        elif order["stage"] in TERMINAL:
            stop.update(state="alreadyTerminal", terminalStage=order["stage"])


def apply_cancel(local, auth, cfg, obj, slots, stops):
    request, cancel_id = obj["requestId"], obj["cancelId"]
    slot = slots.get(request)
    if "orderId" in obj or slot:
        slot = lookup(slots, request, obj, cfg, auth, "work.cancel")
    if cancel_id in stops:
        original = stops[cancel_id]
        if original["original"] != obj:
            old = slots.get(original["original"]["requestId"])
            require(visible(old, cfg, auth, "work.cancel"), "unknown")
            raise Refusal("conflict")
        return cancel_receipt(original)
    early_scope = scope_for(cfg, auth, "work.cancel")
    if not slot:
        require(early_scope is not None or "*" in permitted(cfg, auth, "work.cancel"), "unknown")
        slot = slots.setdefault(request, {"scope": early_scope or "*", "kind": None})
    require(slot["kind"] in (None, "work", "delegate"), "unknown")
    if slot.get("tombstone"):
        return cancel_receipt(stops[slot["tombstone"]])
    stop = stops[cancel_id] = dict(original=obj, state="pending")
    order = slot.get("order")
    if order and order["delegated"] and order["stage"] not in TERMINAL:
        _, member = bound_member(cfg, auth, order["delegated"], lookup_only=True)
        effect = auth["effects"].get(member.get("attempt"))
        if effect:
            install_effect(order, effect)
    if not order:
        stop["state"] = "stopped"
        slot["tombstone"] = cancel_id
    elif order["stage"] in TERMINAL:
        stop.update(state="alreadyTerminal", terminalStage=order["stage"])
    else:
        if order["delegated"]:
            operation, member = bound_member(cfg, auth, order["delegated"], lookup_only=True)
            member["stopped"] = True
        if not order["cancelRequested"]:
            order["cancelRequested"] = True
            order["revision"] += 1
            stop["wins"] = True
    return cancel_receipt(stop)


def content(obj, order, fits):
    require(obj["kind"] == "report" and order.get("result", {}).get("outcome") == "success"
            and obj["ref"] == order["reportRef"], "unknown")
    metadata = select(obj, {"target", "kind", "ref"})
    value = {"text": order["report"]}
    if "page" not in obj:
        unpaged = dict(metadata, content=value)
        if fits("work.content", unpaged):
            return "work.content", unpaged
        return "work.content", dict(metadata, pageRequired={"totalBytes": str(len(encode(value)))})
    raw = encode(value)
    start = int(obj["page"]["offset"])
    require(start <= len(raw))
    maximum = min(obj["page"]["limitBytes"], len(raw) - start)

    def build(length):
        return dict(metadata, page={"offset": str(start), "nextOffset": str(start + length),
                    "totalBytes": str(len(raw)), "bytes": base64.b64encode(raw[start:start + length]).decode()})

    low, high = (1 if start < len(raw) else 0), maximum
    require(low <= high and fits("work.content", build(low)), "unsupported")
    while low < high:
        mid = (low + high + 1) // 2
        if fits("work.content", build(mid)):
            low = mid
        else:
            high = mid - 1
    return "work.content", build(low)


def configure_control(local, auth, cfg, kind, obj):
    operation, member = bound_member(cfg, auth, obj, lookup_only=kind != "work.assign")
    require(scoped(permitted(cfg, auth, kind), member["scope"]), "denied")
    if kind == "work.freeze":
        require(member.get("round") == obj["round"], "conflict")
        if "report" not in member:
            state = "done" if member.get("attempt") else "unsent"
            member["report"] = dict(obj, executor=member["executor"], state=state, proofRef=token("proof-"))
        return "work.report", member["report"]
    if kind in ("work.assign", "work.assign.status"):
        expected = member.get("assignment")
        require(expected is not None, "unknown")
        require(select(expected, ASSIGN if kind.endswith(".status") else ASSIGN | GRANT) == obj, "conflict")
        records = local["assignments"].setdefault(obj["operation"], {})
        if kind == "work.assign":
            require(operation["current"] == obj["assignment"], "conflict")
            records[obj["assignment"]] = expected
        require(records.get(obj["assignment"]) == expected, "unknown")
        return "assign.receipt", select(expected, ASSIGN)
    require(obj["executor"] == member["executor"], "unknown")
    effect = auth["effects"].get(obj["attempt"])
    require(effect and effect["operation"] == obj["operation"] and effect["assignment"] == obj["assignment"], "unknown")
    if obj["kind"] == "effect":
        return "effect.receipt", effect["evidence"]
    require(effect.get("cost", {}).get("costRef") == obj["costRef"], "unknown")
    return "cost.receipt", effect["cost"]


def dispatch(local, auth, cfg, kind, obj, fits):
    require(auth_current(cfg, auth), "denied")
    scopes = permitted(cfg, auth, kind)
    require(scopes, "denied")
    slots, stops = namespace(local, cfg)
    if kind.startswith("work.") and kind in ("work.freeze", "work.assign", "work.assign.status", "work.evidence.get"):
        return configure_control(local, auth, cfg, kind, obj)
    if kind == "work.delegate":
        return process_delegation(local, auth, cfg, obj, slots, stops)
    if kind == "work.cancel":
        return apply_cancel(local, auth, cfg, obj, slots, stops)
    request = obj.get("requestId")
    slot = slots.get(request)
    if kind == "input.prepare":
        scope = scope_for(cfg, auth, kind)
        require(scope is not None, "denied")
        verify_slot(slot, scope, obj["intent"], cfg, auth, kind)
        if slot and slot.get("tombstone"):
            require(obj["intent"] == "work", "conflict")
            return cancel_receipt(stops[slot["tombstone"]])
        require(not obj["attachments"] and "text" in obj["content"] and obj["intent"] != "followup", "unsupported")
        require("replyToRef" not in obj, "unknown")
        slot = slots.setdefault(request, {"kind": obj["intent"], "scope": scope, "manifests": {}})
        require(all(x["inputRef"] == obj["inputRef"] for x in slot["manifests"].values()), "conflict")
        version = obj["inputVersion"]
        old = slot["manifests"].get(version)
        if "intent" in slot:
            require(old is not None and slot["intent"] == select(obj, INPUT), "conflict")
        require(old in (None, obj), "conflict")
        slot["manifests"][version] = obj
        return "input.prepared", select(obj, INPUT)
    if kind in ("input.status", "chat.send"):
        require(visible(slot, cfg, auth, kind), "unknown")
        if slot.get("tombstone") and kind == "chat.send":
            require(slot["kind"] in (None, "work"), "conflict")
            return cancel_receipt(stops[slot["tombstone"]])
        manifest = slot.get("manifests", {}).get(obj["inputVersion"])
        require(manifest is not None, "unknown")
        require(manifest["inputRef"] == obj["inputRef"], "conflict")
        if kind == "input.status":
            return "input.prepared", obj
        require(slot.get("intent") in (None, obj), "conflict")
        if slot["kind"] == "reply":
            if "intent" not in slot:
                slot["intent"] = obj
                slot["reply"] = "Word count: %d." % len(manifest["content"]["text"].split())
            return "chat.accepted", obj
        require(slot["kind"] == "work")
        require(scoped(permitted(cfg, auth, "work.submit"), slot["scope"]), "denied")
        if "order" not in slot:
            slot["intent"] = obj
            new_order(local, cfg, slot, request, manifest["content"]["text"])
        return "work.receipt", receipt(request, slot["order"])
    if kind == "chat.status":
        require(visible(slot, cfg, auth, kind) and "reply" in slot, "unknown")
        require("page" not in obj, "unsupported")
        return "chat.final", dict(requestId=request, lastIndex="0", state="completed", text=slot["reply"])
    target = obj["target"] if kind == "work.read" else obj
    slot = lookup(slots, target["requestId"], target, cfg, auth, kind)
    if kind == "work.status" and slot.get("tombstone"):
        return cancel_receipt(stops[slot["tombstone"]])
    order = slot.get("order")
    require(order, "unknown")
    if kind == "work.status":
        return "work.receipt", receipt(request, order)
    if kind == "work.result.get":
        require("result" in order, "busy")
        if order["result"]["outcome"] == "success":
            require(scoped(permitted(cfg, auth, "work.read"), slot["scope"]), "unknown")
        return "work.result", dict(obj, **order["result"])
    return content(obj, order, fits)


def install_effect(order, effect):
    order["invocations"] = 1
    order["report"] = effect["report"]
    change(order, "completed")
    complete(order, "success")


def run_jobs(local, auth, ready_cfg, now):
    for slots in local["slots"].values():
        for slot in slots.values():
            order = slot.get("order")
            if order is None or order["stage"] in TERMINAL:
                continue
            cfg = order["config"]
            if order["cancelRequested"]:
                change(order, "cancelled")
                complete(order, "cancelled")
                settle_stop(local, cfg, order)
                continue
            if not auth_current(cfg, auth):
                continue
            delegated = order["delegated"]
            if delegated:
                if ready_cfg is None or linked_key(ready_cfg) != linked_key(cfg):
                    continue
                operation, member = bound_member(cfg, auth, delegated, lookup_only=True)
                attempt = member.get("attempt")
                if attempt in auth["effects"]:
                    effect = auth["effects"][attempt]
                    install_effect(order, effect)
                    continue
                if (operation["current"] != delegated["assignment"] or operation["cancelled"]
                        or member.get("round") or member.get("stopped")
                        or authority_time(auth) >= utc_ms(delegated["expiresAt"])):
                    continue
                if delegated["operation"] not in local["released"] and not cfg.get("autoDelegate", False):
                    continue
                if operation["spent"] + member["units"] > operation["ceiling"]:
                    continue
                attempt = token("attempt-")
                member["attempt"] = attempt
                report = "Word count: %d." % len(order["text"].split())
                key = dict(operation=delegated["operation"], assignment=delegated["assignment"],
                           executor=cfg["local"]["principal"], attempt=attempt)
                auth["effects"][attempt] = dict(key, report=report,
                    evidence=dict(key, proofRef=token("proof-"), outcome="done"),
                    cost=dict(key, proofRef=token("proof-"), costRef=token("cost-")), units=member["units"])
                operation["spent"] += member["units"]
            if order["stage"] == "accepted":
                change(order, "running")
                order["invocations"] = 1
                order["dueMs"] = now + cfg.get("workDelayMs", 35)
                if not delegated:
                    continue
            if delegated or now >= order["dueMs"]:
                order["report"] = "Word count: %d." % len(order["text"].split())
                change(order, "completed")
                complete(order, "success")
                local["events"].append({"event": "completed", "requestId": order["request"]})
