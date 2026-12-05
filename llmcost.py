#!/usr/bin/env python3
"""What Claude API calls cost, the client the paid tools use, and an optional
ledger of what they have spent.

    tools/llmcost.py                   # spend per week, from the ledger
    tools/llmcost.py --since 2026-11-29

llmname.py and llmloop.py (with a `claude-` model) call the Messages and
Batch APIs and pay per token. This module prices a response's usage, makes
the SDK client, and keeps the ledger.

Keys. The client reads `anthropic.key` (and llmloop.py `openrouter.key`) from
the directory `$LLM_KEYS`, default `~/.config/stagecoach/`; with no key file,
the Anthropic SDK finds credentials itself (`ANTHROPIC_API_KEY`). A key is
never printed.

Ledger. With `$LLM_LEDGER` set to a tab-separated file, every run that spends
appends one row to it,

    date  model  program  function  outcome  compiles  turns  seconds  usd  note

(for a naming run `function` is the number of units and `outcome` the names
kept; for a loop run they are the number of functions and of matches), and
llmname.py prints the week's spend before it submits. Without it nothing is
recorded and the week's spend reads 0.

Prices are dollars per million tokens (input, output, cache read, 5-minute
cache write), from the Claude API reference; the Batch API charges half of
each.
"""
import argparse
import collections
import datetime
import os
import sys

KEY_DIR = os.path.expanduser(os.environ.get("LLM_KEYS") or "~/.config/stagecoach")
KEY_FILE = os.path.join(KEY_DIR, "anthropic.key")
OPENROUTER_KEY_FILE = os.path.join(KEY_DIR, "openrouter.key")

PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-fable-5-2": (8.00, 40.00, 0.20, 10.00),
}
BATCH_DISCOUNT = 0.5
HEADER = ["date", "model", "program", "function", "outcome", "compiles", "turns",
          "seconds", "usd", "note"]
# Rows written by the tools that call the Messages and Batch APIs; a ledger
# may hold rows from other spending too.
CREDIT_TOOLS = ("llmname", "llmloop")


def ledger():
    """The ledger's path, or None when $LLM_LEDGER is not set."""
    p = os.environ.get("LLM_LEDGER")
    return os.path.expanduser(p) if p else None


def cost(model, usage, batch=False):
    """Dollars for one response's usage (an SDK Usage object or a dict)."""
    get = (lambda k: usage.get(k) or 0) if isinstance(usage, dict) else \
        (lambda k: getattr(usage, k, 0) or 0)
    pi, po, pr, pw = PRICES.get(model, PRICES["claude-opus-5-5"])
    usd = (get("input_tokens") * pi + get("output_tokens") * po
           + get("cache_read_input_tokens") * pr
           + get("cache_creation_input_tokens") * pw) / 1e6
    return usd * (BATCH_DISCOUNT if batch else 1.0)


def key(path=KEY_FILE):
    """The key in `path`, or None if there is no such file."""
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return f.read().strip()


def client(**kw):
    """An SDK client on the key file if there is one, else on the SDK's own
    credentials; the key is never printed."""
    import anthropic
    k = key()
    return anthropic.Anthropic(**({"api_key": k} if k else {}), **kw)


def record(model, program, function, outcome, usd, note="", compiles="",
           turns="", seconds="", path=None):
    """Append one row to the ledger, if there is one."""
    path = path or ledger()
    if not path:
        return
    when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    row = [when, model, program, str(function), outcome, str(compiles),
           str(turns), str(seconds), f"{usd:.2f}", note.replace("\t", " ").replace("\n", " ")]
    new = not os.path.exists(path)
    with open(path, "a") as f:
        if new:
            f.write("\t".join(HEADER) + "\n")
        f.write("\t".join(row) + "\n")


def rows(since=None, path=None):
    path = path or ledger()
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            if since and r["date"][:10] < since:
                continue
            out.append(r)
    return out


def week_of(date):
    """The Sunday a ledger date's week starts on (weeks run Sunday to Saturday)."""
    d = datetime.date.fromisoformat(date[:10])
    return d - datetime.timedelta(days=(d.weekday() + 1) % 7)


def on_credit(row):
    return row.get("note", "").split(" ", 1)[0] in CREDIT_TOOLS


def spent_this_week(today=None, path=None):
    """What the Messages and Batch runs in the ledger spent this week."""
    start = week_of((today or datetime.date.today()).isoformat())
    return sum(float(r["usd"] or 0) for r in rows(path=path)
               if week_of(r["date"]) == start and on_credit(r))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", help="only rows from this date (YYYY-MM-DD)")
    args = ap.parse_args(argv)
    if not ledger():
        print("no ledger: set $LLM_LEDGER to a file", file=sys.stderr)
        return 1
    by = collections.defaultdict(lambda: [0, 0.0])
    for r in rows(args.since):
        tool = r["note"].split(" ", 1)[0] if on_credit(r) else "other"
        k = (week_of(r["date"]).isoformat(), f"{r['model']} ({tool})")
        by[k][0] += 1
        by[k][1] += float(r["usd"] or 0)
    week = None
    for (w, model), (n, usd) in sorted(by.items()):
        if w != week:
            total = sum(v[1] for (w2, _), v in by.items() if w2 == w)
            print(f"week of {w}: ${total:.2f}")
            week = w
        print(f"  {model:<30} {n:>3} runs  ${usd:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
