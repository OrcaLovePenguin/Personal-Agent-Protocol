"""Adapter for the sealed synthetic Host under interop/host.

The sealed Host runs unchanged and reads the trusted settings file itself as its
authority file. It ends after its actions, so it cannot keep running across a cut.
"""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

SUPPORTS = ["trust", "evidence"]


def command(source, state, *arguments):
    return [sys.executable, "-B", str(source / "pap_host.py"), "--config", str(state / "host.json"),
            "--journal", str(state / "host.sqlite"), *map(str, arguments)]


def plan(actions):
    """Translate the case's user actions into this Host's local plan."""
    steps = []
    for action in actions:
        step = {"action": action["do"], "requestId": "req-" + action["request"]}
        if action["do"] == "submit":
            step.update(inputRef="text-" + action["request"], inputVersion="1", text=action["text"])
        elif action["do"] == "cancel":
            step["cancelId"] = "cancel-" + action["request"]
        elif action["do"] == "readEvidence":
            step.update(action="read", evidenceRef=action["ref"])
        steps.append(step)
    return steps


def records(state):
    """Read the Host's journal and what it showed. Its inspect command refuses after revocation."""
    shown = []
    for line in (state / "host.log").read_text().splitlines():
        event = json.loads(line)
        if event["event"] == "work.content":
            shown.append(event["body"])
    journal = sqlite3.connect(state / "host.sqlite")
    rows = [json.loads(row) for (row,) in journal.execute("SELECT state FROM records ORDER BY rowid")]
    journal.close()
    requests = []
    for record in rows:
        mine = [body for body in shown if body["target"]["requestId"] == record["requestId"]]
        cancels = [one.get("receipt", {}).get("state") for one in record["cancellations"].values()]
        requests.append({
            "requestId": record["requestId"],
            "orders": [record["receipt"]["orderId"]] if "receipt" in record else [],
            "stopped": record["submission"] == "stopped",
            "reports": [body["content"]["text"] for body in mine if body["kind"] == "report"],
            "evidence": [body["content"]["excerpt"] for body in mine if body["kind"] == "evidence"],
            "cancel": cancels[-1] if cancels else None,
            "outcome": record.get("result", {}).get("outcome"),
        })
    return {"requests": requests}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=Path(__file__).parent.parent / "host")
    parser.add_argument("verb", choices=("describe", "run", "records"))
    parser.add_argument("--state", type=Path)
    parser.add_argument("--context", type=Path)
    parser.add_argument("--trust", type=Path)
    parser.add_argument("--actions", type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    if args.verb == "describe":
        print(json.dumps({"supports": SUPPORTS}))
        return
    if args.verb == "records":
        print(json.dumps(records(args.state)))
        return
    fixture = json.loads(args.context.read_text())
    del fixture["grantAuthority"]  # This Host takes no such member: it is the authority itself.
    (args.state / "host.json").write_text(json.dumps(fixture))
    (args.state / "plan.json").write_text(json.dumps(plan(json.loads(args.actions.read_text()))))
    # Delivered content and operator events go to a log that survives a killed process.
    log = os.open(args.state / "host.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    os.dup2(log, 2)
    run = command(source, args.state, "--authority", args.trust, "run", "--actions", args.state / "plan.json")
    os.execv(run[0], run)


if __name__ == "__main__":
    main()
