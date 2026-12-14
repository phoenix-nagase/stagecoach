#!/usr/bin/env python3
"""Write a unit's data as C definitions with initialisers, from the image.

Examples from Bellissima, whose reference release ([game] reference in
stagecoach.toml) is USA: "USA" below means the reference release.

    tools/datac.py -p dat01 libapi 0x8016F94C 0x8016F970            # print the C
    tools/datac.py -p dat01 libapi 0x8016F94C 0x8016F970 --write    # and file it
    tools/datac.py -p dat01 cd_queue 0x80182A44 0x80182A60 --section .sdata --write
    tools/datac.py -p dat01 --owners [START END]                    # who reaches what
    tools/datac.py -p dat01 --owners --section .rodata              # the same, read-only data
    tools/datac.py -p dat01 --commons [--write]                     # one-unit commons
    tools/datac.py -p dat01 --decls [--write]                       # one-unit declarations
    tools/datac.py -p dat01 cd_queue 0x801600AC 0x801600F4 --strings [--write]
    tools/datac.py -p dat00 6991C --releases [--write]             # every release

The range START..END (USA addresses, or symbol names) is the part of the
program's raw data split that the unit owns. For every symbol the USA ELF has
in it, the tool takes the type the unit's C sees (the declaration in one of
the program's headers of globals or in the unit, read with clang), reads the object's
bytes from the USA image and writes `T name = initialiser;`:

  - integers by their type, pointers as the symbol they address (cast where
    the types differ) or as a cast constant, `char` arrays that hold text as
    string literals, arrays and structs brace by brace;
  - an unsized array (`extern int x[];`) gets the size the next symbol leaves;
  - bytes after an object that no symbol names become an object of their own,
    `D_<address>`, unless they are zeros that alignment explains;
  - a symbol nothing declares is written as words (or bytes) under its name.

The other releases are compared through tools/regionmap.py's address mapping:
a value that differs is written with the region macro that fits (the
project file's `[[region_values]]`, such as `USA_EUR(u, e)`, defined in the
game's headers), and one no macro fits is written with USA's value and a
`REGION(data)` comment to settle by hand.

--reference-only (once --usa-only) is the fallback for a range whose values differ between the
releases in ways the macros do not cover: the other releases are not
compared, the definitions go under `#ifdef REGION_<REFERENCE>` with a `REGION(data)`
tag and an `#else` branch of externs, and each other release needs
`raw <program> <offset>` in its config/<region>/regionmap.txt so that
tools/regionmap.py keeps the range a raw split there.

--releases UNIT is how such a range becomes one source again: the unit's
piece of the section is laid out once per release, each from its own image,
ELF and declarations, with the strings its tables point to written as
literals, and the six are merged: one definition where they agree, a region
macro on an element that differs, `#if` around what only some releases have
or shape differently. --write replaces the unit's REGION(data) block; the
yaml and regionmap.txt are then edited by hand (docs/workflow.md, "One
source for data the releases do not share").

--write puts the definitions in src/<program>/<unit>.c above its first
function, removes each object's line from the program's header of globals
that declares it (variables.h, or a header per subsystem: project.py,
variable_headers) when no other file uses the name (it stays, as `extern`,
when one does), and turns
the raw `data` subsegment at START in config/<reference>/<program>.yaml into
`[START, <section>, <unit>]`, followed by a raw one at END. Then: `make split`,
`make`, and `tools/regionmap.py <region> --write` with a split and a build for
each other release (docs/workflow.md, "Moving data into C").

--pins prints, instead of the C, a symbol-file line for every address in the
image that the range's pointers hold and no symbol names (a string in the
read-only data, usually): add them to config/<reference>/symbol_addrs.<program>.txt
under better names, `make split`, `make`, and run again.

--strings is for read-only data: every symbol of the range must be one
string that this unit's C alone reaches by name. Each name in the C becomes
the literal, the header lines go, and the range becomes the unit's `.rodata`
in the yaml (joined to the piece the unit already has, such as a jump table
after the strings). The compiler emits a literal when the first function
that uses it is compiled, so the build tells whether the order is retail's.
The other releases are compared as for data: a string one of them changes
is written with the region macro that fits, `USA_FRA_GER("TARGET AIR ", ...)`.
With --section .sdata the range is a -G8 unit's small data instead (literals
of up to 8 bytes go there), cut from the raw `data` split; a variable among
the strings is written by a run without --strings on its own range, which
the yaml joins to the unit's piece, and its definition placed by hand
between the functions whose literals it falls between.

--commons moves each common (`int x;`, no extern) that a single unit uses
from the program's headers of globals into that unit, unchanged: the same `.comm`,
placed by the linker as before, declared where it is used.

--decls moves each declaration of the program's headers of globals, `extern`
or common, that a single unit uses (tools/decls.py: a file that only defines
the object, such as commons.c, is not a user) into that unit, as the same
line, with the comment above it, after the unit's `#include` lines. The
compiler sees the same declaration before the same code, so nothing in the
build changes. A declaration under `#if` in the header is listed and left.

--owners lists every symbol of the range (default: all the writable data in
the image; with --section .rodata, the read-only data before the code) with
the units whose objects refer to it, C or assembly units, which is where the
boundaries between the units' data come from; a unit whose object defines the
symbol (a stub's assembly that carries its read-only data) shows as
`<unit>(defines)`. Reads build/<reference> (run make). tools/rocut.py goes
further for read-only data: the function that uses each object, the cuts,
and the INCLUDE_RODATA lines.
"""
import argparse
import collections
import glob
import json
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "analysis"))
import project  # noqa: E402
import decls  # noqa: E402

P = project.load()

CROSS = "mipsel-linux-gnu-"
BINUTILS = "/opt/homebrew/opt/mipsel-linux-gnu-binutils/bin"
REF = P.reference
CLANG = ["clang", "--target=mipsel-unknown-none-elf", "-std=gnu89", "-fsyntax-only",
         "-I" + P.include_root, f"-Ibuild/{REF}", "-D__GNUC__=2", "-D" + P.region_macro(REF),
         "-Wno-everything"]
SRC = {p.name: p.sources for p in P.programs.values()}
# The headers of each program's globals: variables.h and, where the
# declarations are split by subsystem, a header per subsystem beside it.
HEADERS = {p.name: P.variable_headers(p.name) for p in P.programs.values()}
REGIONS = list(P.release_tags())
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)

SCALARS = {"char": (1, True), "signed char": (1, True), "unsigned char": (1, False),
           "short": (2, True), "unsigned short": (2, False),
           "int": (4, True), "unsigned int": (4, False),
           "long": (4, True), "unsigned long": (4, False)}
SPELLINGS = {"short int": "short", "signed short": "short", "short signed int": "short",
             "unsigned short int": "unsigned short", "short unsigned int": "unsigned short",
             "signed": "int", "signed int": "int", "unsigned": "unsigned int",
             "long int": "long", "signed long": "long", "long signed int": "long",
             "unsigned long int": "unsigned long", "long unsigned int": "unsigned long"}


def read_text(path, encoding=None):
    with open(path, encoding=encoding) as f:
        return f.read()


def write_text(path, text, encoding=None):
    with open(path, "w", encoding=encoding) as f:
        f.write(text)


def env():
    e = dict(os.environ)
    e["PATH"] = BINUTILS + os.pathsep + e.get("PATH", "")
    return e


# ------------------------------------------------------------------ types

class Type:
    """kind: 'int' (size, signed), 'ptr' (spelling), 'array' (elem, count or
    None), 'record' (fields [(name, offset, Type)], size), 'bytes' (size)."""

    def __init__(self, kind, size, **kw):
        self.kind, self.size = kind, size
        self.__dict__.update(kw)

    @property
    def align(self):
        if self.kind == "array":
            return self.elem.align
        if self.kind == "record":
            return max([t.align for _, _, t in self.fields] or [1])
        return min(self.size, 4) or 1


class Types:
    """Resolves type spellings against a translation unit's typedefs and
    record layouts."""

    def __init__(self, typedefs=None, records=None):
        self.typedefs = typedefs or {}      # name -> spelling
        self.records = records or {}        # name -> structs.Record

    def parse(self, spelling):
        t = re.sub(r"\b(const|volatile|register)\b", " ", spelling)
        t = re.sub(r"\s+", " ", t).strip()
        m = re.search(r"\(\s*\*+\s*((?:\[\s*\w*\s*\])*)\s*\)", t)
        if m:                                # pointer to function or to array
            orig = re.sub(r"\s+", " ", spelling).strip()
            plain = re.sub(r"\(\s*(\*+)\s*(?:\[\s*\w*\s*\])*\s*\)", r"(\1)", orig, count=1)
            ptr = Type("ptr", 4, spelling=plain, pointee=None, function=True)
            for d in reversed(re.findall(r"\[\s*(\w*)\s*\]", m.group(1))):
                n = int(d, 0) if d else None
                ptr = Type("array", None if n is None else n * ptr.size, elem=ptr, count=n)
            return ptr
        m = re.match(r"^(.*?)\s*\[\s*(\w*)\s*\]((?:\s*\[\s*\w+\s*\])*)$", t)
        if m:
            elem = self.parse(m.group(1) + m.group(3))
            n = int(m.group(2), 0) if m.group(2) else None
            size = None if n is None or elem.size is None else n * elem.size
            return Type("array", size, elem=elem, count=n)
        if t.endswith("*"):
            # The cast keeps the qualifiers of what it points to.
            orig = re.sub(r"\s+", " ", spelling).strip()
            orig = re.sub(r"(\*)\s*(?:(?:const|volatile)\s*)+$", r"\1", orig)
            return Type("ptr", 4, spelling=orig, pointee=t[:-1].strip())
        tagged = re.match(r"^(struct|union|enum)\s+(\w+)$", t)
        if tagged and tagged.group(1) == "enum":
            return Type("int", 4, signed=True)
        name = tagged.group(2) if tagged else t
        name = SPELLINGS.get(name, name)
        if name in SCALARS and not tagged:
            return Type("int", SCALARS[name][0], signed=SCALARS[name][1])
        if name in self.typedefs and not tagged and self.typedefs[name] != name:
            target = self.typedefs[name]
            if not re.match(r"^(struct|union)\s+%s$" % re.escape(name), target) \
                    and "unnamed" not in target and "anonymous" not in target:
                return self.parse(target)
        if name in self.records:
            return self.record(self.records[name])
        raise KeyError(f"type not understood: {spelling!r}")

    def record(self, rec):
        fields = self._fields(rec.fields, 0)
        return Type("record", rec.size, fields=fields)

    def _fields(self, fields, base):
        """The direct members among `fields` (a record's, or a nested anonymous
        record's), offsets relative to base. A union keeps its first member."""
        out = []
        if not fields:
            return out
        top = min(f.level for f in fields)
        i = 0
        end = -1
        while i < len(fields):
            f = fields[i]
            j = i + 1
            while j < len(fields) and fields[j].level > top:
                j += 1
            if f.bits is not None:
                raise KeyError("bit-field")
            try:
                t = self.parse(f.type)
            except KeyError:
                if j == i + 1:
                    raise
                sub = self._fields(fields[i + 1:j], f.offset)
                t = Type("record", max(o + s.size for _, o, s in sub), fields=sub)
            if f.offset - base >= end or end < 0:        # not a later union member
                out.append((f.path.rsplit(".", 1)[-1], f.offset - base, t))
                end = f.offset - base + (t.size or 0)
            i = j
        return out


