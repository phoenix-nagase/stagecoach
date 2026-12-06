#!/usr/bin/env python3
"""Profile how each data symbol is actually accessed.

Types for the globals have so far been inferred one function at a time, from
the width of whichever instruction happened to touch them. That guesses wrong
when two functions disagree, and it does not notice that neighbouring addresses
belong to one structure. This gathers the evidence instead: for every symbol,
every access across the whole module, with its width and whether it is indexed.

    tools/dataref.py                      # summary, widest-disagreement first
    tools/dataref.py --range A B          # only symbols in [A, B)
    tools/dataref.py --symbol D_801DCFD0  # every access to one symbol
    tools/dataref.py --structs -p dat00   # candidate typedefs for records
    tools/dataref.py --structs --unit 70DCC --range 0x800B7000 0x800C0000

--structs reads the linked program (build/, the way tools/siblings.py does), so
every function counts, in C or not. Per basic block it follows what registers
hold (a scaled index, a %hi, a pointer loaded from a global) and files each
load and store. Two kinds of proposal, each a typedef whose fields are the
offsets accessed, with the width and signedness the loads show, `pad` where
nothing was seen and a comment where the evidence conflicts (two widths,
signed and unsigned loads, an overlap) instead of a guess:

  records by address   neighbouring addresses reached with an index scaled by
                       a common stride (a table of records), and, less
                       surely, unindexed runs that functions touch together;
  records through a global  a pointer loaded from a global (D_800B7CA0), an
                       optional scaled index added (a step like `addiu a1,
                       a1, 0x24` counts), and constant offsets off the result,
                       merged across functions and folded modulo the stride.

The tracking is dropped at a branch target, after a call (caller-saved
registers) or jump, and at redefinition; nothing flows across blocks. Largest
evidence (accesses) first; --unit keeps the functions of one unit. Offsets of
the first kind are from the lowest address seen, which may not be the first
field. The other modes still read the assembly of the stubbed functions.
"""
import argparse
import collections
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import twins  # noqa: E402

BOLD, DIM, RED, YELLOW, GREEN, RESET = (
    "\033[1m", "\033[2m", "\033[31m", "\033[33m", "\033[32m", "\033[0m")

WIDTH = {"lb": 1, "lbu": 1, "sb": 1, "lh": 2, "lhu": 2, "sh": 2,
         "lw": 4, "sw": 4, "lwl": 4, "lwr": 4, "swl": 4, "swr": 4}
SIGNED = {"lb": True, "lh": True, "lbu": False, "lhu": False}
STORES = {"sb", "sh", "sw", "swl", "swr"}


class Access:
    __slots__ = ("op", "width", "store", "indexed", "offset", "func", "unit",
                 "deref", "stride")

    def __init__(self, op, indexed, offset, func, unit, deref=False, stride=None):
        self.deref = deref
        self.stride = stride
        self.op = op
        self.width = WIDTH.get(op, 0)
        self.store = op in STORES
        self.indexed = indexed
        self.offset = offset
        self.func = func
        self.unit = unit


