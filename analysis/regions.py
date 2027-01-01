#!/usr/bin/env python3
"""Compare the other releases of the game with the reference build, program by program.

    tools/analysis/regions.py ident                 hashes of every file and program
    tools/analysis/regions.py headers               load, entry, sizes, $gp, .bss
    tools/analysis/regions.py funcs [-p PROG] [-r REGION] [--top N] [--moves]
    tools/analysis/regions.py table [-p PROG]       the same as markdown, all builds
    tools/analysis/regions.py dat                   ACE2.DAT entries that differ

Reads disc/<region>/ as tools/extract.py writes it, and for the reference
release's function list (USA below, Bellissima's reference) the linked ELFs in
build/<reference>/ (run `make` first). Prints counts and names only, no code.
tools/regionmap.py and tools/datac.py use its Build and compare. `dat` is
written for Ace Combat 2: it reads ACE2.DAT through Bellissima's extract
hook's Archive class, which the hook contract does not require.

Functions of another build have no symbols, so both sides are cut the same
way: a piece ends after a `jr $ra` or `jr $t2` (BIOS call stubs) and its delay
slot, or after a `break` other than the division checks' codes 6 and 7;
padding words of zero are skipped. On the USA image this reproduces about 99%
of the ELF's function starts; the misses join a function to the piece before.
Each piece is reduced to its relocation-masked shape (tools/twins.py:
`jal` targets, `lui`/`%lo` pairs and `$gp` offsets that address the program
are masked; branches and constants are kept), and the two sequences of shapes
are aligned. Pieces are named after the USA functions they start or hold.

Results per USA piece:
  same     identical masked shape, in the aligned position
  gp       identical once the addressing mode ($gp or lui) is ignored
  changed  paired with a piece of the other build in the same position, but
           different; the count of differing instructions measures by how much
  moved    identical shape found out of order
  only     no counterpart (pieces of the other build likewise)
"""
import argparse
import collections
import difflib
import hashlib
import json
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import project  # noqa: E402
import psxexe  # noqa: E402
import twins  # noqa: E402

P = project.load()
REF = P.reference
REGIONS = list(P.release_tags())
PROGRAMS = list(P.program_names())
CROSS = "mipsel-linux-gnu-"

JR_RA = 0x03E00008
JR_T2 = 0x01400008


def u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def sha1(data):
    return hashlib.sha1(data).hexdigest()


def disc_dir(region):
    return os.path.join(REPO, "disc", region)


def manifest(region):
    with open(os.path.join(disc_dir(region), "manifest.json")) as f:
        return json.load(f)


def exe_bytes(region, prog):
    """The whole PS-X EXE of a program, header included."""
    name = manifest(region)["boot"] if prog == P.boot.name else f"{prog}.exe"
    with open(os.path.join(disc_dir(region), name), "rb") as f:
        return f.read()


# --- crt0 -------------------------------------------------------------------

def crt0(words, load, entry):
    """$gp and the range crt0 clears, read from the first instructions at the
    entry point: two `lui`/`addiu` pairs (start and end of the cleared range)
    and a `lui gp`/`addiu gp`. Returns (gp, bss_start, bss_end); None where the
    pattern is absent."""
    regs = {}
    pairs = []
    gp = None
    i = (entry - load) // 4
    for x in words[i:i + 64]:
        op, rs, rt, imm = x >> 26, (x >> 21) & 31, (x >> 16) & 31, x & 0xFFFF
        if op == 0x0F:
            regs[rt] = imm << 16
        elif op in (0x09, 0x0D) and rs == rt and rt in regs:
            lo = imm if op == 0x0D else (imm - 0x10000 if imm & 0x8000 else imm)
            value = (regs.pop(rt) + lo) & 0xFFFFFFFF
            if rt == 28:
                gp = value
            else:
                pairs.append(value)
    # Some entry points are ordinary functions. Constants in their first
    # basic blocks need not describe a cleared range.
    bss = pairs[:2] if len(pairs) >= 2 and load <= pairs[0] < pairs[1] else [None, None]
    return gp, bss[0], bss[1]


