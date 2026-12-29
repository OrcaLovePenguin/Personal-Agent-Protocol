"""Durable local ledgers and the trusted synthetic fixture authority."""
import contextlib
import json
import sqlite3
import time
from datetime import datetime
from uuid import uuid4


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def token(prefix):
    return prefix + uuid4().hex[:12]


class Refusal(Exception):
    def __init__(self, code):
        self.code = code


def require(condition, code="invalid"):
    if not condition:
        raise Refusal(code)


def initial_local():
    return dict(epochs={}, slots={}, stops={}, outbox=[], received=[], assignments={},
                released=[], events=[], commands=[], attempts={}, proofs={}, evidence={})


def initial_authority():
    return dict(revoked=[], clockMs=None, operations={}, grants={}, effects={}, orders={}, namespaceScopes={})


class Store:
    def __init__(self, path, factory=None):
        if factory is None:
            self.db = sqlite3.connect(f"file:{path.resolve()}?mode=rw", uri=True, timeout=2)
        else:
            self.db = sqlite3.connect(path, timeout=2)
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("CREATE TABLE IF NOT EXISTS ledger (id INTEGER PRIMARY KEY, state TEXT NOT NULL)")
            self.db.execute("INSERT OR IGNORE INTO ledger VALUES (1,?)", (encode(factory()).decode(),))
            self.db.commit()

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            old = self.db.execute("SELECT state FROM ledger WHERE id=1").fetchone()[0]
            result = json.loads(old)
            yield result
            new = encode(result).decode()
            if new != old:
                self.db.execute("UPDATE ledger SET state=? WHERE id=1", (new,))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise


def linked_key(cfg):
    return json.dumps([cfg["pair"], cfg["peer"]["principal"], cfg["local"]["principal"]], separators=(",", ":"))


def authority_time(auth):
    return auth["clockMs"] if auth["clockMs"] is not None else time.time_ns() // 1_000_000


def auth_current(cfg, auth):
    grant = auth["grants"].get(cfg["grantRef"])
    return bool(grant and grant["version"] == cfg["grantVersion"]
                and grant["pair"] == cfg["pair"]
                and ("identities" not in grant or all(
                    grant["identities"].get(cfg[side]["endpoint"]) == cfg[side] for side in ("local", "peer")))
                and ("principals" not in grant or grant["principals"] == sorted(
                    [cfg["local"]["principal"], cfg["peer"]["principal"]]))
                and grant["endpoints"] == sorted([cfg["local"]["endpoint"], cfg["peer"]["endpoint"]])
                and [cfg["grantRef"], cfg["grantVersion"]] not in auth["revoked"]
                and grant.get("validFromMs", 0) <= authority_time(auth) < grant["expiresMs"])


def utc_ms(value):
    try:
        return int(datetime.fromisoformat(value[:-1] + "+00:00").timestamp() * 1000)
    except (ValueError, TypeError, OverflowError):
        raise Refusal("invalid") from None
