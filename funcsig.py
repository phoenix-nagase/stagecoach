#!/usr/bin/env python3
"""Recover each function's signature from how it uses the calling convention.

Drafting a function is held back less by unknown data types than by unknown
signatures: a call to something still in assembly comes out as `? func_X(?, ?)`,
and the draft of the caller is wrong in ways that are easy to miss. Guessing
from the few instructions before a call also misreads often — six functions in
this project were first converted with the wrong arity that way.

Two independent signals are used here:

  callee side   which of $a0-$a3 the function reads before writing, and
                whether it sets $v0 before returning
  caller side   which argument registers each call site sets

They are reported together so disagreement is visible rather than averaged
away.

    tools/funcsig.py                  # summary
    tools/funcsig.py --emit           # print recovered declarations
    tools/funcsig.py --header         # regenerate include/functions.h
    tools/funcsig.py --symbol func_X  # the evidence for one function
"""
import argparse
import collections
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

P = project.load()
BOOT = P.boot

BOLD, DIM, RED, YELLOW, GREEN, RESET = (
    "\033[1m", "\033[2m", "\033[31m", "\033[33m", "\033[32m", "\033[0m")

ARGS = ["a0", "a1", "a2", "a3"]

# Instruction shapes, as splat prints them, reduced to (destination, sources).
THREE = re.compile(r"(?:addu|subu|and|or|xor|nor|slt|sltu|mult|multu|div|divu"
                   r"|sllv|srlv|srav|add|sub)\s+\$(\w+), \$(\w+), \$(\w+)")
TWO_IMM = re.compile(r"(?:addiu|addi|andi|ori|xori|slti|sltiu|sll|srl|sra)\s+"
                     r"\$(\w+), \$(\w+), ")
LOAD = re.compile(r"(?:lw|lh|lhu|lb|lbu|lwl|lwr)\s+\$(\w+), \S*\(\$(\w+)\)")
STORE = re.compile(r"(?:sw|sh|sb|swl|swr)\s+\$(\w+), \S*\(\$(\w+)\)")
LUI = re.compile(r"lui\s+\$(\w+), ")
MOVE_FROM = re.compile(r"(?:mflo|mfhi)\s+\$(\w+)")
BRANCH = re.compile(r"(?:beq|bne|blez|bgtz|bltz|bgez|beqz|bnez)\s+\$(\w+)"
                    r"(?:, \$(\w+))?")
JALR = re.compile(r"jalr?\s+\$(\w+)")


def effects(line):
    """(destination register or None, [source registers]) for one instruction."""
    m = THREE.match(line)
    if m:
        return m.group(1), [m.group(2), m.group(3)]
    m = TWO_IMM.match(line)
    if m:
        return m.group(1), [m.group(2)]
    m = LOAD.match(line)
    if m:
        return m.group(1), [m.group(2)]
    m = STORE.match(line)
    if m:
        return None, [m.group(1), m.group(2)]
    m = LUI.match(line)
    if m:
        return m.group(1), []
    m = MOVE_FROM.match(line)
    if m:
        return m.group(1), []
    m = BRANCH.match(line)
    if m:
        return None, [g for g in m.groups() if g]
    m = JALR.match(line)
    if m:
        return None, [m.group(1)]
    return None, []


def analyse(lines):
    """Parameters read before being written, and whether $v0 is set."""
    written, params = set(), []
    sets_v0 = False
    for line in lines:
        # A call clobbers the argument and result registers, so anything read
        # after one tells us nothing about this function's own parameters.
        if re.match(r"jal\b", line):
            written.update(ARGS)
            written.add("v0")
            sets_v0 = False
            continue
        dest, srcs = effects(line)
        for reg in srcs:
            if reg in ARGS and reg not in written and reg not in params:
                params.append(reg)
        if dest:
            written.add(dest)
            if dest == "v0":
                sets_v0 = True
    # The convention is positional: using $a2 implies $a0 and $a1 exist.
    arity = 0
    for i, reg in enumerate(ARGS):
        if reg in params:
            arity = i + 1
    return arity, sets_v0, params


