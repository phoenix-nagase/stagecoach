#!/usr/bin/env python3
"""Cut a program's read-only data into its units' pieces, by who uses each object.

    tools/rocut.py [-p PROG]                     # every object: size, kind, users, owner
    tools/rocut.py [-p PROG] --cuts              # the `.rodata` pieces the users imply
    tools/rocut.py [-p PROG] --deferred          # per unit: literals before an earlier
                                                 # function's jump table
    tools/rocut.py [-p PROG] --place [UNIT ...] [--write]   # INCLUDE_RODATA lines

The read-only data is what precedes the code (the project file's `text`
start). Its objects are the reference build's symbols there
(build/<reference>/<prog>.elf: run make), each to its size, but for a
symbol off a word boundary, which is a label inside a string and gets no
file of its own. What no symbol names (a C function's literals have local
labels) and a symbol with no size of its own (one only a symbol file
defines) are cut where the code or a word of data points (`<unnamed>`
objects). The users of an object are the functions whose code forms its
address (a `lui`/`%lo` pair, or $gp plus an offset), read from the linked
image (tools/twins.py), so a function counts whether it is C or still
assembly; a function's unit is the code subsegment of the split config that
holds it. A word of data that holds an object's address (a table of
strings) is a use too, by the unit whose `.data` piece holds the word, if
any: the listing names the symbol the word is in.

Kinds: `table`, a jump table (splat's `jtbl_` name, or every word an address
inside one function that uses it); `string`, text and a NUL padded with
zeros; `data`, anything else. A literal below is any object but a table.

--cuts gives each object to the unit that uses it and cuts where that unit
changes; an object no unit uses, or several do, goes with its neighbours
when the units on both sides agree (and use it: one unit can define what
others use), and stays raw otherwise (a literal two units share, or strings
only data points to: pin those so the rest can go). A splat suggestion
falls at the first table of a new alignment, which is not where the objects
change hands. What to check is listed after the lines: an object given to
its neighbours' unit, a unit that owns objects in two places (an object has
one `.rodata` section), and a table not 8-aligned from its piece's start
(GCC 2.7.2 and 2.8.1 align a jump table to 8 within the section: then the
piece holds two objects, and is to be cut at the first object of the
second).

--deferred counts, per unit, the literals that precede (have a lower
address than) the jump table of an earlier function of the same unit; each
object belongs to the first function that uses it. Zero means the compiler
wrote each function's literals and tables in place, function by function;
more means it deferred the function bodies (tables in them) to the end of
its output, as cc1 does under a non-zero -G, and the C cannot put those
literals back in order with the bodies in place (tools/ungpopt.py). Check
it before promising literals in C.

--place is for a C unit whose `.rodata` piece the split config already
names. splat writes a read-only object into the function file of the one
function that uses it (`.section .rodata` above the `glabel`), and writes an
object no stub carries only if the C names it in an INCLUDE_RODATA line.
Each object of the piece is placed in the unit's order of functions and
INCLUDE_RODATA lines, so that the objects come out in address order: one a
stub carries is fixed at its stub; an existing INCLUDE_RODATA line, or a
definition in the C, is fixed where it is; one a C function uses without
naming it is the compiler's literal, taken to be at that function (its
table is left out: where the bodies are deferred, it comes out after all of
them). Every other object gets a line, before the first function that uses
it when that keeps the order, else as early as the order allows. Fixed
objects the C names (not the compiler's) out of address order are listed:
the C's function order or a line is wrong there, and nothing places those.
--write adds the lines, above a function's comment; then `make split`
(splat writes the new files) and `make`.
"""
import argparse
import bisect
import collections
import glob
import os
import re
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = project.load()
REF = P.reference
CROSS = "mipsel-linux-gnu-"

# unsized: where the object ends is not known (unnamed, or a symbol with no
# size of its own, one only a symbol file defines).
Obj = collections.namedtuple("Obj", "addr name size unsized", defaults=(False,))


# ------------------------------------------------------------------ objects

