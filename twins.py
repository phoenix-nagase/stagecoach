#!/usr/bin/env python3
"""Find each function's twin in another program, and the address map it implies.

A game's programs (stagecoach.toml: the boot module and those it loads) are
often linked from the same SDK release, so much of the code occurs in more
than one of them, differing only in the addresses it was linked against.
Comparing instructions with relocated fields masked finds those twins;
pairing the masked fields of matched instructions then says which address in
one program is which in the other, so names and C carry over.

Fields masked: `jal`/`j` targets outside the function, `lui` + `%lo` pairs and
`$gp` offsets whose address falls inside the program. Branches and jumps
within the function stay as they are. Constants (an address outside the
program, such as a hardware register) are compared exactly.

Tiers, best first:
  strict  identical masked words. The same C with the same flags matches.
  gp      identical once the addressing mode is ignored too: one side reaches a
          global through `$gp`, the other through `lui`/`%lo`. Same C, a
          different -G.
  near    the closest source function by sequence similarity at or above
          --near (default 0.9) on the gp-tier tokens. Related, not the same.

Examples from Bellissima (programs main, dat00, dat01):

    tools/twins.py dat01                  # summary, source main
    tools/twins.py dat01 --list           # every target function and its twin
    tools/twins.py dat01 --runs           # runs of twins of converted C
    tools/twins.py dat01 --map            # source -> target address map
    tools/twins.py dat01 --write-names    # names and pins, symbol_addrs.dat01.txt
    tools/twins.py dat01 --transplant src/dat01/libgpu.c   # stubs -> source C
    tools/twins.py dat00 --source dat01   # any pair of programs

--transplant into a program with headers of its own (include/<program>/, as
Bellissima's dat00 and dat01 have): a prototype the new C needs and the
headers lack goes into functions.h at its address's place, a missing typedef
at the end of structs.h, a global into the C file when no other file of the
program uses it, else into the header of globals tools/decls.py picks (by its
prefix: docs/workflow.md, "Where a global is declared"), never a variables.h
that only includes the others; the file includes each header of globals
whose declarations it uses. Where functions.h already has a prototype for a
function being transplanted, the definition's own signature replaces it. For
each such prototype that now accepts other arguments, the uses in the
program's C files (file:line) are listed: those may need a cast. A target
without headers gets the declarations written into its C file.

Reads the extracted images (disc/<region>/) and the linked ELFs for function
boundaries, so run `make` first.
"""
import argparse
import collections
import difflib
import glob
import os
import re
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402
import decls  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CROSS = "mipsel-linux-gnu-"

P = project.load()
# load address, $gp, end of the program's address space (image + bss),
# symbol file, C sources (glob) of the program.
PROGRAMS = {p.name: (p.load, p.gp, p.end, p.symbols, p.source_glob)
            for p in P.programs.values()}

GP = 28
LOADS_STORES = set(range(0x20, 0x2F)) | {0x32, 0x3A}  # incl. lwc2/swc2
WRITES_RT = set(range(8, 16)) | set(range(0x20, 0x27))
BEGIN = "// --- twins.py: begin (generated; edit above or below) ---"
END = "// --- twins.py: end ---"


def sext16(x):
    return x - 0x10000 if x & 0x8000 else x


