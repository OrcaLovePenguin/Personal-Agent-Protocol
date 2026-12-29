"""Local coordinator controls. All dispatch fences live in the fixture authority."""
from shape import OPERATIONS, body
from store import authority_time, require, token, utc_ms


def queue(local, pair, kind, obj):
    require(kind in OPERATIONS and kind != "work.submit", "unsupported")
    body(kind, obj)
    row = dict(id=token("out-"), pair=pair, type=kind, body=obj, state="queued")
    local["outbox"].append(row)
    return row["id"]


def verify_member(auth, coordinator, item):
    needed = {"executor", "pair", "scope", "units", "unit", "text", "delegate"}
    require(needed <= item.keys() <= needed | {"contextBaseAvailable"})
    obj = item["delegate"]
    body("work.delegate", obj)
    grant = auth["grants"].get(obj["grantRef"])
    require(grant and grant["version"] == obj["grantVersion"] and grant["pair"] == item["pair"]
            and [obj["grantRef"], obj["grantVersion"]] not in auth["revoked"], "denied")
    require(grant.get("validFromMs", 0) <= authority_time(auth)
            < utc_ms(obj["expiresAt"]) <= grant["expiresMs"], "denied")
    require(coordinator != item["executor"] and sorted(grant.get("principals", [])) == sorted([coordinator, item["executor"]]), "denied")
    require(item["scope"] in grant["directions"].get(coordinator, {}).get("work.delegate", [])
            and item["scope"] in grant["directions"].get(coordinator, {}).get("work.cancel", []), "denied")
    require(len(obj["lineage"]) == 1 and obj["lineage"][0]["agent"] == coordinator and not obj["redelegate"], "denied")
    require(type(item["text"]) is str and bool(item["text"]))
    item["text"].encode("utf-8")
    require(type(item["units"]) is int and item["units"] >= 0 and type(item["unit"]) is str and bool(item["unit"]))


def open_operation(auth, cfg, supplied):
    require(set(supplied) == {"ceiling", "unit", "member"})
    coordinator = cfg["local"]["principal"]
    member = supplied["member"]
    verify_member(auth, coordinator, member)
    obj = member["delegate"]
    require(obj["assignment"] == "1" and obj["operation"] not in auth["operations"], "conflict")
    require(type(supplied["ceiling"]) is int and 0 <= member["units"] <= supplied["ceiling"]
            and member["unit"] == supplied["unit"], "denied")
    auth["operations"][obj["operation"]] = dict(coordinator=coordinator, cancelled=False, current="1",
          revision=1, ceiling=supplied["ceiling"], unit=supplied["unit"], spent=0, members={"1": member})
    return obj["operation"]


def get_operation(auth, cfg, op_id):
    operation = auth["operations"].get(op_id)
    require(operation and operation["coordinator"] == cfg["local"]["principal"], "unknown")
    return operation


def operate(local, auth, cfg, action, payload):
    if action == "open":
        return open_operation(auth, cfg, payload)
    op_id = payload["operation"]
    op = get_operation(auth, cfg, op_id)
    current = op["current"]
    member = op["members"][current]
    if action == "freeze":
        require(payload["assignment"] == current and payload["revision"] == op["revision"] and not op["cancelled"], "conflict")
        require(not member.get("round") and member.get("submissionSent"), "conflict")
        known = any(row["pair"] == member["pair"] and row["type"] == "work.receipt"
                    and row["body"]["requestId"] == member["delegate"]["requestId"] for row in local["received"])
        require(known, "conflict")
        round_id = str(op["revision"])
        member["round"] = round_id
        op["revision"] += 1
        return queue(local, member["pair"], "work.freeze", dict(operation=op_id, assignment=current, round=round_id))
    if action == "replace":
        require(payload["assignment"] == current and payload["revision"] == op["revision"]
                and not op["cancelled"], "conflict")
        require(member.get("round") == payload["round"] and member.get("verifiedReport")
                and member["report"]["state"] == "unsent", "conflict")
        candidate = payload["member"]
        verify_member(auth, op["coordinator"], candidate)
        obj, old = candidate["delegate"], member["delegate"]
        require(candidate["executor"] != member["executor"] and candidate["scope"] == member["scope"]
                and candidate["text"] == member["text"] and candidate["unit"] == op["unit"], "denied")
        require(op["spent"] + candidate["units"] <= op["ceiling"], "denied")
        require(all(obj[key] == old[key] for key in ("operation", "goalRef", "root", "parent", "lineage", "context")), "conflict")
        require(candidate["units"] <= member["units"], "denied")
        require(all(candidate["delegate"]["requestId"] != old_member["delegate"]["requestId"]
                    and candidate["delegate"]["budgetRef"] != old_member["delegate"]["budgetRef"]
                    for old_member in op["members"].values()), "conflict")
        require(obj["assignment"] == str(int(current) + 1), "conflict")
        assignment = dict(operation=op_id, assignment=obj["assignment"], round=payload["round"],
                          executor=candidate["executor"], requestId=obj["requestId"],
                          grantRef=obj["grantRef"], grantVersion=obj["grantVersion"])
        candidate["assignment"] = assignment
        op["current"] = obj["assignment"]
        op["revision"] += 1
        op["members"][obj["assignment"]] = candidate
        return queue(local, candidate["pair"], "work.assign", assignment)
    if action == "submit":
        require(payload["assignment"] == current and not op["cancelled"] and not member.get("round")
                and not member.get("submissionSent"), "conflict")
        if current != "1":
            assignment = member["assignment"]
            require(any(row["pair"] == member["pair"] and row["type"] == "assign.receipt"
                        and row["body"]["operation"] == op_id and row["body"]["assignment"] == current
                        and row["body"]["requestId"] == assignment["requestId"] for row in local["received"]), "unknown")
        require(not any(row["pair"] == member["pair"] and row["type"] == "work.delegate"
                        and row["body"] == member["delegate"] for row in local["outbox"]), "conflict")
        return queue(local, member["pair"], "work.delegate", member["delegate"])
    if action == "cancel-root":
        if not op["cancelled"]:
            op["cancelled"] = True
            op["revision"] += 1
            for child in op["members"].values():
                child["stopped"] = True
                cancel_id = child["rootCancelId"] = token("stop-")
                queue(local, child["pair"], "work.cancel",
                      dict(requestId=child["delegate"]["requestId"], cancelId=cancel_id))
        else:
            for child in op["members"].values():
                cancel_id = child["rootCancelId"]
                prior = [row for row in local["outbox"] if row["pair"] == child["pair"]
                         and row["type"] == "work.cancel" and row["body"]["cancelId"] == cancel_id]
                if not child.get("settled") and prior and prior[-1]["state"] == "confirmed":
                    queue(local, child["pair"], "work.cancel", prior[-1]["body"])
        return "stopped" if all(child.get("settled") for child in op["members"].values()) else "pending"
    raise ValueError("Unknown coordinator action")
