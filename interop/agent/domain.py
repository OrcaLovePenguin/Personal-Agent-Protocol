"""Agent admission, execution, cancellation and coordinator decisions."""
import base64
from ancestor import children_settled, fence_children, live_ancestors, record_child, renew_stops, resolve_lineage
from coordinator import queue
import worker
from store import Refusal, auth_current, authority_time, encode, linked_key, require, token, utc_ms
from shape import ASSIGN, GRANT, INPUT, TERMINAL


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


def remember_scope(auth, cfg, scope):
    scopes = auth.setdefault("namespaceScopes", {}).setdefault(linked_key(cfg), [])
    if scope not in scopes:
        scopes.append(scope)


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


def new_order(local, cfg, slot, request, text, delegation=None, stable_id=None):
    allocator = cfg.get("allocator", "opaque")
    if allocator == "fixture" and request == "req-count":
        order_id, report_ref = "ord-count", "count-report-v1"
    else:
        order_id, report_ref = token("w-"), token("r-")
    order = dict(id=stable_id or order_id, reportRef=report_ref, stage="accepted", revision=1,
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
    require(resolve_lineage(auth, obj, cfg["peer"]["principal"]) == operation["ancestors"], "conflict")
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
    live_ancestors(auth, operation, obj, cfg["peer"]["principal"])
    remember_scope(auth, cfg, scope)
    slot = slots.setdefault(request, {"kind": "delegate", "scope": scope, "intent": obj})
    stable_id = member.setdefault("admittedOrderId", token("w-"))
    order = new_order(local, cfg, slot, request, member["text"], obj, stable_id)
    record_child(auth, operation, member, order)
    return "work.receipt", receipt(request, order)


def settle_stop(local, auth, cfg, order):
    if order.get("issuerOrder") and not children_settled(auth, order["issuerOrder"]):
        return
    _, stops = namespace(local, cfg)
    for stop in stops.values():
        if stop["original"]["requestId"] != order["request"] or stop["state"] != "pending":
            continue
        if stop.get("wins") and order["stage"] == "cancelled":
            stop["state"] = "stopped"
        elif order["stage"] in TERMINAL:
            stop.update(state="alreadyTerminal", terminalStage=order["stage"])


def authoritative_absence(auth, cfg, cancel_scopes):
    grant = auth["grants"][cfg["grantRef"]]
    peer = cfg["peer"]["principal"]
    if not grant.get("namespaceComplete", True):
        return False
    potential = set(auth.setdefault("namespaceScopes", {}).get(linked_key(cfg), []))
    for operation, scopes in grant.get("directions", {}).get(peer, {}).items():
        if operation in ("input.prepare", "chat.send", "work.submit", "work.delegate", "work.followup"):
            potential.update(scopes)
    return all(scoped(cancel_scopes, scope) for scope in potential)


def apply_cancel(local, auth, cfg, obj, slots, stops):
    request, cancel_id = obj["requestId"], obj["cancelId"]
    slot = slots.get(request)
    early_scope = scope_for(cfg, auth, "work.cancel")
    cancel_scopes = permitted(cfg, auth, "work.cancel")
    if "orderId" in obj or slot:
        slot = lookup(slots, request, obj, cfg, auth, "work.cancel")
    else:
        require(early_scope is not None or "*" in cancel_scopes, "unknown")
        require(authoritative_absence(auth, cfg, cancel_scopes), "unknown")
    if cancel_id in stops:
        original = stops[cancel_id]
        if original["original"] != obj:
            old = slots.get(original["original"]["requestId"])
            require(visible(old, cfg, auth, "work.cancel"), "unknown")
            raise Refusal("conflict")
        order = slot.get("order") if slot else None
        if original["state"] == "pending" and order and order.get("issuerOrder"):
            renew_stops(local, auth, order["issuerOrder"], queue)
        return cancel_receipt(original)
    if not slot:
        slot = slots.setdefault(request, {"scope": early_scope or "*", "kind": None})
    require(slot["kind"] in (None, "work", "delegate"), "unknown")
    if slot.get("tombstone"):
        return cancel_receipt(stops[slot["tombstone"]])
    stop = stops[cancel_id] = dict(original=obj, state="pending")
    order = slot.get("order")
    if not order:
        stop["state"] = "stopped"
        slot["tombstone"] = cancel_id
    else:
        if order["delegated"]:
            _, member = bound_member(cfg, auth, order["delegated"], lookup_only=True)
            refresh_delegated(local, auth, order, member)
            descendants_pending = not children_settled(auth, order["issuerOrder"])
            if order["stage"] not in TERMINAL or descendants_pending:
                member["stopped"] = True
                fence_children(local, auth, order["issuerOrder"], queue)
        else:
            descendants_pending = False
        if (order["stage"] not in TERMINAL or descendants_pending) and not order["cancelRequested"]:
            order["cancelRequested"] = True
            order["revision"] += 1
            if order["stage"] not in TERMINAL:
                stop["wins"] = True
        settle_stop(local, auth, cfg, order)
    return cancel_receipt(stop)


def paginated(kind, target, page, raw, metadata, full, projection, fits, page_filter):
    if page is None:
        return kind, full if fits(kind, full) else dict(metadata, pageRequired={"totalBytes": str(len(raw))})

    def slice_page():
        start = int(page["offset"])
        require(start <= len(raw))
        maximum = min(page["limitBytes"], len(raw) - start)

        def build(length):
            return dict(metadata, page={"offset": str(start), "nextOffset": str(start + length),
                        "totalBytes": str(len(raw)), "bytes": base64.b64encode(raw[start:start + length]).decode()})

        low, high = (1 if start < len(raw) else 0), maximum
        require(low <= high and fits(kind, build(low)), "unsupported")
        while low < high:
            middle = (low + high + 1) // 2
            if fits(kind, build(middle)):
                low = middle
            else:
                high = middle - 1
        return build(low)

    return kind, page_filter(kind, target, page, raw, projection, slice_page)


def publication_allowed(local, auth, cfg, order):
    if order["delegated"]:
        operation, member = bound_member(cfg, auth, order["delegated"], lookup_only=True)
        worker.live_boundary(auth, order, operation, member, cfg)
        attempt = worker.attempt_record(local, order)
        effect = auth["effects"].get(attempt["attempt"]) if attempt else None
        require(effect and effect.get("disclosure"), "busy")


def content(obj, order, fits, page_filter, projection):
    require(obj["kind"] == "report" and order.get("result", {}).get("outcome") == "success"
            and obj["ref"] == order["reportRef"], "unknown")
    metadata = select(obj, {"target", "kind", "ref"})
    value = {"text": order["report"] if projection == "full" else "[data omitted]"}
    return paginated("work.content", metadata, obj.get("page"), encode(value), metadata,
                     dict(metadata, content=value), projection, fits, page_filter)


def configure_control(local, auth, cfg, kind, obj):
    operation, member = bound_member(cfg, auth, obj, lookup_only=kind != "work.assign")
    require(scoped(permitted(cfg, auth, kind), member["scope"]), "denied")
    if kind == "work.freeze":
        return "work.report", worker.freeze_proof(local, auth, member, obj)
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
    return worker.evidence_receipt(local, auth, obj)


def dispatch(local, auth, cfg, kind, obj, fits, work_admission, page_filter):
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
        remember_scope(auth, cfg, scope)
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
        manifest = slot.get("manifests", {}).get(obj["inputVersion"])
        if slot.get("tombstone") and kind == "chat.send":
            require(manifest and manifest["intent"] == "work" and select(manifest, INPUT) == obj,
                    "unknown")
            work_admission()
            require(scoped(permitted(cfg, auth, "work.submit"), slot["scope"]), "denied")
            return cancel_receipt(stops[slot["tombstone"]])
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
        work_admission()
        require(scoped(permitted(cfg, auth, "work.submit"), slot["scope"]), "denied")
        if "order" not in slot:
            slot["intent"] = obj
            new_order(local, cfg, slot, request, manifest["content"]["text"])
        return "work.receipt", receipt(request, slot["order"])
    if kind == "chat.status":
        require(visible(slot, cfg, auth, kind) and "reply" in slot, "unknown")
        plaintext = slot["reply"]
        metadata = dict(requestId=request, lastIndex="0", state="completed")
        return paginated("chat.final", request, obj.get("page"), plaintext.encode("utf-8"),
                         metadata, dict(metadata, text=plaintext), "full", fits, page_filter)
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
            publication_allowed(local, auth, cfg, order)
        return "work.result", dict(obj, **order["result"])
    publication_allowed(local, auth, cfg, order)
    policy = auth["grants"][cfg["grantRef"]].get("reportProjection", {})
    projection = policy.get(cfg["peer"]["principal"], "full")
    return content(obj, order, fits, page_filter, projection)


def refresh_delegated(local, auth, order, member):
    attempt = worker.attempt_record(local, order)
    effect = auth["effects"].get(attempt["attempt"]) if attempt else None
    if effect:
        worker.received_proofs(local, effect)
        order["invocations"] = 1
    if order["stage"] in TERMINAL:
        return effect
    outcome = effect["evidence"]["outcome"] if effect else None
    if outcome == "done":
        order["report"] = effect["report"]
        change(order, "completed")
        complete(order, "success")
    elif order["cancelRequested"] and outcome in (None, "notExecuted"):
        change(order, "cancelled")
        complete(order, "cancelled")
    elif outcome == "notExecuted":
        change(order, "failed")
        complete(order, "failure")
    elif outcome == "unknown" and order["stage"] != "unknown":
        change(order, "unknown")
        complete(order, "unknown")
    return effect


def execute_command(local, auth, order, operation, member, ready_cfg, command, durable_attempts):
    attempt = worker.attempt_record(local, order)
    prior_send = bool(attempt and attempt["attempt"] in auth["effects"])
    try:
        if command["step"] == "send":
            require(attempt and attempt["attempt"] in durable_attempts, "busy")
        worker.action(local, auth, order, operation, member, ready_cfg, command["step"])
        state = "recorded"
        if (command.get("crashAfterAuthority") and command["step"] == "send" and not prior_send
                and ready_cfg["binding"] == "pipe"):
            local["crashNow"] = True
    except Refusal as exc:
        state = exc.code
    local["events"].append(dict(event="worker-control", operation=order["delegated"]["operation"],
                                step=command["step"], state=state, controlId=command["id"]))


def run_jobs(local, auth, ready_cfg, now):
    durable_attempts = {attempt["attempt"] for attempt in local.get("attempts", {}).values()}
    for slots in local["slots"].values():
        for slot in slots.values():
            order = slot.get("order")
            if order is None:
                continue
            cfg = order["config"]
            delegated = order["delegated"]
            if delegated:
                try:
                    operation, member = bound_member(cfg, auth, delegated, lookup_only=True)
                except Refusal:
                    continue
                ready = ready_cfg is not None and linked_key(ready_cfg) == linked_key(cfg)
                if ready:
                    controls = local.setdefault("workerControls", [])
                    for command in controls[:]:
                        if command["operation"] == delegated["operation"]:
                            execute_command(local, auth, order, operation, member, ready_cfg, command, durable_attempts)
                            controls.remove(command)
                    if not cfg.get("manualWorker", False) and (delegated["operation"] in local["released"]
                                                             or cfg.get("autoDelegate", False)):
                        worker.automatic(local, auth, order, operation, member, ready_cfg)
                refresh_delegated(local, auth, order, member)
                settle_stop(local, auth, cfg, order)
                continue
            if order["stage"] in TERMINAL:
                continue
            if order["cancelRequested"]:
                change(order, "cancelled")
                complete(order, "cancelled")
                settle_stop(local, auth, cfg, order)
                continue
            if not auth_current(cfg, auth):
                continue
            if order["stage"] == "accepted":
                change(order, "running")
                order["invocations"] = 1
                order["dueMs"] = now + cfg.get("workDelayMs", 35)
                continue
            if now >= order["dueMs"]:
                order["report"] = f"Word count: {len(order['text'].split())}."
                change(order, "completed")
                complete(order, "success")
                local["events"].append({"event": "completed", "requestId": order["request"]})