def elf_objects(prog, region=REF):
    """{address: (name, size)} of the global data symbols of a program's
    linked ELF (size 0 where the symbol has none), without splat's and the
    linker script's own names (`<prog>_VRAM`)."""
    elf = os.path.join(REPO, "build", region, f"{prog}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no build/{region}/{prog}.elf: run make first")
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
    own = re.compile(r"^(%s)_[A-Z_]+$" % "|".join(map(re.escape, P.programs)))
    out = {}
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) < 8 or c[4] != "GLOBAL" or c[3] not in ("OBJECT", "NOTYPE"):
            continue
        name = c[7]
        if name.endswith(".NON_MATCHING") or name.startswith(("_gp", "__")) or own.match(name):
            continue
        out.setdefault(int(c[1], 16), (name, int(c[2], 0)))
    return out


UNNAMED = "<unnamed>"


def objects(symbols, lo, hi):
    """[Obj] of the symbols in [lo, hi) on a word boundary, each running to
    its size, else to the next one (the last to hi). A symbol off a word
    boundary is a label inside the object before it. The words past an
    object's size that no symbol names (a compiler's literal, which has a
    local label) are an object of their own, named `<unnamed>`; tell it
    from padding by its users (see analyse)."""
    addrs = sorted(a for a in symbols if lo <= a < hi and a % 4 == 0)
    first = addrs[0] if addrs else hi
    out = [Obj(lo, UNNAMED, first - lo, True)] if first > lo else []
    for i, a in enumerate(addrs):
        nxt = addrs[i + 1] if i + 1 < len(addrs) else hi
        name, size = symbols[a]
        end = a + size if 0 < size < nxt - a else nxt
        out.append(Obj(a, name, end - a, size == 0))
        gap = (end + 3) & ~3
        if gap < nxt:
            out.append(Obj(gap, UNNAMED, nxt - gap, True))
    return out


def kind_of(name, raw, users, funcs):
    """`table` for splat's name of a jump table (jtbl_), or when every word
    of raw is an address inside one function of `users` (addresses);
    `string` for text, a NUL and zeros; else `data`. funcs: {address:
    (size, name)}."""
    n = len(raw) // 4
    if name.startswith("jtbl_"):
        return "table"
    if n >= 2 and len(raw) % 4 == 0:
        words = struct.unpack(f"<{n}I", raw)
        for u in users:
            size = funcs[u][0]
            if all(u <= w < u + size for w in words):
                return "table"
    text = raw.rstrip(b"\0")
    if text and len(text) < len(raw) and b"\0" not in text and \
            all(c >= 0x20 or c in (9, 10, 13) for c in text):
        return "string"
    return "data"


# ------------------------------------------------------------------ users

def function_refs(prog, funcs, lo, hi):
    """{function address: [addresses in [lo, hi) its code forms]}: `lui`/
    `%lo` pairs and $gp offsets, as tools/twins.py resolves them."""
    import twins
    out = {}
    for addr, (size, _) in funcs.items():
        _, _, _, srel = twins.analyse(prog, addr, size)
        out[addr] = sorted({a for r in srel if r for a in [r[1]] if lo <= a < hi})
    return out


def split_unnamed(objs, refs, pointed=()):
    """objs with each object whose end is not known (unnamed, or a symbol
    without a size) cut at every word the code addresses inside it: a
    compiler's literals have local labels, so each address a function forms
    (or a word of data holds: pointed) starts an object; the pieces after
    the first are unnamed."""
    targets = sorted({a for v in refs.values() for a in v if a % 4 == 0} | set(pointed))
    out = []
    for o in objs:
        if o.name != UNNAMED and not o.unsized:
            out.append(o)
            continue
        i = bisect.bisect_right(targets, o.addr)
        cut = [o.addr]
        while i < len(targets) and targets[i] < o.addr + o.size:
            cut.append(targets[i])
            i += 1
        cut.append(o.addr + o.size)
        out += [Obj(a, o.name if a == o.addr else UNNAMED, b - a, True)
                for a, b in zip(cut, cut[1:])]
    return out


def users_of(objs, refs):
    """{object address: [function addresses]}, each function once, in
    address order; an address inside an object is a use of it."""
    starts = [o.addr for o in objs]
    out = collections.defaultdict(list)
    for f in sorted(refs):
        seen = set()
        for a in refs[f]:
            i = bisect.bisect_right(starts, a) - 1
            if i >= 0 and a < objs[i].addr + objs[i].size and objs[i].addr not in seen:
                seen.add(objs[i].addr)
                out[objs[i].addr].append(f)
    return out