def clang_unit(path, head=None, region=REF):
    """({variable: (written, desugared)}, {typedef: spelling}, {function:
    (type, storage class)}) of a C file as clang sees it. With head (a line
    count), only what the file's first lines declare."""
    if head is not None:
        os.makedirs(os.path.join(REPO, "build"), exist_ok=True)
        text = read_text(os.path.join(REPO, path), encoding="latin-1").split("\n")
        path = os.path.join("build", "datac_head.c")
        write_text(os.path.join(REPO, path), "\n".join(text[:head]) + "\n", encoding="latin-1")
    flags = [f.replace(f"build/{REF}", f"build/{region}").replace(P.region_macro(REF), P.region_macro(region))
             for f in CLANG]
    r = subprocess.run(flags + ["-Xclang", "-ast-dump=json", path], cwd=REPO,
                       capture_output=True, text=True)
    if not r.stdout.strip():
        sys.exit(f"clang could not read {path}:\n{r.stderr[-2000:]}")
    tu = json.loads(r.stdout)
    variables, typedefs, functions = {}, {}, {}
    for n in tu.get("inner", []):
        k, name = n.get("kind"), n.get("name")
        if not name:
            continue
        ty = n.get("type", {})
        if k == "VarDecl":
            variables[name] = (ty.get("qualType", ""), ty.get("desugaredQualType"))
        elif k == "TypedefDecl":
            typedefs[name] = ty.get("desugaredQualType") or ty.get("qualType", "")
        elif k == "FunctionDecl":
            functions.setdefault(name, (ty.get("qualType", ""), n.get("storageClass", "")))
    return variables, typedefs, functions


def unit_types(path, variables, typedefs):
    """A Types for the file, with the layout of every record the variables'
    types name (clang's -fdump-record-layouts, through tools/structs.py)."""
    import structs
    names = set()
    for written, desugared in variables.values():
        for t in (written, desugared or ""):
            for w in re.findall(r"[A-Za-z_]\w*", t):
                names.add(w)
    probes = []
    for w in sorted(names):
        if w in SCALARS or w in ("struct", "union", "enum", "const", "volatile",
                                 "unsigned", "signed", "void"):
            continue
        probes.append(w if w in typedefs else None)
    probes = [p for p in probes if p]
    tagged = sorted({m for written, d in variables.values()
                     for m in re.findall(r"\b(?:struct|union)\s+\w+", (d or written))})
    text = read_text(os.path.join(REPO, path), encoding="latin-1")
    records = structs.probe_layouts(text, probes + tagged)
    return Types(typedefs, records)


# ------------------------------------------------------------------ images

class Image:
    """One release's program: the bytes of the image by address."""

    def __init__(self, load, data):
        self.load, self.data = load, data

    def bytes(self, addr, n):
        o = addr - self.load
        if o < 0 or o + n > len(self.data):
            return None
        return self.data[o:o + n]


def elf_symbols(prog, region=REF):
    """{address: [names]} and {name: (address, 'FUNC' | 'OBJECT' | ...)} of
    a release's ELF (USA's by default), without splat's and the linker
    script's own names."""
    elf = os.path.join(REPO, "build", region, f"{prog}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no build/{region}/{prog}.elf: run make first")
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True, env=env())
    by_addr, by_name = collections.defaultdict(list), {}
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) < 8 or c[4] != "GLOBAL" or c[3] not in ("FUNC", "OBJECT", "NOTYPE"):
            continue
        name = c[7]
        if name.endswith(".NON_MATCHING") or name.startswith(("_gp", "__")) or \
                re.match(r"^(%s)_[A-Z_]+$" % "|".join(P.programs), name):
            continue
        a = int(c[1], 16)
        by_addr[a].append(name)
        by_name[name] = (a, c[3], c[6])
    return by_addr, by_name


def asm_unit_objects(prog):
    """[(unit, object path)] of the program's assembly units (`asm` and
    `hasm` subsegments of the split config), as the Makefile builds them:
    build/<reference>/<asm_path>/<unit>.s.o."""
    path = os.path.join(REPO, "config", REF, P.program(prog).yaml)
    if not os.path.exists(path):
        return []
    text = read_text(path)
    m = re.search(r"^\s*asm_path:\s*(\S+)", text, re.M)
    if not m:
        return []
    names = re.findall(r"^\s*- \[0x[0-9A-Fa-f]+,\s*h?asm,\s*(\w+)\]", text, re.M)
    return [(n, os.path.join(REPO, "build", REF, m.group(1), n + ".s.o")) for n in names]


def unit_references(prog):
    """{symbol: [units]}: the units whose objects (C, or an assembly unit's)
    leave the symbol undefined or common, or reach it through $gp; a unit
    whose object defines it (its data, or read-only data a stub's assembly
    carries) is listed as `<unit>(defines)`."""
    out = collections.defaultdict(list)
    objs = [(os.path.basename(o)[:-4], o)
            for o in sorted(glob.glob(os.path.join(REPO, "build", REF, SRC[prog], "*.c.o")))]
    for unit, o in objs + [(u, o) for u, o in asm_unit_objects(prog) if os.path.exists(o)]:
        r = subprocess.run([CROSS + "nm", o], capture_output=True, text=True, env=env())
        for line in r.stdout.splitlines():
            c = line.split()
            if len(c) >= 2 and c[-2] in ("U", "C", "D", "G", "S", "B", "R"):
                out[c[-1]].append(unit if c[-2] in ("U", "C") else unit + "(defines)")
    return out


# ------------------------------------------------------------------ values

def region_choice(vals, fmt):
    """(C text, problem or None) for one value that differs between releases:
    vals is [(region, raw or None)], the reference first; fmt writes one raw
    value. The first of the project's region_values whose groups split the
    values (each group one value, the groups' values distinct), or the reference's value
    with a REGION(data) comment when none does."""
    v = dict(vals)
    f = lambda r: fmt(v[r])
    have = [r for r in REGIONS if v.get(r) is not None]

    def same(group):
        g = [v[r] for r in group if r in have]
        return len(set(g)) <= 1

    def split(*groups):
        gs = [[r for r in g if r in have] for g in groups]
        if not all(gs) or sum(map(len, gs)) != len(have):
            return False
        firsts = [v[g[0]] for g in gs]
        return all(same(g) for g in groups) and len(set(firsts)) == len(firsts)

    for rv in P.region_values:
        if split(*rv.groups):
            args = [f([r for r in g if r in have][0]) for g in rv.groups]
            return f"{rv.macro}({', '.join(args)})", None
    others = ", ".join(f"{r} {f(r)}" for r in have[1:] if v[r] != v[REF])
    return f"{f(REF)} /* REGION(data): {others} */", f"no region macro fits ({others})"