def is_end(x):
    """True for the last instruction of a piece: `jr $ra`, `jr $t2`, or a
    `break` that is not a division check (codes 6 and 7)."""
    if x in (JR_RA, JR_T2):
        return True
    return (x & 0xFC00003F) == 0x0D and ((x >> 16) & 0x3FF) not in (6, 7)


def split(words, first, last):
    """Pieces [(start index, end index)] of words[first:last]."""
    out = []
    i = first
    while i < last:
        while i < last and words[i] == 0:
            i += 1
        if i >= last:
            break
        start = i
        while i < last and not is_end(words[i]):
            i += 1
        if i < last and (words[i] & 0xFC00003F) == 0x0D:
            i += 1                      # a break has no delay slot
        else:
            i += 2
        out.append((start, min(i, last)))
    return out


def code_range(words, load, entry):
    """Start and end of the code: from the lowest address that is the target
    of two `jal` words or is the empty function crt0 calls (8 bytes before
    the entry point), to the delay slot of the last `jr $ra` of the main run
    (a `jr $ra` more than 32 KB after the previous one is taken to be in
    data). A single `jal`-like word can be data. An image whose entry point
    is not in it (an overlay's header has pc 0) starts at the lowest such
    target, else at its load address; one with no `jr $ra` ends at its end."""
    end = load + 4 * len(words)
    refs = collections.Counter(((x & 0x3FFFFFF) << 2) | (load & 0xF0000000)
                               for x in words if x >> 26 == 3)
    starts = [t for t, n in refs.items() if n >= 2 and load <= t < end]
    if load <= entry - 8 < end:
        starts.append(entry - 8)
    start = min(starts or [load])
    last = None
    for i, x in enumerate(words):
        a = load + 4 * i
        if x == JR_RA and a >= start:
            if last is not None and a - last > 0x8000:
                break
            last = a
    return start, (last + 8 if last is not None else end)


class Build:
    """One program of one release: image, header fields, crt0 values, pieces."""

    def __init__(self, region, prog):
        self.region, self.prog = region, prog
        exe = exe_bytes(region, prog)
        self.header = psxexe.parse(exe[:0x800])
        self.image = exe[0x800:]
        self.load = self.header["text_addr"]
        self.entry = self.header["pc"]
        self.words = list(struct.unpack_from(f"<{len(self.image) // 4}I", self.image))
        self.gp, self.bss_start, self.bss_end = crt0(self.words, self.load, self.entry)
        if self.header["bss_size"]:
            self.bss_start = self.header["bss_addr"]
            self.bss_end = self.bss_start + self.header["bss_size"]
        self.end = self.bss_end or (self.load + len(self.image))
        self.code_start, self.code_end = code_range(self.words, self.load, self.entry)
        lo = (self.code_start - self.load) // 4
        hi = (self.code_end - self.load) // 4
        self.pieces = [(self.load + 4 * a, 4 * (b - a)) for a, b in split(self.words, lo, hi)]

    def inside(self, addr):
        return self.load <= addr <= self.end

    def words_at(self, addr, size):
        off = (addr - self.load) // 4
        return self.words[off:off + size // 4]


class _Shim:
    """Adapter giving twins.analyse the interface it expects."""

    def __init__(self, build):
        self.b = build
        self.gp = build.gp or 0

    def inside(self, addr):
        return self.b.inside(addr)

    def words(self, addr, size):
        return self.b.words_at(addr, size)


def shapes(build):
    shim = _Shim(build)
    out = []
    for start, size in build.pieces:
        s, l, _, _ = twins.analyse(shim, start, size)
        out.append((s, l))
    return out


def usa_functions(prog):
    """{address: (size, name)} of the reference release's ELF's functions."""
    elf = os.path.join(REPO, "build", REF, f"{prog}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no {os.path.relpath(elf, REPO)}; run make first")
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
    out = {}
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) < 8 or c[3] != "FUNC" or c[7].endswith(".NON_MATCHING"):
            continue
        a, s = int(c[1], 16), int(c[2], 0)
        if s >= 4 and (a not in out or out[a][0] < s):
            out[a] = (s, c[7])
    return out


