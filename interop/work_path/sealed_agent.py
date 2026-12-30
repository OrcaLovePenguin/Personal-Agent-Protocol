"""Adapter for the sealed synthetic Agent under interop/agent.

The sealed Agent's session, ledger and permission code run unchanged. This file
supplies the transport loop, so one process can serve a new channel after a cut,
feeds the trusted settings file to its authority store, and replaces the worker.
"""

import argparse
import contextlib
import json
import os
from pathlib import Path
import select
import sqlite3
import struct
import subprocess
import sys

SUPPORTS = ["reconnect", "trust", "worker"]


def command(source, *arguments):
    return [sys.executable, "-B", str(source / "agent.py"), *map(str, arguments)]


def initialize(source, state, fixture):
    host, agent = fixture["host"], fixture["agent"]
    operations = fixture["operations"]
    grant = {
        "pair": fixture["pair"], "version": fixture["grantVersion"], "expiresMs": fixture["expiresMs"],
        "authority": fixture["grantAuthority"],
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


def serve(source, state, trust, worker, setup_fd):
    sys.path.insert(0, str(source))
    import agent
    import channel
    import domain
    import shape
    import store

    class Authority(store.Store):
        """Re-read the trusted settings at every authority transaction."""

        @contextlib.contextmanager
        def transaction(self):
            with super().transaction() as auth:
                settings = json.loads(trust.read_text())
                auth["clockMs"] = settings["nowMs"]
                auth["revoked"] = [[one["grantRef"], one["grantVersion"]] for one in settings["revoked"]]
                yield auth

    def work(local, auth, ready_cfg, now):
        """Stand in for the job only; every ledger change uses the sealed functions."""
        mode = json.loads(worker.read_text())["mode"]
        if mode == "normal":
            return domain.run_jobs(local, auth, ready_cfg, now)
        for slots in local["slots"].values():
            for slot in slots.values():
                order = slot.get("order")
                if not order or order["stage"] in shape.TERMINAL:
                    continue
                if not order["invocations"]:  # Queued, whatever stage the ledger reports.
                    if now < order.get("notBeforeMs", 0):  # The ledger's own dispatch time.
                        continue
                    domain.change(order, "running")
                    order.update(invocations=order["invocations"] + 1, dueMs=now)
                if mode == "succeed":
                    order["report"] = f"Word count: {len(order['text'].split())}."
                    stage, outcome = "completed", "success"
                elif mode == "fail":
                    stage, outcome = "failed", "failure"
                elif mode == "stop" and order["cancelRequested"]:
                    stage, outcome = "cancelled", "cancelled"
                else:
                    continue
                domain.change(order, stage)
                domain.complete(order, outcome)
                domain.settle_stop(local, auth, order["config"], order)

    channel.run_jobs = work
    cfg = agent.config(state / "agent.json")
    local, authority = store.Store(state / "agent.db"), Authority(state / "authority.db")
    pipe = agent.Pipe()

    def open_channel():
        session = channel.Session(cfg, local, authority, pipe.send)
        session.flush()
        return session

    buffer = b""
    try:
        if setup_fd is not None:
            # The synthetic session (and its 500 ms hello clock) starts after database setup.
            with os.fdopen(setup_fd, "wb") as setup:
                setup.write(b"1")
        session = open_channel()
        while True:
            if select.select([pipe.input], [], [], 0.005)[0]:
                data = os.read(pipe.input, 65536)
                if not data:
                    return
                buffer += data
            while len(buffer) >= 4 and len(buffer) >= 4 + (size := struct.unpack(">I", buffer[:4])[0]):
                raw, buffer = buffer[4:4 + size], buffer[4 + size:]
                if raw:
                    session.receive(raw)
                else:  # A channel cut: confirm it and accept a new channel.
                    pipe.send(b"")
                    session = open_channel()
            if not buffer:
                session.tick()
    except (store.Refusal, ValueError, UnicodeError, BrokenPipeError, RecursionError, sqlite3.Error) as error:
        print(f"Channel retired ({getattr(error, 'code', 'invalid or closed transport')})", file=sys.stderr)
        sys.exit(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=Path(__file__).parent.parent / "agent")
    parser.add_argument("verb", choices=("describe", "run", "records"))
    parser.add_argument("--state", type=Path)
    parser.add_argument("--context", type=Path)
    parser.add_argument("--trust", type=Path)
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--setup-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    source = args.source.resolve()
    if args.verb == "describe":
        print(json.dumps({"supports": SUPPORTS}))
    elif args.verb == "records":
        print(json.dumps(records(source, args.state)))
    else:
        if not (args.state / "agent.db").exists():
            initialize(source, args.state, json.loads(args.context.read_text()))
        serve(source, args.state, args.trust, args.worker, args.setup_fd)


if __name__ == "__main__":
    main()