class Writer:
    """Formats initialisers. `images` is [(region, Image, map)] with USA first;
    map(usa address) is the address in that release (None when unknown)."""

    def __init__(self, types, images, by_addr, by_name, variables, functions, span):
        self.types, self.images = types, images
        self.by_addr, self.by_name = by_addr, by_name
        self.variables, self.functions = variables, functions
        self.later = {}                      # functions the file defines further down
        self.local = {}                      # objects this block has defined: name -> spelling
        self.unnamed = set()                 # addresses in the image that no symbol names
        self.image_end = images[0][1].load + len(images[0][1].data)
        self.lo, self.hi = span              # the program's address space
        self.undeclared = set()              # symbols the initialisers name
        self.problems = []
        self.literal_spans = None            # --releases: where a pointed-to string is a literal

    def literal_at(self, v):
        """The C literal for the string at v, when v is in the read-only or
        small data, no C object is defined there and the bytes are one
        NUL-terminated string padded to a word; else None."""
        if not self.literal_spans or v % 4 or not any(a <= v < b for a, b in self.literal_spans):
            return None
        raw = self.images[0][1].bytes(v, min(2048, self.image_end - v)) or b""
        text = raw.split(b"\0", 1)[0]
        if len(text) == len(raw) or any(raw[len(text):(len(text) + 4) & ~3]):
            return None
        if any(c < 32 and c not in (9, 10, 13) for c in text):
            return None
        return c_literal(text)

    # -- symbols

    def symbol_at(self, v):
        names = self.by_addr.get(v)
        if not names:
            return None
        declared = [n for n in names if n in self.variables or n in self.functions]
        return (declared or sorted(names))[0]

    def reference(self, v, want):
        """C for the address v as a value of type `want` (a pointer spelling,
        or 'int'), or None when no symbol is at v."""
        name = self.symbol_at(v)
        if name is None:
            return None
        if name in self.functions or name in self.later or self.by_name[name][1] == "FUNC":
            if name not in self.functions:
                self.undeclared.add(("func", name))
            ftype = (self.functions.get(name) or self.later.get(name) or ("", ""))[0]
            if want == "int":
                return f"(int){name}"
            # `int (int)` is what `int (*)(int)` points to.
            same = want is None or _plain(ftype.replace("(", "(*)(", 1)) == _plain(want)
            return name if same else f"({want}){name}"
        is_array = True
        if name in self.variables or name in self.local:
            w, d = self.variables.get(name) or (self.local[name], None)
            spelled = d or w
            is_array = spelled.rstrip().endswith("]")
            elem = re.sub(r"\s*\[[^\]]*\]$", "", spelled).strip() if is_array else spelled
        else:
            self.undeclared.add(("data", name))
            elem = "char"
        expr = name if is_array else "&" + name
        if want == "int":
            return f"(int){expr}"
        if want is None:
            return expr
        pointee = want.rstrip()[:-1].strip()
        same = _plain(pointee) == _plain(elem) or _plain(pointee) == "void"
        return expr if same else f"({want}){expr}"

    # -- one leaf, in every release

    def leaf_values(self, addr, size, offset_in_obj, obj_addrs):
        """[(region, raw int or None)] for the bytes at USA address addr."""
        out = []
        for (region, image, _), base in zip(self.images, obj_addrs):
            if base is None:
                out.append((region, None))
                continue
            b = image.bytes(base + offset_in_obj, size)
            out.append((region, None if b is None else int.from_bytes(b, "little")))
        return out

    def near(self, v, want):
        """C for an address no symbol is at: the symbol below it, plus the
        distance in bytes."""
        below = [a for a in self.by_addr if a <= v]
        if not below:
            return None
        a = max(below)
        base = self.reference(a, "char *")
        if base is None or v - a > 0x10000:
            return None
        self.problems.append(f"0x{v:08X} is written as {self.symbol_at(a)} + 0x{v - a:X}: "
                             f"check which object it points into")
        return f"({want})({base} + 0x{v - a:X})"

    def scalar(self, t, raw, moves=False):
        """C for one integer or pointer value. moves: the value is an
        address that another release has elsewhere, so it must be written
        through a symbol."""
        if t.kind == "ptr":
            want = t.spelling
            if raw == 0:
                return "0"
            lit = self.literal_at(raw)
            if lit is not None:
                return lit if _plain(want) == "char *" else f"({want}){lit}"
            if self.lo <= raw < self.hi:
                ref = self.reference(raw, want) or (self.near(raw, want) if moves else None)
                if ref:
                    return ref
                self.unnamed.add(raw)
            return f"({want})0x{raw:08X}"
        if t.size == 4 and self.literal_at(raw) is not None:
            return "(int)" + self.literal_at(raw)
        if t.size == 4 and self.lo <= raw < self.hi and raw in self.by_addr:
            return self.reference(raw, "int")
        if t.size == 4 and self.lo <= raw < self.image_end and not moves:
            self.unnamed.add(raw)            # an integer that looks like an address
        if moves:
            ref = self.near(raw, "int")
            if ref:
                return ref
        if t.signed and raw >= 1 << (8 * t.size - 1):
            v = raw - (1 << (8 * t.size))
            if t.size == 1 and v != -1:
                return f"0x{raw:02X}"        # a byte of a table, not a count
            return str(v) if v > -10000 else f"0x{raw:0{2 * t.size}X}"
        return str(raw) if raw < 10 else f"0x{raw:0{2 * t.size}X}" if raw > 0xFFFF or t.size < 4 \
            else f"0x{raw:X}"

    def leaf(self, t, addr, off, obj_addrs):
        vals = self.leaf_values(addr, t.size, off, obj_addrs)
        usa = vals[0][1]
        texts = []
        moves = False
        for (region, raw), (_, _, amap) in zip(vals, self.images):
            if raw is None:
                texts.append((region, None))
                continue
            # The same value: equal bytes, or the USA address carried over.
            if raw != usa and t.size == 4 and self.lo <= usa < self.hi and amap(usa) == raw:
                raw = usa
                moves = True
            texts.append((region, raw))
        distinct = {raw for _, raw in texts if raw is not None}
        if len(distinct) <= 1:
            return self.scalar(t, usa, moves)
        return self.regional(t, texts, addr + off)

    def regional(self, t, vals, where):
        text, problem = region_choice(vals, lambda raw: self.scalar(t, raw))
        if problem:
            self.problems.append(f"0x{where:08X}: {problem}")
        return text

    # -- aggregates

    def value(self, t, addr, off, obj_addrs, indent):
        if t.kind in ("int", "ptr"):
            return self.leaf(t, addr, off, obj_addrs)
        pad = "    " * indent
        if self.all_zero(t, off, obj_addrs):
            return "{ 0 }"
        if t.kind == "array":
            e = t.elem
            if e.kind == "int" and e.size < 4 and (addr + off) % 4 == 0:
                self.addresses_in(addr + off, t.size)
            if e.kind == "int" and e.size == 1:
                s = self.string(t, addr, off, obj_addrs)
                if s is not None:
                    return s
            items = [self.value(e, addr, off + i * e.size, obj_addrs, indent + 1)
                     for i in range(t.count)]
            if e.kind in ("int", "ptr"):
                # The size is written, so zeros at the end need not be.
                while len(items) > 1 and items[-1] == "0":
                    items.pop()
                per = 8 if all(len(x) <= 10 for x in items) else 4 if all(len(x) <= 24 for x in items) else 1
                if any('"' in x for x in items):
                    per = 1                  # a table of strings: one to a line
                    if len(items) > 1:
                        return "{\n" + "".join(f"{pad}    {x},\n" for x in items) + pad + "}"
                if len(items) <= per and sum(len(x) + 2 for x in items) < 76:
                    return "{ " + ", ".join(items) + " }"
                rows = [", ".join(items[i:i + per]) for i in range(0, len(items), per)]
                return "{\n" + "".join(f"{pad}    {r},\n" for r in rows) + pad + "}"
            return "{\n" + "".join(f"{pad}    {x},\n" for x in items) + pad + "}"
        if t.kind == "record":
            covered = 0
            items = []
            for name, o, ft in t.fields:
                self.zero_gap(addr, off + covered, off + o, "padding inside a record")
                items.append(self.value(ft, addr, off + o, obj_addrs, indent + 1))
                covered = o + ft.size
            self.zero_gap(addr, off + covered, off + t.size, "padding inside a record")
            one = "{ " + ", ".join(items) + " }"
            if len(one) < 76 and "\n" not in one:
                return one
            return "{\n" + "".join(f"{pad}    {x},\n" for x in items) + pad + "}"
        raise KeyError(t.kind)

    def all_zero(self, t, off, obj_addrs):
        for (region, image, _), base in zip(self.images, obj_addrs):
            if base is None:
                continue
            raw = image.bytes(base + off, t.size)
            if raw is None or any(raw):
                return False
        return True

    def addresses_in(self, addr, size):
        """Report an array of bytes or halfwords whose words are addresses of
        symbols: its declared type is not what it holds."""
        raw = self.images[0][1].bytes(addr, size - size % 4)
        hits = [v for (v,) in struct.iter_unpack("<I", raw or b"")
                if self.lo <= v < self.hi and v in self.by_addr]
        if hits:
            self.problems.append(f"0x{addr:08X}: {len(hits)} word(s) of this byte or halfword "
                                 f"array are addresses of symbols; give it its real type")

    def zero_gap(self, addr, a, b, what):
        if b > a:
            raw = self.images[0][1].bytes(addr + a, b - a)
            if raw and any(raw):
                self.problems.append(f"0x{addr + a:08X}: non-zero {what}")

    def string(self, t, addr, off, obj_addrs):
        """A string literal for a char array that holds text in every
        release alike, else None."""
        raws = set()
        for (region, image, _), base in zip(self.images, obj_addrs):
            if base is not None:
                raws.add(image.bytes(base + off, t.size))
        if len(raws) != 1:
            return None
        raw = raws.pop()
        text = raw.rstrip(b"\0")
        if not text or len(text) == len(raw) or len(text) < 3:
            return None
        if not all(32 <= c < 127 or c in (9, 10, 13) for c in text):
            return None
        esc = {9: "\\t", 10: "\\n", 13: "\\r", 34: '\\"', 92: "\\\\"}
        return '"' + "".join(esc.get(c, chr(c)) for c in text) + '"'