def piece_names(build, funcs):
    """Name of each piece: the USA functions starting inside it, or the one it
    lies in."""
    starts = sorted(funcs)
    import bisect
    names = []
    for start, size in build.pieces:
        inside = [funcs[a][1] for a in starts if start <= a < start + size]
        if not inside:
            i = bisect.bisect(starts, start) - 1
            inside = [funcs[starts[i]][1] + "(part)"] if i >= 0 else ["?"]
        names.append("+".join(inside))
    return names


def differing(a, b):
    """Instructions not in the longest common alignment of two shapes."""
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    same = sum(m.size for m in sm.get_matching_blocks())
    return len(a) + len(b) - 2 * same


def pair_block(ua, ta):
    """Order-preserving pairing of two runs of shapes by similarity
    (Needleman-Wunsch on difflib ratios). Returns [(i or None, j or None)]."""
    m, n = len(ua), len(ta)
    if m * n > 40000:          # too large to pair; report as unpaired
        return [(i, None) for i in range(m)] + [(None, j) for j in range(n)]
    sim = [[difflib.SequenceMatcher(None, ua[i], ta[j], autojunk=False).ratio()
            for j in range(n)] for i in range(m)]
    score = [[0.0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            best = max(score[i + 1][j], score[i][j + 1])
            if sim[i][j] >= 0.5:
                best = max(best, sim[i][j] + score[i + 1][j + 1])
            score[i][j] = best
    out, i, j = [], 0, 0
    while i < m and j < n:
        if sim[i][j] >= 0.5 and abs(score[i][j] - (sim[i][j] + score[i + 1][j + 1])) < 1e-9:
            out.append((i, j))
            i += 1
            j += 1
        elif score[i][j] == score[i + 1][j]:
            out.append((i, None))
            i += 1
        else:
            out.append((None, j))
            j += 1
    out += [(k, None) for k in range(i, m)] + [(None, k) for k in range(j, n)]
    return out


def compare(usa, other):
    """Align the pieces of two builds. Returns a list of rows
    (kind, usa piece index or None, other piece index or None, differing)."""
    us, ot = shapes(usa), shapes(other)
    ukey = [hash(s) for s, _ in us]
    okey = [hash(s) for s, _ in ot]
    sm = difflib.SequenceMatcher(None, ukey, okey, autojunk=False)
    rows = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            rows += [("same", i1 + k, j1 + k, 0) for k in range(i2 - i1)]
            continue
        for i, j in pair_block([us[i][0] for i in range(i1, i2)],
                               [ot[j][0] for j in range(j1, j2)]):
            ui = None if i is None else i1 + i
            oj = None if j is None else j1 + j
            if ui is not None and oj is not None:
                kind = "gp" if us[ui][1] == ot[oj][1] else "changed"
                rows.append((kind, ui, oj, differing(us[ui][0], ot[oj][0])))
            else:
                rows.append(("only", ui, oj, 0))
    # An unpaired piece whose exact shape is unpaired on the other side too
    # has moved.
    lone_u = collections.defaultdict(list)
    lone_o = collections.defaultdict(list)
    for n, (kind, ui, oj, _) in enumerate(rows):
        if kind == "only" and ui is not None:
            lone_u[ukey[ui]].append(n)
        elif kind == "only":
            lone_o[okey[oj]].append(n)
    for key, ns in lone_u.items():
        for nu, no in zip(ns, lone_o.get(key, [])):
            ui, oj = rows[nu][1], rows[no][2]
            kind = "same" if in_order(rows, ui, oj) else "moved"
            rows[nu] = (kind, ui, oj, 0)
            rows[no] = (kind + "-to", None, oj, 0)
    return rows


def in_order(rows, ui, oj):
    """True when a pair lies between the pairs before and after it, so that
    only the alignment, not the link order, separated it."""
    before = [o for k, u, o, _ in rows if k in ("same", "gp", "changed")
              and u is not None and o is not None and u < ui]
    after = [o for k, u, o, _ in rows if k in ("same", "gp", "changed")
             and u is not None and o is not None and u > ui]
    return (not before or max(before) < oj) and (not after or min(after) > oj)


# --- commands ---------------------------------------------------------------

def present(regions):
    return [r for r in regions if os.path.exists(os.path.join(disc_dir(r), "manifest.json"))]


def cmd_ident(args):
    regions = present(REGIONS)
    files = dict.fromkeys(f for r in regions for f in P.release(r).files)
    names = (["SYSTEM.CNF", "boot"] + list(files)
             + [f"{p}.exe" for p in PROGRAMS if p != P.boot.name])
    groups = {}
    for name in names:
        print(f"{name}")
        seen = {}
        for r in regions:
            fname = manifest(r)["boot"] if name == "boot" else name
            if name in ("SYSTEM.CNF", *files) and fname not in manifest(r)["files"]:
                print(f"  {r:<5} absent")
                continue
            data = open(os.path.join(disc_dir(r), fname), "rb").read()
            h = sha1(data)
            seen.setdefault(h, []).append(r)
            print(f"  {r:<5} {h}  {len(data):>10,}  {fname}")
        groups[name] = list(seen.values())
        print("  same bytes: " + "; ".join("=".join(g) for g in seen.values()))
    for prog in PROGRAMS:
        print(f"{prog} image without the header, same bytes: "
              + "; ".join("=".join(g) for g in distinct(prog, regions)))
    for r in regions:
        if "SYSTEM.CNF" not in manifest(r)["files"]:
            continue
        cnf = open(os.path.join(disc_dir(r), "SYSTEM.CNF"), "rb").read()
        print(f"{r:<5} SYSTEM.CNF: " + " | ".join(l.strip() for l in cnf.decode("ascii").splitlines() if l.strip()))


def cmd_headers(args):
    for prog in PROGRAMS:
        print(prog)
        print("  region load       entry      image    rodata   code     data     "
              "gp         bss")
        for r in present(REGIONS):
            b = Build(r, prog)
            rodata = b.code_start - b.load
            code = b.code_end - b.code_start
            data = b.load + len(b.image) - b.code_end
            bss = (f"0x{b.bss_start:08X}-0x{b.bss_end:08X}" if b.bss_start else "-")
            print(f"  {r:<6} 0x{b.load:08X} 0x{b.entry:08X} 0x{len(b.image):05X}  "
                  f"0x{rodata:05X}  0x{code:05X}  0x{data:05X}  "
                  f"0x{(b.gp or 0):08X} {bss}  pieces {len(b.pieces)}")


def distinct(prog, regions):
    """Regions with distinct images of prog (the header aside: its region
    string differs between areas), each with those sharing it."""
    out = collections.OrderedDict()
    for r in regions:
        h = sha1(exe_bytes(r, prog)[0x800:])
        out.setdefault(h, []).append(r)
    return list(out.values())


def cmd_funcs(args):
    progs = [args.prog] if args.prog else PROGRAMS
    for prog in progs:
        funcs = usa_functions(prog)
        usa = Build(REF, prog)
        names = piece_names(usa, funcs)
        groups = distinct(prog, present(REGIONS))
        for group in groups:
            r = group[0]
            if r == REF or (args.region and args.region not in group):
                continue
            other = Build(r, prog)
            rows = compare(usa, other)
            count = collections.Counter(k for k, *_ in rows)
            usize = collections.Counter()
            for k, ui, oj, _ in rows:
                if ui is not None:
                    usize[k] += usa.pieces[ui][1]
            o_only = [oj for k, ui, oj, _ in rows if k == "only" and ui is None]
            print(f"{prog} {REF} -> {'='.join(group)}: {REF} pieces {len(usa.pieces)}, "
                  f"theirs {len(other.pieces)}")
            for k in ("same", "gp", "changed", "moved", "only"):
                n = sum(1 for kk, ui, *_ in rows if kk == k and ui is not None)
                print(f"  {k:<8} {n:>5}  {usize[k]:>8,} bytes of {REF}")
            print(f"  only in {r}: {len(o_only)} pieces, "
                  f"{sum(other.pieces[j][1] for j in o_only):,} bytes")
            # Order: the moved pieces are the only departures from USA's order.
            moved = [(ui, oj) for k, ui, oj, _ in rows if k == "moved"]
            print(f"  order: {'same as ' + REF if not moved else str(len(moved)) + ' pieces moved'}")
            if args.moves or moved:
                for ui, oj in moved:
                    print(f"    moved {names[ui]} {REF} 0x{usa.pieces[ui][0]:08X} -> "
                          f"{r} 0x{other.pieces[oj][0]:08X}")
            ch = [(d, ui, oj) for k, ui, oj, d in rows if k in ("changed", "gp")]
            ch.sort(key=lambda t: (-t[0], usa.pieces[t[1]][0]))
            print(f"  largest differences (differing instructions):")
            for d, ui, oj in ch[:args.top]:
                print(f"    {names[ui]:<40} {REF} {usa.pieces[ui][1]:>6}  {r} "
                      f"{other.pieces[oj][1]:>6}  diff {d}")
            if args.list:
                for k, ui, oj, d in rows:
                    un = names[ui] if ui is not None else "-"
                    ua = f"0x{usa.pieces[ui][0]:08X}" if ui is not None else "-"
                    usz = usa.pieces[ui][1] if ui is not None else 0
                    oa = f"0x{other.pieces[oj][0]:08X}" if oj is not None else "-"
                    osz = other.pieces[oj][1] if oj is not None else 0
                    print(f"    {k:<8} {ua:<10} {usz:>6} {oa:<10} {osz:>6} {d:>4}  {un}")


def cmd_table(args):
    """Markdown tables over every distinct build: counts, then the pieces
    that differ most, with their size in each build."""
    progs = [args.prog] if args.prog else PROGRAMS
    for prog in progs:
        funcs = usa_functions(prog)
        usa = Build(REF, prog)
        names = piece_names(usa, funcs)
        groups = [g for g in distinct(prog, present(REGIONS)) if REF not in g]
        if not groups:
            print(f"{prog}: every release has the {REF} image")
            continue
        per = {}
        for g in groups:
            other = Build(g[0], prog)
            per[g[0]] = (other, compare(usa, other))
        cols = [g[0] for g in groups]
        print(f"\n{prog}: {len(usa.pieces)} {REF} pieces, {usa.code_end - usa.code_start:,} bytes")
        print("\n| | " + " | ".join("=".join(g) for g in groups) + " |")
        print("|---|" + "---|" * len(groups))
        for k in ("same", "gp", "changed", "moved", "only"):
            cells = []
            for c in cols:
                other, rows = per[c]
                n = [ui for kk, ui, _, _ in rows if kk == k and ui is not None]
                cells.append(f"{len(n)} ({sum(usa.pieces[u][1] for u in n):,})")
            print(f"| {REF} pieces {k} | " + " | ".join(cells) + " |")
        cells = []
        for c in cols:
            other, rows = per[c]
            n = [oj for kk, ui, oj, _ in rows if kk == "only" and ui is None]
            cells.append(f"{len(n)} ({sum(other.pieces[j][1] for j in n):,})")
        print("| pieces only in the other build | " + " | ".join(cells) + " |")
        # The pieces that differ most in any build.
        diff = collections.defaultdict(dict)
        for c in cols:
            other, rows = per[c]
            for kk, ui, oj, d in rows:
                if ui is None:
                    continue
                if kk in ("same", "moved"):
                    diff[ui][c] = (other.pieces[oj][1], 0)
                elif kk in ("gp", "changed"):
                    diff[ui][c] = (other.pieces[oj][1], d)
                else:
                    diff[ui][c] = (None, usa.pieces[ui][1] // 4)
        worst = sorted((u for u in diff if any(d for _, d in diff[u].values())),
                       key=lambda u: (-max(d for _, d in diff[u].values()), u))
        print(f"\nLargest differences: size in bytes in each build, and in brackets the "
              f"instructions that differ from {REF} (-: no counterpart)\n")
        print(f"| {REF} function | {REF} | " + " | ".join("=".join(g) for g in groups) + " |")
        print("|---|---|" + "---|" * len(groups))
        for u in worst[:args.top]:
            cells = []
            for c in cols:
                size, d = diff[u].get(c, (None, 0))
                cells.append("-" if size is None else (f"{size}" + (f" ({d})" if d else "")))
            print(f"| `{names[u]}` | {usa.pieces[u][1]} | " + " | ".join(cells) + " |")


def dat_rows(regions):
    """Per entry: sizes in each release and the groups of releases whose
    bytes agree."""
    # ACE2.DAT's reader is the game's extract hook (stagecoach.toml).
    ace2dat = project.load().hook("extract_hook")
    tables = {r: ace2dat.Archive(os.path.join(disc_dir(r), "ACE2.DAT")) for r in regions}
    n = max(len(t.entries) for t in tables.values())
    rows = []
    for i in range(n):
        sizes, hashes = [], collections.OrderedDict()
        for r in regions:
            if i >= len(tables[r].entries):
                sizes.append(None)
                continue
            e = tables[r].entries[i]
            sizes.append(e.size)
            hashes.setdefault(sha1(tables[r].data(e)), []).append(r)
        rows.append((i, sizes, " ".join("=".join(g) for g in hashes.values())))
    return tables, rows


def ranges(rows, regions):
    """Runs of consecutive entries with the same grouping and the same size
    difference from the first release in each release."""
    out = []
    for i, sizes, groups in rows:
        delta = tuple(None if s is None else s - sizes[0] for s in sizes)
        key = (groups, delta)
        if out and out[-1][2] == key and out[-1][1] == i - 1:
            out[-1][1] = i
        else:
            out.append([i, i, key])
    return out


def cmd_dat(args):
    regions = present(REGIONS)
    tables, rows = dat_rows(regions)
    print("entries: " + ", ".join(f"{r} {len(tables[r].entries)}" for r in regions))
    if args.all:
        for i, sizes, groups in rows:
            print(f"{i:>5}  " + "  ".join(f"{s:>10}" for s in sizes) + "   " + groups)
        return
    print("\n| Entries | Same bytes | Size against " + regions[0] + ": "
          + ", ".join(regions[1:]) + " |")
    print("|---|---|---|")
    for lo, hi, (groups, delta) in ranges(rows, regions):
        span = f"{lo}" if lo == hi else f"{lo}-{hi}"
        d = ", ".join("-" if x is None else ("0" if x == 0 else f"{x:+,}") for x in delta[1:])
        print(f"| {span} | {groups} | {d} |")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ident")
    sub.add_parser("headers")
    f = sub.add_parser("funcs")
    f.add_argument("-p", "--prog", choices=PROGRAMS)
    f.add_argument("-r", "--region")
    f.add_argument("--top", type=int, default=30)
    f.add_argument("--moves", action="store_true")
    f.add_argument("--list", action="store_true", help="every aligned row")
    t = sub.add_parser("table", help="markdown tables over all builds")
    t.add_argument("-p", "--prog", choices=PROGRAMS)
    t.add_argument("--top", type=int, default=30)
    d = sub.add_parser("dat", help="ACE2.DAT's entries (Ace Combat 2 only)")
    d.add_argument("--all", action="store_true")
    args = ap.parse_args()
    {"ident": cmd_ident, "headers": cmd_headers, "funcs": cmd_funcs,
     "table": cmd_table, "dat": cmd_dat}[args.cmd](args)


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
