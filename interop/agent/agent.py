"""Command line launcher for the synthetic PAP Agent."""
import argparse
import json
import os
import selectors
import sqlite3
import struct
import sys
from pathlib import Path

from channel import BOOTSTRAP, Session, now_ms
from ancestor import order_key
from coordinator import operate, queue
from domain import run_jobs
from shape import body, integer, unique_strings
from store import Refusal, Store, encode, initial_authority, initial_local, require, token
from worker import ACTIONS


class Pipe:
    def __init__(self):
        self.input = sys.stdin.fileno()
        self.output = sys.stdout.fileno()
        os.set_blocking(self.input, False)
        os.set_blocking(self.output, False)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.input, selectors.EVENT_READ)
        self.buffer = bytearray()
        self.started = None

    def send(self, raw):
        framed = struct.pack(">I", len(raw)) + raw
        with selectors.DefaultSelector() as output:
            output.register(self.output, selectors.EVENT_WRITE)
            deadline = now_ms() + 250
            while framed:
                remain = deadline - now_ms()
                require(remain > 0 and output.select(remain / 1000), "busy")
                try:
                    count = os.write(self.output, framed)
                except BlockingIOError:
                    continue
                require(count > 0, "gap")
                framed = framed[count:]

    def serve(self, session):
        session.flush()
        while True:
            if self.started is not None:
                require(now_ms() - self.started < 250, "gap")
            events = self.selector.select(0.005)
            if events:
                cap = BOOTSTRAP if session.phase == "hello" else session.max_bytes
                expected = struct.unpack(">I", self.buffer[:4])[0] if len(self.buffer) >= 4 else None
                if expected is not None:
                    require(0 < expected <= cap)
                size = (4 if expected is None else 4 + expected) - len(self.buffer)
                try:
                    data = os.read(self.input, size)
                except BlockingIOError:
                    continue
                if not data:
                    require(not self.buffer, "gap")
                    return
                if self.started is None:
                    self.started = now_ms()
                self.buffer.extend(data)
                if len(self.buffer) >= 4:
                    expected = struct.unpack(">I", self.buffer[:4])[0]
                    require(0 < expected <= cap)
                    if len(self.buffer) == 4 + expected:
                        raw = bytes(self.buffer[4:])
                        self.buffer.clear()
                        self.started = None
                        session.receive(raw)
            # Prefer complete wire frames over queued work at the effect boundary.
            if not self.buffer:
                session.tick()


def read_json(path):
    with open(path, encoding="utf-8") as source:
        return json.load(source)