def stride_of(lines, i, base):
    """The factor the index added to `base` just before line i was scaled by
    (4 for `sll $v0, $a2, 2`; 36 for `sll 3; addu x, x, i; sll 2`), or None
    when the shifts and adds cannot be followed."""
    k = None
    for j in range(i - 1, max(-1, i - 4), -1):
        m = re.match(rf"addu \${base}, \${base}, \$(\w+)$", lines[j])
        if m:
            k = j
            idx = m.group(1)
            break
    if k is None:
        return None

    def value(reg, at, depth=0):
        """(tag, multiplier) of reg as read by line `at`."""
        if reg == "zero":
            return ("zero", 0)
        for j in range(at - 1, max(-1, at - 120), -1):
            m = re.match(r"(\w+)\s+\$(\w+), (.*)$", lines[j])
            if not m or m.group(2) != reg:
                continue
            op, args = m.group(1), [a.strip() for a in m.group(3).split(",")]
            if depth > 6:
                break
            if op == "sll" and re.fullmatch(r"\d+|0x[0-9A-Fa-f]+", args[1]):
                t, mm = value(args[0].lstrip("$"), j, depth + 1)
                return (t, mm << int(args[1], 0))
            if op in ("addu", "subu") and len(args) == 2:
                a, b = value(args[0].lstrip("$"), j, depth + 1), value(args[1].lstrip("$"), j, depth + 1)
                if b[0] == "zero":
                    return a
                if a[0] == b[0]:
                    return (a[0], a[1] + b[1] if op == "addu" else a[1] - b[1])
                break
            if op == "mflo":
                for q in range(j - 1, max(-1, j - 6), -1):
                    mq = re.match(r"mult\s+\$(\w+), \$(\w+)$", lines[q])
                    if mq:
                        for x, y in ((mq.group(1), mq.group(2)), (mq.group(2), mq.group(1))):
                            c = value(y, q, depth + 1)
                            if c[0] == "const":
                                t, mm = value(x, q, depth + 1)
                                return (t, mm * c[1])
                        break
                break
            if op in ("addiu", "ori") and args[0] == "$zero":
                try:
                    return ("const", int(args[1], 0))
                except ValueError:
                    break
            break
        return (("in", reg), 1)

    # The index register's tag is its source; its multiplier is the stride.
    t, mult = value(idx, k)
    if t in ("const", "zero") or mult < 2:
        return None
    return mult


def collect(region, program="*"):
    """symbol -> [Access], from the assembly of the functions not yet in C."""
    out = collections.defaultdict(list)
    pattern = os.path.join(REPO, "asm", region, program, "nonmatchings", "**", "*.s")
    for path in glob.glob(pattern, recursive=True):
        text = open(path).read()
        m = re.search(r"^nonmatching (\S+), 0x", text, re.M)
        if not m:
            continue
        func = m.group(1)
        unit = os.path.basename(os.path.dirname(path))
        lines = [re.sub(r"\s+", " ", x).strip()
                 for x in re.findall(r"\*/\s+(\S.*)", text)]
        for i, line in enumerate(lines):
            # An access through a hi/lo pair, optionally with an index added in.
            mm = re.match(r"(\w+)\s+\$\w+, %lo\((\w+)\)\(\$(\w+)\)", line)
            if mm:
                op, sym, base = mm.group(1), mm.group(2), mm.group(3)
                indexed = any(
                    re.match(rf"addu \$\{{0,1}}{base}, \${base}, \$", prev)
                    or re.match(rf"addu \${base}, \${base}, \$\w+", prev)
                    for prev in lines[max(0, i - 3):i])
                stride = stride_of(lines, i, base) if indexed else None
                # A pointer: the value loaded here is used as a base address
                # a few instructions later. Declaring such a symbol by its
                # storage width alone would be misleading.
                deref = False
                if op == "lw":
                    reg = re.match(r"\w+\s+\$(\w+),", line).group(1)
                    for nxt in lines[i + 1:i + 5]:
                        if re.search(rf"\w+ \$\w+, -?(0x)?[0-9A-Fa-f]*\(\${reg}\)", nxt):
                            deref = True
                            break
                out[sym].append(Access(op, indexed, 0, func, unit, deref, stride))
                continue
            # A $gp-relative access to a named variable.
            mm = re.match(r"(\w+)\s+\$\w+, %gp_rel\((\w+)\)\(\$gp\)", line)
            if mm and mm.group(1) in WIDTH:
                out[mm.group(2)].append(Access(mm.group(1), False, 0, func, unit))
                continue
            # A $gp-relative access, where the offset is the identity.
            mm = re.match(r"(\w+)\s+\$\w+, (-?0x[0-9A-Fa-f]+|\d+)\(\$gp\)", line)
            if mm and mm.group(1) in WIDTH:
                off = int(mm.group(2), 0)
                out[f"gp+0x{off:X}"].append(
                    Access(mm.group(1), False, off, func, unit))
    return out


