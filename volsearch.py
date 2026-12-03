#!/usr/bin/env python3
"""Find which globals a function treats as volatile.

Variables shared with interrupt handlers are declared volatile, and that is
visible in the output — no reuse of a loaded value, no forwarding of a stored
one, no folding of a narrow unsigned load into a signed one — but which ones
are volatile is not visible in a draft. This tries it: given a candidate where
each global is declared on its own `extern` line, it marks subsets of them
volatile, smallest subsets first, and reports the first that matches.

    tools/volsearch.py candidate.c 0x801CDDE8 112 -G 8
    tools/volsearch.py candidate.c 0x801CDDE8 112 -G 8 --max 3

Matching here is trycc's: an exact match, or one differing only in fields the
linker fills in. Confirm with `make`.
"""
import argparse
import itertools
import os
import re
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# An extern or a common (`int x;`), kept as it is when made volatile.
DECL = re.compile(r"^(extern\s+)?(?!volatile|typedef|return|extern\b)([A-Za-z_][\w ]*?)\s+(\*?\s*\w+)\s*;\s*$", re.M)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("addr")
    ap.add_argument("size")
    ap.add_argument("-G", default="0")
    ap.add_argument("--max", type=int, default=4, help="largest subset to try")
    args = ap.parse_args()

    text = open(args.source).read()
    decls = [(m.start(), m.end(), (m.group(1) or "") + m.group(2), m.group(3))
             for m in DECL.finditer(text) if "(" not in m.group(0)]
    if not decls:
        sys.exit("no single-variable declarations to vary")
    names = [d[3].replace("*", "").strip() for d in decls]
    print(f"varying {len(decls)} variable(s): {', '.join(names)}")

    tried = 0
    for k in range(0, min(args.max, len(decls)) + 1):
        for subset in itertools.combinations(range(len(decls)), k):
            out = text
            for i in sorted(subset, reverse=True):
                s, e, typ, name = decls[i]
                ext, _, base = typ.rpartition("extern ")
                out = out[:s] + f"{'extern ' if _ else ''}volatile {base} {name};" + out[e:]
            with tempfile.NamedTemporaryFile("w", suffix=".c", delete=False) as f:
                f.write(out)
                path = f.name
            r = subprocess.run([sys.executable, os.path.join(REPO, "tools", "trycc.py"),
                                path, args.addr, args.size, "-G", args.G],
                               capture_output=True, text=True).stdout
            os.unlink(path)
            tried += 1
            if "MATCH" in r or ("only" in r and "relocated" in r):
                chosen = [names[i] for i in subset]
                print(f"match after {tried} tries, volatile: {', '.join(chosen) or 'none'}")
                return 0
    print(f"no subset of up to {args.max} matched ({tried} tries)")
    return 1


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
