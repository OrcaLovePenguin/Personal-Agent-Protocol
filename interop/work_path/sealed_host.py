"""Adapter for the sealed synthetic Host under interop/host."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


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
        steps.append(step)
    return steps


def records(source, state):
    done = subprocess.run(command(source, state, "inspect"), capture_output=True, check=True)
    delivered = []
    for line in (state / "host.log").read_text().splitlines():
        event = json.loads(line)
        if event["event"] == "work.content" and event["body"]["kind"] == "report":
            delivered.append(event["body"])
    return {"requests": [{
        "requestId": record["requestId"],
        "orders": [record["work"]["orderId"]] if "work" in record else [],
        "stopped": record["submission"] == "stopped",
        "reports": [body["content"]["text"] for body in delivered
                    if body["target"]["requestId"] == record["requestId"]],
    } for record in json.loads(done.stdout)["records"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).parent.parent / "host")
    parser.add_argument("verb", choices=("run", "records"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--actions", type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    if args.verb == "records":
        print(json.dumps(records(source, args.state)))
        return
    (args.state / "host.json").write_text(args.context.read_text())
    (args.state / "plan.json").write_text(json.dumps(plan(json.loads(args.actions.read_text()))))
    # Delivered content and operator events go to a log that survives a killed process.
    log = os.open(args.state / "host.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    os.dup2(log, 2)
    run = command(source, args.state, "run", "--actions", args.state / "plan.json")
    os.execv(run[0], run)


if __name__ == "__main__":
    main()
