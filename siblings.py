#!/usr/bin/env python3
"""Rank the functions already in C that look most like one still in assembly.

A function that resists matching often has a sibling: the same global tables,
the same callees, the same loop written once already and matched. Copying the
sibling's form (its variable order, its casts, its helper) is far quicker than
searching for one. This lists the candidates, best first, from the linked ELF
and the program image (the evidence tools/twins.py reads), counting

  globals  data addresses both functions reach (through a %hi/%lo pair or $gp)
  callees  call targets both make, compared in call order
  shape    opcodes with every operand masked: bigram overlap, scaled by size

and score = 100 * (0.5 shape + 0.25 globals + 0.25 callees). A function counts
as in C when its unit's C file defines it rather than INCLUDE_ASM-ing it.
Twins of the function in the other programs (identical code once relocated
fields are masked) follow the table.

    tools/siblings.py func_800930E0              # top 10 in the default program (stagecoach.toml)
    tools/siblings.py func_8001A2B4 -p main -n 20
    tools/siblings.py func_80092674 --no-twins   # skip the other programs
"""
import argparse
import collections
import difflib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import twins  # noqa: E402


def profile(prog, addr, size):
    """(globals, callees in order, bigram counter, opcode count) of a function."""
    _strict, loose, lrel, _srel = twins.analyse(prog, addr, size)
    globs = {r[1] for r in lrel if r and r[0] != "func"}
    calls = [r[1] for r in lrel if r and r[0] == "func"]
    ops = []
    for w in prog.words(addr, size):
        op = w >> 26
        ops.append(op if op not in (0, 1, 0x10, 0x12) else (op, w & 0x3F if op == 0 else (w >> 16) & 31))
    grams = collections.Counter(zip(ops, ops[1:]))
    return globs, calls, grams, len(ops)


def dice(a, b):
    """Overlap of two multisets, 0..1."""
    tot = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / tot if tot else 0.0


def unit_of(prog, name):
    path = prog.c_defs.get(name)
    return os.path.splitext(os.path.basename(path))[0] if path else None


def score(t, c):
    """(score, shared globals, shared callees) of candidate profile c for target t."""
    tg, tc, tgr, tn = t
    cg, cc, cgr, cn = c
    shared_g = tg & cg
    shared_c = [x for x in dict.fromkeys(tc) if x in cc]
    gl = len(shared_g) / len(tg | cg) if tg | cg else 0.0
    ca = difflib.SequenceMatcher(None, tc, cc, autojunk=False).ratio() if tc or cc else 0.0
    shape = dice(tgr, cgr) * (min(tn, cn) / max(tn, cn))
    return 100 * (0.5 * shape + 0.25 * gl + 0.25 * ca), shared_g, shared_c


def rank(prog, name):
    """[(score, unit, name, size, shared globals, shared callees)] best first."""
    addr = prog.address_of(name)
    if addr not in prog.funcs:
        addr = next((a for a, (_, n) in prog.funcs.items() if n == name), None)
    if addr is None:
        sys.exit(f"{name}: not a function of {prog.name}")
    target = profile(prog, addr, prog.funcs[addr][0])
    rows = []
    for a, (size, n) in prog.funcs.items():
        unit = unit_of(prog, n)
        if a == addr or unit is None:
            continue
        s, g, c = score(target, profile(prog, a, size))
        rows.append((s, unit, n, size, g, c))
    rows.sort(key=lambda r: (-r[0], r[2]))
    return addr, rows


def other_twins(prog, addr, region):
    """[(program, name, unit or None)] of the function's twins in the other programs."""
    strict, loose, _, _ = twins.analyse(prog, addr, prog.funcs[addr][0])
    out = []
    for other in twins.PROGRAMS:
        if other == prog.name:
            continue
        q = twins.Program(other, region)
        ix = twins.Index(q)
        for a in ix.by_strict.get(strict, []) + ix.by_loose.get(loose, []):
            if a in q.funcs and (other, q.funcs[a][1]) not in [(o, n) for o, n, _ in out]:
                out.append((other, q.funcs[a][1], unit_of(q, q.funcs[a][1])))
    return out


def names(prog, addrs, limit=4):
    shown = [prog.name_of(a) or f"{a:08X}" for a in sorted(addrs)]
    return ",".join(shown[:limit]) + (f"+{len(shown) - limit}" if len(shown) > limit else "") or "-"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("function")
    ap.add_argument("-p", "--program", default=twins.P.default_program,
                    choices=list(twins.PROGRAMS))
    ap.add_argument("-n", type=int, default=10, help="how many candidates (default 10)")
    ap.add_argument("--region", default=twins.P.reference)
    ap.add_argument("--no-twins", action="store_true", help="skip the other programs")
    args = ap.parse_args()

    prog = twins.Program(args.program, args.region)
    addr, rows = rank(prog, args.function)
    size = prog.funcs[addr][0]
    here = unit_of(prog, prog.funcs[addr][1])
    print(f"{args.function}  {args.program}/{here or '(asm)'}  {size} bytes; "
          f"best of {len(rows)} functions in C")
    print(f"{'score':>5}  {'program/unit':<16} {'function':<16} {'size':>5}  "
          f"{'shared globals':<30} shared callees")
    for s, unit, n, sz, g, c in rows[:args.n]:
        print(f"{s:5.1f}  {args.program + '/' + unit:<16} {n:<16} {sz:>5}  "
              f"{names(prog, g):<30} {','.join(prog.name_of(x) or f'{x:08X}' for x in c[:4]) or '-'}"
              + (f"+{len(c) - 4}" if len(c) > 4 else ""))
    if not args.no_twins:
        for other, n, unit in other_twins(prog, addr, args.region):
            print(f"twin   {other}/{unit or '(asm)':<10} {n}" + ("" if unit else "  (not in C)"))
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
