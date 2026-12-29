"""Adapter for the sealed synthetic Agent under interop/agent."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def command(source, *arguments):
    return [sys.executable, "-B", str(source / "agent.py"), *map(str, arguments)]


def initialize(source, state, fixture):
    host, agent = fixture["host"], fixture["agent"]
    operations = fixture["operations"]
    grant = {
        "pair": fixture["pair"], "version": fixture["grantVersion"], "expiresMs": fixture["expiresMs"],
        "authority": host["principal"],
        "endpoints": sorted([host["endpoint"], agent["endpoint"]]),
        "principals": sorted([host["principal"], agent["principal"]]),
        "identities": {party["endpoint"]: party for party in (host, agent)},
        "directions": {host["principal"]: {name: [fixture["scope"]] for name in operations}},
    }
    context = {
        "local": agent, "peer": host, "pair": fixture["pair"], "scope": fixture["scope"],
        "grantRef": fixture["grantRef"], "grantVersion": fixture["grantVersion"],
        "binding": "pipe", "direction": "accept", "offer": operations, "want": [],
    }
    (state / "agent.json").write_text(json.dumps(context))
    (state / "grants.json").write_text(json.dumps({"clockMs": 0, "grants": {fixture["grantRef"]: grant}}))
    for arguments in (("init-authority", "--authority", state / "authority.db", "--fixture", state / "grants.json"),
                      ("init-agent", "--state", state / "agent.db")):
        subprocess.run(command(source, *arguments), check=True)


def records(source, state):
    done = subprocess.run(command(source, "inspect", "--state", state / "agent.db"), capture_output=True, check=True)
    requests = []
    for slots in json.loads(done.stdout)["slots"].values():
        for request, slot in slots.items():
            order = slot.get("order")
            requests.append({"requestId": request, "orders": [order["id"]] if order else [],
                             "executions": order["invocations"] if order else 0})
    return {"requests": requests}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).parent.parent / "agent")
    parser.add_argument("verb", choices=("run", "records"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    source = args.source.resolve()
    if args.verb == "records":
        print(json.dumps(records(source, args.state)))
        return
    if not (args.state / "agent.db").exists():
        initialize(source, args.state, json.loads(args.context.read_text()))
    serve = command(source, "serve", "--state", args.state / "agent.db", "--authority",
                    args.state / "authority.db", "--context", args.state / "agent.json")
    os.execv(serve[0], serve)


if __name__ == "__main__":
    main()
