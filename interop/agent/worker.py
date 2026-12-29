"""Durable synthetic execution with independent commit and evidence boundaries."""
from ancestor import live_ancestors
from store import Refusal, auth_current, authority_time, encode, require, token, utc_ms

ACTIONS = ("prepare", "send", "execute", "charge", "publish", "discard", "observe")
EFFECT_FIELDS = ("operation", "assignment", "executor", "attempt")


def attempt_key(delegate, executor):
    return encode([delegate["operation"], delegate["assignment"], executor]).decode()


def attempt_record(local, order):
    key = attempt_key(order["delegated"], order["config"]["local"]["principal"])
    return local.setdefault("attempts", {}).get(key)


def live_boundary(auth, order, operation, member, active_cfg):
    cfg = order["config"]
    obj = order["delegated"]
    require(active_cfg is not None and active_cfg["pair"] == cfg["pair"]
            and active_cfg["local"] == cfg["local"] and active_cfg["peer"] == cfg["peer"], "busy")
    require(auth_current(cfg, auth) and authority_time(auth) < utc_ms(obj["expiresAt"]), "denied")
    require(operation["current"] == obj["assignment"] and not operation["cancelled"]
            and not member.get("round") and not member.get("stopped")
            and not order["cancelRequested"], "denied")
    require(member.get("delegate") == obj and member["executor"] == cfg["local"]["principal"]
            and member["pair"] == cfg["pair"] and member.get("submissionSent"), "denied")
    require(member.get("subReserved", 0) == 0 and member["units"] <= operation["ceiling"], "denied")
    live_ancestors(auth, operation, obj, cfg["peer"]["principal"])
    node = auth["orders"].get(order.get("issuerOrder"))
    require(node and node.get("reachable", True), "busy")
    require(not node["stopped"], "denied")


def received_proofs(local, entry):
    if entry is None:
        return
    proof_records = local.setdefault("proofs", {})
    evidence = entry.get("evidence")
    for proof in (entry.get("send"), evidence, entry.get("cost"), entry.get("disclosure")):
        if proof:
            proof_records[proof["proofRef"]] = proof


def effect_key(effect):
    return {key: effect[key] for key in EFFECT_FIELDS}


def settle_effect(effect, outcome):
    prior = effect["evidence"]["outcome"]
    require(prior in ("unknown", outcome), "conflict")
    if prior == "unknown":
        effect.setdefault("evidenceHistory", []).append(effect["evidence"])
        effect["evidence"] = dict(effect_key(effect), proofRef=token("effect-proof-"), outcome=outcome)


def action(local, auth, order, operation, member, active_cfg, command):
    cfg, obj = order["config"], order["delegated"]
    executor = cfg["local"]["principal"]
    key = attempt_key(obj, executor)
    attempts = local.setdefault("attempts", {})
    entry = attempts.get(key)
    attempt = entry["attempt"] if entry else None
    effect = auth["effects"].get(attempt)
    if command == "observe":
        require(effect is not None, "unknown")
        received_proofs(local, effect)
        return
    if command == "discard":
        # The enclosed provider can withdraw a queued submission that never committed an effect.
        require(effect is not None, "unknown")
        require(auth_current(cfg, auth), "denied")
        settle_effect(effect, "notExecuted")
        received_proofs(local, effect)
        return
    live_boundary(auth, order, operation, member, active_cfg)
    if command == "prepare":
        if not entry:
            attempts[key] = dict(operation=obj["operation"], assignment=obj["assignment"], executor=executor,
                                 attempt=token("attempt-"), localState="prepared", orderId=order["id"])
        return
    require(entry is not None, "unknown")
    if command == "send":
        require(member.get("attempt") in (None, attempt), "conflict")
        if effect is None:
            require(operation["spent"] + member["units"] <= operation["ceiling"], "denied")
            key_fields = effect_key(entry)
            member["attempt"] = attempt
            auth["effects"][attempt] = effect = dict(key_fields, units=member["units"], unit=member["unit"],
                send=dict(key_fields, proofRef=token("send-proof-")),
                evidence=dict(key_fields, proofRef=token("effect-proof-"), outcome="unknown"),
                dispatchedText=order["text"])
        entry["localState"] = "submitted"
    else:
        require(effect is not None, "unknown")
        if command == "execute":
            require(effect["evidence"]["outcome"] != "notExecuted", "conflict")
            if effect["evidence"]["outcome"] != "done":
                effect["report"] = f"Word count: {len(effect['dispatchedText'].split())}."
                settle_effect(effect, "done")
        elif command == "charge":
            if "cost" not in effect:
                require(operation["spent"] + effect["units"] <= operation["ceiling"], "denied")
                effect["cost"] = dict(effect_key(effect), proofRef=token("cost-proof-"), costRef=token("charge-"))
                operation["spent"] += effect["units"]
        elif command == "publish":
            require(effect["evidence"]["outcome"] == "done", "busy")
            if "disclosure" not in effect:
                effect["disclosure"] = dict(effect_key(effect), proofRef=token("release-proof-"))
    received_proofs(local, effect)