def config(path):
    cfg = read_json(path)
    require(cfg["binding"] in ("pipe", "queue"))
    for key in ("local", "peer"):
        require(set(cfg[key]) == {"principal", "endpoint", "device", "role"})
        require(all(type(value) is str and value for value in cfg[key].values()))
    if "workDelayMs" in cfg:
        require(integer(cfg["workDelayMs"]) and cfg["workDelayMs"] <= 10000)
    if "offer" in cfg:
        unique_strings(cfg["offer"])
    if "want" in cfg:
        unique_strings(cfg["want"])
    return cfg


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("init-agent", "inspect", "advance", "init-authority", "inspect-authority", "clock", "revoke",
                 "serve", "send", "release", "ingress", "coordinate", "worker", "order-availability", "projection"):
        args = actions.add_parser(name)
        if name in ("init-agent", "inspect", "advance", "serve", "send", "release", "ingress", "coordinate", "worker"):
            args.add_argument("--state", type=Path, required=True)
        if name in ("init-authority", "inspect-authority", "clock", "revoke", "serve", "advance", "coordinate", "order-availability", "projection"):
            args.add_argument("--authority", type=Path, required=True)
        if name in ("serve", "coordinate"):
            args.add_argument("--context", type=Path, required=True)
        if name == "init-authority":
            args.add_argument("--fixture", type=Path, required=True)
        if name == "clock":
            args.add_argument("ms", type=int)
        if name == "revoke":
            args.add_argument("grant_ref")
            args.add_argument("grant_version")
        if name == "send":
            args.add_argument("--pair", required=True)
            args.add_argument("kind")
            args.add_argument("payload", type=Path)
        if name == "release":
            args.add_argument("operation")
        if name == "ingress":
            args.add_argument("mode", choices=("pause", "drain"))
        if name == "worker":
            args.add_argument("operation")
            args.add_argument("step", choices=ACTIONS)
            args.add_argument("--crash-after-authority", action="store_true")
        if name == "order-availability":
            args.add_argument("issuer")
            args.add_argument("order")
            args.add_argument("status", choices=("available", "unreachable"))
        if name == "projection":
            args.add_argument("grant_ref")
            args.add_argument("reader")
            args.add_argument("mode", choices=("full", "redacted"))
        if name == "coordinate":
            args.add_argument("decision", choices=("open", "freeze", "replace", "submit", "cancel-root"))
            args.add_argument("payload", type=Path)
    args = parser.parse_args()
    action = args.action
    if action == "init-agent":
        Store(args.state, initial_local)
        return
    if action == "init-authority":
        fixture = read_json(args.fixture)
        require(set(fixture) <= {"grants", "clockMs"} and "grants" in fixture)
        require(not args.authority.exists(), "conflict")
        authority = Store(args.authority, initial_authority)
        with authority.transaction() as auth:
            auth.update(fixture)
        return
    local = Store(args.state) if hasattr(args, "state") else None
    authority = Store(args.authority) if hasattr(args, "authority") else None
    if action == "serve":
        cfg = config(args.context)
        require(cfg["binding"] == "pipe", "unsupported")
        pipe = Pipe()
        try:
            session = Session(cfg, local, authority, pipe.send)
            pipe.serve(session)
        except Refusal as exc:
            print(f"Channel retired ({exc.code})", file=sys.stderr)
            sys.exit(2)
        except (ValueError, UnicodeError, BrokenPipeError, RecursionError, sqlite3.Error):
            print("Channel retired (invalid or closed transport)", file=sys.stderr)
            sys.exit(2)
        return
    if action == "inspect" or action == "inspect-authority":
        with (local or authority).transaction() as data:
            print(json.dumps(data, indent=2, ensure_ascii=False))
    elif action in ("revoke", "clock", "order-availability", "projection"):
        with authority.transaction() as auth:
            if action == "revoke":
                require(auth["grants"].get(args.grant_ref, {}).get("version") == args.grant_version, "unknown")
                value = [args.grant_ref, args.grant_version]
                if value not in auth["revoked"]:
                    auth["revoked"].append(value)
            elif action == "order-availability":
                ancestor = auth.setdefault("orders", {}).get(order_key(args.issuer, args.order))
                require(ancestor is not None, "unknown")
                ancestor["reachable"] = args.status == "available"
            elif action == "projection":
                grant = auth["grants"].get(args.grant_ref)
                require(grant and args.reader in grant.get("principals", []), "unknown")
                grant.setdefault("reportProjection", {})[args.reader] = args.mode
            else:
                require(integer(args.ms) and (auth["clockMs"] is None or args.ms >= auth["clockMs"]))
                auth["clockMs"] = args.ms
    elif action == "advance":
        with local.transaction() as ledger, authority.transaction() as auth:
            run_jobs(ledger, auth, None, now_ms())
    elif action == "send":
        with local.transaction() as ledger:
            print(queue(ledger, args.pair, args.kind, read_json(args.payload)))
    elif action == "coordinate":
        cfg = config(args.context)
        with local.transaction() as ledger, authority.transaction() as auth:
            print(operate(ledger, auth, cfg, args.decision, read_json(args.payload)))
    else:
        with local.transaction() as ledger:
            if action == "worker":
                require(not args.crash_after_authority or args.step == "send")
                reference = token("ctl-")
                ledger.setdefault("workerControls", []).append(dict(id=reference, operation=args.operation,
                    step=args.step, crashAfterAuthority=args.crash_after_authority))
                print(reference)
            if action == "release":
                ledger["commands"].append({"action": "release", "operation": args.operation})
            elif action == "ingress":
                ledger["commands"].append({"action": "ingress", "paused": args.mode == "pause"})


if __name__ == "__main__":
    try:
        main()
    except Refusal as exc:
        print(f"Local operation refused ({exc.code})", file=sys.stderr)
        sys.exit(2)