class Program:
    def __init__(self, name, region):
        self.name = name
        self.load, self.gp, self.end, self.symfile, self.srcglob = PROGRAMS[name]
        path = os.path.join(REPO, "disc", region, f"{name}.text")
        if not os.path.exists(path):
            sys.exit(f"no extracted image {os.path.relpath(path, REPO)}; run make setup")
        self.image = open(path, "rb").read()
        elf = os.path.join(REPO, "build", region, f"{name}.elf")
        if not os.path.exists(elf):
            sys.exit(f"no linked ELF {os.path.relpath(elf, REPO)}; run make first")
        self.funcs = self._functions(elf)          # addr -> (size, name)
        self.names = self._names(region)           # addr -> (name, type)
        self.c_defs = self._c_definitions()        # name -> source file

    def _functions(self, elf):
        r = subprocess.run([CROSS + "readelf", "-sW", elf],
                           capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(r.stderr)
        out = {}
        for line in r.stdout.splitlines():
            c = line.split()
            if len(c) < 8 or c[3] != "FUNC" or c[7].endswith(".NON_MATCHING"):
                continue
            addr, size = int(c[1], 16), int(c[2], 0)
            if size < 4 or not (self.load <= addr < self.load + len(self.image)):
                continue
            if addr not in out or out[addr][0] < size:
                out[addr] = (size, c[7])
        return out

    def _names(self, region):
        out = {}
        path = os.path.join(REPO, "config", region, self.symfile)
        if os.path.exists(path):
            for m in re.finditer(r"^(\w+)\s*=\s*(0x[0-9A-Fa-f]+);(?:\s*//\s*(.*))?$",
                                 open(path).read(), re.M):
                t = re.search(r"type:(\w+)", m.group(3) or "")
                out[int(m.group(2), 16)] = (m.group(1), t.group(1) if t else None)
        return out

    def _c_definitions(self):
        out = {}
        for path in sorted(glob.glob(os.path.join(REPO, self.srcglob))):
            text = open(path).read()
            stubs = set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', text))
            for name in re.findall(r"^[A-Za-z_][\w \*]*?\b(\w+)\s*\([^;{]*\)\s*" + OLD_STYLE + r"\{",
                                   text, re.M):
                if name not in stubs:
                    out[name] = os.path.relpath(path, REPO)
        return out

    def inside(self, addr):
        return self.load <= addr < self.end

    def words(self, addr, size):
        off = addr - self.load
        return list(struct.unpack_from(f"<{size // 4}I", self.image, off))

    def address_of(self, name):
        """The address a symbol name stands for: its own, for a `func_`/`D_`
        name, else the symbol file's."""
        m = ADDR_NAME.fullmatch(name)
        if m:
            return int(m.group(2), 16)
        for a, v in self.names.items():
            if v[0] == name:
                return a
        return None

    def name_of(self, addr):
        if addr in self.funcs:
            return self.funcs[addr][1]
        if addr in self.names:
            return self.names[addr][0]
        return None


def analyse(prog, start, size):
    """Masked words, gp-tier tokens, and per-token relocated addresses.

    Returns (strict, loose, loose_relocs, strict_relocs): strict is one masked
    word per instruction; loose drops address `lui`s and the base register.
    Each reloc list holds, per token, a (kind, address) or None.
    """
    w = prog.words(start, size)
    n = len(w)
    end = start + size
    hi = {}                  # reg -> (lui index, value) while it holds a %hi
    addr_of = [None] * n     # resolved address of a consumer
    kind_of = [None] * n
    lui_used = set()
    for i, x in enumerate(w):
        op, rs, rt = x >> 26, (x >> 21) & 31, (x >> 16) & 31
        imm = x & 0xFFFF
        dest = None
        if op == 0:
            funct, rd = x & 0x3F, (x >> 11) & 31
            if funct == 0x21 and (rs in hi or rt in hi) and not (rs in hi and rt in hi):
                # addu of an index onto a %hi keeps it a %hi.
                hi[rd] = hi[rs] if rs in hi else hi[rt]
                continue
            if funct not in (0x08, 0x18, 0x19, 0x1A, 0x1B, 0x11, 0x13, 0x0C, 0x0D):
                dest = rd
        elif op == 0x0F:     # lui
            hi[rt] = (i, imm << 16)
            continue
        elif op == 3:        # jal
            dest = 31
        if op in LOADS_STORES or op == 9:
            base = None
            if rs == GP:
                base = prog.gp
                k = "gp"
            elif rs in hi:
                base = hi[rs][1]
                k = "lo"
            if base is not None:
                a = (base + sext16(imm)) & 0xFFFFFFFF
                if prog.inside(a):
                    addr_of[i], kind_of[i] = a, k
                    if k == "lo":
                        lui_used.add(hi[rs][0])
        if op in WRITES_RT:
            dest = rt
        if op == 0x12 and rs in (0, 2):   # mfc2/cfc2
            dest = rt
        if dest is not None:
            hi.pop(dest, None)
    # A %hi is masked when a use of it resolved to an address in the program.
    strict, srel, loose, lrel = [], [], [], []
    for i, x in enumerate(w):
        op, rs, rt = x >> 26, (x >> 21) & 31, (x >> 16) & 31
        if op in (2, 3):
            target = ((start + 4 * i) & 0xF0000000) | ((x & 0x3FFFFFF) << 2)
            if start <= target < end:
                strict.append((op << 26) | (target - start))
                srel.append(None)
                loose.append(("j", op))
                lrel.append(None)
            else:
                strict.append(x & 0xFC000000)
                srel.append(("func", target))
                loose.append(("call", op))
                lrel.append(("func", target))
            continue
        if op == 0x0F and i in lui_used:
            strict.append(x & 0xFFFF0000)
            srel.append(None)
            continue                       # dropped from the loose tokens
        if addr_of[i] is not None:
            strict.append(x & 0xFFFF0000)
            srel.append((kind_of[i], addr_of[i]))
            loose.append(("la", rt) if op == 9 else ("mem", op, rt))
            lrel.append((kind_of[i], addr_of[i]))
            continue
        strict.append(x)
        srel.append(None)
        if op in (1, 4, 5, 6, 7, 0x14, 0x15, 0x16, 0x17):
            loose.append(("b", x & 0xFFFF0000))
        else:
            loose.append(x)
        lrel.append(None)
    return tuple(strict), tuple(loose), lrel, srel


class Index:
    def __init__(self, prog):
        self.prog = prog
        self.fn = {}
        self.by_strict = collections.defaultdict(list)
        self.by_loose = collections.defaultdict(list)
        for addr, (size, name) in sorted(prog.funcs.items()):
            s, l, lrel, srel = analyse(prog, addr, size)
            self.fn[addr] = (size, name, s, l, lrel, srel)
            self.by_strict[s].append(addr)
            self.by_loose[l].append(addr)


def pick(cands, prev_pair, src):
    """Among equal candidates prefer the one that continues the previous pair:
    the libraries were linked in the same order in every program."""
    if len(cands) == 1:
        return cands[0], False
    if prev_pair:
        ps, pt = prev_pair
        want = ps + src.fn[ps][0]
        if want in cands:
            return want, False
    return cands[0], True


def match(src, tgt, near):
    rows = []
    prev = None
    for addr in sorted(tgt.fn):
        size, name, s, l, lrel, srel = tgt.fn[addr]
        tier, other, ratio, ambiguous = None, None, 0.0, False
        if s in src.by_strict:
            other, ambiguous = pick(src.by_strict[s], prev, src)
            tier, ratio = "strict", 1.0
        elif l in src.by_loose:
            other, ambiguous = pick(src.by_loose[l], prev, src)
            tier, ratio = "gp", 1.0
        elif near < 1.0 and len(l) >= 4:
            best = (0.0, None)
            for sa, (ss, _, _, sl, _, _) in src.fn.items():
                if not (0.7 * len(l) <= len(sl) <= 1.3 * len(l)):
                    continue
                sm = difflib.SequenceMatcher(None, sl, l, autojunk=False)
                if sm.real_quick_ratio() < near or sm.quick_ratio() < near:
                    continue
                r = sm.ratio()
                if r > best[0]:
                    best = (r, sa)
            if best[0] >= near:
                tier, other, ratio = "near", best[1], best[0]
        contig = bool(prev and other == prev[0] + src.fn[prev[0]][0])
        rows.append((addr, size, name, tier, other, ratio, ambiguous, contig))
        prev = (other, addr) if tier in ("strict", "gp") and not ambiguous else None
    return rows


def address_map(src, tgt, rows):
    """source address -> Counter of target addresses, from matched pairs."""
    votes = collections.defaultdict(collections.Counter)
    for addr, size, name, tier, other, ratio, amb, contig in rows:
        if tier is None or amb:
            continue
        # A twin that continues a run of twins is the one to name, where a
        # function occurs twice.
        votes[other][addr] += 2 if contig else 1
        ts, tl, tlrel, tsrel = tgt.fn[addr][2:]
        ss, sl, slrel, ssrel = src.fn[other][2:]
        if tier == "strict":
            pairs = zip(ssrel, tsrel)
        elif tier == "gp":
            pairs = zip(slrel, tlrel)
        else:
            sm = difflib.SequenceMatcher(None, sl, tl, autojunk=False)
            pairs = [(slrel[b.a + k], tlrel[b.b + k])
                     for b in sm.get_matching_blocks() for k in range(b.size)]
        for a, b in pairs:
            if a and b and a[0] == "func" and b[0] == "func":
                votes[a[1]][b[1]] += 1
            elif a and b:
                votes[a[1]][b[1]] += 1
    return votes


def resolve(votes):
    """Majority target per source address; and the ones that disagree."""
    best, conflicts = {}, {}
    for a, c in votes.items():
        (b, n), *rest = c.most_common()
        if rest:
            conflicts[a] = c
            if rest[0][1] == n:
                continue        # a tie says nothing
        best[a] = b
    # Two source addresses claiming one target: keep the better-supported.
    claim = {}
    for a, b in best.items():
        if b not in claim or votes[a][b] > votes[claim[b]][b]:
            claim[b] = a
    return {a: b for a, b in best.items() if claim[b] == a}, conflicts


def fmt_name(prog, addr):
    n = prog.name_of(addr)
    return n if n else f"0x{addr:08X}"


def write_names(src, tgt, amap, rows, region):
    """Carry the source's real names (not address names) over to the target,
    and pin every strict twin of a source function in C, since that is what
    can be transplanted and a converted function must be pinned. Written
    between markers in the target's symbol file, so it can be re-run."""
    path = os.path.join(REPO, "config", region, tgt.prog.symfile)
    text = open(path).read() if os.path.exists(path) else ""
    if BEGIN in text:
        head, rest = text.split(BEGIN, 1)
        tail = rest.split(END, 1)[1] if END in rest else ""
    else:
        head, tail = text.rstrip("\n") + "\n\n", "\n"
    # Names already set by hand outside the block win.
    manual = {int(m.group(2), 16) for m in re.finditer(
        r"^(\w+)\s*=\s*(0x[0-9A-Fa-f]+);", head + tail, re.M)}
    entries = {}
    for a, b in amap.items():
        if a not in src.prog.names:
            continue
        name, typ = src.prog.names[a]
        if re.fullmatch(r"(func|D|jtbl)_[0-9A-Fa-f]{8}", name) or name == "_start":
            continue
        entries[b] = (name, typ, a)
    named = len(entries)
    for addr, size, name, tier, other, ratio, amb, contig in rows:
        if tier != "strict" or addr in entries:
            continue
        cands = [a for a in src.by_strict[tgt.fn[addr][2]]
                 if src.fn[a][1] in src.prog.c_defs]
        if cands:
            entries[addr] = (f"func_{addr:08X}", "func",
                             other if other in cands else cands[0])
    lines = []
    for b in sorted(entries):
        if b in manual:
            continue
        name, typ, a = entries[b]
        t = f" // type:{typ}" if typ else " //"
        lines.append(f"{name} = 0x{b:08X};{t} {src.prog.name} 0x{a:08X}")
    block = (f"{BEGIN}\n// Twins in {src.prog.name}: its names, and a pin for each "
             f"twin of a function it has\n// in C "
             f"(tools/twins.py {tgt.prog.name} --write-names).\n"
             + "".join(l + "\n" for l in lines) + END)
    open(path, "w").write(head + block + tail)
    return named, len(lines) - named


def runs(src, tgt, rows):
    """Contiguous runs of target functions whose strict twin is C in the source."""
    out, cur = [], []
    for row in rows:
        addr, size, name, tier, other, ratio, amb, contig = row
        unit = src.prog.c_defs.get(src.fn[other][1]) if tier == "strict" else None
        if unit and cur and cur[-1][1] == unit:
            cur.append((row, unit))
            continue
        if cur:
            out.append(cur)
        cur = [(row, unit)] if unit else []
    if cur:
        out.append(cur)
    return [[r for r, _ in run] for run in out], [run[0][1] for run in out]


ADDR_NAME = re.compile(r"\b(func|D|jtbl)_([0-9A-Fa-f]{8})\b")


def small_data(path):
    """The -G a C file is built with, from the Makefile's per-file overrides."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import batch
    rel = os.path.relpath(path, REPO)
    unit = os.path.splitext(os.path.basename(rel))[0]
    return batch.gp_units().get(f"{P.program_of_path(rel)}/{unit}", 0)


# The parameter declarations of an old-style (K&R) definition, between its
# `)` and its `{`: `char *fmt; int a1, a2, a3;`.
OLD_STYLE = r"(?:[A-Za-z_][\w \*,]*;\s*)*"


def top_level(text):
    """Split C source into top-level items: ('def', name, start, end) for a
    function definition (start at its signature), ('decl', text) for a
    declaration statement."""
    items, i, n, last = [], 0, len(text), 0
    depth = 0
    while i < n:
        c = text[i]
        if text.startswith("/*", i):
            j = text.index("*/", i) + 2
            if depth == 0 and text[last:i].strip() == "":
                last = j
            i = j
            continue
        if text.startswith("//", i):
            # A line comment: skipped like a block comment, so an apostrophe in
            # it is not taken for a character literal.
            j = text.find("\n", i)
            j = len(text) if j < 0 else j
            if depth == 0 and text[last:i].strip() == "":
                last = j
            i = j
            continue
        if c in "\"'":
            j = i + 1
            while text[j] != c:
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if depth == 0 and c == "#" and text[last:i].strip() == "":
            i = text.index("\n", i)
            while text[i - 1] == "\\":       # a directive continued over lines
                i = text.index("\n", i + 1)
            last = i
            continue
        if c == "{":
            if depth == 0:
                head = text[last:i]
                if not head.strip() and items and items[-1][0] == "decl":
                    # An old-style definition: its parameter declarations
                    # were taken for statements. Put its head together again.
                    k = len(items)
                    while k and items[k - 1][0] == "decl" and "(" not in items[k - 1][1]:
                        k -= 1
                    if k and items[k - 1][0] == "decl" and re.match(
                            r"[A-Za-z_][\w \*]*?\b\w+\s*\(\s*\w+(\s*,\s*\w+)*\s*\)\s*[A-Za-z_][\w \*,]*;$",
                            items[k - 1][1]):
                        last = text.rfind(items[k - 1][1], 0, i)
                        del items[k - 1:]
                        head = text[last:i]
                m = re.search(r"(\w+)\s*\([^;{]*\)\s*" + OLD_STYLE + "$", head)
                if m and "=" not in head:
                    start = last + len(head) - len(head.lstrip())
                    items.append(["def", m.group(1), start, None])
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0 and items and items[-1][0] == "def" and items[-1][3] is None:
                items[-1][3] = i + 1
                last = i + 1
        elif c == ";" and depth == 0:
            items.append(["decl", text[last:i + 1].strip()])
            last = i + 1
        i += 1
    return items


def comment_above(text, start):
    """The comment block directly above a definition, if any: a /* */ comment,
    or a run of whole-line // comments."""
    before = text[:start].rstrip(" \t")
    if before.endswith("\n") and re.search(r"^[ \t]*//", before[:-1].rsplit("\n", 1)[-1]):
        lines = before.split("\n")[:-1]
        k = len(lines)
        while k and lines[k - 1].lstrip().startswith("//"):
            k -= 1
        return "\n".join(lines[k:]) + "\n"
    if not before.endswith("*/\n") and not before.endswith("*/"):
        return ""
    j = before.rindex("/*")
    if before[:j].strip() and not before[:j].endswith("\n"):
        return ""
    return before[j:]


class CSource:
    def __init__(self, path):
        self.path = path
        self.text = open(path).read()
        self.items = top_level(self.text)
        self.defs = {it[1]: it for it in self.items if it[0] == "def"}
        self.stubs = set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', self.text))
        self.includes = re.findall(r'^#include "([^"]+)"', self.text, re.M)
        # File-scope typedefs, name -> (order, text).
        self.typedefs = {}
        for k, it in enumerate(self.items):
            if it[0] == "decl" and it[1].lstrip().startswith("typedef"):
                m = re.search(r"(\w+)\s*;$", it[1])
                if m:
                    self.typedefs[m.group(1)] = (k, it[1].strip())

    def declaration(self, name):
        for it in self.items:
            if it[0] != "decl":
                continue
            s = re.sub(r"/\*.*?\*/", "", it[1], flags=re.S).strip()
            if s.startswith(("typedef", "INCLUDE_")) or not re.search(rf"\b{name}\b", s):
                continue
            return s
        return None

    def defined_data(self):
        """Names defined (not just declared) at file scope: with an initialiser
        or static. A bare `int x;` is a common, which the link resolves to the
        variable's one definition, so it does not count."""
        out = set()
        for it in self.items:
            if it[0] == "decl":
                s = re.sub(r"/\*.*?\*/", "", it[1], flags=re.S).strip()
                if "=" not in s and not s.startswith("static"):
                    continue
                if not s.startswith(("extern", "typedef", "INCLUDE_")) and "(" not in s.split("=")[0]:
                    m = re.search(r"(\w+)\s*(\[[^\]]*\])*\s*(=|;)", s)
                    if m:
                        out.add(m.group(1))
        return out


def rodata_owners(cpath, region):
    """Functions of a source C file whose compiled output has read-only data
    of its own (a jump table, a string, a constant), from the build's
    compiler output; None if it has not been built."""
    rel = os.path.relpath(cpath, REPO)
    s = os.path.join(REPO, "build", region, rel[:-2] + ".s")
    if not os.path.exists(s):
        return None
    out, chunk = set(), []
    for line in open(s):
        chunk.append(line)
        m = re.match(r"\s*\.end\s+(\w+)", line)
        if m:
            if any(re.match(r"\s*\.(rdata|rodata)\b", l) for l in chunk):
                out.add(m.group(1))
            chunk = []
    return out


def signature(decl):
    """A declaration with storage class and spacing taken out, for comparing."""
    s = re.sub(r"\bextern\s+", "", decl)
    return re.sub(r"\s+", " ", s).replace(" (", "(").replace("( ", "(").strip(" ;")


def defined_in(body, name):
    """The signature the C text gives a function, by definition or by
    declaration, as a declaration."""
    m = re.search(rf"^([A-Za-z_][\w \*]*?\b{name}\s*\([^;{{]*\))\s*(\{{|;)", body, re.M)
    if not m:
        # An old-style definition gives no prototype: `type name();`.
        m = re.search(rf"^([A-Za-z_][\w \*]*?\b{name})\s*\([^;{{]*\)\s*{OLD_STYLE}\{{", body, re.M)
        return m.group(1) + "();" if m else None
    return m.group(1) + ";"


C_WORDS = {"int", "char", "short", "long", "unsigned", "signed", "void", "float",
           "double", "const", "volatile", "struct", "union", "enum", "extern"}


def canon(decl):
    """A prototype with parameter names, spacing and `(void)` taken out: two
    prototypes with the same canon accept the same arguments."""
    s = signature(decl)
    m = re.match(r"^([^()]*)\((.*)\)([^()]*)$", s)
    toks = lambda t: " ".join(re.findall(r"\w+|\*|\.\.\.", t))
    if not m:
        return toks(s)
    params = []
    depth, cur = 0, ""
    for c in m.group(2) + ",":
        if c == "," and depth == 0:
            params.append(cur)
            cur = ""
            continue
        depth += c == "("
        depth -= c == ")"
        cur += c
    out = []
    for p in params:
        if "(" in p:
            out.append(toks(p))
            continue
        t = re.findall(r"\w+|\*|\.\.\.", p)
        if len(t) >= 2 and re.fullmatch(r"\w+", t[-1]) and t[-1] not in C_WORDS:
            t = t[:-1]
        out.append(" ".join(t))
    if out == ["void"] or out == [""]:
        out = []
    return toks(m.group(1)) + "(" + ", ".join(out) + ")" + toks(m.group(3))


QUALIFIERS = r"\b(volatile|const)\b"


def unqualified(decl):
    """canon() with volatile and const taken out."""
    return canon(re.sub(QUALIFIERS, " ", decl))


def plain_proto(decl):
    return re.sub(r"\s*__attribute__\s*\(\(.*?\)\)", "", decl)


def arity(decl, name):
    """Parameters a prototype takes; None for an unprototyped `()` and for a
    variadic one, which any number of arguments suits."""
    m = re.search(rf"\b{name}\s*\((.*)\)", signature(plain_proto(decl)))
    if not m:
        return None
    inner = m.group(1).strip()
    if inner == "" or inner.endswith("..."):
        return None
    if inner == "void":
        return 0
    return split_args(inner)


def split_args(inner):
    """Top-level comma-separated items in an argument or parameter list."""
    depth, n = 0, 1
    for c in inner:
        depth += c in "(["
        depth -= c in ")]"
        n += c == "," and depth == 0
    return n if inner.strip() else 0


def return_type(decl, name):
    s = signature(plain_proto(decl))
    i = re.search(rf"\b{name}\s*\(", s)
    return " ".join(re.findall(r"\w+|\*", s[:i.start()])) if i else None


def blank_noncode(text):
    """The text with comments (/* */ and //) and string and character
    literals overwritten by spaces, newlines kept, so offsets and lines stay
    those of the original."""
    out = list(text)
    for m in re.finditer(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'',
                         text, re.S):
        for i in range(m.start(), m.end()):
            if out[i] != "\n":
                out[i] = " "
    return "".join(out)


def call_arities(prog, name, texts=None):
    """(file:line, arguments passed) for each call of `name` in the program's
    C files; `texts` gives the text of a file not yet written. A name inside a
    comment or a string is not a call."""
    out = []
    for path in sorted(glob.glob(os.path.join(REPO, prog.srcglob))):
        orig = (texts or {}).get(path) or open(path).read()
        text = blank_noncode(orig)
        for m in re.finditer(rf"\b{name}\s*\(", text):
            ls = text.rfind("\n", 0, m.start()) + 1
            line = orig[ls:orig.find("\n", m.start())]
            if line.startswith(("INCLUDE_", "/*", " *", "extern")) or \
                    re.match(rf"^[A-Za-z_][\w \*]*\b{name}\s*\(", line):
                continue
            i, depth = m.end(), 1
            while depth and i < len(text):
                depth += text[i] == "("
                depth -= text[i] == ")"
                i += 1
            n = text.count("\n", 0, m.start()) + 1
            out.append((f"{os.path.relpath(path, REPO)}:{n}", split_args(text[m.end():i - 1])))
    return out


def decl_name(text):
    """The name a declaration declares (the first one, for several)."""
    s = re.sub(r"__attribute__\s*\(\(.*?\)\)", "", text)
    s = re.sub(r"__asm__\s*\(\s*\"[^\"]*\"\s*\)", "", s)     # a symbol alias is not a call
    m = re.match(r"[^(]*\(\s*\*+\s*(\w+)\s*\)", s)     # `void (*fn)(int)`: the name is in the
    if m:                                                    # first parentheses, not in a parameter's
        return m.group(1)
    m = re.search(r"\b(\w+)\s*(?:\(|\[|;|,|=)", s)
    return m.group(1) if m else None


def is_function(decl, name):
    """Whether decl declares `name` as a function: `name(` is there and it is
    not the pointer `(*name)` of a function-pointer variable. A function-pointer
    parameter (`void f(void (*cb)(void))`) does not make the declaration a
    pointer."""
    return bool(re.search(rf"\b{name}\s*\(", decl)
                and not re.match(rf"[^(]*\(\s*\*+\s*{name}\s*\)", decl))


class Header:
    """One of a program's shared headers (include/<program>/*.h): entries are
    a declaration with the comment above it, one after another."""

    def __init__(self, path, prog):
        self.path, self.prog = path, prog
        self.lines = open(path).read().split("\n")
        self.changed = False

    def _addr(self, name, text):
        if not name:
            return None
        a = self.prog.address_of(name)
        if a is None:
            m = re.search(r'__asm__\s*\(\s*"(?:D|func)_([0-9A-Fa-f]{8})"\s*\)', text)
            a = int(m.group(1), 16) if m else None
        return a

    def entries(self):
        L, out, i = self.lines, [], 0
        while i < len(L):
            if not L[i].strip() or L[i].startswith("#"):
                i += 1
                continue
            start = i
            if L[i].lstrip().startswith("/*"):
                while "*/" not in L[i]:
                    i += 1
                i += 1
                if i >= len(L) or not L[i].strip() or L[i].startswith("#"):
                    continue
            dstart, depth = i, 0
            while i < len(L):
                depth += L[i].count("{") - L[i].count("}")
                if depth == 0 and L[i].rstrip().endswith(";"):
                    break
                i += 1
            text = "\n".join(L[dstart:i + 1])
            if text.lstrip().startswith("typedef"):
                m = re.search(r"(\w+)\s*;\s*$", text)
                name = m.group(1) if m else None
            else:
                name = decl_name(text)
            out.append(dict(start=start, dstart=dstart, end=i, text=text, name=name,
                            addr=self._addr(name, text)))
            i += 1
        return out

    def find(self, name):
        for e in self.entries():
            if e["name"] == name:
                return e
        return None

    def insert(self, text, name):
        """Add a declaration at its address's place among the entries."""
        es = self.entries()
        addr = self.prog.address_of(name)
        new = text.split("\n")
        after = [e for e in es if addr is not None and e["addr"] is not None
                 and e["addr"] > addr]
        if after:
            at = after[0]["start"]
        elif es:
            at = es[-1]["end"] + 1
        else:
            # The first entry: above the closing #endif, keeping the blank
            # line before it.
            at = self._endif()
            if at and not self.lines[at - 1].strip():
                new = new + [""]
        self.lines[at:at] = new
        self.changed = True

    def append_type(self, text):
        es = self.entries()
        if es:
            at = es[-1]["end"] + 1
        else:
            at = self._endif()
            if at and not self.lines[at - 1].strip():
                at -= 1
        self.lines[at:at] = [""] + text.split("\n")
        self.changed = True

    def _endif(self):
        """Index of the header's closing #endif (its include guard's), or of
        its end when it has none."""
        ends = [i for i, l in enumerate(self.lines) if l.startswith("#endif")]
        if ends:
            return ends[-1]
        n = len(self.lines)
        return n - 1 if n and not self.lines[-1] else n

    def replace(self, name, text):
        e = self.find(name)
        self.lines[e["dstart"]:e["end"] + 1] = text.split("\n")
        self.changed = True

    def save(self):
        if self.changed:
            open(self.path, "w").write("\n".join(self.lines))


def program_headers(prog):
    """include/<program>/structs.h and functions.h as Headers (keys
    "structs" and "functions"), and each header of its globals
    (project.variable_headers: variables.h and, where the declarations are
    split by subsystem, a header per subsystem), keyed by its path from the
    root; None for a program that keeps its declarations in its C files."""
    d = P.own_include(prog.name)
    if d is None:
        return None
    paths = {k: os.path.join(REPO, d, k + ".h") for k in ("structs", "functions")}
    if not all(os.path.exists(p) for p in paths.values()):
        return None
    hs = decls.HEADERS[prog.name][0]
    if not hs:
        return None
    out = {k: Header(p, prog) for k, p in paths.items()}
    for h in hs:
        out[h] = Header(os.path.join(REPO, h), prog)
    return out


def global_headers(hdrs):
    """The headers of globals among program_headers(): {path from the root: Header}."""
    return {k: h for k, h in (hdrs or {}).items() if k not in ("structs", "functions")}


def find_global(hdrs, name):
    """The header of globals that declares `name`, or None."""
    return next((h for h in global_headers(hdrs).values() if h.find(name)), None)


def place_global(hdrs, prog, name, decl, unit, read, write, comment=None, sort_name=None,
                 share=True):
    """Where a new declaration `decl` of global `name`, which C file `unit`
    (an absolute path) now uses, goes: (None, decl, notes) when no other C
    file of the program uses it (the caller declares it in the unit), or when
    share is false (the caller declares it in the unit and no other file is
    read or written; the notes name the files that use it and how they
    declare it), else
    (Header, the declaration put there, notes) for the header decls.home()
    picks. Where another user declares the name itself, the first one's line
    (and the comment directly above it) is what the header gets, noted when
    it differs from `decl`; each user that declares it that same way
    (`extern` or common alike) gives up its line and includes the header,
    read and written through `read` and `write`, and one that declares it
    otherwise keeps its line, noted. The header takes it at the address of `sort_name` (default `name`; an
    alias's label). Raises ValueError when no header fits."""
    rel = os.path.relpath(unit, REPO)
    others = [u for u in decls.users(prog, name) if u != rel]
    if not others:
        return None, decl, []
    if not share:
        return None, decl, others_note(name, decl, others, read)
    where = decls.home(prog, name, [rel] + others)
    if where is None:
        raise ValueError(
            f"{name} is used by {', '.join([os.path.basename(rel)] + [os.path.basename(u) for u in others])} "
            f"and no header of globals is named for it: give its prefix (or the name) a "
            f"header in [programs.{prog}.decl_headers] of the project file")
    notes, theirs = [], []
    for u in others:
        text, lines = decls.drop_unit_decl(read(os.path.join(REPO, u)), name)
        if lines:
            theirs.append((u, text, lines))
    def form(d):
        # an extern and a common are different declarations to a -G8 unit
        d = re.sub(r"\s*/\*.*?\*/\s*$", "", d.strip())
        return d.startswith("extern"), canon(d)

    use = decl
    if theirs:
        use = theirs[0][2][-1].strip()
        if form(use) != form(decl):
            notes.append(f"kept {theirs[0][0]}'s `{signature(re.sub(r'/[*].*', '', use))}` "
                         f"(candidate: `{signature(decl)}`)")
        comment = "\n".join(theirs[0][2][:-1]) or comment
    for u, text, lines in theirs:
        if form(lines[-1]) == form(use):
            write(os.path.join(REPO, u), decls.add_include(text, where))
        else:
            notes.append(f"{u} keeps its own `{signature(re.sub(r'/[*].*', '', lines[-1]))}`")
    h = hdrs[where]
    h.insert((comment + "\n" if comment else "") + use, sort_name or name)
    return h, use, notes


def others_note(name, decl, others, read):
    """The notes for a global declared in the one unit that integrates it
    while other files of the program use it: who they are, and each one's own
    declaration where it is not the candidate's."""
    def form(d):
        d = re.sub(r"\s*/\*.*?\*/\s*$", "", d.strip())
        return d.startswith("extern"), canon(d)

    notes = [f"{name} is used by {', '.join(os.path.basename(u) for u in others)} too: declared "
             "in this unit only, theirs left as they are (--share-globals moves it to a header)"]
    for u in others:
        _, lines = decls.drop_unit_decl(read(os.path.join(REPO, u)), name)
        if lines and form(lines[-1]) != form(decl):
            notes.append(f"{u} declares it `{signature(re.sub(r'/[*].*', '', lines[-1]))}` "
                         f"(candidate: `{signature(decl)}`)")
    return notes


def unit_includes(hdrs, text):
    """The headers of globals (from the root) that declare a name the C text
    uses outside comments and literals, and are not umbrellas."""
    code = set(re.findall(r"\b[A-Za-z_]\w*\b", blank_noncode(text)))
    out = []
    for k, h in global_headers(hdrs).items():
        if any(e["name"] in code for e in h.entries() if e["name"]):
            out.append(k)
    return out


def callers(prog, name):
    """file:line of every call of `name` in the program's C files, and of
    any other use that is not a definition or prototype."""
    out = []
    for path in sorted(glob.glob(os.path.join(REPO, prog.srcglob))):
        for n, line in enumerate(open(path).read().split("\n"), 1):
            if re.search(rf"\b{name}\b", line) and not line.startswith(("INCLUDE_", "/*", " *")) \
                    and not re.match(rf"^[A-Za-z_][\w \*]*\b{name}\s*\(", line):
                out.append(f"{os.path.relpath(path, REPO)}:{n}")
    return out


_SYNTAX = {}


def syntax_check(region=None):
    """The Makefile's SYNTAX_CHECK command as a list, with its make variables
    expanded for the release (`make REGION=<region>` is asked for them: a
    `$(info)` in a makefile read after the game's own), else the text
    split at spaces; [] where the Makefile has none or it is empty. The
    command is the host compiler's syntax and type check the build runs on
    every C file before cc1: add the file to check."""
    region = region or P.reference
    if region in _SYNTAX:
        return list(_SYNTAX[region])
    path = os.path.join(REPO, "Makefile")
    cmd = []
    if os.path.exists(path):
        import shlex
        import tempfile
        with open(path) as f:
            text = f.read()
        m = re.search(r"^SYNTAX_CHECK\s*[:?]?=\s*((?:.*\\\n)*.*)$", text, re.M)
        raw = m.group(1).replace("\\\n", " ").split() if m else []
        cmd = raw
        if raw:
            with tempfile.NamedTemporaryFile("w", suffix=".mk") as f:
                f.write("$(info $(SYNTAX_CHECK))\n_syntax_check_vars:\n\t@:\n")
                f.flush()
                r = subprocess.run(["make", "-s", "--no-print-directory", "-f", path, "-f", f.name,
                                    "_syntax_check_vars", f"REGION={region}"],
                                   cwd=REPO, capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                try:
                    cmd = shlex.split(r.stdout.strip().splitlines()[-1])
                except ValueError:
                    pass
    _SYNTAX[region] = cmd
    return list(cmd)


CAST_ERR = re.compile(r"^(.+?):(\d+):\d+:((?:\{\d+:\d+-\d+:\d+\})+).*error: incompatible "
                      r"(?:pointer types|integer to pointer conversion|pointer to integer "
                      r"conversion) (passing|assigning to|initializing) '([^']+)'"
                      r"(?: to parameter of type '([^']+)')?")


def fix_casts(paths):
    """Cast what clang finds of another pointer (or integer) type than the
    place it goes: an argument to its parameter's type, the value assigned or
    initialised to the variable's. Such a cast changes no code. Returns
    (file:line, cast) for each."""
    done = []
    for path in paths:
        for _ in range(4):
            r = subprocess.run(syntax_check() + ["-fdiagnostics-print-source-range-info",
                                                 "-fno-color-diagnostics", path],
                               cwd=REPO, capture_output=True, text=True)
            fixes = []
            for m in map(CAST_ERR.match, r.stderr.splitlines()):
                if not m or not os.path.samefile(os.path.join(REPO, m.group(1)), path):
                    continue
                ranges = [tuple(map(int, x)) for x in
                          re.findall(r"\{(\d+):(\d+)-(\d+):(\d+)\}", m.group(3))]
                # The argument is the one range of a `passing`; the value is the
                # last range of an assignment or initialisation.
                rng = ranges[0] if m.group(4) == "passing" else ranges[-1]
                ty = m.group(6) if m.group(4) == "passing" else m.group(5)
                fixes.append((rng, ty))
            if not fixes:
                break
            lines = open(path).read().split("\n")
            seen = set()
            # Last first, so earlier columns on a line stay put.
            for (l1, c1, l2, c2), ty in sorted(fixes, reverse=True):
                if l1 != l2 or (l1, c1) in seen:
                    continue
                seen.add((l1, c1))
                line = lines[l1 - 1]
                expr = line[c1 - 1:c2 - 1]   # clang's end column is one past
                wrapped = f"({ty}){expr}" if re.fullmatch(r"\w+", expr) else f"({ty})({expr})"
                lines[l1 - 1] = line[:c1 - 1] + wrapped + line[c2 - 1:]
                done.append((f"{os.path.relpath(path, REPO)}:{l1}", ty))
            open(path, "w").write("\n".join(lines))
    return done


def transplant(src, tgt, rows, amap, path, region):
    """Replace the stubs in a target C file whose function has a strict twin
    in C in the source with that C, renamed through the address map."""
    target = CSource(path)
    tgt_g = small_data(path)
    unit = os.path.splitext(os.path.basename(path))[0]
    yaml = open(os.path.join(REPO, "config", region, f"{tgt.prog.name}.yaml")).read()
    owns_rodata = re.search(rf"\[\s*0x[0-9A-Fa-f]+\s*,\s*\.rodata\s*,\s*{unit}\s*\]", yaml)
    by_name = {r[2]: r for r in rows}
    variables = CSource(os.path.join(REPO, P.boot.variables))
    # A program with include/<program>/ headers keeps its declarations there:
    # transplant adds to them instead of to the C file.
    hdrs = program_headers(tgt.prog)
    src_hdrs = program_headers(src.prog)
    src_decls = [CSource(h.path) for h in (src_hdrs or {}).values()]
    sources = {}
    done, skipped, notes = [], [], []
    changed = {}        # function -> (old prototype, new one) in the header
    qualified = {}      # global -> (header's declaration, source's) where a qualifier was taken
    arities = {}        # function -> (parameters, [(call, arguments)]) where they disagree
    returns = {}        # function -> (old return type, new one, [uses])
    macros = {}         # macro -> (source file, #define line)
    owns = {}           # target function transplanted -> its definition's prototype
    reconcile_later = set()   # callees whose arity disagrees with their definition
    added = collections.defaultdict(list)   # file (from the root) -> names added to it
    unit_decls = {}     # global -> declaration this file gets (no other file uses it)
    known, includes, types = {}, [], {}
    body = target.text

    def target_name(b, kind):
        # The symbol file first: --write-names may have named it since the
        # last split, and the next split will use that name.
        n = tgt.prog.names[b][0] if b in tgt.prog.names else tgt.prog.name_of(b)
        if n and not n.endswith(".NON_MATCHING"):
            return n
        return f"{kind}_{b:08X}"

    pending = sorted(target.stubs, key=lambda n: by_name[n][0] if n in by_name else 0)
    progress = True
    # A function can wait on another's prototype, which transplanting that
    # one replaces; go round again while something changes.
    while progress:
        progress = False
        skipped = []
        for name in list(pending):
            row = by_name.get(name)
            if not row or row[3] != "strict":
                continue
            if row[6]:
                # Several identical source functions: any one in C serves, since
                # names are renamed through this pair's own instructions.
                cands = [a for a in src.by_strict[tgt.fn[row[0]][2]]
                         if src.fn[a][1] in src.prog.c_defs]
                if not cands:
                    continue
                row = row[:4] + (cands[0],) + row[5:]
            sname = src.fn[row[4]][1]
            cfile = src.prog.c_defs.get(sname)
            if not cfile:
                continue
            cpath = os.path.join(REPO, cfile)
            if cpath not in sources:
                sources[cpath] = CSource(cpath)
            cs = sources[cpath]
            # The threshold only decides how data is reached, so a function that
            # reaches none (calls and arithmetic only) compiles the same either way.
            touches_data = any(r and r[0] in ("gp", "lo") for r in tgt.fn[row[0]][5])
            if small_data(cpath) != tgt_g and touches_data:
                skipped.append((name, f"{cfile} is -G{small_data(cpath)}, this file -G{tgt_g}"))
                continue
            it = cs.defs[sname]
            code = cs.text[it[2]:it[3]]
            owners = rodata_owners(cpath, region)
            # A literal used by several functions is emitted with the first only,
            # so the compiled source does not show it for the others.
            has_rodata = ('"' in code or (sname in owners if owners is not None
                                           else "switch" in code))
            if has_rodata and not owns_rodata:
                skipped.append((name, "has read-only data of its own (jump table or "
                                      "string); give the file its slice first"))
                continue
            local_data = cs.defined_data() & set(re.findall(r"\w+", code))
            if local_data:
                skipped.append((name, f"uses file-scope data {', '.join(sorted(local_data))}"))
                continue
            # This pair's own instruction-level map first, the global one after.
            local = {a[1]: b[1] for a, b in zip(src.fn[row[4]][5], tgt.fn[row[0]][5])
                     if a and b}
            local[row[4]] = row[0]
            src_named = {v[0]: k for k, v in src.prog.names.items()}

            def lookup(a):
                for m in (local, amap):
                    if a in m:
                        return m[a]
                # Reached only at an offset: take the offset of the mapped
                # addresses just above it, if they agree.
                for m in (local, amap):
                    deltas = {v - k for k, v in m.items() if a < k < a + 0x100}
                    if len(deltas) == 1:
                        return a + deltas.pop()
                    if deltas:
                        return None
                return None

            def address(ident):
                m = ADDR_NAME.fullmatch(ident)
                if m:
                    return int(m.group(2), 16), m.group(1)
                if ident in src_named:
                    return src_named[ident], "func"
                return None, None

            comment = comment_above(cs.text, it[2])
            idents = set(re.findall(r"\b[A-Za-z_]\w*\b", code))
            # Macros the source file defines for itself.
            my_macros = {m.group(1): m.group(0) for m in
                         re.finditer(r"^#define\s+(\w+)\b(?:[^\n]*\\\n)*[^\n]*$", cs.text, re.M)
                         if m.group(1) in idents}
            rename, missing = {}, []
            for ident in sorted(idents | set(re.findall(r"\b[A-Za-z_]\w*\b", comment))):
                a, kind = address(ident)
                if a is None:
                    continue
                b = lookup(a)
                if b is None:
                    if ident in idents:
                        missing.append(ident)
                    else:
                        notes.append((name, f"comment names {ident}, not mapped"))
                    continue
                rename[ident] = target_name(b, kind)
            if missing:
                skipped.append((name, f"no address in this program for {', '.join(missing)}"))
                continue

            def rn(s):
                return re.sub(r"\b[A-Za-z_]\w*\b",
                              lambda m: rename.get(m.group(0), m.group(0)), s)

            def rn_comment(s):
                def hexaddr(m):
                    a = int(m.group(1), 16)
                    if not src.prog.inside(a):
                        return m.group(0)
                    b = lookup(a)
                    if b is None:
                        notes.append((name, f"comment gives 0x{a:08X}, not mapped"))
                        return m.group(0)
                    return f"0x{b:08X}"
                return re.sub(r"\b0x([0-9A-Fa-f]{8})\b", hexaddr, rn(s))

            new = rn_comment(comment) + rn(code)
            mine = {}
            for ident in sorted(idents):
                if ident == sname or ident not in rename:
                    continue
                d = None
                if src_hdrs and ident in cs.defs:
                    # The definition, not a header's guess at it.
                    start = cs.defs[ident][2]
                    d = re.sub(r"\s+", " ", cs.text[start:cs.text.index("{", start)]).strip() + ";"
                d = (d or cs.declaration(ident)
                     or next((x for x in (h.declaration(ident) for h in src_decls) if x), None)
                     or variables.declaration(ident))
                if d is None and ident in cs.defs:
                    start = cs.defs[ident][2]
                    d = re.sub(r"\s+", " ", cs.text[start:cs.text.index("{", start)]).strip() + ";"
                if d is None:
                    continue
                d = rn(d)
                if not d.startswith("extern") and "(" in d:
                    d = "extern " + d
                mine[rename[ident]] = d
            # Two source functions can map to one target function, with different
            # prototypes: a call from a twin can land on a function that is a
            # twin of something else. Keep such a function as assembly.
            own = rn(re.sub(r"\s+", " ", code[:code.index("{")]).strip() + ";")
            own_name = rename.get(sname, name)
            if hdrs:
                # The header's prototype of a function being transplanted is
                # replaced, so only the callees and the file itself can clash.
                # A header left unprototyped on purpose (callers and definition
                # disagree on arity) accepts any call with the same return type.
                # So does one whose definition in this program takes another
                # number of arguments than the source's callers pass: the pass
                # after the loop leaves that one unprototyped.
                # In this file, only one defined after the caller: a definition's
                # prototype is in scope for the calls after it.
                here_rel = os.path.relpath(os.path.abspath(path), REPO)

                def arity_only(a, b, n):
                    if not (is_function(b, n) and return_type(a, n) == return_type(b, n)
                            and (arity(a, n) is None or arity(a, n) != arity(b, n))):
                        return False
                    if n in tgt.prog.c_defs and tgt.prog.c_defs[n] != here_rel:
                        return True
                    na = tgt.prog.address_of(n)
                    return na is not None and na > row[0] and (
                        defined_in(body, n) or n in target.stubs)

                def clashes(n, d):
                    h = hdrs["functions"].find(n)
                    if n != own_name and h is not None and arity_only(h["text"], d, n):
                        reconcile_later.add(n)
                        return False
                    here = defined_in(body, n)
                    if here and n != own_name and arity_only(here, d, n):
                        reconcile_later.add(n)
                        here = None
                    differs = (h is not None and canon(h["text"]) != canon(d)
                               and not (arity(h["text"], n) is None
                                        and return_type(h["text"], n) == return_type(d, n)))
                    return ((n in known and canon(known[n]) != canon(d))
                            or (n != own_name and is_function(d, n) and differs)
                            or canon(here or d) != canon(d))
            else:
                def clashes(n, d):
                    return ((n in known and signature(known[n]) != signature(d))
                            or (signature(defined_in(body, n) or d) != signature(d)))
            clash = [n for n, d in list(mine.items()) + [(own_name, own)] if clashes(n, d)]
            if clash:
                where = "the header" if hdrs else "this file"
                skipped.append((name, f"prototype of {', '.join(sorted(set(clash)))} "
                                      f"differs from the one in {where}"))
                continue
            body = re.sub(rf'INCLUDE_ASM\("[^"]+",\s*{name}\);', lambda m: new, body, count=1)
            progress = True
            pending.remove(name)
            for n, d in mine.items():
                known.setdefault(n, d)
                # A callee this program already defines: the post-pass gives
                # the header its definition's prototype.
                if hdrs and is_function(d, n) and n in tgt.prog.c_defs:
                    reconcile_later.add(n)
            if hdrs:
                for n, d in mine.items():
                    # A common stays a common ($gp in a -G8 unit); a prototype,
                    # an unsized array or an initialised variable becomes extern.
                    if not d.startswith("extern") and (
                            is_function(d, n) or re.search(r"\[\s*\]", d) or "=" in d):
                        d = "extern " + d
                    kind = "functions" if is_function(d, n) else "variables"
                    holder = hdrs["functions"] if kind == "functions" else find_global(hdrs, n)
                    e = holder.find(n) if holder else None
                    if not e and kind == "variables" and (
                            n in unit_decls or decls.drop_unit_decl(body, n)[1]):
                        continue        # the file declares it itself
                    if not e and kind == "functions":
                        holder.insert(d, n)
                        added[os.path.relpath(holder.path, REPO)].append(n)
                    elif not e:
                        try:
                            holder, d2, why = place_global(
                                hdrs, tgt.prog.name, n, d, os.path.abspath(path),
                                lambda f: open(f).read(), lambda f, t: open(f, "w").write(t))
                        except ValueError as err:
                            notes.append((name, str(err) + "; declared in this file"))
                            holder, d2, why = None, d, []
                        notes += [(name, w) for w in why]
                        if holder is None:
                            unit_decls[n] = d2
                            added[os.path.relpath(path, REPO)].append(n)
                        else:
                            added[os.path.relpath(holder.path, REPO)].append(n)
                    elif kind == "variables" and canon(e["text"]) != canon(d):
                        # An existing declaration is the program's, but a
                        # qualifier the source has (volatile: the reloads)
                        # changes the transplanted code, so take it.
                        # Only ever add one: a header's own volatile was put
                        # there for a function already matching with it.
                        if unqualified(e["text"]) == unqualified(d) and \
                                len(re.findall(QUALIFIERS, d)) > len(re.findall(QUALIFIERS, e["text"])):
                            holder.replace(n, d)
                            qualified[n] = (signature(e["text"]), signature(d))
                        elif (not callers(tgt.prog, n)
                              or re.fullmatch(r"(unsigned )?char \w+\[\]", signature(e["text"]))):
                            # Nothing else in the program uses it, or the header
                            # has the placeholder for an object of unknown type:
                            # the header's type was a guess, the source's is the
                            # definition's.
                            holder.replace(n, d)
                            qualified[n] = (signature(e["text"]), signature(d))
                        else:
                            notes.append((name, f"{n}: header declares "
                                                f"`{signature(e['text'])}`, source "
                                                f"`{signature(d)}`; kept the header's"))
                owns[own_name] = "extern " + own
            # Types the file defines for itself, and the types those use.
            typedefs = dict(cs.typedefs)
            for h in src_decls:
                typedefs.update({t: (k + 100000, x) for t, (k, x) in h.typedefs.items()
                                 if t not in typedefs})
            want = [t for t in idents | set(re.findall(r"\w+", " ".join(mine.values())))
                    if t in typedefs]
            while want:
                t = want.pop()
                if (cs.path, t) in types:
                    continue
                k, text = typedefs[t]
                types[(cs.path, t)] = (k, rn(text), t)
                want += [u for u in re.findall(r"\w+", text) if u in typedefs and u != t]
            for inc in cs.includes:
                if re.match(r"(%s)/" % "|".join(PROGRAMS), inc):
                    continue        # a program's own headers: the target has its own
                # the boot program's globals are not the target's
                boot_vars = os.path.relpath(P.boot.variables, P.include_root)
                for i2 in (["structs.h", "psyq/kernel.h"] if inc == boot_vars else [inc]):
                    if i2 not in includes:
                        includes.append(i2)
            if src_hdrs and not hdrs:
                for i2 in ("structs.h", "psyq/kernel.h", "psyq/libgpu.h"):
                    if i2 not in includes:
                        includes.append(i2)
            for mname, line in my_macros.items():
                macros.setdefault(mname, (cfile, line))
            done.append((name, sname))

    if not done:
        return done, skipped, notes, None
    if hdrs:
        # Each transplanted function's header prototype becomes its definition's;
        # once the whole file is in, so every call is counted.
        texts = {os.path.abspath(path): body}
        for n in sorted(set(owns) | reconcile_later):
            defn = owns.get(n)
            if defn is None:
                f = tgt.prog.c_defs.get(n)
                defn = defined_in(open(os.path.join(REPO, f)).read(), n) if f else \
                    defined_in(body, n)
                if defn is None:
                    continue
                defn = defn if defn.startswith("extern") else "extern " + defn
            h = hdrs["functions"].find(n)
            if not h:
                continue
            attr = re.search(r"\s*__attribute__\s*\(\(.*?\)\)", h["text"])
            plain = plain_proto(h["text"])
            a = attr.group(0) if attr else ""
            want = arity(defn, n)
            calls = call_arities(tgt.prog, n, texts)
            odd = [(w, k) for w, k in calls if want is not None and k != want]
            if odd:
                # Callers pass another number of arguments than the definition
                # takes (pass-through): leave it unprototyped.
                new_p = re.sub(rf"\b{n}\s*\(.*\)\s*;$", f"{n}()" + a + ";", defn)
                passed = sorted({k for _, k in odd})
                com = (f"/* Defined with {want} argument{'s' * (want != 1)}; callers "
                       f"pass {' or '.join(map(str, passed))}. */")
                if signature(plain) != signature(plain_proto(new_p)):
                    if h["start"] < h["dstart"]:
                        hdrs["functions"].lines[h["start"]:h["dstart"]] = []
                        hdrs["functions"].changed = True
                    hdrs["functions"].replace(n, com + "\n" + new_p)
                    arities[n] = (want, odd)
                    changed[n] = (re.sub(r"\s+", " ", h["text"]).strip(), new_p)
            elif signature(plain) != signature(defn):
                if canon(plain) != canon(defn):
                    changed[n] = (re.sub(r"\s+", " ", h["text"]).strip(), defn)
                # The definition's signature, keeping an attribute the header
                # gave (noreturn changes the code around calls).
                hdrs["functions"].replace(n, defn[:-1] + a + ";")
            rt_old, rt_new = return_type(plain, n), return_type(defn, n)
            if rt_old != rt_new:
                returns[n] = (rt_old, rt_new, [w for w, _ in calls])
    # Includes after common.h, declarations before the first function.
    # With headers of its own: structs.h and functions.h, each header of
    # globals that declares something the file uses, and the globals only
    # this file uses declared at its top.
    if hdrs:
        includes += [os.path.relpath(hdrs[k].path, os.path.join(REPO, P.include_root))
                     for k in ("structs", "functions")]
    have = set(re.findall(r'^#include "([^"]+)"', body, re.M))
    add = "".join(f'#include "{i}"\n' for i in includes if i not in have)
    body = body.replace('#include "common.h"\n', '#include "common.h"\n' + add, 1)
    if hdrs:
        for h in unit_includes(hdrs, body):
            body = decls.add_include(body, h)
        if unit_decls:
            body = decls.add_unit_decls(body, [d for _, d in sorted(unit_decls.items())], path)
    # Macros go after the includes, unless the file or a target header has them.
    hdr_text = "".join(open(h.path).read() for h in (hdrs or {}).values())
    new_macros = [(n, f, l) for n, (f, l) in sorted(macros.items())
                  if not re.search(rf"^#define\s+{n}\b", body + "\n" + hdr_text, re.M)]
    if new_macros:
        incs = list(re.finditer(r'^#include "[^"]+"\n', body, re.M))
        at = incs[-1].end() if incs else 0
        text = "".join(f"\n/* As in {f}. */\n{l}\n" for n, f, l in new_macros)
        body = body[:at] + text + body[at:]
    extra = dict(qualified=qualified, arities=arities, returns=returns,
                 macros=[n for n, _, _ in new_macros])
    if hdrs:
        # Typedefs the file needs go to structs.h.
        have_types = {e["name"] for e in hdrs["structs"].entries()}
        for _, text, t in sorted(types.values()):
            if t not in have_types:
                hdrs["structs"].append_type(text)
                added[os.path.relpath(hdrs["structs"].path, REPO)].append(t)
        for h in hdrs.values():
            h.save()
        open(path, "w").write(body)
        out = {n: (old, new, callers(tgt.prog, n)) for n, (old, new) in changed.items()}
        return done, skipped, notes, (out, dict(added), extra)
    existing = CSource.__new__(CSource)
    existing.items = top_level(body)
    have_types = {it[1] for it in existing.items if it[0] == "decl"}
    new_types = [t for _, t, _ in sorted(types.values()) if t not in have_types]
    new_decls = [d for n, d in sorted(known.items(), key=lambda x: x[0])
                 if not any(it[0] == "decl" and not it[1].startswith("INCLUDE_")
                            and re.search(rf"\b{n}\b", it[1])
                            for it in existing.items)]
    if new_types:
        new_decls = ["\n\n".join(new_types) + "\n"] + new_decls
    if new_decls:
        first = min(i for i in (body.find("INCLUDE_ASM("),
                                *[it[2] for it in existing.items if it[0] == "def"])
                    if i >= 0)
        cut = body.rfind("\n\n", 0, first)
        cut = first if cut < 0 else cut + 2
        body = body[:cut] + "\n".join(new_decls) + "\n\n" + body[cut:]
    open(path, "w").write(body)
    return done, skipped, notes, ({}, {}, extra)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("target", choices=PROGRAMS)
    ap.add_argument("--source", choices=PROGRAMS, default=P.boot.name)
    ap.add_argument("--region", default=P.reference)
    ap.add_argument("--near", type=float, default=0.9,
                    help="similarity for a near twin; 1 disables the search")
    ap.add_argument("--list", action="store_true", help="every target function")
    ap.add_argument("--runs", action="store_true",
                    help="runs of strict twins of source functions in C")
    ap.add_argument("--map", action="store_true", help="the address map")
    ap.add_argument("--write-names", action="store_true",
                    help="write the source's names into the target symbol file")
    ap.add_argument("--transplant", metavar="FILE",
                    help="replace stubs in a target C file with the source's C; with "
                         "include/<program>/ headers, declarations go there "
                         "(missing ones added by address, a prototype replaced by "
                         "the definition's, its callers listed for casts), else "
                         "into the file")
    args = ap.parse_args()
    if args.source == args.target:
        sys.exit("source and target are the same program")

    src = Index(Program(args.source, args.region))
    tgt = Index(Program(args.target, args.region))
    rows = match(src, tgt, args.near)
    votes = address_map(src, tgt, rows)
    amap, conflicts = resolve(votes)

    if args.list:
        for addr, size, name, tier, other, ratio, amb, contig in rows:
            if tier is None:
                print(f"0x{addr:08X} {size:6} {name:<22} -")
                continue
            sname = src.fn[other][1]
            c = src.prog.c_defs.get(sname, "")
            flag = " ambiguous" if amb else ""
            print(f"0x{addr:08X} {size:6} {name:<22} {tier:<6} {ratio:4.2f} "
                  f"0x{other:08X} {sname:<22} {c}{flag}")
        return
    if args.map:
        for a in sorted(amap):
            b = amap[a]
            extra = ""
            if a in conflicts:
                extra = "  also " + ", ".join(f"0x{x:08X}x{n}" for x, n in
                                              conflicts[a].most_common()[1:])
            print(f"0x{a:08X} {fmt_name(src.prog, a):<24} -> 0x{b:08X} "
                  f"{fmt_name(tgt.prog, b):<24} {votes[a][b]:3}{extra}")
        return
    if args.runs:
        rr, units = runs(src, tgt, rows)
        for run, unit in sorted(zip(rr, units), key=lambda x: -len(x[0])):
            a0, a1 = run[0][0], run[-1][0] + run[-1][1]
            print(f"{len(run):3} functions 0x{a0:08X}-0x{a1:08X} "
                  f"({a1 - a0} bytes) from {unit}")
            for addr, size, name, tier, other, ratio, amb, contig in run:
                print(f"      0x{addr:08X} {size:5}  <- {src.fn[other][1]}")
        return
    if args.transplant:
        done, skipped, notes, hdr = transplant(src, tgt, rows, amap, args.transplant,
                                               args.region)
        changed, added, extra = hdr if hdr else ({}, {}, {})
        # Arguments of another pointer type than a changed prototype takes.
        files = {os.path.abspath(args.transplant)}
        for n, (old, new, calls) in changed.items():
            files |= {os.path.join(REPO, c.rsplit(":", 1)[0]) for c in calls}
        casts = fix_casts(sorted(files)) if changed else []
        for name, sname in done:
            print(f"  {name:<22} <- {sname}")
        for name, why in skipped:
            print(f"  {name:<22} kept: {why}")
        for name, why in dict.fromkeys(notes):
            print(f"  {name:<22} note: {why}")
        for where, names in added.items():
            print(f"  {where}: added {', '.join(names)}")
        for n, (old, new, calls) in changed.items():
            print(f"  {n:<22} prototype changed:\n      was {old}\n      now {new}")
            print("      uses that may need a cast: "
                  + (", ".join(calls) if calls else "none"))
        for n, (old, new) in extra.get("qualified", {}).items():
            print(f"  {n:<22} qualifier taken from the source: was {old}, now {new}"
                  " (other users in this program may compile differently)")
        for where, ty in casts:
            print(f"  {where:<22} argument cast to ({ty})")
        for n in extra.get("macros", []):
            print(f"  {n:<22} macro copied into the file")
        for n, (want, odd) in extra.get("arities", {}).items():
            print(f"  {n:<22} defined with {want} parameter(s), but "
                  + ", ".join(f"{w} passes {k}" for w, k in odd)
                  + ": header prototype left as ()")
        for n, (old, new, uses) in extra.get("returns", {}).items():
            print(f"  {n:<22} return type {old} -> {new}: callers that use the "
                  "result may compile differently; if one does, it needs its own "
                  "declaration in its unit: " + (", ".join(uses) or "no callers"))
        print(f"{len(done)} transplanted, {len(skipped)} kept as assembly; "
              f"now run make")
        return
    if args.write_names:
        named, pins = write_names(src, tgt, amap, rows, args.region)
        print(f"wrote {named} names and {pins} pins to "
              f"config/{args.region}/{tgt.prog.symfile}")
        return

    count = collections.Counter(r[3] for r in rows)
    size = collections.Counter()
    for r in rows:
        size[r[3]] += r[1]
    total = len(rows)
    print(f"{args.target}: {total} functions, {sum(size.values())} bytes; "
          f"twins in {args.source}:")
    for t in ("strict", "gp", "near", None):
        print(f"  {t or 'none':<7} {count[t]:5}  {size[t]:7} bytes")
    amb = sum(1 for r in rows if r[6])
    conv = [r for r in rows if r[3] == "strict"
            and src.fn[r[4]][1] in src.prog.c_defs]
    print(f"  ambiguous (several equal candidates, none continuing a run): {amb}")
    print(f"  strict twins of {args.source} functions already in C: {len(conv)}")
    # Calls are the check on the map: a call from a twin should land on the
    # twin of the callee.
    pairs = {r[4]: r[0] for r in rows if r[3] in ("strict", "gp") and not r[6]}
    ok = bad = 0
    for a, b in amap.items():
        if a in src.fn and a in pairs:
            ok += pairs[a] == b
            bad += pairs[a] != b
    print(f"  address map: {len(amap)} addresses, {len(conflicts)} with "
          f"disagreeing votes; calls agree with function twins {ok}, not {bad}")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
