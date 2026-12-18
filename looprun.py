"""Local run journal for llmloop. Never store keys, prompts or hidden reasoning."""
import contextlib
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading


def identity(row):
    addr = row["addr"]
    addr = int(addr, 16) if isinstance(addr, str) else addr
    if not re.fullmatch(r"[\w-]+", row["prog"]) or not re.fullmatch(r"[A-Za-z_]\w*", row["func"]):
        raise ValueError("invalid program or function")
    return f"{row['prog']}/{addr:08X}"


def directory(row):
    return identity(row) if row.get("layout") == 2 else ""


def batch(funcs):
    unique = {}
    for fn in funcs:
        key = identity(fn)
        if unique.setdefault(key, fn) != fn:
            raise ValueError("conflicting inputs for " + key)
    return list(unique.values())


def atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


@contextlib.contextmanager
def run(root, resume, manifest):
    import fcntl
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        meta = root / "run.json"
        if resume:
            if not meta.exists() or json.loads(meta.read_text()) != manifest:
                raise ValueError("resume requires the original run settings and batch")
        else:
            if any(p.name != ".lock" for p in root.iterdir()):
                raise ValueError("output directory in use, supply --resume or a new directory")
            atomic(meta, json.dumps(manifest, indent=2))
        yield root


def money(value):
    n = Decimal(str(value))
    if not n.is_finite() or n < 0:
        raise ValueError("expected a finite nonnegative dollar amount")
    return n


class Spend:
    """Reserve before dispatch. A pending receipt is never retried automatically."""
    def __init__(self, budget, reserve=None, root=None):
        self.limit = None if budget is None else money(budget)
        self.reserve = money(reserve or 0)
        if self.limit is not None and not self.reserve:
            raise ValueError("--budget requires a positive --reserve-usd per request")
        self.condition = threading.Condition()
        self.inflight = 0
        self.blocked = False
        self.total = Decimal(0)
        self.calls = 0
        if root:
            for receipt in Path(root).glob("work/*/*/r*.receipt"):
                data = json.loads(receipt.read_text())
                if "usage" not in data:
                    raise RuntimeError(f"unresolved request, reconcile before resuming: {receipt}")
                cost = money(data["usage"]["cost"])
                if self.limit is not None and cost > self.reserve:
                    raise ValueError("increase --reserve-usd to cover previous actual cost")
                self.total += cost
        self.initial = self.total

    def request(self, path, system, user, send):
        path = Path(path)
        digest = hashlib.sha256(json.dumps([system, user]).encode()).hexdigest()
        if path.exists():
            data = json.loads(path.read_text())
            if data.get("digest") != digest or "usage" not in data:
                raise RuntimeError(f"prompt changed or request unresolved: {path}")
            return data
        with self.condition:
            while True:
                if self.blocked:
                    raise RuntimeError("run suspended, reconcile request receipts")
                if self.limit is None or self.total + (self.inflight + 1) * self.reserve <= self.limit:
                    break
                if not self.inflight:
                    return None
                self.condition.wait()
            self.inflight += 1
        ok = False
        try:
            atomic(path, json.dumps({"digest": digest, "reserved": str(self.reserve)}))
            answer = send()
            usage = answer.get("usage") or {}
            if usage.get("cost") is None:
                raise RuntimeError(f"missing cost, reconcile request: {path}")
            cost = money(usage["cost"])
            choice = (answer.get("choices") or [{}])[0]
            data = dict(digest=digest, provider=answer.get("provider"), usage=usage,
                        reserved=str(self.reserve), choices=[dict(
                            message={"content": (choice.get("message") or {}).get("content")},
                            finish_reason=choice.get("finish_reason"))])
            atomic(path, json.dumps(data))
            with self.condition:
                self.total += cost
                self.calls += 1
            if self.limit is not None and cost > self.reserve:
                raise RuntimeError(f"actual cost exceeded reservation: {path}")
            ok = True
            return data
        finally:
            with self.condition:
                self.blocked |= not ok
                self.inflight -= 1
                self.condition.notify_all()
