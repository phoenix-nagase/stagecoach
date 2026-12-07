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

`--header` writes the boot module's include/functions.h (the context the
drafts are made with), every function of its linked ELF in address order:
the signature of its C definition; nothing for a function the SDK headers
(include/psyq/) declare, which are included instead; for one kept as
assembly, the prototype the sources declare it with (the one most of them
give), else the recovered one. A header of the game's that defines a type
a prototype names is included too. Run make first.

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
import subprocess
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

/* Prototypes of the boot module's functions, by address. Generated by
 * `tools/funcsig.py --header`; do not edit by hand.
 *
 * Included only by tools/ctx.c, so that the decompiler drafting a function
 * knows what its callees look like; the sources declare what they call
 * themselves.
 *
 * A function written in C has the signature of its definition. One the SDK
 * declares (include/psyq/) is left to that header, included below. One kept
 * as assembly has the prototype the sources declare it with, or where none
 * does, one recovered from the calling convention: the argument registers
 * it reads before writing, those its call sites in assembly set, and
 * whether it leaves a value in the result register, the arguments typed
 * `int`. A note on such an entry means the two signals disagreed, which is
 * usually a forwarding thunk: it reads nothing itself but passes its
 * registers on.
 */

"""

COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
STRING = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\'')
PREPROC = re.compile(r"^[ \t]*#(?:[^\n]*\\\n)*[^\n]*", re.M)
# `type name(params)`, the type made of words and stars only (so a pointer
# to a function, `long (*func)()`, is not taken for one)
SIGNATURE = re.compile(r"^((?:[A-Za-z_]\w*[\s\*]+)+?)(\w+)\s*\((.*)\)$", re.S)
NOT_FUNCTIONS = {"if", "while", "for", "switch", "return", "sizeof", "typedef",
                 "INCLUDE_ASM", "INCLUDE_RODATA"}
STORAGE = re.compile(r"\b(?:extern|static|inline|__inline__|__inline)\b")


def top_level(text):
    """[(head, end)] of the top-level pieces of C text, comments, strings and
    preprocessor lines left out: `end` is "{" for a head followed by a body
    (a function's, or an initialiser's or a struct's), ";" for a declaration."""
    text = PREPROC.sub(" ", STRING.sub('""', COMMENT.sub(" ", text)))
    out, cur, depth = [], [], 0
    for ch in text:
        if depth:
            depth += {"{": 1, "}": -1}.get(ch, 0)
            continue
        if ch in "{;":
            out.append((re.sub(r"\s+", " ", "".join(cur)).strip(), ch))
            cur = []
            depth = ch == "{"
        elif ch == "}":
            cur = []
        else:
            cur.append(ch)
    return out


# the name in a declarator that returns a pointer to a function or an
# array, `void (*CdDataCallback(void (*func)()))`: the first word followed by
# its parameters, not by `(*`
INNER_NAME = re.compile(r"\b([A-Za-z_]\w*)\s*\((?!\s*\*)")


def signature(head):
    """(name, prototype) of a function's head or prototype, storage classes
    left out (`int f(int a)`); None for anything else."""
    head = STORAGE.sub(" ", head).strip()
    if "=" in head or not head:
        return None
    m = SIGNATURE.match(head)
    if m:
        if m.group(2) in NOT_FUNCTIONS or m.group(1).split()[0] in NOT_FUNCTIONS:
            return None
        ret = re.sub(r"\s+", " ", m.group(1)).strip()
        ret = re.sub(r"\s*\*", "*", ret).replace("*", " *", 1) if "*" in ret else ret
        params = re.sub(r"\s+", " ", m.group(3)).strip() or "void"
        return m.group(2), f"{ret}{'' if ret.endswith('*') else ' '}{m.group(2)}({params})"
    if "(*" in head.replace(" ", ""):
        m = INNER_NAME.search(head, head.index("("))
        if m and m.group(1) not in NOT_FUNCTIONS and head.endswith(")"):
            return m.group(1), re.sub(r"\s+", " ", head)
    return None


def definitions(text):
    """{name: prototype} of the functions text defines, and {name:
    [prototype]} of the functions it declares."""
    defs, protos = {}, collections.defaultdict(list)
    for head, end in top_level(text):
        sig = signature(head)
        if not sig:
            continue
        name, proto = sig
        if end == "{":
            defs.setdefault(name, proto)
        else:
            protos[name].append(proto)
    return defs, protos


def sdk_declared(root=REPO):
    """{name: header} of the functions the SDK headers (include/psyq/) declare."""
    out = {}
    inc = os.path.join(root, P.include_root)
    for h in sorted(glob.glob(os.path.join(inc, "psyq", "*.h"))):
        _defs, protos = definitions(open(h).read())
        for name in protos:
            out.setdefault(name, os.path.relpath(h, inc))
    return out


def declared(paths):
    """{name: prototype} of the functions the files define, and {name:
    prototype} of those they declare: the prototype most of the
    declarations give (the first of a tie)."""
    defs, protos = {}, collections.defaultdict(list)
    for path in paths:
        d, p = definitions(open(path).read())
        for name, sig in d.items():
            defs.setdefault(name, sig)
        for name, sigs in p.items():
            protos[name] += sigs
    common = {}
    for name, sigs in protos.items():
        counts = collections.Counter(sigs)
        common[name] = max(sigs, key=lambda sig: counts[sig])
    return defs, common


def boot_functions(region):
    """[(address, name)] of the boot module's functions, from its ELF."""
    elf = os.path.join(REPO, "build", region, f"{BOOT.name}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no {os.path.relpath(elf, REPO)}: run make first")
    r = subprocess.run(["mipsel-linux-gnu-readelf", "-sW", elf],
                       capture_output=True, text=True)
    out = set()
    for line in r.stdout.splitlines():
        c = line.split()
        # an absolute FUNC is a label the assembly defines inside a function
        if len(c) >= 8 and c[3] == "FUNC" and c[4] == "GLOBAL" and c[6].isdigit():
            out.add((int(c[1], 16), c[7]))
    return sorted(out)


C_WORDS = {"void", "int", "char", "short", "long", "unsigned", "signed", "const",
           "volatile", "struct", "union", "enum", "float", "double", "extern"}
TYPEDEF_NAMES = (re.compile(r"\btypedef\b[^;{]*?(\w+)\s*(?:\[[^\]]*\])?\s*;"),
                 re.compile(r"\btypedef\b[^;{]*\(\s*\*\s*(\w+)\s*\)"),
                 re.compile(r"\}\s*(\w+)\s*;"))


def typedefs(header, inc, seen=None):
    """The type names a header under inc defines, with those of the headers
    it includes."""
    seen = set() if seen is None else seen
    path = os.path.join(inc, header)
    if header in seen or not os.path.exists(path):
        return set()
    seen.add(header)
    text = COMMENT.sub(" ", open(path).read())
    out = set()
    for pat in TYPEDEF_NAMES:
        out |= set(pat.findall(text))
    for h in re.findall(r'^\s*#\s*include\s+"([^"]+)"', text, re.M):
        out |= typedefs(h, inc, seen)
    return out


def type_words(proto):
    """The words of a prototype that name types: not C's own words, the
    function's name or a parameter's."""
    name = re.search(r"(\w+)\s*\((?!\s*\*)", proto).group(1)
    params = proto[proto.index(name) + len(name):]
    names = {name}
    for p in params.strip()[1:-1].split(","):
        w = re.findall(r"[A-Za-z_]\w*", p)
        if len(w) > 1:
            names.add(w[-1])
    return [w for w in re.findall(r"[A-Za-z_]\w*", proto)
            if w not in C_WORDS and w not in names]


def misdeclared_void(sites, real):
    """Functions declared void whose callers in assembly read their result."""
    out = []
    for name, proto in sorted(real.items()):
        if proto.startswith("void ") and any(u for _c, _r, u in sites.get(name, [])):
            callers = sorted({c for c, _r, u in sites[name] if u})
            out.append((name, callers))
    return out


def header_lines(functions, defs, protos, sdk, recovered):
    """The header's includes and prototypes, for the functions [(address,
    name)] in address order: a definition's signature, nothing for what the
    SDK headers declare (they are included instead), a declaration's, or
    the one recovered {name: (arity, callers' arity, returns)}."""
    includes, lines, missing = set(), [], []
    for _addr, name in functions:
        if name in sdk:
            includes.add(sdk[name])
        elif name in defs:
            lines.append(f"extern {defs[name]};")
        elif name in protos:
            lines.append(f"extern {protos[name]};")
        elif name in recovered:
            arity, ca, v0 = recovered[name]
            params = ", ".join("int" for _ in range(max(arity, ca))) or "void"
            note = "" if arity == ca else "  /* callee %d, callers %d */" % (arity, ca)
            lines.append(f"extern {'int' if v0 else 'void'} {name}({params});{note}")
        else:
            missing.append(name)
    return sorted(includes), lines, missing


def write_header(rows, sites=None, region=None):
    region = region or P.reference
    inc = os.path.join(REPO, P.include_root)
    out_path = os.path.join(REPO, BOOT.functions)
    paths = sorted(glob.glob(os.path.join(REPO, BOOT.source_glob)))
    paths += [h for h in sorted(glob.glob(os.path.join(inc, "*.h")))
              if os.path.abspath(h) != os.path.abspath(out_path)]
    defs, protos = declared(paths)
    sdk = sdk_declared()
    for name, callers in misdeclared_void(sites or {}, defs):
        print(f"  warning: {name} is declared void but {', '.join(callers[:3])}"
              f" use{'s' if len(callers) == 1 else ''} its result", file=sys.stderr)
    recovered = {name: (arity, ca, v0) for _a, name, _u, arity, ca, v0, _n, _p in rows}
    includes, lines, missing = header_lines(boot_functions(region), defs, protos, sdk,
                                            recovered)
    for name in missing:
        print(f"  warning: {name}: no definition, declaration or assembly",
              file=sys.stderr)
    heads = ["types.h", os.path.relpath(os.path.join(REPO, BOOT.structs), inc)] + includes
    # A type a prototype names that these headers do not define is from
    # another of the game's headers (one the units include): that header
    # is included too.
    known = set()
    for h in heads:
        known |= typedefs(h, inc)
    others = {}
    for h in sorted(glob.glob(os.path.join(inc, "*.h"))):
        if os.path.abspath(h) != os.path.abspath(out_path):
            for t in typedefs(os.path.basename(h), inc):
                others.setdefault(t, os.path.basename(h))
    for line in lines:
        for t in type_words(line.split(";")[0][len("extern "):]):
            if t not in known and t in others and others[t] not in heads:
                heads.append(others[t])
                known |= typedefs(others[t], inc)
            elif t not in known:
                print(f"  warning: {t}, in {line.split(';')[0]}, is no type "
                      f"the header knows", file=sys.stderr)
    with open(out_path, "w") as f:
        f.write(HEADER + "".join(f'#include "{h}"\n' for h in heads) + "\n"
                + "\n".join(lines) + "\n\n#endif /* FUNCTIONS_H */\n")
    n_def = sum(1 for l in lines if re.search(r"(\w+)\(", l).group(1) in defs)
    print(f"wrote {os.path.relpath(out_path, REPO)}: {len(lines)} prototypes, "
          f"{n_def} from definitions; the SDK's own in {len(includes)} header(s)")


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
        write_header(rows, sites, args.region)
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
