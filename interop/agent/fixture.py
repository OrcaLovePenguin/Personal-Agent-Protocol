"""Initialize an isolated, editable synthetic fixture for a third-party driver."""
import argparse
from pathlib import Path
from shape import OPERATIONS
from store import Store, encode, initial_authority, initial_local, require


def endpoint(principal, identifier, device, role="agent"):
    return dict(principal=principal, endpoint=identifier, device=device, role=role)


def context(local, peer, pair, ref, offer, want, **settings):
    direction = "dial" if local["endpoint"].encode() < peer["endpoint"].encode() else "accept"
    return dict(local=local, peer=peer, pair=pair, grantRef=ref, grantVersion="1",
                binding="pipe", direction=direction, offer=offer, want=want, scope="count-text", **settings)


def authority_entry(local, peer, pair, sender, operations):
    return dict(pair=pair, version="1", expiresMs=10000, authority=sender,
                endpoints=sorted([local["endpoint"], peer["endpoint"]]),
                principals=sorted([local["principal"], peer["principal"]]),
                identities={party["endpoint"]: party for party in (local, peer)},
                directions={sender: {op: ["count-text"] for op in operations}})


def put(directory, name, value):
    with (directory / (name + ".json")).open("xb") as destination:
        destination.write(encode(value) + b"\n")


def candidate(letter, assignment, text):
    return dict(executor=letter, pair="pair-A" + letter, scope="count-text", unit="synthetic", units=1, text=text,
                delegate=dict(requestId="request-" + letter, root="root-work", parent="root-work",
                              lineage=[dict(agent="A", order="root-work")],
                              operation="count-operation", assignment=assignment, goalRef="word-count-v1",
                              grantRef="grant-A" + letter, grantVersion="1", expiresAt="1970-01-01T00:00:09Z",
                              budgetRef="reservation-" + letter, redelegate=False,
                              context={"ref": "synthetic-words", "version": "1"}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path, help="new directory to hold synthetic fixture databases and context")
    parser.add_argument("--extended-host", action="store_true", help="also authorize work.cancel, input.status and chat.status")
    parser.add_argument("--text", default="café tea leaf mint", help="synthetic input for the delegated operation")
    parser.add_argument("--manual-worker", action="store_true", help="drive each delegated commit with agent.py worker")
    options = parser.parse_args()
    root = options.directory
    require(not root.exists(), "conflict")
    root.mkdir(mode=0o700, parents=True)
    host = endpoint("desk-host", "01-host", "desk-device", "app")
    agent = endpoint("count-agent", "02-agent", "count-device")
    a, b, c = (endpoint(letter, f"1{index}-{letter}", f"{letter}-device") for index, letter in enumerate("ABC", 1))
    app_ops = ["input.prepare", "chat.send", "work.submit", "work.status", "work.result.get", "work.read"]
    if options.extended_host:
        app_ops += ["work.cancel", "input.status", "chat.status"]
    put(root, "count", context(agent, host, "pair-count", "grant-count", app_ops, [], allocator="fixture"))
    put(root, "host", context(host, agent, "pair-count", "grant-count", [], app_ops, allocator="fixture"))
    grants = {"grant-count": authority_entry(agent, host, "pair-count", host["principal"], app_ops)}
    for other in (b, c):
        suffix = "A" + other["principal"]
        pair, grant = "pair-" + suffix, "grant-" + suffix
        put(root, suffix, context(a, other, pair, grant, [], list(OPERATIONS)))
        put(root, suffix[::-1], context(other, a, pair, grant, list(OPERATIONS), [],
                                         manualWorker=options.manual_worker))
        grants[grant] = authority_entry(a, other, pair, "A", list(OPERATIONS))
    with Store(root / "authority.db", initial_authority).transaction() as auth:
        auth.update(clockMs=0, grants=grants)
    for name in ("count", "A", "B", "C"):
        Store(root / (name + ".db"), initial_local)
    put(root, "open", dict(ceiling=1, unit="synthetic", member=candidate("B", "1", options.text)))
    put(root, "submit-B", dict(operation="count-operation", assignment="1"))
    put(root, "freeze-B", dict(operation="count-operation", assignment="1", revision=1))
    put(root, "replace-B-with-C", dict(operation="count-operation", assignment="1", revision=2,
                                      round="1", member=candidate("C", "2", options.text)))
    put(root, "submit-C", dict(operation="count-operation", assignment="2"))
    put(root, "stop-root", dict(operation="count-operation"))


if __name__ == "__main__":
    main()
