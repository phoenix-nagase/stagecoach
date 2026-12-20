#!/usr/bin/env python3
"""Every INCLUDE_ASM stub in src/ against the rows of drafts/parked.txt.

    tools/stubs.py            # per program: stubs, [asm:handwritten], [asm:data],
                              # parked C candidates (row without an asm tag), no row
    tools/stubs.py --list     # the names in each class
    tools/stubs.py --program <program>

Accepts both "program unit function note" and "function program: note".
Exit status 1 if a stub has no row or a row names a function that is no
longer a stub (a stale row) or is listed twice, or if a stub's `/* HASM: */`
marker disagrees with its row: a stub is marked exactly when its row says
[asm:handwritten] or [asm:data] (the marker is what tools/objdiff_report.py
reads, since the parked list is not public). A row for a function that is
in C but still has a draft in drafts/ is not stale, nor is a row for a
function that only another release keeps as assembly (an
INCLUDE_REGION_ASM line); those lines need no row. Without a parked list
(a new game) there is nothing to check, and the status is 0. tools/tags.py
--stubs runs the same check. See docs/tags.md.
"""
import argparse
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import batch  # noqa: E402
import project  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = project.load()
PROGRAMS = P.program_names()
STUB_RE = re.compile(r'^\s*INCLUDE_ASM\(\s*"[^"]*"\s*,\s*(\w+)\s*\)', re.M)
REGION_STUB_RE = re.compile(r'^\s*INCLUDE_REGION_ASM\(\s*"[^"]*"\s*,\s*(\w+)\s*\)', re.M)
HASM_RE = re.compile(r'^\s*INCLUDE_ASM\(\s*"[^"]*"\s*,\s*(\w+)\s*\);\s*/\*\s*HASM:', re.M)
ASM_TAG = re.compile(r"\[asm:(handwritten|data)\]")


def program_of(rel):
    return P.program_of_path(rel)


def find_stubs(root=REPO, marked=False, region=False):
    """{program: [function]} of every INCLUDE_ASM line in src/; with
    marked, only the lines with a HASM marker; with region, the
    INCLUDE_REGION_ASM lines (assembly in another release only) instead."""
    out = {p: [] for p in PROGRAMS}
    rx = REGION_STUB_RE if region else HASM_RE if marked else STUB_RE
    for path in sorted(glob.glob(os.path.join(root, "src", "**", "*.c"), recursive=True)):
        rel = os.path.relpath(path, root)
        text = open(path, errors="replace").read()
        out[program_of(rel)] += rx.findall(text)
    return out


def find_rows(text):
    """[(program, function, asm class or None)] per row of parked.txt."""
    rows = []
    for line in text.splitlines():
        row = batch.parked_row(line)
        if row:
            program, function, note = row
            m = ASM_TAG.search(note)
            rows.append((program, function, m.group(1) if m else None))
    return rows


def draft_names(root=REPO, rows=()):
    """Recognize named drafts and address drafts with an unambiguous parked row."""
    owners = {}
    for program, function, _ in rows:
        owners.setdefault(function, set()).add(program)
    out = set()
    for path in glob.glob(os.path.join(root, "drafts", "*.c")):
        name = os.path.basename(path)[:-2]
        function, _, program = name.rpartition(".")
        if function and program in PROGRAMS:
            out.add((program, function))
        elif re.fullmatch(r"func_[0-9a-fA-F]{8}", name) and len(owners.get(name, ())) == 1:
            out.add((next(iter(owners[name])), name))
    return out


def classify(stubs, rows, drafts=frozenset(), hasm=None, region=None):
    """{program: {stubs, handwritten, data, candidate, norow, stale, dup, hasm}}
    of name lists; hasm: the stubs whose HASM marker disagrees with their row
    (hasm, the marked stubs per program, None to skip the check); region: the
    INCLUDE_REGION_ASM names per program, whose rows are not stale."""
    res = {}
    for p in PROGRAMS:
        mine = {}
        dup = []
        for prog, fn, cls in rows:
            if prog == p:
                if fn in mine:
                    dup.append(fn)
                mine[fn] = cls
        st = list(stubs.get(p, []))
        r = {"stubs": st, "handwritten": [], "data": [], "candidate": [], "norow": [],
             "stale": [], "dup": dup, "hasm": []}
        for fn in st:
            if fn not in mine:
                r["norow"].append(fn)
            elif mine[fn] == "handwritten":
                r["handwritten"].append(fn)
            elif mine[fn] == "data":
                r["data"].append(fn)
            else:
                r["candidate"].append(fn)
        other = set((region or {}).get(p, []))
        r["stale"] = [fn for fn in mine
                      if fn not in st and fn not in other and (p, fn) not in drafts]
        if hasm is not None:
            marked = set(hasm.get(p, []))
            r["hasm"] = [fn for fn in st if (fn in marked) != (mine.get(fn) in ("handwritten", "data"))]
        res[p] = r
    return res


def report(res, show_list=False, programs=PROGRAMS, out=sys.stdout):
    cols = [("stubs", "stubs"), ("handwritten", "[asm:handwritten]"), ("data", "[asm:data]"),
            ("candidate", "parked C candidates"), ("norow", "NO row"), ("stale", "stale rows"),
            ("dup", "duplicate rows"), ("hasm", "HASM marker disagrees")]
    bad = False
    for p in programs:
        r = res[p]
        out.write("%s\n" % p)
        for key, label in cols:
            out.write("  %-22s %4d\n" % (label, len(r[key])))
            if show_list and key != "stubs":
                for fn in r[key]:
                    out.write("      %s\n" % fn)
        bad |= bool(r["norow"] or r["stale"] or r["dup"] or r.get("hasm"))
    return bad


def run(program=None, show_list=False, root=REPO, out=sys.stdout):
    path = os.path.join(root, "drafts", "parked.txt")
    if not os.path.exists(path):
        # A new game parks nothing yet: there is nothing to check against.
        out.write("no drafts/parked.txt: no parked functions to check the stubs against\n")
        return 0
    with open(path) as f:
        rows = find_rows(f.read())
    res = classify(find_stubs(root), rows, draft_names(root, rows), find_stubs(root, marked=True),
                   find_stubs(root, region=True))
    progs = (program,) if program else PROGRAMS
    return 1 if report(res, show_list, progs, out) else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--list", action="store_true", help="names in each class")
    ap.add_argument("--program", choices=PROGRAMS)
    args = ap.parse_args()
    return run(args.program, args.list)


if __name__ == "__main__":
    sys.exit(main())