def load(region, program=BOOT.name):
    """name -> (address, instructions, unit) for one program's functions still
    in assembly. One program at a time: a real name (printf) is in all three."""
    funcs = {}
    pattern = os.path.join(REPO, "asm", region, program, "nonmatchings", "**", "*.s")
    for path in glob.glob(pattern, recursive=True):
        text = open(path).read()
        m = re.search(r"^nonmatching (\S+), 0x([0-9A-Fa-f]+)", text, re.M)
        if not m:
            continue
        lines = [re.sub(r"\s+", " ", x).strip()
                 for x in re.findall(r"\*/\s+(\S.*)", text)]
        name = m.group(1)
        # The address from the assembly, never parsed out of the name.
        code = text[text.index(".section .text"):] if ".section .text" in text else text
        mm = re.search(r"/\* \w+ ([0-9A-F]{8}) ", code)
        addr = int(mm.group(1), 16) if mm else 0
        funcs[name] = (addr, lines, os.path.basename(os.path.dirname(path)))
    return funcs


def uses_result(after):
    """Whether code following a call reads $v0 before overwriting it."""
    for line in after:
        if re.match(r"(jal|jalr|jr|j)\b", line):
            return False
        dest, srcs = effects(line)
        if "v0" in srcs:
            return True
        if dest == "v0":
            return False
        if re.match(r"(beq|bne|blez|bgtz|bltz|bgez|beqz|bnez)\b", line):
            # The branch itself was checked above; stop at the block's end.
            return False
    return False


def call_sites(funcs):
    """callee -> [(caller, argument registers set, whether $v0 is used after)]."""
    out = collections.defaultdict(list)
    for caller, (_, lines, _unit) in funcs.items():
        for i, line in enumerate(lines):
            m = re.match(r"jal\s+(\w+)", line)
            if not m:
                continue
            # Only the run of instructions since the previous call or branch
            # can be setting up this call. A wider window picks up register
            # traffic that has nothing to do with it.
            start = i
            while start > 0:
                prev = lines[start - 1]
                if re.match(r"(jal|jr|j|b|beq|bne|blez|bgtz|bltz|bgez|beqz|bnez)\b",
                            prev):
                    break
                start -= 1
            regs = set()
            for w in lines[start:i] + lines[i + 1:i + 2]:
                dest, _ = effects(w)
                if dest in ARGS:
                    regs.add(dest)
            # The delay slot runs before the call, so what follows starts after it.
            out[m.group(1)].append((caller, sorted(regs), uses_result(lines[i + 2:i + 12])))
    return out


HEADER = """#ifndef FUNCTIONS_H
#define FUNCTIONS_H

/* Signatures for every function in the module. Generated by
 * `tools/funcsig.py --header`; do not edit by hand.
 *
 * Included only by tools/ctx.c, so that the decompiler drafting a function
 * knows what its callees look like. Deliberately not included by the sources:
 * these are recovered rather than declared, and a wrong one here should mislead
 * a draft, not break the build.
 *
 * Where a function has already been converted, its real signature is taken
 * from the source. Otherwise it is recovered from the calling convention: the
 * argument registers the function reads before writing, those its call sites
 * set, and whether it leaves a value in the result register. Arguments are
 * typed `int` because the convention says nothing about what they hold.
 *
 * A note on an entry means the two signals disagreed, which is usually a
 * forwarding thunk: it reads nothing itself but passes its registers on.
 */

#include "types.h"
#include "structs.h"
#include "psyq/libgpu.h"

"""


def real_signatures():
    """name -> declaration for functions already converted, from the source."""
    out = {}
    for path in sorted(glob.glob(os.path.join(REPO, BOOT.source_glob))):
        text = open(path).read()
        for m in re.finditer(r"^([A-Za-z_][\w \*]*?)\b(\w+)\(([^;{)]*)\)\s*\{",
                             text, re.M):
            out[m.group(2)] = (f"{m.group(1).strip()} {m.group(2)}"
                               f"({m.group(3).strip()})")
    return out


def misdeclared_void(sites, real):
    """Converted functions declared void whose callers read their result."""
    out = []
    for name, decl in sorted(real.items()):
        if re.match(r"void\s", decl) and any(u for _c, _r, u in sites.get(name, [])):
            callers = sorted({c for c, _r, u in sites[name] if u})
            out.append((name, callers))
    return out