def _plain(t):
    t = re.sub(r"\b(const|volatile|struct|union)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return SPELLINGS.get(t, t)


# ------------------------------------------------------------------ objects

DECL_LINE = re.compile(r"^(?P<ext>extern\s+)?(?P<body>[^;=]*?\b(?P<name>\w+)\s*(?P<dims>(?:\[[^\]]*\])*))\s*;"
                       r"(?P<tail>.*)$")
FNPTR_LINE = re.compile(r"^(?P<ext>extern\s+)?(?P<body>[^;=]*\(\s*\*+\s*(?P<name>\w+)\s*(?P<dims>(?:\[[^\]]*\])*)\)\s*\([^;]*\))\s*;"
                        r"(?P<tail>.*)$")


def header_decls(path):
    """{name: (line index, match)} for the one-line declarations of a header."""
    out = {}
    lines = read_text(path).split("\n")
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith(("#", "//", "/*", "*", "typedef", "}")):
            continue
        m = FNPTR_LINE.match(s) or DECL_LINE.match(s)
        if m and m.group("name") not in out:
            out[m.group("name")] = (i, m)
    return lines, out


def program_decls(prog):
    """({header: lines}, {name: (header, line index, match)}) for the one-line
    declarations of every header of the program's globals (paths from the
    root); a name declared in two is the first's."""
    lines, out = {}, {}
    for h in HEADERS[prog]:
        path = os.path.join(REPO, h)
        if not os.path.exists(path):
            continue
        lines[h], found = header_decls(path)
        for name, (i, m) in found.items():
            out.setdefault(name, (h, i, m))
    return lines, out


def all_header_decls(prog):
    """{name: (line index, match)} over every header of the program's
    globals, as header_decls gives one header's (lay_out reads the match)."""
    return {n: (i, m) for n, (_, i, m) in program_decls(prog)[1].items()}


def definition(m, t, init, count):
    """The definition text from a declaration's match: `extern` dropped, an
    unsized array sized, the initialiser added, the trailing comment kept."""
    body = m.group("body")
    if count is not None and re.search(r"\[\s*\]", m.group("dims") or ""):
        s, e = m.span("dims")
        s -= m.start("body")
        e -= m.start("body")
        dims = re.sub(r"\[\s*\]", f"[{count}]", m.group("dims"), count=1)
        body = body[:s] + dims + body[e:]
    tail = m.group("tail").rstrip()
    return f"{body} = {init};{tail}"


def own_names(region, prog):
    """{name: address} of the own-symbols section of a release's symbol file:
    names its split gives where the mapping of addresses finds no USA one
    (strings that moved, docs/workflow.md)."""
    import regionmap
    path = os.path.join(REPO, "config", region, regionmap.SYMFILE[prog])
    out = {}
    if os.path.exists(path):
        text = open(path).read()
        if regionmap.OWN_MARKER in text:
            for line in text.split(regionmap.OWN_MARKER, 1)[1].splitlines():
                m = regionmap.SYMLINE.match(line)
                if m:
                    out[m.group(1)] = int(m.group(2), 16)
    return out


def release_map(mp, by_addr, names):
    """USA address -> the release's: a name the release's own symbols give
    the address first, then the mapping of the images."""
    def amap(a):
        for n in by_addr.get(a, []):
            if n in names:
                return names[n]
        return mp.addr(a)[0]
    return amap


def release_images(prog, usa, by_addr, regions=None):
    """[(region, Image, USA address -> the release's)] for USA and each other
    release that is extracted, one per distinct image."""
    import regionmap
    import regions as regs
    images = [(REF, Image(usa.load, usa.image), lambda a: a)]
    seen = {bytes(usa.image): REF}
    for r in (regions if regions is not None else REGIONS[1:]):
        if not os.path.exists(os.path.join(REPO, "disc", r, f"{prog}.text")) and \
                not os.path.exists(os.path.join(REPO, "disc", r)):
            continue
        try:
            b = regs.Build(r, prog)
        except (OSError, SystemExit):
            continue
        if bytes(b.image) in seen and b.load == usa.load:
            continue                         # the same image as one already compared
        seen[bytes(b.image)] = r
        mp = regionmap.Mapping(r, prog)
        images.append((r, Image(b.load, b.image), release_map(mp, by_addr, own_names(r, prog))))
    return images


def plan(prog, unit, start, end, section, regions=None):
    """The definitions for start..end: (lines, names defined, problems)."""
    import regionmap
    import regions as regs
    path = os.path.join(SRC[prog], unit + ".c")
    # What the definitions can name is what the file declares above them.
    text = read_text(os.path.join(REPO, path), encoding="latin-1").split("\n")
    variables, typedefs, functions = clang_unit(path, head=insertion_line(text))
    later = clang_unit(path)[2]
    types = unit_types(path, variables, typedefs)
    by_addr, by_name = elf_symbols(prog)
    usa = regs.Build(REF, prog)
    images = release_images(prog, usa, by_addr, regions)
    w = Writer(types, images, by_addr, by_name, variables, functions, (usa.load, usa.end))
    w.later = later
    hdecls = all_header_decls(prog)
    small = 0
    if section == ".data":
        import batch
        if f"{prog}/{unit}" in batch.gp_units():
            small = 8
    return lay_out(w, types, hdecls, unit, start, end, unit_references(prog), small)


SECTION_TAG = ("/* FAKE(section): small object retail has in .data, reached with lui; "
               "cc1 -G8 would put it in .sdata */")


SMALL_ARRAY = re.compile(r"(?P<head>[^=\[]*\b(?P<name>\w+))\[(?P<n>\d+)\] = \{ (?P<items>[^{}\"]*?),? \};(?P<tail>.*)$")


def unsized_array(text, hdecls):
    """A one-line, one-dimensional array definition with a brace list,
    rewritten without its size and with every element listed, or None when
    the text is not one or a header declares the array with a size.

    cc1 decides whether an object is small data when it first sees its
    declarator: an array with no size has none yet, so `char s[] = { 1, 2 };`
    stays in .data and is reached with lui, whatever its final size (a string
    initialiser completes the type first, so that form does not work)."""
    m = SMALL_ARRAY.match(text)
    if not m:
        return None
    h = hdecls.get(m.group("name"), (None, None))[1]
    if h is not None and re.search(r"\[\s*\w+\s*\]", h.group("dims") or ""):
        return None
    items = [x.strip() for x in m.group("items").split(",")]
    n = int(m.group("n"))
    if not all(items) or len(items) > n:
        return None
    items += ["0"] * (n - len(items))
    return f"{m.group('head')}[] = {{ {', '.join(items)} }};{m.group('tail')}"


def lay_out(w, types, hdecls, unit, start, end, refs, small=0):
    """The definitions for start..end from a Writer's symbols, declarations
    and images: (lines, names defined, problems, symbol-file lines).

    small is the unit's -G threshold when the range is .data: cc1 puts an
    object of at most that many bytes in .sdata (and maspsx then reaches it
    through $gp). A small array is written without its size, which keeps it
    in .data (unsized_array); any other small object gets a section
    attribute and a tag."""
    by_addr, variables, images, later = w.by_addr, w.variables, w.images, w.later
    usa_image = images[0][1]

    def emit(text, size):
        if 0 < size <= small:
            unsized = unsized_array(text, hdecls)
            if unsized:
                text = unsized
            else:
                text = text.replace(" = ", ' __attribute__((section(".data"))) = ', 1)
                out.append(SECTION_TAG)
        out.append(text)

    def declared_type(a):
        """(name, Type or None) for the symbol at a; the type is None when
        nothing declares it or its type is not understood."""
        names = by_addr.get(a, [])
        declared = [n for n in names if n in variables]
        name = (declared or sorted(names) or [f"D_{a:08X}"])[0]
        t = None
        if name in variables:
            try:
                try:
                    t = types.parse(variables[name][0])
                except KeyError:
                    t = types.parse(variables[name][1] or variables[name][0])
            except KeyError as e:
                w.problems.append(f"{name}: {e.args[0]}; written as words")
        return name, t

    # Where an object can start. The compiler puts an array or a record on a
    # word boundary and a scalar on a multiple of its size, so a symbol
    # anywhere else is an address inside the object before it.
    typed = {a: declared_type(a) for a in sorted(by_addr) if start <= a < end}
    starts, inner = [], []
    for a, (name, t) in typed.items():
        if a % (object_align(t) if t is not None else 4) == 0 or a == start:
            starts.append(a)
        else:
            inner.extend(by_addr[a])
    if not starts or starts[0] != start:
        starts.insert(0, start)
        typed[start] = (f"D_{start:08X}", None)
    out, defined = [], []
    skip_until = start
    for i, a in enumerate(starts):
        if a < skip_until:
            inner.extend(by_addr.get(a, []))
            continue
        name, t = typed[a]
        for other in by_addr.get(a, []):
            if other != name and other in variables:
                w.problems.append(f"{other}: a second name for 0x{a:08X} ({name}); "
                                  f"give the linker its address or use {name}")
        nxt = starts[i + 1] if i + 1 < len(starts) else end
        obj_addrs = [amap(a) for _, _, amap in images]
        if t is not None and t.kind == "array" and t.count is None:
            # Unsized: every whole element up to the next object.
            es = t.elem.size
            n = max((nxt - a) // es, 1)
            t = Type("array", n * es, elem=t.elem, count=n)
        if t is not None and a + t.size > nxt:
            # The declared type runs over the next symbols: they are inside.
            k = a + t.size
            if k > end:
                w.problems.append(f"{name}: its type ends at 0x{k:08X}, past the range")
            skip_until = k
            nxt = min([b for b in starts if b >= k] or [end])
        m = hdecls.get(name, (None, None))[1]
        if t is None:
            t, text = raw_object(name, a, nxt - a)
            init = w.value(t, a, 0, obj_addrs, 0)
            emit(f"{text} = {init};", t.size)
            if ("data", name) in w.undeclared:
                w.problems.append(f"{name}: named by an initialiser above its definition; "
                                  f"declare it before the block")
            w.local[name] = "unsigned " + ("int" if t.align == 4 else "char") + \
                (" [%d]" % t.count if t.kind == "array" else "")
        else:
            _set_spellings(t, variables[name][0], types)
            init = w.value(t, a, 0, obj_addrs, 0)
            if m is None:
                # Declared in the unit itself: the C there carries the type.
                spelled = variables[name][0]
                decl = _declarator(spelled, name, t)
                emit(f"{decl} = {init};", t.size)
                w.problems.append(f"{name}: declared in {unit}.c, not the header; "
                                  f"remove that declaration by hand")
            else:
                emit(definition(m, t, init, t.count if t.kind == "array" else None), t.size)
        defined.append(name)
        # What the type leaves before the next object: nothing to write when
        # it is zeros that the next object's alignment accounts for.
        rest_a = a + t.size
        if rest_a >= nxt:
            continue
        nt = typed.get(nxt, (None, None))[1]
        nalign = 4 if nxt == end or nt is None else object_align(nt)
        raw = usa_image.bytes(rest_a, nxt - rest_a)
        if not any(raw) and (rest_a + nalign - 1) // nalign * nalign == nxt:
            continue
        note = " /* no symbol: nothing refers to these bytes */"
        lead = min((-rest_a) % 4, nxt - rest_a)
        if lead and rest_a + lead < nxt and not any(raw[:lead]):
            rest_a += lead                   # the bytes after it start on a word boundary
        while rest_a % 4 and rest_a < nxt:
            # A byte of its own: an array would start on a word boundary.
            v = usa_image.bytes(rest_a, 1)[0]
            emit(f"unsigned char D_{rest_a:08X} = {v if v < 10 else hex(v)};{note}", 1)
            rest_a += 1
        if rest_a < nxt:
            ft, text = raw_object(f"D_{rest_a:08X}", rest_a, nxt - rest_a)
            fa = [None if x is None else x + (rest_a - a) for x in obj_addrs]
            emit(f"{text} = {w.value(ft, rest_a, 0, fa, 0)};{note}", ft.size)
    for n in inner:
        if not refs.get(n):
            continue                         # a label of the split only
        w.problems.append(f"{n}: an address inside an object defined here; its declaration "
                          f"stays, and the link needs the address from the linker script "
                          f"(splat's undefined_syms_auto), or the C reaches it through the object")
    head = []
    for v in sorted(w.unnamed):
        w.problems.append(f"0x{v:08X}: an address in the image with no symbol (or an integer "
                          f"that looks like one); `--pins` proposes a name")
    for kind, n in sorted(w.undeclared):
        if kind == "data":
            head.append(f"extern char {n}[];")
        elif n in later:
            # Defined further down in this file: a prototype of its own type.
            ftype, storage = later[n]
            proto = ftype.replace("(", f"{n}(", 1)
            head.append(("static " if storage == "static" else "") + proto + ";")
        else:
            w.problems.append(f"{n}: a function no prototype declares; add one to functions.h")
    return head + out, defined, w.problems, pins(w)


def pins(w):
    """Symbol-file lines for the image addresses the initialisers hold that
    no symbol names: a string is named after its text."""
    out, used = [], set(w.by_name)
    image = w.images[0][1]
    for v in sorted(w.unnamed):
        raw = image.bytes(v, min(64, w.image_end - v)) or b""
        text = raw.split(b"\0", 1)[0]
        name, attr = f"D_{v:08X}", ""
        if text and len(text) < len(raw) and all(32 <= c < 127 or c in (9, 10, 13) for c in text):
            word = re.sub(r"[^A-Za-z0-9]+", "_", text.decode("latin-1")).strip("_")[:24]
            name = f"str_{word}" if word else f"str_{v:08X}"
            attr = " // type:asciz"
        if name in used:
            name = f"{name}_{v:08X}"
        used.add(name)
        out.append(f"{name} = 0x{v:08X};{attr}")
    return out


def object_align(t):
    """Where cc1 starts an object of this type: arrays and records on a word
    boundary (the MIPS DATA_ALIGNMENT), scalars on their size."""
    return 4 if t.kind in ("array", "record") else min(t.size, 4) or 1


def raw_object(name, addr, size):
    """(Type, declaration text) for bytes no declaration types."""
    if addr % 4 == 0 and size % 4 == 0:
        n = size // 4
        t = Type("array", size, elem=Type("int", 4, signed=False), count=n)
        if n == 1:
            return Type("int", 4, signed=False), f"unsigned int {name}"
        return t, f"unsigned int {name}[{n}]"
    t = Type("array", size, elem=Type("int", 1, signed=False), count=size)
    return t, f"unsigned char {name}[{size}]"


def _set_spellings(t, spelled, types):
    """Give each pointer leaf the spelling its cast needs."""
    if t.kind == "ptr":
        if t.spelling is None:
            t.spelling = (t.pointee + " *") if t.pointee else None
    elif t.kind == "array":
        _set_spellings(t.elem, spelled, types)
    elif t.kind == "record":
        for _, _, ft in t.fields:
            _set_spellings(ft, spelled, types)


def _declarator(spelled, name, t):
    m = re.match(r"^(.*?)\s*((?:\[[^\]]*\])*)$", spelled)
    dims = m.group(2)
    if t.kind == "array" and re.search(r"\[\s*\]", dims):
        dims = re.sub(r"\[\s*\]", f"[{t.count}]", dims, count=1)
    base = m.group(1)
    sep = "" if base.endswith("*") else " "
    return f"{base}{sep}{name}{dims}"


# ------------------------------------------------------------------ writing

FIRST_FUNCTION = re.compile(r"^(INCLUDE_ASM|INCLUDE_REGION_ASM)\b|^[A-Za-z_][\w\s\*]*\((?:[^;]*$|[^;{]*\)\s*\{)")


def insertion_line(lines):
    """Index of the line the definitions go above: the first function (or
    stub) of the file, with the comment above it; or, when that function is
    inside a preprocessor conditional (crt0's `#ifndef REGION_JPN`), the
    outermost open `#if` and the comment above that."""
    depth = 0
    conds = []                               # lines of the open #if's

    def comment_above(k):
        while k > 0:
            above = lines[k - 1].strip()
            if above.endswith("*/"):
                # Up to the line that opens the comment.
                k -= 1
                while k > 0 and "/*" not in lines[k]:
                    k -= 1
            elif above.startswith("//"):
                k -= 1
            else:
                break
        return k

    alt = []                                 # per open #if: in an #elif/#else branch
    for i, line in enumerate(lines):
        s = line.strip()
        if re.match(r"#\s*if", s):
            conds.append(i)
            alt.append(False)
        elif re.match(r"#\s*(elif|else)\b", s) and alt:
            alt[-1] = True
        elif re.match(r"#\s*endif", s) and conds:
            conds.pop()
            alt.pop()
        if depth == 0 and FIRST_FUNCTION.match(line) and \
                not s.startswith(("typedef", "struct", "union", "enum", "extern", "#")):
            # A definition: its `{` comes before any blank line (an old-style
            # one has its parameter declarations in between).
            j = i
            opens = lambda l: l.rstrip().endswith("{") or re.search(r"\)\s*\{", l)
            while j < len(lines) and lines[j].strip() and not opens(lines[j]):
                j += 1
            if line.startswith("INCLUDE") or (j < len(lines) and opens(lines[j])):
                return comment_above(conds[0] if conds else i)
        # Braces count in the first branch of a conditional only: the others
        # repeat its definitions for other releases.
        # A brace inside a literal (a Shift-JIS byte) is not one.
        if not any(alt):
            code = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "\"\"", line)
            depth += code.count("{") - code.count("}")
    return len(lines)


def write_unit(prog, unit, block):
    path = os.path.join(REPO, SRC[prog], unit + ".c")
    # The unit is read and written byte for byte (latin-1); text from the
    # header (a carried comment) is UTF-8, so it goes in as its bytes.
    block = [l.encode("utf-8").decode("latin-1") for l in block]
    lines = read_text(path, encoding="latin-1").split("\n")
    # A range that continues the unit's definitions (the same section, ending
    # where this starts) goes under their heading, which takes the new end.
    m = re.match(r"/\* (\w+)'s (\.\w+), 0x([0-9A-F]{8})-0x([0-9A-F]{8})\. \*/$", block[0])
    if m:
        head = f"/* {m.group(1)}'s {m.group(2)}, 0x"
        for j, line in enumerate(lines):
            if line.startswith(head) and line.endswith(f"-0x{m.group(3)}. */"):
                lines[j] = line[:-len(f"{m.group(3)}. */")] + f"{m.group(4)}. */"
                block = block[1:]
                break
    k = insertion_line(lines)
    new = lines[:k] + block + [""] + lines[k:]
    write_text(path, "\n".join(new), encoding="latin-1")


def other_users(prog, name, unit):
    pat = re.compile(r"\b%s\b" % re.escape(name))
    out = []
    for f in sorted(glob.glob(os.path.join(REPO, SRC[prog], "*.c"))):
        if os.path.basename(f) == unit + ".c":
            continue
        if pat.search(COMMENT.sub(" ", read_text(f, encoding="latin-1"))):
            out.append(os.path.basename(f))
    return out


def header_comment(lines, i):
    """The index of the first line of the comment directly above line i (no
    blank line between), or i if there is none. Only whole-line comments
    count: a `/* ... */` block that starts its line, or a run of `//` lines."""
    k = i
    if k > 0 and lines[k - 1].strip().endswith("*/"):
        j = k - 1
        while j > 0 and "/*" not in lines[j]:
            j -= 1
        if lines[j].strip().startswith("/*"):
            return j
        return k
    while k > 0 and lines[k - 1].strip().startswith("//"):
        k -= 1
    return k


def with_comments(block, comments):
    """The definition block with each carried header comment put above its
    object's definition."""
    out = []
    for line in block:
        for name, text in comments.items():
            if not line[:1].isspace() and \
                    re.search(r"\b%s\b(\s*\[[^\]]*\])*\s*(=|;)" % re.escape(name), line):
                out.extend(text)
                comments = {n: t for n, t in comments.items() if n != name}
                break
        out.append(line)
    return out


def write_header(prog, unit, defined, comments=None):
    """Drop the header lines of the names only this unit uses; make the
    others `extern`, each in the header of globals that declares it.
    Returns (removed, kept). Given a dict `comments`, a whole-line comment
    directly above a dropped line goes with it, into `comments` {name:
    lines}."""
    all_lines, found = program_decls(prog)
    removed, kept = [], []
    drops = collections.defaultdict(set)
    for name in defined:
        if name not in found:
            continue
        h, i, m = found[name]
        lines = all_lines[h]
        if other_users(prog, name, unit):
            kept.append(name)
            if not m.group("ext"):
                indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
                lines[i] = indent + "extern " + lines[i].lstrip()
                drops.setdefault(h, set())      # written again
        else:
            removed.append(name)
            drops[h].add(i)
    if comments is not None:
        for name in removed:
            h, i, _ = found[name]
            lines = all_lines[h]
            c = header_comment(lines, i)
            if c < i and comment_goes(lines, i, drops[h]):
                drops[h].update(range(c, i))
                comments[name] = lines[c:i]
    for h, drop in drops.items():
        write_text(os.path.join(REPO, h),
                   "\n".join(l for i, l in enumerate(all_lines[h]) if i not in drop))
    return removed, kept


def comment_goes(lines, i, drop):
    """Whether the comment above line i is about objects that all leave the
    header: every declaration from line i to the next blank line or comment
    is dropped. A comment over a group some of which stays, stays."""
    k = i
    while k < len(lines) and lines[k].strip() and \
            not lines[k].strip().startswith(("/*", "//", "#")):
        if k not in drop:
            return False
        k += 1
    return True


SUBSEG = re.compile(r"^(\s*)- \[(0x[0-9A-Fa-f]+),\s*([.\w]+)(?:,\s*(\w+))?\]\s*$")
SUBSEG_DICT = re.compile(r"^(\s*)- \{\s*start:\s*(0x[0-9A-Fa-f]+),\s*type:\s*([.\w]+)(?:,\s*name:\s*(\w+))?.*\}\s*$")


def subsegment_line(indent, off, section, unit):
    """A C file's piece of the data. `.data` is the list form; another
    section is placed among the `.data` entries in the order written
    (splat's linker_section_order), since the raw splits after it are
    `data` and the script would otherwise group the sections apart."""
    if section == ".data":
        return f"{indent}- [0x{off:X}, {section}, {unit}]"
    return (f"{indent}- {{start: 0x{off:X}, type: {section}, name: {unit}, "
            f"linker_section_order: .data}}")


def write_yaml(path, unit, start, end, section, load):
    """Give start..end to the unit: the raw `data` subsegment that holds the
    range becomes [start, <section>, unit], with a raw one before it if it
    began earlier and a raw one at `end` if it went on. Returns an error
    text, or None."""
    lines = read_text(path).split("\n")
    s_off, e_off = start - load, end - load
    subs = []                                # (line index, offset, type, name, indent)
    for i, line in enumerate(lines):
        m = SUBSEG.match(line) or SUBSEG_DICT.match(line)
        if m:
            subs.append((i, int(m.group(2), 16), m.group(3), m.group(4), m.group(1)))
            continue
        m = re.match(r"^(\s*)- \[(0x[0-9A-Fa-f]+)\]\s*$", line)
        if m:
            subs.append((i, int(m.group(2), 16), None, None, m.group(1)))
    for k, (i, off, kind, name, ind) in enumerate(subs[:-1]):
        nxt = subs[k + 1][1]
        if not (off <= s_off < nxt):
            continue
        if kind != "data" or name:
            return f"0x{s_off:X} is in `{lines[i].strip()}`, not in a raw data split"
        if e_off > nxt:
            return f"the range ends at 0x{e_off:X}, past the raw split's end 0x{nxt:X}"
        new = []
        if off < s_off:
            new.append(lines[i])
        prev = subs[k - 1] if k else None
        if not (off == s_off and prev and prev[2] == section and prev[3] == unit):
            new.append(subsegment_line(ind, s_off, section, unit))
        # else the unit's piece just before goes on: it takes the range.
        if e_off < nxt:
            new.append(f"{ind}- [0x{e_off:X}, data]")
        lines[i:i + 1] = new
        write_text(path, "\n".join(lines))
        return None
    return f"no subsegment holds 0x{s_off:X}"


def reference_only_block(prog, unit, block, defined):
    """The definitions for the reference release alone: the other releases see the objects as
    `extern` (the header lines that --write removes) and assemble the range
    from their own images (`raw` in config/<region>/regionmap.txt)."""
    lines, decls = program_decls(prog)
    externs = []
    for name in defined:
        if name in decls and not other_users(prog, name, unit):
            h, i, _ = decls[name]
            text = lines[h][i].strip()
            externs.append(text if text.startswith("extern") else "extern " + text)
    return ([f"#ifdef {P.region_macro(REF)} /* REGION(data): defined for {REF.upper()} only; the other releases "
             "differ here and keep the range as assembly */"] + block +
            ["#else"] + externs + ["#endif"])


C_ESCAPES = {7: "\\a", 8: "\\b", 9: "\\t", 10: "\\n", 11: "\\v", 12: "\\f", 13: "\\r",
             34: '\\"', 92: "\\\\"}


def c_literal(text):
    """A C string literal for bytes (no NUL inside). A byte outside ASCII is
    an octal escape, which cannot run into the character after it."""
    out = []
    for c in text:
        out.append(C_ESCAPES.get(c) or (chr(c) if 32 <= c < 127 else "\\%03o" % c))
    return '"' + "".join(out) + '"'


def string_objects(image, by_addr, start, end, is_string=None):
    """[(name, literal)] for the symbols of start..end when each is one
    NUL-terminated string followed only by zeros; (None, reasons) if not.
    With is_string (a name -> bool test), a range that also holds other
    objects: the symbols it rejects are skipped, and the second value lists
    them instead of the reasons."""
    addrs = sorted(a for a in by_addr if start <= a < end)
    out, bad = [], []
    if is_string is not None:
        for i, a in enumerate(addrs):
            name = sorted(by_addr[a])[0]
            nxt = addrs[i + 1] if i + 1 < len(addrs) else end
            one, _ = string_objects(image, {a: by_addr[a]}, a, nxt)
            if one and is_string(name):
                out += one
            else:
                bad.append(name)
        return out, bad
    if not addrs or addrs[0] != start:
        bad.append(f"0x{start:08X}: no symbol at the start of the range")
    for i, a in enumerate(addrs):
        nxt = addrs[i + 1] if i + 1 < len(addrs) else end
        raw = image.bytes(a, nxt - a)
        text, _, rest = raw.partition(b"\0")
        name = sorted(by_addr[a])[0]
        if len(text) == len(raw) or any(rest):
            bad.append(f"{name}: not one NUL-terminated string")
        elif len(raw) - len(text) > 4 + 4:
            bad.append(f"{name}: {len(raw) - len(text)} zero bytes after the text")
        else:
            out.append((name, c_literal(text)))
    return (None, bad) if bad else (out, [])


def literals_in(text, strings):
    """C text with each name of `strings` replaced by its literal, outside
    comments. Returns (text, {name: uses})."""
    uses = {}
    pieces, pos = [], 0
    for m in list(COMMENT.finditer(text)) + [None]:
        code = text[pos:m.start()] if m else text[pos:]
        for name, lit in strings:
            # A declaration of the name in the unit goes with the name.
            code = re.sub(r"(?m)^[ \t]*extern\b[^;\n]*\b%s\b\s*(?:\[[^\]]*\])?\s*;[ \t]*\n"
                          % re.escape(name), "", code)
            code, n = re.subn(r"\b%s\b" % re.escape(name), lambda _: lit, code)
            uses[name] = uses.get(name, 0) + n
        pieces.append(code)
        if m:
            pieces.append(m.group(0))
            pos = m.end()
    return "".join(pieces), uses


def write_rodata_yaml(path, unit, start, end, load):
    """Give the read-only range start..end to the unit: cut from the raw
    `rodata` split that holds it and joined to the unit's `.rodata` piece
    when that is next to it (a file has one `.rodata` section)."""
    lines = read_text(path).split("\n")
    s_off, e_off = start - load, end - load
    subs = []
    for i, line in enumerate(lines):
        m = SUBSEG.match(line) or re.match(r"^(\s*)- \[(0x[0-9A-Fa-f]+)()()\]\s*$", line)
        if m:
            subs.append((i, int(m.group(2), 16), m.group(3) or None, m.group(4) or None, m.group(1)))
    for k, (i, off, kind, name, ind) in enumerate(subs[:-1]):
        nxt_i, nxt, nkind, nname, _ = subs[k + 1]
        if not (off <= s_off < nxt):
            continue
        if kind != "rodata" or name:
            return f"0x{s_off:X} is in `{lines[i].strip()}`, not in a raw rodata split"
        if e_off > nxt:
            return f"the range ends at 0x{e_off:X}, past the raw split's end 0x{nxt:X}"
        prev = subs[k - 1] if k else None
        joins_before = off == s_off and prev and prev[2] == ".rodata" and prev[3] == unit
        joins_after = e_off == nxt and nkind == ".rodata" and nname == unit
        new = []
        if off < s_off:
            new.append(lines[i])
        if not joins_before:
            new.append(f"{ind}- [0x{s_off:X}, .rodata, {unit}]")
        if e_off < nxt:
            new.append(f"{ind}- [0x{e_off:X}, rodata]")
        if joins_after:
            del lines[nxt_i]                 # the unit's piece now starts earlier
        lines[i:i + 1] = new
        write_text(path, "\n".join(lines))
        return None
    return f"no subsegment holds 0x{s_off:X}"


def strings_yaml(path, unit, start, end, load, section):
    """Give a range of strings to the unit: its `.rodata`, or with section
    ".sdata" its small data, cut from the raw `data` split and joined to
    the unit's `.sdata` piece just before."""
    if section == ".sdata":
        return write_yaml(path, unit, start, end, section, load)
    return write_rodata_yaml(path, unit, start, end, load)


def release_string(image, addr):
    """The NUL-terminated bytes at addr in a release's image, or None."""
    if addr is None:
        return None
    o = addr - image.load
    if o < 0 or o >= len(image.data):
        return None
    e = image.data.find(b"\0", o)
    return None if e < 0 else bytes(image.data[o:e])


def regional_literals(strings, images, by_name):
    """[(name, literal)] with each string the releases change written with
    the region macro that fits (`USA_FRA_GER("TARGET AIR ", ...)`), and the
    problems: a release whose mapping finds no address keeps USA's text."""
    out, problems = [], []
    for name, lit in strings:
        addr = by_name[name][0]
        vals = []
        for region, image, amap in images:
            try:
                there = amap(addr)
            except (KeyError, TypeError):
                there = None
            vals.append((region, release_string(image, there)))
        missing = [r for r, v in vals if v is None]
        if missing:
            problems.append(f"{name}: no address in {' '.join(missing)}; written as USA's")
        distinct = {v for _, v in vals if v is not None}
        if len(distinct) > 1:
            lit, problem = region_choice(vals, c_literal)
            if problem:
                problems.append(f"{name}: {problem}")
        out.append((name, lit))
    return out, problems


def char_array_names(prog, unit):
    """The names the unit's C or the program's header declares as char
    arrays (`char NAME[]`, `extern char NAME[8]`): the strings a range of
    mixed objects may hold."""
    text = read_text(os.path.join(REPO, SRC[prog], unit + ".c"), encoding="latin-1")
    for h in HEADERS[prog]:
        if os.path.exists(os.path.join(REPO, h)):
            text += read_text(os.path.join(REPO, h), encoding="latin-1")
    return set(re.findall(r"\bchar\s+(\w+)\s*\[[^\]]*\]\s*;", text))


def strings_to_literals(prog, unit, start, end, write, section=".rodata", mixed=False):
    """The strings of start..end, which the unit's C reaches by name, as
    literals where they are used; their header lines go, and the range
    becomes the unit's `.rodata` in the yaml (its `.sdata` with section
    ".sdata": a -G8 unit's literals of at most 8 bytes). The build must then
    agree: literals come out in the order of the functions that first use
    them. With mixed, the range may hold other objects (constants, small
    variables): only the symbols the C declares as char arrays are taken,
    the others are listed, and the yaml is left to be cut by hand."""
    import regions as regs
    by_addr, by_name = elf_symbols(prog)
    usa = regs.Build(REF, prog)
    test = None
    if mixed:
        arrays = char_array_names(prog, unit)
        test = arrays.__contains__
    strings, bad = string_objects(Image(usa.load, usa.image), by_addr, start, end, test)
    if strings is None:
        sys.exit("\n".join(["not only strings; nothing written:"] + bad))
    if mixed and bad:
        print("left (not declared as a char array): " + " ".join(bad))
    strings, problems = regional_literals(strings, release_images(prog, usa, by_addr), by_name)
    for problem in problems:
        print("check: " + problem)
    path = os.path.join(REPO, SRC[prog], unit + ".c")
    text, uses = literals_in(read_text(path, encoding="latin-1"), strings)
    status = 0
    for name, lit in strings:
        others = other_users(prog, name, unit)
        note = "" if uses[name] else "  (not used in the unit: its bytes would be missing)"
        if others:
            note += f"  (also used in {' '.join(others)})"
        if not uses[name] or others:
            status = 1
        print(f"{name:<32} {uses[name]} use(s)  {lit}{note}")
    if status:
        sys.exit("nothing written: every string must be used in this unit and no other")
    if write:
        err = None if mixed else strings_yaml(os.path.join(REPO, "config", REF, f"{prog}.yaml"),
                                              unit, start, end, usa.load, section)
        if err:
            sys.exit(err)
        write_text(path, text, encoding="latin-1")
        removed, _ = write_header(prog, unit, [n for n, _ in strings])
        print(f"{SRC[prog]}/{unit}.c: {len(strings)} string(s) written as literals; "
              f"headers of globals: {len(removed)} line(s) removed", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ every release

def _subsegments(prog, region):
    """[(offset, type, name)] of a release's yaml, in order, and the load address."""
    import yaml
    with open(os.path.join(REPO, "config", region, f"{prog}.yaml")) as f:
        cfg = yaml.safe_load(f)
    seg = [s for s in cfg["segments"] if isinstance(s, dict) and s.get("name") == prog][0]
    out = []
    for e in seg["subsegments"]:
        if isinstance(e, dict):
            n = e.get("name")
            out.append((e["start"], e.get("type"), None if n is None else str(n)))
        else:
            # A unit named by its offset in hex digits alone (62720) is an
            # int to YAML.
            out.append((e[0], e[1] if len(e) > 1 else None, str(e[2]) if len(e) > 2 else None))
    return out, seg["vram"]


def unit_piece(prog, region, unit, section):
    """(start, end, [(lo, hi)]) in a release: the addresses of the unit's
    piece of `section`, found at the position USA's has in the yaml (tools/
    regionmap.py keeps the order), and the spans of the read-only and small
    data, where a string a table points to is a literal."""
    usa, _ = _subsegments(prog, REF)
    here, load = _subsegments(prog, region)
    if len(usa) != len(here):
        sys.exit(f"config/{region}/{prog}.yaml has {len(here)} subsegments, USA's {len(usa)}: "
                 f"run tools/regionmap.py {region} --write")
    hits = [i for i, (_, t, n) in enumerate(usa) if n == unit and t == section]
    if len(hits) != 1:
        sys.exit(f"{unit}: {len(hits)} {section} pieces in config/{REF}/{prog}.yaml")
    i = hits[0]
    code = min(o for o, t, _ in here if t in ("c", "asm", "hasm"))
    small = min([o for o, t, _ in here if t == ".sdata"] or [here[-1][0]])
    spans = []
    for (o, t, n), nxt in zip(here, here[1:]):
        # A string is a literal where it lies in a raw piece of the read-only
        # or small data, or in this unit's own (one the C already emits).
        if (o < code or o >= small) and (t in ("rodata", "data") or
                                         (n == unit and t in (".rodata", ".sdata"))):
            spans.append((load + o, load + nxt[0]))
    return load + here[i][0], load + here[i + 1][0], spans


DEF_NAME = re.compile(r"(\w+)(?:\s*\[[^\]]*\])*(?: __attribute__\(\(section\(\"\.data\"\)\)\))? = ")


def release_objects(prog, unit, region, section):
    """([(name, text)], externs, problems) for one release's piece of the
    unit, from that release's image, ELF and view of the declarations."""
    import regions as regs
    start, end, spans = unit_piece(prog, region, unit, section)
    path = os.path.join(SRC[prog], unit + ".c")
    text = read_text(os.path.join(REPO, path), encoding="latin-1").split("\n")
    variables, typedefs, functions = clang_unit(path, head=insertion_line(text), region=region)
    if region != REF:
        # An array this release sees unsized has the size USA's definition gives.
        for n, v in clang_unit(path, head=insertion_line(text))[0].items():
            if n in variables and variables[n][0].endswith("[]") and not v[0].endswith("[]"):
                variables[n] = v
    types = unit_types(path, variables, typedefs)
    by_addr, by_name = elf_symbols(prog, region)
    b = regs.Build(region, prog)
    w = Writer(types, [(region, Image(b.load, b.image), lambda a: a)], by_addr, by_name,
               variables, functions, (b.load, b.end))
    w.later = clang_unit(path, region=region)[2]
    w.literal_spans = spans
    hdecls = all_header_decls(prog)
    small = 0
    if section == ".data":
        import batch
        if f"{prog}/{unit}" in batch.gp_units():
            small = 8
    lines, _, problems, _ = lay_out(w, types, hdecls, unit, start, end, {}, small)
    objects, externs, tag = [], [], None
    for line in lines:
        if line == SECTION_TAG:
            tag = line
            continue
        m = DEF_NAME.search(line.split("\n", 1)[0])
        if m is None:
            externs.append(line)
            continue
        objects.append((m.group(1), (tag + "\n" if tag else "") + line))
        tag = None
    problems = [p for p in problems if "declared in" not in p]
    return objects, externs, [f"{region}: {p}" for p in problems]


def region_condition(group):
    """The preprocessor condition that is true in exactly the releases of group."""
    g = set(group)
    parts = []
    for macro, members in P.macro_groups():
        if members <= g:
            parts.append(f"defined({macro})")
            g -= members
    parts += [f"defined({P.region_macro(r)})" for r in REGIONS if r in g]
    return " || ".join(parts)


def _one_item(line):
    """The single initialiser a line holds (`    x,`), or None."""
    m = re.match(r"^\s+(.*),$", line)
    if not m or "," in re.sub(r'"(?:[^"\\]|\\.)*"', "S", m.group(1)):
        return None
    return m.group(1)


def merge_object(name, texts, everywhere):
    """[(condition or None or "else", text)] for one object from {region: text}: one definition where the
    releases agree, a region macro on each element that differs when one
    fits, else one definition per group of releases under #if. everywhere:
    the releases compared; an object some lack is under #if as a whole."""
    have = [r for r in everywhere if r in texts]
    groups = collections.OrderedDict()
    for r in have:
        groups.setdefault(texts[r], []).append(r)
    body = None
    if len(groups) == 1:
        body = [texts[have[0]]]
    elif len(have) == len(everywhere) and len({t.count("\n") for t in groups}) == 1:
        rows = [texts[r].split("\n") for r in have]
        out = []
        for row in zip(*rows):
            if len(set(row)) == 1:
                out.append(row[0])
                continue
            items = [_one_item(x) for x in row]
            choice, problem = (None, True) if None in items else \
                region_choice(list(zip(have, items)), lambda x: x)
            if problem:
                out = None
                break
            out.append(re.match(r"^\s*", row[0]).group(0) + choice + ",")
        if out is not None:
            body = ["\n".join(out)]
    if body is not None:
        return [(None if len(have) == len(everywhere) else region_condition(have), body[0])]
    order = sorted(groups.items(), key=lambda kv: REF in kv[1])   # the reference's group is the #else
    out = []
    for i, (text, rs) in enumerate(order):
        last = i == len(order) - 1 and len(have) == len(everywhere)
        out.append(("else" if last else region_condition(rs), text))
    return out


def conditional_lines(merged):
    """C lines from [[(condition, text)]], one list per object in link
    order: consecutive objects with the same conditions share one #if."""
    out, i = [], 0
    while i < len(merged):
        conds = [c for c, _ in merged[i]]
        j = i
        while j < len(merged) and [c for c, _ in merged[j]] == conds:
            j += 1
        if conds == [None]:
            out += [m[0][1] for m in merged[i:j]]
        else:
            for k, c in enumerate(conds):
                out.append("#else" if c == "else" else ("#if " if k == 0 else "#elif ") + c)
                out += [m[k][1] for m in merged[i:j]]
            out.append("#endif")
        i = j
    return out


def merge_releases(per_region):
    """One block of C from {region: [(name, text)]}: the objects in link
    order (which must agree between the releases that have both of a pair),
    each through merge_object."""
    order = []
    for r in per_region:
        prev = None
        for name, _ in per_region[r]:
            if name not in order:
                order.insert(order.index(prev) + 1 if prev else 0, name)
            prev = name
    problems = []
    for r in per_region:
        names = [n for n, _ in per_region[r]]
        if names != [n for n in order if n in names]:
            problems.append(f"{r}: its objects are in another order than the merged block")
    merged = []
    for name in order:
        texts = {r: dict(per_region[r])[name] for r in per_region if name in dict(per_region[r])}
        merged.append(merge_object(name, texts, list(per_region)))
    return conditional_lines(merged), problems


REGION_BLOCK = f"#ifdef {P.region_macro(REF)} /* REGION(data):"


def all_releases(prog, unit, section, write):
    """--releases: the unit's piece of `section` defined for every release
    from each one's own image, merged into one block."""
    per_region, externs, problems = collections.OrderedDict(), [], []
    for r in REGIONS:
        if not os.path.exists(os.path.join(REPO, "build", r, f"{prog}.elf")):
            continue
        per_region[r], ext, probs = release_objects(prog, unit, r, section)
        externs += [e for e in ext if e not in externs]
        problems += probs
    block, probs = merge_releases(per_region)
    problems += probs
    start, end, _ = unit_piece(prog, REF, unit, section)
    block = [f"/* {unit}'s {section}, 0x{start:08X}-0x{end:08X} in {REF.upper()}. */"] + externs + block
    path = os.path.join(REPO, SRC[prog], unit + ".c")
    lines = read_text(path, encoding="latin-1").split("\n")
    at = [i for i, l in enumerate(lines) if l.startswith(REGION_BLOCK)]
    if not write or len(at) != 1:
        print("\n".join(block))
        if write:
            problems.append(f"{len(at)} REGION(data) blocks in the unit: place the block by hand")
    else:
        depth, j = 0, at[0]
        while True:
            if lines[j].startswith("#if"):
                depth += 1
            elif lines[j].startswith("#endif"):
                depth -= 1
                if depth == 0:
                    break
            j += 1
        lines[at[0]:j + 1] = block
        write_text(path, "\n".join(lines), encoding="latin-1")
        print(f"{SRC[prog]}/{unit}.c: the REGION(data) block replaced by {len(block)} lines for "
              f"{' '.join(per_region)}; now the yaml and regionmap.txt (docs/workflow.md)",
              file=sys.stderr)
    for p in problems:
        print("check: " + p, file=sys.stderr)
    return 0


def one_unit(prog, kind):
    """{header: [(name, units)]}: the declarations of `kind` (extern or
    common) in each header of the program's globals that one unit alone
    uses (tools/decls.py)."""
    out = collections.OrderedDict((h, []) for h in HEADERS[prog])
    for h, name, k, cls, users in decls.rows(prog):
        if k == kind and cls == "one unit":
            out.setdefault(h, []).append((name, users))
    return out


def move_commons(prog, write):
    """Move each common (`int x;`, no extern) that one unit alone uses from
    the program's headers of globals into that unit, as the same line.
    Nothing in the build changes: it is the same `.comm`, which the linker
    still places at the address the split data or the linker script gives
    the name."""
    by_unit = collections.OrderedDict()
    kept = {}
    for h, found in one_unit(prog, "common").items():
        if not found:
            continue
        lines, hdecls = header_decls(os.path.join(REPO, h))
        drop = set()
        for name, users in found:
            if name not in hdecls:
                continue
            i, _ = hdecls[name]
            unit = os.path.basename(users[0])[:-2]
            by_unit.setdefault(unit, []).append((h, i, lines[i].strip()))
            drop.add(i)
        if drop:
            kept[h] = [l for i, l in enumerate(lines) if i not in drop]
    for unit, items in by_unit.items():
        block = [f"/* {unit}'s uninitialised data: commons, which the linker places. */"] + \
                [text for _, _, text in sorted(items)]
        if write:
            write_unit(prog, unit, block)
        else:
            print("\n".join([f"// {SRC[prog]}/{unit}.c"] + block + [""]))
    if write:
        for h, lines in kept.items():
            write_text(os.path.join(REPO, h), "\n".join(lines))
        print(f"{sum(len(v) for v in by_unit.values())} common(s) moved into "
              f"{len(by_unit)} unit(s)", file=sys.stderr)
    return 0


include_end = decls.include_end


def guarded(lines):
    """The indexes of the header lines inside an `#if` other than the
    include guard (`#ifndef X_H`)."""
    out, stack = set(), []
    for i, line in enumerate(lines):
        s = line.strip()
        if re.match(r"#\s*if", s):
            stack.append(not re.match(r"#\s*ifndef\s+\w+_H\b", s))
        elif re.match(r"#\s*endif", s) and stack:
            stack.pop()
        elif any(stack):
            out.add(i)
    return out


TAG_COMMENT = re.compile(r"^(/\*|//)\s*(ALIAS|PROTO|FAKE\(\w+\))\b")


def _is_decl(line):
    s = line.strip()
    return bool(s) and not s.startswith(("/*", "//", "#", "*")) and not s.endswith("*/")


def plan_decls(lines, moves):
    """moves: {header line index: unit}. Returns (the header's lines without
    the moved ones, {unit: [lines to add]}): each declaration goes with the
    comment directly above its group (the declarations up to a blank line or
    comment) when the whole group leaves; a group spread over several units
    gives each of them the comment. A tag comment is copied with a line that
    leaves its group."""
    drop = set(moves)
    blocks = collections.OrderedDict()
    gone, seen = set(), set()
    last = {}                          # unit: (group start, whether commented)
    for i in sorted(moves):
        k = i
        while k > 0 and _is_decl(lines[k - 1]):
            k -= 1
        c = header_comment(lines, k)
        text = []
        goes = c < k and comment_goes(lines, k, drop)
        # A tag comment (ALIAS, FAKE, PROTO: docs/tags.md) marks each line of
        # its group, so a line that leaves takes a copy when others stay.
        if goes or (c < k and TAG_COMMENT.match(lines[c].strip())):
            if goes:
                gone.update(range(c, k))
            if (c, moves[i]) not in seen:
                seen.add((c, moves[i]))
                text = lines[c:k]
        block = blocks.setdefault(moves[i], [])
        prev = last.get(moves[i])
        commented = (c, moves[i]) in seen
        if block and prev and prev[0] != k and (prev[1] or commented):
            block.append("")             # a commented group stands apart
        last[moves[i]] = (k, commented)
        block.extend(text + [lines[i]])
    kept = [l for j, l in enumerate(lines) if j not in drop and j not in gone]
    return kept, blocks


def add_decls(path, block):
    """Put block (declaration lines) after the unit's #include lines, under
    its heading (decls.heading; appended to the block already there)."""
    block = [l.encode("utf-8").decode("latin-1") for l in block]
    write_text(path, decls.add_unit_decls(read_text(path, encoding="latin-1"), block, path),
               encoding="latin-1")


def move_decls(prog, write):
    """Move each declaration that one unit alone uses from the program's
    headers of globals into that unit (--decls)."""
    found = collections.OrderedDict((h, []) for h in HEADERS[prog])
    for kind in ("extern", "common"):
        for h, got in one_unit(prog, kind).items():
            found[h] += got
    blocks, moved, kept = collections.OrderedDict(), 0, {}
    for h, items in found.items():
        if not items:
            continue
        lines, hdecls = header_decls(os.path.join(REPO, h))
        skip = guarded(lines)
        moves = {}
        for name, users in items:
            if name not in hdecls:
                print(f"{name}: not a one-line declaration in {h}, left", file=sys.stderr)
                continue
            i, _ = hdecls[name]
            if i in skip:
                print(f"{name}: under #if in {h}, left", file=sys.stderr)
                continue
            moves[i] = os.path.basename(users[0])[:-2]
        if not moves:
            continue
        kept[h], got = plan_decls(lines, moves)
        moved += len(moves)
        for unit, block in got.items():
            if unit in blocks:
                blocks[unit].append("")
            blocks.setdefault(unit, []).extend(block)
    for unit, block in blocks.items():
        if write:
            add_decls(os.path.join(REPO, SRC[prog], unit + ".c"), block)
        else:
            print("\n".join([f"// {SRC[prog]}/{unit}.c"] + block + [""]))
    if write:
        for h, lines in kept.items():
            write_text(os.path.join(REPO, h), "\n".join(lines))
        print(f"{moved} declaration(s) moved into {len(blocks)} unit(s)", file=sys.stderr)
    return 0


# ------------------------------------------------------------------ main

def resolve(prog, token):
    try:
        return int(token, 16)
    except ValueError:
        _, by_name = elf_symbols(prog)
        if token not in by_name:
            sys.exit(f"{token}: not an address nor a symbol of build/{REF}/{prog}.elf")
        return by_name[token][0]


def owners(prog, start, end, section=".data"):
    """Print each symbol of start..end with the units that refer to it; the
    range defaults to the writable data after the code, or with section
    ".rodata" to the read-only data before it (the project file's)."""
    import regions as regs
    by_addr, by_name = elf_symbols(prog)
    refs = unit_references(prog)
    if section == ".rodata":
        lo, hi = P.program(prog).rodata
    else:
        usa = regs.Build(REF, prog)
        lo, hi = usa.code_end, usa.load + len(usa.image)
    lo = start if start is not None else lo
    hi = end if end is not None else hi
    for a in sorted(by_addr):
        if lo <= a < hi:
            for n in sorted(by_addr[a]):
                print(f"0x{a:08X}  {n:<32} {' '.join(refs.get(n, [])) or '-'}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 epilog="See the module docstring (tools/datac.py) and "
                                        "docs/workflow.md, \"Moving data into C\".")
    ap.add_argument("-p", "--program", choices=sorted(SRC), default=P.boot.name)
    ap.add_argument("--owners", action="store_true",
                    help="list the symbols of the range with the units that refer to each "
                         "(default range: the writable data; with --section .rodata, the "
                         "read-only data)")
    ap.add_argument("--commons", action="store_true",
                    help="move the commons that one unit alone uses from the headers of "
                         "globals into that unit (with --write; without, print them)")
    ap.add_argument("--decls", action="store_true",
                    help="move every declaration that one unit alone uses (extern or common) "
                         "from the headers of globals into that unit, after its #include "
                         "lines (with --write; without, print them)")
    ap.add_argument("--strings", action="store_true",
                    help="read-only data: write the strings of the range as literals where "
                         "the unit's C names them, and make the range the unit's .rodata")
    ap.add_argument("--mixed", action="store_true",
                    help="with --strings: the range may hold other objects; take only the "
                         "symbols the C declares as char arrays, list the rest, and leave "
                         "the yaml to be cut by hand")
    ap.add_argument("--section", default=".data", choices=[".data", ".sdata", ".rodata"],
                    help="the section the unit's objects are in (default .data; .rodata "
                         "with --owners alone)")
    ap.add_argument("--write", action="store_true",
                    help="file the definitions, the header and the yaml")
    ap.add_argument("--pins", action="store_true",
                    help="print symbol-file lines for the image addresses the data holds "
                         "that have no symbol (rename them, add them to "
                         f"config/{REF}/symbol_addrs*.txt, make split, make, run again)")
    ap.add_argument("--reference-only", "--usa-only", dest="reference_only", action="store_true",
                    help="the fallback when the releases differ beyond a macro: do not "
                         "compare them, and put the definitions under "
                         f"#ifdef {P.region_macro(REF)} "
                         "(tagged REGION(data)) with externs for the others")
    ap.add_argument("--releases", action="store_true",
                    help="UNIT alone: define its piece of the section for every release, "
                         "each from its own image, as one block (region macros, #if); "
                         "strings the tables point to become literals. With --write it "
                         "replaces the unit's REGION(data) block")
    ap.add_argument("args", nargs="*", metavar="UNIT START END")
    args = ap.parse_args(argv)
    prog = args.program
    if args.commons:
        return move_commons(prog, args.write)
    if args.decls:
        return move_decls(prog, args.write)
    if args.owners:
        a = [resolve(prog, x) for x in args.args[-2:]] if len(args.args) >= 2 else [None, None]
        return owners(prog, a[0], a[1], args.section)
    if args.section == ".rodata":
        ap.error("--section .rodata: with --owners only (--strings writes read-only data "
                 "without it; tools/rocut.py places a unit's read-only objects)")
    if args.releases:
        if len(args.args) != 1:
            ap.error("--releases UNIT")
        return all_releases(prog, args.args[0], args.section, args.write)
    if len(args.args) != 3:
        ap.error("UNIT START END")
    unit = args.args[0]
    start, end = resolve(prog, args.args[1]), resolve(prog, args.args[2])
    if not os.path.exists(os.path.join(REPO, SRC[prog], unit + ".c")):
        sys.exit(f"no {SRC[prog]}/{unit}.c")
    if args.strings:
        return strings_to_literals(prog, unit, start, end, args.write,
                                   ".sdata" if args.section == ".sdata" else ".rodata",
                                   mixed=args.mixed)
    lines, defined, problems, pin_lines = plan(prog, unit, start, end, args.section,
                                               regions=[] if args.reference_only else None)
    if args.pins:
        print("\n".join(pin_lines))
        return 0
    block = [f"/* {unit}'s {args.section}, 0x{start:08X}-0x{end:08X}. */"] + lines
    if args.reference_only:
        block = reference_only_block(prog, unit, block, defined)
    if not args.write:
        print("\n".join(block))
    else:
        import regions as regs
        err = write_yaml(os.path.join(REPO, "config", REF, f"{prog}.yaml"), unit, start, end,
                         args.section, regs.Build(REF, prog).load)
        if err:
            sys.exit(err)
        comments = {}
        removed, kept = write_header(prog, unit, defined, comments)
        write_unit(prog, unit, with_comments(block, comments))
        if comments:
            print(f"carried the header comment of {' '.join(comments)}; check that each "
                  f"is about that object alone", file=sys.stderr)
        print(f"{SRC[prog]}/{unit}.c: {len(defined)} object(s) defined, "
              f"{end - start} bytes; headers of globals: {len(removed)} line(s) removed, "
              f"{len(kept)} kept as extern ({' '.join(kept) or 'none'})", file=sys.stderr)
    if args.reference_only:
        import regions as regs
        off = start - regs.Build(REF, prog).load
        print(f"each other release keeps the range as assembly: add `raw {prog} 0x{off:X}` to "
              f"its config/<region>/regionmap.txt", file=sys.stderr)
    for p in problems:
        print("check: " + p, file=sys.stderr)
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
