"""Verified issuer-scoped ancestry and atomic stop/commit ordering."""
from store import authority_time, encode, require, token, utc_ms


def order_key(issuer, order):
    return encode([issuer, order]).decode()


def lineage_keys(delegate):
    return [order_key(node["agent"], node["order"]) for node in delegate["lineage"]]


def tracked_orders(auth):
    return auth.setdefault("orders", {})


def establish_root(auth, delegate, coordinator):
    keys = lineage_keys(delegate)
    if len(keys) == 1:
        require(delegate["lineage"][0]["agent"] == coordinator, "denied")
        root = tracked_orders(auth).setdefault(keys[0], {"parent": None, "stopped": False, "reachable": True})
        require(root["parent"] is None, "denied")
    return resolve_lineage(auth, delegate, coordinator)


def resolve_lineage(auth, delegate, coordinator):
    require(delegate["lineage"][-1]["agent"] == coordinator, "conflict")
    keys = lineage_keys(delegate)
    parent = None
    for key in keys:
        row = tracked_orders(auth).get(key)
        require(row is not None, "unknown")
        require(row["parent"] == parent, "conflict")
        parent = key
    return keys


def live_ancestors(auth, operation, delegate, coordinator):
    keys = resolve_lineage(auth, delegate, coordinator)
    require(keys == operation["ancestors"], "conflict")
    for key in keys:
        row = tracked_orders(auth)[key]
        require(row.get("reachable", True), "busy")
        require(not row["stopped"], "denied")
        if "operation" in row:
            parent_operation = auth["operations"].get(row["operation"])
            require(parent_operation is not None, "unknown")
            parent = parent_operation["members"].get(row["assignment"])
            require(parent is not None, "unknown")
            delegated = parent["delegate"]
            grant_ref, grant_version = delegated["grantRef"], delegated["grantVersion"]
            grant = auth["grants"].get(grant_ref)
            require(grant and grant["version"] == grant_version and [grant_ref, grant_version] not in auth["revoked"]
                    and grant.get("validFromMs", 0) <= authority_time(auth)
                    < min(grant["expiresMs"], utc_ms(delegated["expiresAt"])), "denied")
            require(parent_operation["current"] == row["assignment"] and not parent.get("round")
                    and not parent.get("stopped") and not parent_operation["cancelled"], "denied")
    return keys


def record_child(auth, operation, member, order):
    delegate = member["delegate"]
    keys = resolve_lineage(auth, delegate, operation["coordinator"])
    key = order_key(member["executor"], order["id"])
    stored = tracked_orders(auth).setdefault(key, dict(parent=keys[-1], stopped=False, reachable=True,
                                     operation=delegate["operation"], assignment=delegate["assignment"],
                                     executor=member["executor"]))
    require(stored["parent"] == keys[-1] and stored["operation"] == delegate["operation"]
            and stored["assignment"] == delegate["assignment"], "conflict")
    order["issuerOrder"] = key


def direct_members(auth, key):
    for operation in auth["operations"].values():
        if operation.get("ancestors", [None])[-1] == key:
            yield from operation["members"].values()


def fence_children(local, auth, key, queue):
    order = tracked_orders(auth).get(key)
    require(order is not None, "unknown")
    require(order.get("reachable", True), "busy")
    if not order["stopped"]:
        order["stopped"] = True
    for member in direct_members(auth, key):
        member["stopped"] = True
        if "rootCancelId" not in member:
            cancel = member["rootCancelId"] = token("stop-")
            queue(local, member["pair"], "work.cancel",
                  dict(requestId=member["delegate"]["requestId"], cancelId=cancel))


def renew_stops(local, auth, key, queue):
    for member in direct_members(auth, key):
        cancel = member.get("rootCancelId")
        if member.get("settled") or not cancel:
            continue
        prior = [row for row in local["outbox"] if row["pair"] == member["pair"]
                 and row["type"] == "work.cancel" and row["body"]["cancelId"] == cancel]
        if prior and prior[-1]["state"] == "confirmed":
            queue(local, member["pair"], "work.cancel", prior[-1]["body"])


def children_settled(auth, key):
    return all(member.get("settled") for member in direct_members(auth, key))