def pointer_words(image, load, lo, hi, skip):
    """{address in [lo, hi): [addresses of the words that hold it]}: the
    words of the image outside the ranges in skip (the code) whose value is
    a word-aligned address of [lo, hi) (a table of strings, in the data or
    in the read-only data itself)."""
    out = collections.defaultdict(list)
    for off in range(0, len(image) - 3, 4):
        w = struct.unpack_from("<I", image, off)[0]
        if lo <= w < hi and w % 4 == 0:
            a = load + off
            if not any(s <= a < e for s, e in skip):
                out[w].append(a)
    return out


def unit_finder(subsegments):
    """address -> unit name: the subsegment of a unit that holds it, its
    code (c, asm, hasm) or its data (.data, .sdata); None in a raw piece or
    the read-only data. subsegments: [(address, kind, name)] in order."""
    code = [(a, n if k in ("c", "asm", "hasm", ".data", ".sdata") else None)
            for a, k, n in subsegments]
    starts = [a for a, _ in code]

    def unit(addr):
        i = bisect.bisect_right(starts, addr) - 1
        return code[i][1] if i >= 0 else None
    return unit


# ------------------------------------------------------------------ analysis

class Analysis:
    """A program's read-only objects with their kinds, users and owners.

    users: {object address: [function addresses]}; data: {object address:
    [addresses of data words that hold it]}; unit_of: address -> unit (of
    a function, or of a word in a unit's data); names: {function address:
    name}; labels: address -> the symbol a data word is in, for show."""

    def __init__(self, objs, kinds, users, unit_of, names, data=None, labels=None):
        self.objs, self.kinds, self.users = objs, kinds, users
        self.unit_of, self.names = unit_of, names
        self.data = data or {}
        self.labels = labels or (lambda a: f"0x{a:08X}")

    def function_units(self, o):
        """The units of the functions that use o, in order of first use."""
        out = []
        for f in self.users.get(o.addr, []):
            u = self.unit_of(f)
            if u not in out:
                out.append(u)
        return out

    def units(self, o):
        """The units that use o: its functions', then those whose data
        holds its address."""
        out = self.function_units(o)
        for w in self.data.get(o.addr, []):
            u = self.unit_of(w)
            if u is not None and u not in out:
                out.append(u)
        return out

    def owner(self, o):
        """The one unit that uses o; None if none or several do."""
        u = self.units(o)
        return u[0] if len(u) == 1 else None


def deferred(an):
    """{unit: [(literal, table)]}: per unit, each literal (an object owned by
    the unit's first function that uses it) that precedes the jump table of
    an earlier function of the unit, with the first such table."""
    by_unit = collections.defaultdict(list)
    for o in an.objs:
        u = an.function_units(o)
        if len(u) == 1:
            by_unit[u[0]].append((o, an.users[o.addr][0]))
    out = {}
    for u, items in by_unit.items():
        tables = [(o, f) for o, f in items if an.kinds[o.addr] == "table"]
        hits = []
        for o, f in items:
            if an.kinds[o.addr] == "table":
                continue
            t = next((t for t, g in tables if g < f and t.addr > o.addr), None)
            if t is not None:
                hits.append((o, t))
        out[u] = hits
    return out


def cuts(an, lo):
    """([(address, unit or None, note)], [problem]): the `.rodata` pieces
    the owners imply, in order (unit None: raw), and what is wrong with
    them. lo: the program's load address (pieces are offsets from it)."""
    own = [an.owner(o) for o in an.objs]
    # An object no function uses, or several units use, goes with its
    # neighbours when they agree (and are among its users): an object one
    # unit defines can be used by others.
    for i, o in enumerate(an.objs):
        us = an.units(o)
        if own[i] is None:
            before = next((own[j] for j in range(i - 1, -1, -1) if own[j] is not None), None)
            after = next((own[j] for j in range(i + 1, len(own)) if an.owner(an.objs[j])), None)
            if before is not None and before == after and (not us or before in us):
                own[i] = before
    pieces, problems = [], []
    for o, u in zip(an.objs, own):
        us = an.units(o)
        if u is None and us:
            problems.append(f"{o.name}: used by {', '.join(str(x) for x in us)}: stays raw "
                            "(a literal they share, or strings data points to: pin those)")
        elif u is not None and len(us) > 1:
            problems.append(f"{o.name}: used by {', '.join(str(x) for x in us)}: given to {u}, "
                            "whose objects are on both sides")
        why = "" if u is not None else ("shared" if us else "no function uses it")
        if pieces and pieces[-1][1] == u:
            if why and why not in pieces[-1][2]:
                pieces[-1] = (pieces[-1][0], u, pieces[-1][2] + "; " + why)
            continue
        pieces.append((o.addr, u, why))
    seen = collections.defaultdict(list)
    for a, u, _ in pieces:
        if u is not None:
            seen[u].append(a)
    for u, at in seen.items():
        if len(at) > 1:
            problems.append(f"{u}: owns objects in {len(at)} places "
                            f"({', '.join(f'0x{a - lo:X}' for a in at)}); a unit has one .rodata")
    starts = [a for a, _, _ in pieces]
    for o in an.objs:
        if an.kinds[o.addr] == "table":
            start = starts[bisect.bisect_right(starts, o.addr) - 1]
            if (o.addr - start) % 8:
                problems.append(f"{o.name}: a table at +0x{o.addr - start:X} from its piece's "
                                f"start (0x{start - lo:X}), not 8-aligned: where the unit's "
                                "compiler aligns tables to 8, the piece holds two objects; cut "
                                "it at the first object of the second")
    return pieces, problems