def summarise(sym, accesses):
    widths = sorted({a.width for a in accesses if a.width})
    ops = collections.Counter(a.op for a in accesses)
    indexed = any(a.indexed for a in accesses)
    stores = sum(1 for a in accesses if a.store)
    signed = any(SIGNED.get(a.op) for a in accesses)
    return widths, ops, indexed, stores, signed, any(a.deref for a in accesses)


def suggest(widths, indexed, signed):
    """The declaration the evidence supports, or None if it conflicts."""
    if len(widths) != 1:
        return None
    base = {1: "signed char" if signed else "unsigned char",
            2: "short" if signed else "unsigned short",
            4: "int"}[widths[0]]
    return f"{base} {{}}[]" if indexed else f"{base} {{}}"


TYPES = {(1, True): "signed char", (1, False): "unsigned char",
         (2, True): "short", (2, False): "unsigned short",
         (4, True): "int", (4, False): "int"}


def addr_of(sym):
    m = re.fullmatch(r"D_([0-9A-F]{8})", sym)
    return int(m.group(1), 16) if m else None


def clusters(data, region_ok):
    """[(stride or None, {address: [Access]})]: indexed accesses of one stride
    whose addresses fall within one record, and, with no stride, runs of
    unindexed addresses (gaps of at most 8) that functions touch together."""
    out = []
    by_stride = collections.defaultdict(dict)
    direct = {}
    for sym, accs in data.items():
        a = addr_of(sym)
        if a is None or not region_ok(a):
            continue
        for x in accs:
            if x.indexed and x.stride:
                by_stride[x.stride].setdefault(a, []).append(x)
            elif not x.indexed and x.width and not x.deref:
                direct.setdefault(a, []).append(x)
    for stride, fields in by_stride.items():
        cur = {}
        for a in sorted(fields):
            if cur and a - min(cur) >= stride:
                out.append((stride, cur))
                cur = {}
            cur[a] = fields[a]
        if cur:
            out.append((stride, cur))
    run = {}
    for a in sorted(direct) + [None]:
        if run and (a is None or a - max(run) > 8):
            funcs = collections.Counter(f for accs in run.values() for f in {x.func for x in accs})
            touching = collections.Counter()
            for accs in run.values():
                for f in {x.func for x in accs}:
                    touching[f] += 1
            if len(run) >= 3 and sum(1 for n in touching.values() if n >= 3) >= 2:
                out.append((None, run))
            run = {}
        if a is not None:
            run[a] = direct[a]
    return [(s, f) for s, f in out if len(f) >= 2 or s is None]


def typedef(stride, fields, base=None, head=None, name=None):
    """(C text, number of conflicts) for one cluster. Keys of fields are
    addresses (offsets from the lowest) or, with base given, offsets."""
    base = min(fields) if base is None else base
    lines, cur, conflicts = [], 0, 0
    for a in sorted(fields):
        off, accs = a - base, fields[a]
        widths = sorted({x.width for x in accs})
        loads = [x for x in accs if not x.store]
        signs = {SIGNED[x.op] for x in loads if x.op in SIGNED}
        notes = []
        if off < cur:
            lines.append(f"    /* 0x{off:X}: overlaps the field before ({'/'.join(map(str, widths))} bytes) */")
            conflicts += 1
            continue
        if off > cur:
            lines.append(f"    unsigned char pad{cur:X}[0x{off - cur:X}];")
        ops = ", ".join(sorted({x.op for x in accs}))
        if len(widths) > 1:
            lines.append(f"    /* 0x{off:X}: CONFLICT widths {'/'.join(map(str, widths))} ({ops}) */")
            cur = off + max(widths)
            conflicts += 1
            continue
        if len(signs) > 1:
            notes.append("signed and unsigned loads disagree")
            conflicts += 1
        ty = TYPES[(widths[0], True in signs)]
        if any(x.op in ("lwl", "lwr", "swl", "swr") for x in accs):
            notes.append("unaligned access")
        lines.append(f"    {ty} f{off:X};" + (f"  /* {'; '.join(notes)} */" if notes else ""))
        cur = off + widths[0]
    if stride and stride > cur:
        lines.append(f"    unsigned char pad{cur:X}[0x{stride - cur:X}];")
    name = name or f"S{base:08X}"
    head = head or (f"/* 0x{stride:X}-byte records from 0x{base:08X} */" if stride else
                    f"/* unindexed run from 0x{base:08X} (weaker evidence) */")
    return head + "\ntypedef struct {\n" + "\n".join(lines) + f"\n}} {name};", conflicts