def write_header(rows, sites=None):
    real = real_signatures()
    for name, callers in misdeclared_void(sites or {}, real):
        print(f"  warning: {name} is declared void but {', '.join(callers[:3])}"
              f" use{'s' if len(callers) == 1 else ''} its result", file=sys.stderr)
    lines, seen = [], set()
    for addr, name, unit, arity, ca, v0, n, params in rows:
        seen.add(name)
        if name in real:
            lines.append(f"extern {real[name]};")
            continue
        use = max(arity, ca)
        sig = ", ".join("int" for _ in range(use)) or "void"
        note = "" if arity == ca else "  /* callee %d, callers %d */" % (arity, ca)
        lines.append(f"extern {'int' if v0 else 'void'} {name}({sig});{note}")
    # Converted functions have no split assembly left, so they are not in the
    # recovered set; their callers still need them.
    for name in sorted(set(real) - seen):
        lines.append(f"extern {real[name]};")
    path = os.path.join(REPO, BOOT.functions)
    with open(path, "w") as f:
        f.write(HEADER + "\n".join(lines) + "\n\n#endif /* FUNCTIONS_H */\n")
    print(f"wrote {os.path.relpath(path, REPO)}: {len(lines)} signatures, "
          f"{len(real)} from converted code")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", default=P.reference)
    ap.add_argument("--program", default=BOOT.name, choices=P.program_names(),
                    help="the program to read (--header writes the boot module's)")
    ap.add_argument("--emit", action="store_true")
    ap.add_argument("--header", action="store_true",
                    help="write include/functions.h, merging converted code")
    ap.add_argument("--symbol")
    ap.add_argument("--disagree", action="store_true",
                    help="only where the two signals conflict")
    args = ap.parse_args()

    if args.header and args.program != BOOT.name:
        sys.exit("--header writes include/functions.h, the boot module's")
    funcs = load(args.region, args.program)
    if not funcs:
        sys.exit("no split assembly found; run `make split` first")
    sites = call_sites(funcs)

    rows = []
    for name, (addr, lines, unit) in sorted(funcs.items(), key=lambda kv: kv[1][0]):
        arity, sets_v0, params = analyse(lines)
        seen = sites.get(name, [])
        caller_arity = 0
        for _caller, regs, _used in seen:
            for i, reg in enumerate(ARGS):
                if reg in regs:
                    caller_arity = max(caller_arity, i + 1)
        # A forwarding wrapper never sets $v0 itself, but if its callers read
        # it, it returns whatever its own callee did.
        returns = sets_v0 or any(used for _c, _r, used in seen)
        rows.append((addr, name, unit, arity, caller_arity, returns,
                     len(seen), params))

    if args.symbol:
        for addr, name, unit, arity, ca, v0, n, params in rows:
            if name != args.symbol:
                continue
            print(f"{BOLD}{name}{RESET}  0x{addr:08X} [{unit}]")
            print(f"  reads before writing : {', '.join(params) or 'none'}"
                  f"  -> arity {arity}")
            print(f"  sets $v0 before return: {v0}")
            print(f"  call sites           : {n}")
            for caller, regs, used in sites.get(name, []):
                print(f"    {caller:<22} sets {', '.join(regs) or 'nothing'}"
                      f"{', uses the result' if used else ''}")
            return 0
        sys.exit(f"no function {args.symbol}")

    shown = [r for r in rows if not args.disagree or r[3] != r[4]]
    disagree = sum(1 for r in rows if r[3] != r[4])
    print(f"{BOLD}{len(rows)} function(s){RESET}, {disagree} where the callee's "
          f"own use and its call sites disagree about arity")
    print(f"{DIM}  address    function              callee  callers  v0  sites{RESET}")
    for addr, name, unit, arity, ca, v0, n, params in shown[:40]:
        flag = RED if arity != ca else ""
        print(f"  0x{addr:08X} {name:<21} {flag}{arity:>6}  {ca:>7}{RESET}  "
              f"{'y' if v0 else '-':>2}  {n:>5}")

    if args.header:
        write_header(rows, sites)
        return 0

    if args.emit:
        print()
        for addr, name, unit, arity, ca, v0, n, params in rows:
            # Trust the wider of the two signals: a register the callee reads
            # is certainly a parameter, and one a caller sets probably is.
            use = max(arity, ca)
            sig = ", ".join("int" for _ in range(use)) or "void"
            ret = "int" if v0 else "void"
            note = "" if arity == ca else "  /* callee %d, callers %d */" % (arity, ca)
            print(f"extern {ret} {name}({sig});{note}")
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