# ------------------------------------------------------------------ placing

STUB = re.compile(r'^[ \t]*INCLUDE_ASM\("([^"]+)",\s*(\w+)\);', re.M)
RODATA_LINE = re.compile(r'^[ \t]*INCLUDE_RODATA\("([^"]+)",\s*(\w+)\);', re.M)


def unit_items(text):
    """[(offset, kind, name)] of a unit's C in order: `stub`, `c` (a
    function definition) or `rodata` (an INCLUDE_RODATA line)."""
    import twins
    items = [(m.start(), "stub", m.group(2)) for m in STUB.finditer(text)]
    items += [(m.start(), "rodata", m.group(2)) for m in RODATA_LINE.finditer(text)]
    items += [(it[2], "c", it[1]) for it in twins.top_level(text) if it[0] == "def"]
    return sorted(items)


def attached(folder):
    """{object name: function}: the read-only objects splat put in a
    function's file under folder (`.section .rodata` above its glabel)."""
    out = {}
    for path in sorted(glob.glob(os.path.join(REPO, folder, "*.s"))):
        func = os.path.basename(path)[:-2]
        sec = ""
        for line in open(path, encoding="latin-1"):
            if line.startswith(".section"):
                sec = line.split()[1] if len(line.split()) > 1 else ""
            elif line.startswith("dlabel ") and "rodata" in sec and line.split()[1] != func:
                out[line.split()[1]] = func
    return out