LOADS = {0x20: "lb", 0x21: "lh", 0x22: "lwl", 0x23: "lw", 0x24: "lbu", 0x25: "lhu",
         0x26: "lwr", 0x32: "lw"}
STORE_OPS = {0x28: "sb", 0x29: "sh", 0x2A: "swl", 0x2B: "sw", 0x2E: "swr", 0x3A: "sw"}
CALLER_SAVED = set(range(1, 16)) | {24, 25}


def sx(x):
    return x - 0x10000 if x & 0x8000 else x


def unit_names(prog):
    """function name -> unit (the C file's name, which the asm directory shares),
    for every function a unit's C file defines or stubs."""
    out = {}
    for path in glob.glob(os.path.join(REPO, twins.PROGRAMS[prog][4])):
        text = open(path).read()
        unit = os.path.splitext(os.path.basename(path))[0]
        for n in re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', text):
            out[n] = unit
    return out


def scan(prog, addr, size, func, unit, direct, ptrs):
    """One function, one basic block at a time: follow what registers hold
    ("val" a scaled copy of a value, "hi" an address under construction,
    "ptr" a pointer loaded from a global) and file each load and store at
    an address into `direct` (symbol -> [Access]) or, through a pointer, into
    `ptrs` (global address -> [Access], offset field set). The state is
    dropped at a branch target, after a call (the caller-saved registers) or
    an unconditional jump, and at any redefinition."""
    w = prog.words(addr, size)
    n = len(w)
    targets = set()
    for i, x in enumerate(w):
        op = x >> 26
        if op in (1, 4, 5, 6, 7):
            targets.add(i + 1 + sx(x & 0xFFFF))
        elif op == 2:
            targets.add(((x & 0x3FFFFFF) << 2 | (addr + 4 * i) & 0xF0000000) - addr >> 2)
    regs, tag, pending, drop = {}, [0], None, None
    # A register stepped by one constant (`addiu a1, a1, 0x24` at the foot of
    # a loop) is a strength-reduced index: its step is the stride.
    steps = collections.defaultdict(set)
    for x in w:
        if x >> 26 == 9 and (x >> 21) & 31 == (x >> 16) & 31 and 1 < (x & 0xFFFF) < 0x8000:
            steps[(x >> 16) & 31].add(x & 0xFFFF)

    def get(r):
        if r == 0:
            return ("const", 0)
        return regs.get(r) or ("val", ("r", r), 1)

    def put(r, st):
        if r:
            if st is None:
                tag[0] += 1
                st = ("val", ("d", tag[0]), 1)
            regs[r] = st

    def access(op, acc_addr, indexed, stride, off=None):
        a = Access(op, indexed, off or 0, func, unit, False, stride)
        if off is None:
            direct[f"D_{acc_addr:08X}"].append(a)
        return a

    for i, x in enumerate(w):
        if i in targets:
            regs.clear()
        op, rs, rt, rd = x >> 26, (x >> 21) & 31, (x >> 16) & 31, (x >> 11) & 31
        imm, funct = x & 0xFFFF, x & 0x3F
        call = jump = False
        if op == 0:
            a, b = get(rs), get(rt)
            if funct == 0 and x:
                put(rd, (b[0], b[1], b[2] << ((x >> 6) & 31)) if b[0] == "val" else None)
            elif funct in (0x20, 0x21):
                if rt == 0 or rs == 0:
                    put(rd, a if rt == 0 else b)
                else:
                    ptr, other = (a, b) if a[0] in ("ptr", "hi") else (b, a)
                    if ptr[0] in ("ptr", "hi") and other[0] == "val":
                        m = other[2] if other[2] > 1 else None
                        reg = rt if other is b else rs
                        if m is None and other[1] == ("r", reg) and len(steps[reg]) == 1:
                            m = next(iter(steps[reg]))
                        put(rd, ("ptr", ptr[1], ptr[2], m, ptr[4]) if ptr[0] == "ptr"
                            else ("hi", ptr[1], m, True))
                    elif a[0] == b[0] == "val" and a[1] == b[1]:
                        put(rd, ("val", a[1], a[2] + b[2]))
                    else:
                        put(rd, None)
            elif funct == 0x23:
                put(rd, ("val", a[1], a[2] - b[2]) if a[0] == b[0] == "val" and a[1] == b[1] else None)
            elif funct in (0x18, 0x19):
                pending = (a, b)
            elif funct == 0x12:
                c = [u for u in (pending or ()) if u[0] == "const"]
                v = [u for u in (pending or ()) if u[0] == "val"]
                put(rd, ("val", v[0][1], v[0][2] * c[0][1]) if c and v else None)
            elif funct == 9:
                call = True
                put(rd, None)
            elif funct == 8:
                jump = True
            elif funct not in (0x1A, 0x1B, 0x11, 0x13, 0x0C, 0x0D):
                put(rd, None)
        elif op == 3 or (op == 1 and rt in (0x10, 0x11)):
            call = True
        elif op == 2:
            jump = True
        elif op == 0x0F:
            put(rt, ("hi", imm << 16, None, False))
        elif op in (8, 9):
            a = get(rs)
            if rs == 0:
                put(rt, ("const", sx(imm)))
            elif a[0] == "hi":
                put(rt, ("hi", a[1] + sx(imm), a[2], a[3]))
            elif a[0] == "ptr":
                put(rt, ("ptr", a[1], a[2] + sx(imm), a[3], a[4]))
            elif imm == 0:
                put(rt, a)
            else:
                put(rt, None)
        elif op == 0xD and rs == 0:
            put(rt, ("const", imm))
        elif op in LOADS or op in STORE_OPS:
            name = LOADS.get(op) or STORE_OPS[op]
            base = get(rs)
            off = sx(imm) - (3 if name in ("lwl", "swl") else 0)
            loaded = None
            if rs == 28 or base[0] == "hi":
                a = (prog.gp + sx(imm) if rs == 28 else base[1] + sx(imm)) & 0xFFFFFFFF
                if prog.inside(a):
                    acc = access(name, a, bool(rs != 28 and base[3]), base[2] if rs != 28 else None)
                    if name == "lw":
                        loaded = ("ptr", a, 0, None, acc)
            elif base[0] == "ptr":
                if base[4] is not None:
                    base[4].deref = True
                ptrs[base[1]].append(access(name, 0, base[3] is not None, base[3], base[2] + off))
            if op in LOADS:
                put(rt, loaded)
        elif op in (0x10, 0x12) and rs in (0, 2):
            put(rt, None)
        if drop is not None and drop[0] == i:
            # The delay slot has run: now the call or jump takes effect.
            for r in list(regs):
                if drop[1] == "jump" or r in CALLER_SAVED:
                    del regs[r]
            drop = None
        if call or jump:
            drop = (i + 1, "call" if call else "jump")