def automatic(local, auth, order, operation, member, active_cfg):
    attempt = attempt_record(local, order)
    effect = auth["effects"].get(attempt["attempt"]) if attempt else None
    if attempt is None:
        command = "prepare"
    elif effect is None:
        command = "send"
    elif effect["evidence"]["outcome"] == "unknown":
        command = "execute"
    elif effect["evidence"]["outcome"] == "done" and "cost" not in effect:
        command = "charge"
    elif effect["evidence"]["outcome"] == "done" and "disclosure" not in effect:
        command = "publish"
    else:
        return
    try:
        action(local, auth, order, operation, member, active_cfg, command)
    except Refusal:
        return


def freeze_proof(local, auth, member, request):
    require(member.get("round") == request["round"], "conflict")
    key = encode([request["operation"], request["assignment"], request["round"], member["executor"]]).decode()
    archived = local.setdefault("freezeProofs", {})
    if key not in archived:
        effect = auth["effects"].get(member.get("attempt"))
        state = "unsent"
        if member.get("attempt"):
            state = "unknown" if not effect else "done" if effect["evidence"]["outcome"] == "done" else "attempted"
        report = dict(request, executor=member["executor"], state=state, proofRef=token("fence-proof-"))
        archived[key] = report
        local.setdefault("proofs", {})[report["proofRef"]] = report
    report = archived[key]
    member.setdefault("freezeProofs", {})[request["round"]] = report
    return report


def evidence_receipt(local, auth, request):
    effect = auth["effects"].get(request["attempt"])
    require(effect and all(effect[key] == request[key] for key in EFFECT_FIELDS), "unknown")
    receipt = effect["evidence"] if request["kind"] == "effect" else effect.get("cost")
    require(receipt is not None and local.setdefault("proofs", {}).get(receipt["proofRef"]) == receipt, "unknown")
    if request["kind"] == "cost":
        require(receipt["costRef"] == request["costRef"], "unknown")
    return ("effect.receipt" if request["kind"] == "effect" else "cost.receipt"), receipt


def ingest_evidence(local, auth, kind, obj, cfg):
    require(obj["executor"] == cfg["peer"]["principal"], "unknown")
    operation = auth["operations"].get(obj["operation"])
    member = operation and operation["members"].get(obj["assignment"])
    require(operation and operation["coordinator"] == cfg["local"]["principal"] and member
            and member["pair"] == cfg["pair"] and member["executor"] == obj["executor"], "unknown")
    effect = auth["effects"].get(obj["attempt"])
    require(effect and all(effect[field] == obj[field] for field in EFFECT_FIELDS), "unknown")
    prior = local.setdefault("evidence", {})
    key = encode([*(obj[field] for field in EFFECT_FIELDS), kind, obj.get("costRef")]).decode()
    old = prior.get(key)
    if old == obj:
        return
    actual = effect.get("cost") if kind == "cost.receipt" else effect["evidence"]
    if kind == "effect.receipt" and obj in effect.get("evidenceHistory", []):
        return
    require(obj == actual, "conflict")
    if old:
        require(kind == "effect.receipt" and old["outcome"] == "unknown" and obj["outcome"] != "unknown", "conflict")
    prior[key] = obj