def place(objs, users, items, carried, text, kinds=None):
    """(lines, problems) for one unit: lines {function index: [object
    names]} to put before that function (the index past the last one: at
    the end), so that the objects come out in address order.

    objs: the piece's [Obj] in address order; users: {object address:
    [function names]} in address order; items: unit_items(); carried: {object
    name: stub function} (splat's attachments); text: the unit's C; kinds:
    {object address: kind}. A C function's literal is taken to come out
    with the function, and its table is left out: where the compiler
    deferred the bodies, the table comes out after all of them. Neither is
    reported out of order, only the objects the C names."""
    kinds = kinds or {}
    funcs = [n for _, k, n in items if k != "rodata"]
    index = {n: i for i, n in enumerate(funcs)}
    stubs = {n for _, k, n in items if k == "stub"}
    lined, k = {}, 0
    for _, kind, name in items:
        if kind == "rodata":
            lined[name] = 2 * k
        else:
            k += 1
    starts = [off for off, kind, _ in items if kind != "rodata"]
    for m in re.finditer(r"^(?!extern\b)[A-Za-z_][^;{}()\n]*?\b(\w+)\s*(?:\[[^\]\n]*\]\s*)*=",
                         text, re.M):
        # an object the C defines comes out where it is defined
        lined.setdefault(m.group(1), 2 * bisect.bisect_left(starts, m.start()))
    # The point where each object comes out: 2i before function i, 2i+1 with it.
    fixed = {}
    for o in objs:
        if o.name in lined:
            fixed[o.addr] = (lined[o.name], "line or definition")
        elif o.name in carried and carried[o.name] in index:
            fixed[o.addr] = (2 * index[carried[o.name]] + 1, f"carried by {carried[o.name]}")
        else:
            cu = [f for f in users.get(o.addr, []) if f in index and f not in stubs]
            if cu and (o.name == UNNAMED or not re.search(r"\b%s\b" % re.escape(o.name), text)):
                fixed[o.addr] = (None if kinds.get(o.addr) == "table" else 2 * index[cu[0]] + 1,
                                 "literal")
    lines, problems = collections.defaultdict(list), []
    pos, last, sure = 0, None, False
    for i, o in enumerate(objs):
        if o.name == UNNAMED and o.addr not in fixed or fixed.get(o.addr, (0,))[0] is None:
            continue                # no name to give a line, or a C function's table
        if o.addr in fixed:
            at, why = fixed[o.addr]
            if at < pos and sure and why != "literal":
                problems.append(f"{o.name} ({why}) comes out before {last}, which precedes it "
                                "in the image: the C's order of functions or lines is wrong here")
            pos, last, sure = max(pos, at), o.name, why != "literal"
            continue
        limit = min([fixed[p.addr][0] for p in objs[i + 1:]
                     if fixed.get(p.addr, (None,))[0] is not None] or [2 * len(funcs)])
        mine = [index[f] for f in users.get(o.addr, []) if f in index]
        want = 2 * mine[0] if mine else None
        at = want if want is not None and pos <= want <= limit else pos + pos % 2
        if at > limit:
            problems.append(f"{o.name}: no place between {last} and the next fixed object")
            continue
        lines[at // 2].append(o.name)
        pos, last, sure = at, o.name, True
    return dict(lines), problems


def insert_lines(text, lines, items, folder):
    """The unit's text with INCLUDE_RODATA lines: lines {function index:
    [names]} go above that function and the comment directly above it (past
    the last function: at the end)."""
    starts = [off for off, k, _ in items if k != "rodata"]
    out = text
    for k in sorted(lines, reverse=True):
        block = "".join(f'INCLUDE_RODATA("{folder}", {n});\n\n' for n in lines[k])
        if k < len(starts):
            at = starts[k]
            # back over the comment lines directly above the function
            while True:
                prev = out.rfind("\n", 0, max(at - 1, 0))
                line = out[prev + 1:at - 1] if at > 0 else ""
                s = line.strip()
                if at > 0 and s and (s.startswith(("/*", "*", "//")) or s.endswith("*/")):
                    at = prev + 1
                    continue
                break
            out = out[:at] + block + out[at:]
        else:
            out = out.rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n"
    return out


# ------------------------------------------------------------------ main

def analyse(prog):
    """(Analysis, Program) of a program's reference build."""
    import batch
    import twins
    tw = twins.Program(prog, REF)
    lo, hi = P.program(prog).rodata
    syms = elf_objects(prog)
    objs = objects(syms, lo, hi)
    refs = function_refs(tw, tw.funcs, lo, hi)
    words = pointer_words(tw.image, tw.load, lo, hi, [tuple(P.program(prog).text)])
    objs = split_unnamed(objs, refs, words)
    users = users_of(objs, refs)
    data = {k: [w for w, _ in v] for k, v in
            users_of(objs, {(w, t): [t] for t, ws in words.items() for w in ws}).items()}
    # Unnamed words that are zeros and that nothing uses are padding.
    objs = [o for o in objs if o.name != UNNAMED or o.addr in users or o.addr in data
            or any(tw.image[o.addr - lo:o.addr - lo + o.size])]
    kinds = {o.addr: kind_of(o.name, tw.image[o.addr - lo:o.addr - lo + o.size],
                             users.get(o.addr, []), tw.funcs) for o in objs}
    unit_of = unit_finder(batch.subsegments(prog))
    names = {a: n for a, (_, n) in tw.funcs.items()}
    every = sorted(syms)

    def label(a):
        i = bisect.bisect_right(every, a) - 1
        return syms[every[i]][0] if i >= 0 else f"0x{a:08X}"
    return Analysis(objs, kinds, users, unit_of, names, data, label), tw


def asm_path(prog):
    """The split config's asm_path (where splat writes the assembly)."""
    path = os.path.join(REPO, "config", REF, P.program(prog).yaml)
    m = re.search(r"^\s*asm_path:\s*(\S+)", open(path).read(), re.M)
    return m.group(1) if m else os.path.join("asm", REF, prog)


def show(an, lo):
    for o in an.objs:
        us = " ".join(f"{an.unit_of(f)}:{an.names[f]}" for f in an.users.get(o.addr, []))
        ptr = " ".join(dict.fromkeys("<-" + an.labels(w) for w in an.data.get(o.addr, [])))
        owner = an.owner(o) or ("shared" if an.units(o) else "-")
        print(f"+0x{o.addr - lo:05X} {o.name:<24} {o.size:6d} {an.kinds[o.addr]:<6} "
              f"{owner:<24} {' '.join(x for x in (us, ptr) if x) or '-'}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 epilog="See the module docstring (tools/rocut.py).")
    ap.add_argument("-p", "--program", choices=P.program_names(), default=P.default_program)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--cuts", action="store_true",
                      help="the .rodata pieces the users imply, as split config lines")
    mode.add_argument("--deferred", action="store_true",
                      help="per unit, the literals that precede an earlier function's table")
    mode.add_argument("--place", nargs="*", metavar="UNIT",
                      help="INCLUDE_RODATA lines for the objects of each unit's .rodata "
                           "piece that no stub carries (default: every C unit with a piece)")
    ap.add_argument("--write", action="store_true", help="with --place: add the lines")
    args = ap.parse_args(argv)
    if args.write and args.place is None:
        ap.error("--write goes with --place")
    prog = args.program
    lo = P.program(prog).load
    an, tw = analyse(prog)

    if args.deferred:
        total = 0
        for u, hits in sorted(deferred(an).items(), key=lambda kv: str(kv[0])):
            total += len(hits)
            if hits:
                o, t = hits[0]
                print(f"{u}: {len(hits)} literal(s) before an earlier function's table "
                      f"(first: {o.name} of {an.names[an.users[o.addr][0]]}, before {t.name} "
                      f"of {an.names[an.users[t.addr][0]]})")
            else:
                print(f"{u}: 0")
        print(f"{total} in all: " + ("the bodies are in place" if not total else
                                     "the compiler deferred the bodies of those units"))
        return 0

    if args.cuts:
        pieces, problems = cuts(an, lo)
        for a, u, note in pieces:
            line = f"      - [0x{a - lo:X}, .rodata, {u}]" if u else f"      - [0x{a - lo:X}, rodata]"
            print(line + (f"  # {note}" if note else ""))
        for p in problems:
            print("check: " + p, file=sys.stderr)
        return 0

    if args.place is not None:
        import batch
        subs = batch.subsegments(prog)
        c_units = {n for _, k, n in subs if k == "c"}
        pieces = [(a, subs[i + 1][0] if i + 1 < len(subs) else P.program(prog).text[0], n)
                  for i, (a, k, n) in enumerate(subs) if k == ".rodata" and n in c_units]
        want = set(args.place) or {n for _, _, n in pieces}
        unknown = want - {n for _, _, n in pieces}
        if unknown:
            sys.exit(f"no .rodata piece of a C unit named {' '.join(sorted(unknown))} in "
                     f"config/{REF}/{P.program(prog).yaml}")
        status, added = 0, 0
        for start, end, unit in pieces:
            if unit not in want:
                continue
            path = os.path.join(REPO, P.program(prog).sources, unit + ".c")
            text = open(path, encoding="latin-1").read()
            items = unit_items(text)
            m = STUB.search(text) or RODATA_LINE.search(text)
            folder = m.group(1) if m else os.path.join(asm_path(prog), "nonmatchings", unit)
            objs = [o for o in an.objs if start <= o.addr < end]
            users = {o.addr: [an.names[f] for f in an.users.get(o.addr, [])
                              if an.unit_of(f) == unit] for o in objs}
            lines, problems = place(objs, users, items, attached(folder), text, an.kinds)
            funcs = [n for _, k, n in items if k != "rodata"]
            for k, names in sorted(lines.items()):
                where = f"before {funcs[k]}" if k < len(funcs) else "at the end"
                for n in names:
                    print(f"{unit}: INCLUDE_RODATA {n} {where}")
            for p in problems:
                print(f"{unit}: ORDER: {p}")
                status = 1
            if args.write and lines:
                open(path, "w", encoding="latin-1").write(insert_lines(text, lines, items, folder))
                added += sum(map(len, lines.values()))
        if args.write and added:
            print(f"{added} line(s) added: now `make split` (splat writes their files) and `make`",
                  file=sys.stderr)
        return status

    show(an, lo)
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