def collect_elf(region, program):
    """(symbol -> [Access], global address -> [Access through it]) from the
    linked program's image: every function counts, in C or not."""
    prog = twins.Program(program, region)
    units = unit_names(program)
    direct, ptrs = collections.defaultdict(list), collections.defaultdict(list)
    for addr, (size, name) in sorted(prog.funcs.items()):
        path = prog.c_defs.get(name)
        unit = os.path.splitext(os.path.basename(path))[0] if path else units.get(name, "?")
        scan(prog, addr, size, name, unit, direct, ptrs)
    return direct, ptrs


def show_structs(data, ptrs, args):
    low, high = (int(x, 0) for x in args.range) if args.range else (0, 1 << 32)
    unit = args.unit
    if unit:
        data = {s: [x for x in accs if x.unit == unit] for s, accs in data.items()}
        data = {s: a for s, a in data.items() if a}
        ptrs = {g: [x for x in accs if x.unit == unit] for g, accs in ptrs.items()}
        ptrs = {g: a for g, a in ptrs.items() if a}
    found = clusters(data, lambda a: low <= a < high)
    # Indexed records (a stride seen) before unindexed runs, each largest first.
    found.sort(key=lambda c: (c[0] is None, -sum(len(v) for v in c[1].values())))
    print(f"{BOLD}{len(found)} candidate struct(s){RESET}"
          + (f" in unit {unit}" if unit else ""))
    for stride, fields in found:
        text, conflicts = typedef(stride, fields)
        users = collections.Counter(f"{x.func} ({x.unit})" for accs in fields.values() for x in accs)
        n = sum(len(v) for v in fields.values())
        print(f"\n{n} access(es), {len(users)} function(s)"
              + (f", {RED}{conflicts} conflict(s){RESET}" if conflicts else ""))
        print(text)
        shown = [f for f, _ in users.most_common(8)]
        print(f"/* used by: {', '.join(shown)}" + (f", +{len(users) - 8}" if len(users) > 8 else "") + " */")

    # Records reached through a pointer held in a global.
    recs = []
    for g, accs in ptrs.items():
        if not (low <= g < high):
            continue
        strides = collections.Counter(x.stride for x in accs if x.stride)
        stride = strides.most_common(1)[0][0] if strides else None
        fields = collections.defaultdict(list)
        for x in accs:
            off = x.offset % stride if stride and x.offset >= stride else x.offset
            if off >= 0:
                fields[off].append(x)
        if len(fields) >= 2:
            recs.append((g, stride, strides, fields, len(accs)))
    recs.sort(key=lambda r: -r[4])
    print(f"\n{BOLD}{len(recs)} record kind(s) reached through a global{RESET}")
    for g, stride, strides, fields, n in recs:
        name = f"P{g:08X}"
        text, conflicts = typedef(stride, fields, 0, f"/* records reached through D_{g:08X}"
                                  + (f", stride 0x{stride:X}" if stride else "")
                                  + (f" (strides seen: {', '.join(hex(k) for k in strides)})" if len(strides) > 1 else "")
                                  + " */", name)
        users = collections.Counter(f"{x.func} ({x.unit})" for accs in fields.values() for x in accs)
        print(f"\n{n} access(es), {len(users)} function(s)"
              + (f", {RED}{conflicts} conflict(s){RESET}" if conflicts else ""))
        print(text)
        shown = [f for f, _ in users.most_common(8)]
        print(f"/* used by: {', '.join(shown)}" + (f", +{len(users) - 8}" if len(users) > 8 else "") + " */")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", default=twins.P.reference)
    ap.add_argument("--range", nargs=2, metavar=("LOW", "HIGH"))
    ap.add_argument("--symbol")
    ap.add_argument("--conflicts", action="store_true",
                    help="only symbols whose accesses disagree about width")
    ap.add_argument("--structs", action="store_true",
                    help="propose typedefs for records the accesses show")
    ap.add_argument("-p", "--program", choices=twins.P.program_names(),
                    help="only this program's functions (--structs: default "
                         f"{twins.P.default_program}, "
                         "since the programs' address spaces overlap)")
    ap.add_argument("--unit", help="with --structs: only the functions of this unit")
    ap.add_argument("--emit", action="store_true",
                    help="print declarations for symbols not yet declared")
    args = ap.parse_args()

    if args.structs:
        data, ptrs = collect_elf(args.region, args.program or twins.P.default_program)
        return show_structs(data, ptrs, args)
    data = collect(args.region, args.program or "*")
    if not data:
        sys.exit("no split assembly found; run `make split` first")

    if args.symbol:
        accesses = data.get(args.symbol)
        if not accesses:
            sys.exit(f"no accesses to {args.symbol}")
        widths, ops, indexed, stores, signed, deref = summarise(args.symbol, accesses)
        print(f"{BOLD}{args.symbol}{RESET}  {len(accesses)} access(es), "
              f"{stores} store(s), widths {widths}, "
              f"{'indexed' if indexed else 'direct'}"
              f"{', dereferenced (a pointer)' if deref else ''}")
        print(f"{DIM}  op     function              unit{RESET}")
        for a in sorted(accesses, key=lambda a: (a.op, a.func)):
            print(f"  {a.op:<6} {a.func:<21} {a.unit}"
                  + ("  indexed" if a.indexed else ""))
        return 0

    rows = []
    for sym, accesses in data.items():
        addr = None
        mm = re.search(r"_([0-9A-F]{6,8})$", sym)
        if mm:
            addr = int(mm.group(1), 16)
        if args.range:
            low, high = (int(x, 0) for x in args.range)
            if addr is None or not (low <= addr < high):
                continue
        widths, ops, indexed, stores, signed, deref = summarise(sym, accesses)
        rows.append((addr if addr is not None else 0, sym, widths, ops,
                     indexed, stores, len(accesses), deref))

    if args.emit:
        existing = ""
        for path in glob.glob(os.path.join(REPO, twins.P.boot.include, "*.h")):
            existing += open(path).read()
        for path in glob.glob(os.path.join(REPO, twins.P.boot.sources, "*.c")):
            existing += open(path).read()
        emitted = 0
        for addr, sym, widths, ops, indexed, stores, n, deref in sorted(rows):
            # Jump tables belong to the compiler, not to C.
            if not sym.startswith("D_"):
                continue
            # A pointer needs its target type, which width alone does not give.
            if deref:
                continue
            if re.search(rf"\b{sym}\b", existing):
                continue
            decl = suggest(widths, indexed, any(SIGNED.get(o) for o in ops))
            if decl is None:
                continue
            print(f"extern {decl.format(sym)};"
                  f"  /* 0x{addr:08X}, {n} access(es), {stores} store(s) */")
            emitted += 1
        print(f"\n/* {emitted} declaration(s) */", file=sys.stderr)
        return 0

    conflicts = [r for r in rows if len(r[2]) > 1]
    if args.conflicts:
        rows = conflicts
    rows.sort()

    print(f"{BOLD}{len(rows)} symbol(s){RESET}"
          + (f", {len(conflicts)} with conflicting widths" if not args.conflicts else ""))
    print(f"{DIM}  address    symbol                 n  st  widths  declaration{RESET}")
    for addr, sym, widths, ops, indexed, stores, n, deref in rows:
        decl = suggest(widths, indexed, any(SIGNED.get(o) for o in ops))
        if decl is None:
            shown = f"{RED}conflict: {'/'.join(str(w) for w in widths)}{RESET}"
        else:
            shown = f"{GREEN}{decl.format(sym)}{RESET}"
        print(f"  0x{addr:08X} {sym:<22} {n:>2} {stores:>3}  "
              f"{','.join(str(w) for w in widths):<6}  {shown}")
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
