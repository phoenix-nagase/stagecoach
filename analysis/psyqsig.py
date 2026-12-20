#!/usr/bin/env python3
"""Name SDK functions by matching PsyQ library objects against a program.

The signatures are byte patterns of every object in each PsyQ library
release, with the relocated bytes as wildcards and the offset of each label
in the object (github.com/lab313ru/psx_psyq_signatures, JSON per library per
version). They are not in this repository: clone them once,

    git clone --depth 1 https://github.com/lab313ru/psx_psyq_signatures \\
        ~/.cache/psx_psyq_signatures

or point $PSYQ_SIGS at a copy. Then, after make and make split:

    tools/analysis/psyqsig.py --versions <program>   # matches per SDK version
    tools/analysis/psyqsig.py <program> --raw        # every label, every hit
    tools/analysis/psyqsig.py <program> --objects    # each object's code extent
    tools/analysis/psyqsig.py <program> ... > sig.txt
    tools/rename.py --table sig.txt --no-twins --split

The table names a function only when:
- the object matches exactly once in the program, with at least two fixed
  words that are neither `nop` nor `jr $ra` (two empty functions in a row
  match a libsnd object otherwise);
- the label falls on the start of a function of the linked ELF (labels
  inside a function are internal entry points), and the function is no
  longer than the label's stretch of the object (else splat merged it with
  the code after it);
- no other matched object puts a different name there, and no other
  function gets the same name (a static every object of a library has its
  own copy of, as libspu's memclr).
Rows it leaves out are printed as comments with the reason, and so are
names GCC 2.7.2 treats as built-ins (tools/rename.py refuses them without
--allow-builtin), and a function that already has another real name (the
signature's spelling is PsyQ's own, so that is a disagreement to resolve).
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import project  # noqa: E402
import rename  # noqa: E402

SIGS = os.environ.get("PSYQ_SIGS", os.path.expanduser("~/.cache/psx_psyq_signatures"))
P = project.load()
IMG = {p.name: p.load for p in P.programs.values()}
REF = P.reference
GENERIC = {0x00000000, 0x03E00008}          # nop, jr $ra


def compile_sig(sig):
    toks = sig.split()
    rx = b"".join(b"." if t == "??" else re.escape(bytes([int(t, 16)])) for t in toks)
    words = [toks[i:i + 4] for i in range(0, len(toks) - 3, 4)]
    strong = sum(1 for w in words if "??" not in w
                 and int("".join(reversed(w)), 16) not in GENERIC)
    return re.compile(rx, re.S), len(toks), strong


def scan(program, version, region=REF):
    """[(addr, name, lib, obj, extent, nhits, strong)] for every label of
    every object that matches somewhere (word-aligned)."""
    if not os.path.isdir(os.path.join(SIGS, version)):
        sys.exit(f"no signatures for version {version} under {SIGS}; see the "
                 "docstring for where to get them (or set $PSYQ_SIGS)")
    data = open(os.path.join(REPO, "disc", region, f"{program}.text"), "rb").read()
    base = IMG[program]
    hits = []
    for f in sorted(glob.glob(os.path.join(SIGS, version, "*.json"))):
        lib = os.path.basename(f)[:-5]
        for o in json.load(open(f)):
            if not o.get("sig", "").strip():
                continue
            rx, size, strong = compile_sig(o["sig"])
            at = [m.start() for m in rx.finditer(data) if m.start() % 4 == 0]
            if not at:
                continue
            labels = sorted((l["offset"], l["name"]) for l in o["labels"]
                            if not l["name"].startswith(("loc_", "locret_", "text_")))
            offs = [x for x, _ in labels] + [size]
            for m in at:
                for off, name in labels:
                    nxt = min(x for x in offs if x > off)
                    hits.append((base + m + off, name, lib, o["name"], nxt - off,
                                 len(at), strong))
    return hits


def objects(program, version, region=REF):
    """[(start, end, lib, obj)] of every object that matches exactly once
    with at least two strong words, in address order: the extent of its code
    in the program, which is the evidence for a unit boundary (an object is
    one translation unit, and data is linked in the same order)."""
    seen = {}
    for h in scan(program, version, region):
        if h[5] == 1 and h[6] >= 2:
            seen.setdefault((h[2], h[3]), []).append(h)
    sizes = {}
    for f in sorted(glob.glob(os.path.join(SIGS, version, "*.json"))):
        lib = os.path.basename(f)[:-5]
        for o in json.load(open(f)):
            if o.get("sig", "").strip():
                sizes[(lib, o["name"])] = (len(o["sig"].split()),
                                           {l["name"]: l["offset"] for l in o["labels"]})
    out = []
    for (lib, obj), hs in seen.items():
        size, offs = sizes[(lib, obj)]
        start = hs[0][0] - offs[hs[0][1]]
        out.append((start, start + size, lib, obj))
    return sorted(out)


def functions(program, region=REF):
    """address -> size of each function in the linked ELF."""
    elf = os.path.join(REPO, "build", region, f"{program}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no {os.path.relpath(elf, REPO)}; run make first")
    r = subprocess.run(["mipsel-linux-gnu-readelf", "-sW", elf], capture_output=True, text=True)
    out = {}
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) >= 8 and c[3] == "FUNC" and not c[7].endswith(".NON_MATCHING"):
            a, s = int(c[1], 16), int(c[2], 0)
            out[a] = max(out.get(a, 0), s)
    return out


def current_names(program, region=REF):
    """address -> name: the symbol file's, else the ELF's."""
    out = {a: n for n, a in rename.elf_symbols(program, region).items()}
    for n, a in rename.symbols(program, region).items():
        if n != "_start" or a not in out:
            out[a] = n
    return out


def table(program, version, region=REF):
    """(rows, comments): `program old new` lines and the reasons for the rest."""
    fns = functions(program, region)
    names = current_names(program, region)
    by_addr = {}
    for h in scan(program, version, region):
        if h[0] in fns:
            by_addr.setdefault(h[0], []).append(h)
    rows, notes = [], []
    # A name that several matched objects give to different functions is a
    # static each object has its own copy of (libspu's memclr): one global
    # name cannot stand for them all.
    where = {}
    for a, hs in by_addr.items():
        for h in hs:
            if h[5] == 1 and h[6] >= 2 and fns[a] <= h[4] + 4:
                where.setdefault(h[1], set()).add(a)
    for a in sorted(by_addr):
        good = [h for h in by_addr[a] if h[5] == 1 and h[6] >= 2]
        if not good:
            continue
        good = [h for h in good if fns[a] <= h[4] + 4]   # a trailing nop is padding
        if not good:
            h = by_addr[a][0]
            notes.append(f"{program} 0x{a:08X} {h[1]}: the function is {fns[a]} bytes, "
                         f"the object's stretch {h[4]}: merged with what follows")
            continue
        new = {h[1] for h in good}
        src = sorted({f"{h[2]}:{h[3]}" for h in good})
        if len(new) > 1:
            notes.append(f"{program} 0x{a:08X}: several names {sorted(new)} ({', '.join(src)})")
            continue
        new = new.pop()
        cur = names.get(a, f"func_{a:08X}")
        if len(where[new]) > 1:
            notes.append(f"{program} {cur} {new}  the name of {len(where[new])} functions "
                         f"(a static in several objects: {', '.join(src)}); not named")
            continue
        if cur == new:
            continue
        why = f"{', '.join(src)}"
        if new in rename.BUILTINS:
            notes.append(f"{program} {cur} {new}  built-in name ({why}); test with --allow-builtin")
        elif not rename.ADDR_NAME.fullmatch(cur):
            notes.append(f"{program} {cur} {new}  DISAGREES with the name it has ({why})")
        else:
            rows.append(f"{program} {cur} {new}  # {why}")
    return rows, notes


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("programs", nargs="+", choices=sorted(IMG))
    ap.add_argument("--version", default="370", help="PsyQ release (directory name)")
    ap.add_argument("--versions", action="store_true",
                    help="count objects matched once for every version")
    ap.add_argument("--raw", action="store_true", help="every label of every match")
    ap.add_argument("--objects", action="store_true",
                    help="each object matched once: its code extent and the functions in it")
    a = ap.parse_args()
    if not os.path.isdir(SIGS):
        sys.exit(f"no signatures at {SIGS}; see the docstring (or set $PSYQ_SIGS)")
    for p in a.programs:
        if a.versions:
            for v in sorted(d for d in os.listdir(SIGS) if d.isdigit()):
                u = [h for h in scan(p, v) if h[5] == 1 and h[6] >= 2]
                print(f"{p} {v}: {len({(h[2], h[3]) for h in u})} objects matched once")
        elif a.objects:
            fns = functions(p)
            names = current_names(p)
            for start, end, lib, obj in objects(p, a.version):
                inside = [names.get(f, f"func_{f:08X}") for f in sorted(fns)
                          if start <= f < end]
                print(f"{start:08X}-{end:08X} {lib}:{obj:<14} {' '.join(inside)}")
        elif a.raw:
            for h in sorted(scan(p, a.version)):
                print(f"{h[0]:08X} {h[1]:<28} {h[2]}:{h[3]} stretch={h[4]:#x} "
                      f"hits={h[5]} strong={h[6]}")
        else:
            rows, notes = table(p, a.version)
            print(f"# {p}: {len(rows)} names from PsyQ {a.version}")
            for r in rows:
                print(r)
            for n in notes:
                print(f"# {n}")


if __name__ == "__main__":
    main()
