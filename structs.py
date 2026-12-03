#!/usr/bin/env python3
"""Recover structs from the C that is already written.

tools/dataref.py reads the assembly and maps how data symbols, and pointers
loaded from them, are accessed. This reads the C: once a function is in C its
record accesses are spelled as raw offsets off parameters and locals
(`*(short *)(p + 0x1C)`, `((int *)p)[3]`), and this tool maps those, turns
them into fields of a struct, and finds structs defined twice.

    tools/structs.py offsets src/dat00/flt_main.c              # raw accesses, by function and base
    tools/structs.py offsets FILE --func F --base p        # one function's p
    tools/structs.py offsets FILE --base p --merge         # one table for p across the file
    tools/structs.py offsets FILE --base p --merge --propose Actor   # a typedef from it
    tools/structs.py layout CdldRequest -p dat00           # offsets and sizes of a struct's fields
    tools/structs.py retype FILE --type Actor --base p [--func F ...] [--declare] [--dry-run]
    tools/structs.py dups [--layout]                       # structs defined twice, or the same shape twice

The C is read by the host clang (the Makefile's syntax pass: mipsel target,
gnu89, -Iinclude), from its JSON AST and its record-layout dump, so types,
sizes and offsets are the compiler's, not a regex's guess.

offsets lists, per function and per base expression, every access whose
address is a cast pointer, constant arithmetic or a constant subscript off
that base, with the byte offset, the width, the type read or written, and
whether it is a load, a store, a read-modify-write or an address taken.
Indexed accesses (a variable subscript through a cast) are listed with their
stride. Field accesses (`p->f`, `((T *)p)->f`) are listed too, so a merged
table shows what is already named. Accesses inside a macro expansion are left
out. --merge folds one base across functions (pick it with --base; the base
is matched by its source text, so `p` in two functions is the same base only
if it means the same thing: check). --propose writes a typedef from the
merged table in the house style (fXX fields, padXX gaps, a comment where the
widths or types disagree).

layout prints a struct's fields with their offsets and sizes as clang lays
them out for the R3000 (the same as GCC 2.7.2's for the plain structs used
here), from the headers of a program (-p) or of one C file (--file).

retype rewrites the accesses off the chosen bases (--base, by source text,
in --func or every function) to fields of --type: an access whose offset
lands on a field of the same width and type becomes `((T *)p)->field` (or
`p->field` where p is already a T *); an array element becomes
`->field[k]`, a field of a nested record `->a.b`. With --declare, a parameter
or local whose every use was rewritten is declared T * instead, and its
casts dropped. Each change is then checked against the period compiler:
the unit is compiled through cpp, cc1 and maspsx (make's own rule) and its
assembly compared with the assembly before. All the changes are tried at
once; if the assembly differs, function by function, and in a function that
still differs, access by access, keeping each that leaves the assembly
unchanged (--max-compiles bounds the work). What could not be kept is
listed: it is a steering form (tag it, docs/tags.md) or a sign the field's
type is wrong. The unit's assembly being identical means its object is; run
make before landing anyway. --dry-run lists the rewrites without writing or
compiling.

dups reads every struct typedef and tagged struct definition in include/
and src/ (by text; they are plain), a tag keyed `struct T` since tags are a
namespace of their own, and lists the names defined in more than one place,
marking those whose bodies differ, and the field-type shapes that appear
under more than one name (each definition once). --layout compares byte layouts instead (field offsets and sizes,
pointers counting as words), which also catches `{int a, b, c}` beside
`{u32 *p; int b, c}` and therefore also unrelated records of the same
size: read before merging. `tools/tags.py --lint` fails on a name defined
twice with different bodies, the one case that is always a mistake.
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CLANG = ["clang", "--target=mipsel-unknown-none-elf", "-std=gnu89",
         "-fsyntax-only", "-Iinclude", "-D__GNUC__=2", "-Wno-everything"]
HEADERS = {"main": ["common.h", "structs.h"],
           "dat00": ["common.h", "structs.h", "dat00/structs.h"],
           "dat01": ["common.h", "structs.h", "dat01/structs.h"]}
BINUTILS = "/opt/homebrew/opt/mipsel-linux-gnu-binutils/bin"

TYPEDEFS = {"s8": "char", "u8": "unsigned char", "s16": "short",
            "u16": "unsigned short", "s32": "int", "u32": "unsigned int",
            "s64": "long long", "u64": "unsigned long long", "f32": "float",
            "f64": "double"}
ALIASES = {"signed char": "char", "unsigned": "unsigned int", "signed": "int",
           "signed int": "int", "long": "int", "long int": "int",
           "unsigned long": "unsigned int", "unsigned long int": "unsigned int",
           "short int": "short", "signed short": "short",
           "unsigned short int": "unsigned short", "long long int": "long long"}
SCALAR = {"char": 1, "unsigned char": 1, "short": 2, "unsigned short": 2,
          "int": 4, "unsigned int": 4, "float": 4, "long long": 8,
          "unsigned long long": 8, "double": 8, "void": 1}


# ---------------------------------------------------------------- types

def canon(t):
    """A type spelling reduced to what decides the code: qualifiers, struct
    keywords and scalar typedefs gone, `long` as int, `T *` as `T*`."""
    t = re.sub(r"\b(const|volatile)\b", "", t)
    t = re.sub(r"\b(struct|union|enum)\s+", "", t)
    t = re.sub(r"\s*\*\s*", "*", t)
    t = re.sub(r"\s+", " ", t).strip()
    if "(*)" in t:
        return "fnptr"
    if t.endswith("*"):
        return canon(t[:-1]) + "*"
    t = TYPEDEFS.get(t, t)
    return ALIASES.get(t, t)


def parse_array(t):
    """`T[2][3]` -> ("T", [2, 3]); None for a non-array."""
    m = re.match(r"^(.*?)\s*((?:\[\s*(?:0x[0-9A-Fa-f]+|\d+)\s*\])+)$", t.strip())
    if not m:
        return None
    dims = [int(d, 0) for d in re.findall(r"\[\s*(0x[0-9A-Fa-f]+|\d+)\s*\]", m.group(2))]
    return m.group(1), dims


def sizeof(t, records):
    arr = parse_array(t)
    if arr:
        es = sizeof(arr[0], records)
        if es is None:
            return None
        n = 1
        for d in arr[1]:
            n *= d
        return es * n
    c = canon(t)
    if c.endswith("*") or c == "fnptr":
        return 4
    if c in SCALAR:
        return SCALAR[c]
    if c in records:
        return records[c].size
    return None


def compatible(field_t, access_t):
    """Whether reading field_t compiles to what reading access_t did."""
    a, b = canon(field_t), canon(access_t)
    if a == b:
        return True
    if a.endswith("*") and b.endswith("*"):
        return a == "void*" or b == "void*"
    return False


# ---------------------------------------------------------------- layouts

class Field:
    def __init__(self, path, offset, type_, level, bits):
        self.path, self.offset, self.type, self.level, self.bits = path, offset, type_, level, bits
        self.leaf = True


class Record:
    def __init__(self, name):
        self.name, self.size, self.fields = name, 0, []


def parse_layouts(text):
    """Records from clang's -fdump-record-layouts, by canonical name."""
    records = {}
    for block in text.split("*** Dumping AST Record Layout")[1:]:
        lines = [l for l in block.splitlines() if "|" in l]
        if not lines:
            continue
        head = lines[0].split("|", 1)[1].strip()
        rec = Record(canon(re.sub(r"^(struct|union)\s+", "", head)))
        stack = []
        for line in lines[1:]:
            left, right = line.split("|", 1)
            m = re.match(r"\s*\[sizeof=(\d+)", right)
            if m:
                rec.size = int(m.group(1))
                continue
            left = left.strip()
            bits = None
            if ":" in left:
                left, bits = left.split(":", 1)
            level = (len(right) - len(right.lstrip(" ")) - 1) // 2
            decl = right.strip()
            m = re.match(r"^(.*\S)\s+(\w+)$", decl)
            if not m:
                continue
            type_, name = m.group(1), m.group(2)
            while stack and stack[-1].level >= level:
                stack.pop()
            if stack:
                stack[-1].leaf = False
            path = stack[-1].path + "." + name if stack else name
            f = Field(path, int(left), type_, level, bits)
            rec.fields.append(f)
            stack.append(f)
        records.setdefault(rec.name, rec)
    return records


def clang(args, path):
    r = subprocess.run(CLANG + args + [path], cwd=REPO, capture_output=True, text=True)
    return r.stdout


def probe_layouts(text, types, incdir=None):
    """Lay out `types` after the C text `text` (a file's whole source, or
    #include lines). Each type is laid out by a sizeof after its typedef, so
    an anonymous `typedef struct {...} T` is dumped under T."""
    os.makedirs(os.path.join(REPO, "build"), exist_ok=True)
    probe = os.path.join(REPO, "build", "structs_probe.c")
    with open(probe, "w", encoding="latin-1") as f:
        f.write(text + "\n")
        for i, t in enumerate(types):
            f.write(f"typedef char structs_probe{i}[sizeof({t})];\n")
    extra = ["-I" + incdir] if incdir else []
    return parse_layouts(clang(["-Xclang", "-fdump-record-layouts"] + extra, probe))


def find_field(records, rname, off, width, ctype, prefix=""):
    """The access path inside record rname for a `width`-byte access of type
    ctype at offset off, or None."""
    rec = records.get(canon(rname))
    if rec is None:
        return None
    for f in rec.fields:
        if f.bits is not None:
            continue
        p = prefix + f.path
        arr = parse_array(f.type)
        if arr:
            et, dims = arr
            es = sizeof(et, records)
            if not es:
                continue
            total = es
            for d in dims:
                total *= d
            if not (f.offset <= off < f.offset + total):
                continue
            k, rel = divmod(off - f.offset, es)
            idx = []
            for d in reversed(dims):
                k, i = divmod(k, d)
                idx.append(i)
            sub = p + "".join(f"[{i}]" for i in reversed(idx))
            if rel == 0 and sizeof(et, records) == width and compatible(et, ctype):
                return sub
            if canon(et) in records:
                r = find_field(records, et, rel, width, ctype, sub + ".")
                if r:
                    return r
            continue
        if f.offset == off and compatible(f.type, ctype) and \
                (f.leaf or canon(f.type) == canon(ctype)):
            return p
    return None


def cmd_layout(args):
    if args.file:
        with open(os.path.join(REPO, args.file), encoding="latin-1") as f:
            text = f.read()
        records = probe_layouts(text, [args.type], os.path.dirname(args.file))
    else:
        records = probe_layouts("".join(f'#include "{h}"\n' for h in HEADERS[args.program]), [args.type])
    rec = records.get(canon(args.type))
    if rec is None:
        sys.exit(f"{args.type}: not a struct the headers define")
    print(f"{rec.name}: {rec.size} bytes (0x{rec.size:X})")
    for f in rec.fields:
        size = sizeof(f.type, records) if f.bits is None else f"b{f.bits}"
        where = f"+0x{f.offset:X}"
        print(f"  {where:>10}  {'' if size is None else size:>5}  {'  ' * (f.level - 1)}{f.type} {f.path.split('.')[-1]}")


# ---------------------------------------------------------------- the AST

def json_objects(s):
    dec = json.JSONDecoder()
    i, n = 0, len(s)
    while True:
        while i < n and s[i] in " \t\r\n":
            i += 1
        if i >= n:
            return
        o, i = dec.raw_decode(s, i)
        yield o


def strip(n):
    while n.get("kind") in ("ParenExpr", "ImplicitCastExpr") and n.get("inner"):
        n = n["inner"][0]
    return n


def qtype(n):
    t = n.get("type", {})
    return t.get("desugaredQualType", t.get("qualType", ""))


def written_type(n):
    return n.get("type", {}).get("qualType", "")


def intlit(n):
    n = strip(n)
    if n.get("kind") == "IntegerLiteral":
        return int(n["value"])
    if n.get("kind") == "UnaryOperator" and n.get("opcode") == "-":
        v = intlit(n["inner"][0])
        return None if v is None else -v
    return None


def in_macro(n):
    r = n.get("range", {})
    return any("spellingLoc" in r.get(k, {}) or "expansionLoc" in r.get(k, {})
               for k in ("begin", "end"))


def decays(n):
    """Whether n is an array member or variable decaying to a pointer (a
    subscript of it stays in the record; one of a pointer does not)."""
    return n.get("kind") == "ImplicitCastExpr" and n.get("castKind") == "ArrayToPointerDecay"


def span(n):
    r = n["range"]
    return r["begin"]["offset"], r["end"]["offset"] + r["end"].get("tokLen", 0)


class Access:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Unit:
    """One C file read through clang: its functions and their accesses."""

    def __init__(self, path):
        self.path = path
        with open(os.path.join(REPO, path), encoding="latin-1") as f:
            self.src = f.read()
        self.nl = [i for i, c in enumerate(self.src) if c == "\n"]
        tu = next(json_objects(clang(["-Xclang", "-ast-dump=json"], path)))
        self.records = probe_layouts(self.src, record_types(tu), os.path.dirname(path))
        self.functions = []
        self.cur = None
        for d in tu.get("inner", []):
            self._track(d)

    def line(self, off):
        import bisect
        return bisect.bisect_left(self.nl, off) + 1

    def text(self, a, b):
        return self.src[a:b]

    # clang writes a location's file only when it changes, in dump order
    def _loc(self, loc):
        if not loc:
            return
        for k in ("spellingLoc", "expansionLoc"):
            if k in loc:
                self._loc(loc[k])
        if "file" in loc:
            self.cur = loc["file"]

    def _walk_locs(self, n):
        self._loc(n.get("loc"))
        r = n.get("range")
        if r:
            self._loc(r.get("begin"))
            self._loc(r.get("end"))
        for c in n.get("inner", ()):
            self._walk_locs(c)

    def _track(self, d):
        self._loc(d.get("loc"))
        file_here = self.cur
        r = d.get("range")
        if r:
            self._loc(r.get("begin"))
            self._loc(r.get("end"))
        body = None
        if d.get("kind") == "FunctionDecl":
            body = next((c for c in d.get("inner", ()) if c.get("kind") == "CompoundStmt"), None)
        for c in d.get("inner", ()):
            self._walk_locs(c)
        if body is None or not file_here:
            return
        name = d.get("name", "")
        off = d.get("loc", {}).get("offset")
        if off is None or self.src[off:off + len(name)] != name \
                or os.path.realpath(os.path.join(REPO, file_here)) != os.path.realpath(os.path.join(REPO, self.path)):
            return
        self.functions.append(Function(self, d, body))


def record_types(tu):
    """The names a sizeof can lay out: typedefs of complete records, and
    `struct Tag` for complete tagged ones."""
    complete = {}
    for d in tu.get("inner", ()):
        if d.get("kind") == "RecordDecl" and d.get("completeDefinition"):
            complete[d["id"]] = d
    out = []
    for d in tu.get("inner", ()):
        if d.get("kind") == "TypedefDecl":
            for c in d.get("inner", ()):
                rt = c if c.get("kind") == "RecordType" else next(
                    (x for x in c.get("inner", ()) if x.get("kind") == "RecordType"), None)
                if rt and rt.get("decl", {}).get("id") in complete:
                    out.append(d["name"])
        elif d.get("id") in complete and d.get("name"):
            out.append(f"{d.get('tagUsed', 'struct')} {d['name']}")
    return out


class Function:
    def __init__(self, unit, decl, body):
        self.unit, self.name, self.decl, self.body = unit, decl["name"], decl, body
        self.locals = {}          # decl id -> decl node (params and locals)
        for p in decl.get("inner", ()):
            if p.get("kind") == "ParmVarDecl":
                self.locals[p["id"]] = p
        self._collect_locals(body)
        self.accesses = []
        self.refs = collections.Counter()   # decl id -> DeclRefExpr count
        self.skip = set()                   # ids of nodes folded into an access
        self._visit(body, [])

    def _collect_locals(self, n):
        if n.get("kind") == "VarDecl":
            self.locals[n["id"]] = n
        for c in n.get("inner", ()):
            self._collect_locals(c)

    def _elem(self, t):
        """Bytes one step of pointer arithmetic on a value of type t moves."""
        c = canon(t)
        if c.endswith("*"):
            return sizeof(c[:-1], self.unit.records) or (1 if c == "void*" else None)
        if c in SCALAR or c == "fnptr":
            return 1
        return None

    def _resolve(self, e):
        """(base node, byte offset, cast seen) for a pointer-valued e."""
        e = strip(e)
        k = e.get("kind")
        if k == "CStyleCastExpr":
            b, off, _ = self._resolve(e["inner"][0])
            return b, off, True
        if k == "BinaryOperator" and e.get("opcode") in ("+", "-"):
            l, r = e["inner"]
            lit, other = intlit(r), l
            if lit is None and e["opcode"] == "+":
                lit, other = intlit(l), r
            es = self._elem(qtype(e))
            if lit is not None and es:
                b, off, c = self._resolve(other)
                return b, off + (lit if e["opcode"] == "+" else -lit) * es, c
        if k == "UnaryOperator" and e.get("opcode") == "&":
            x = strip(e["inner"][0])
            if x.get("kind") == "DeclRefExpr":
                return x, 0, False
            if x.get("kind") == "ArraySubscriptExpr":
                idx = intlit(x["inner"][1])
                es = sizeof(qtype(x), self.unit.records)
                if idx is not None and es:
                    b, off, c = self._resolve(x["inner"][0])
                    return b, off + idx * es, c
        return e, 0, False

    def _how(self, n, parents):
        p = parents[-1] if parents else {}
        k = p.get("kind")
        if k == "BinaryOperator" and p.get("opcode") == "=" and p["inner"][0] is n:
            return "store"
        if k == "CompoundAssignOperator" and p["inner"][0] is n:
            return "rmw"
        if k == "UnaryOperator" and p.get("opcode") in ("++", "--"):
            return "rmw"
        if k == "UnaryOperator" and p.get("opcode") == "&":
            return "addr"
        return "load"

    def _add(self, n, parents, base, off, kind, indexed=False, stride=None, field=None):
        if in_macro(n) or in_macro(base):
            return
        u = self.unit
        bs, be = span(base)
        ref = strip(base)
        decl = None
        if ref.get("kind") == "DeclRefExpr":
            decl = ref.get("referencedDecl", {})
        s, e = span(n)
        self.accesses.append(Access(
            func=self.name, start=s, end=e, line=u.line(s),
            base=re.sub(r"\s+", " ", u.text(bs, be)).strip(), base_span=(bs, be),
            base_decl=decl, local=bool(decl and decl.get("id") in self.locals),
            offset=off, width=sizeof(qtype(n), u.records), ctype=written_type(n),
            how=self._how(n, parents), kind=kind, indexed=indexed, stride=stride,
            field=field))

    def _visit(self, n, parents):
        k = n.get("kind")
        if k == "DeclRefExpr":
            self.refs[n.get("referencedDecl", {}).get("id")] += 1
        if k == "UnaryOperator" and n.get("opcode") == "*":
            ptr = n["inner"][0]
            b, off, cast = self._resolve(ptr)
            if cast or off or b is not strip(ptr):
                self._add(n, parents, b, off, "deref")
        elif k == "ArraySubscriptExpr":
            a, i = n["inner"]
            lit = intlit(i)
            es = sizeof(qtype(n), self.unit.records)
            b, off, cast = self._resolve(a)
            if id(n) in self.skip:
                pass
            elif lit is not None and decays(a) and strip(a).get("kind") == "MemberExpr":
                self._member(n, parents)
            elif lit is not None and es:
                self._add(n, parents, b, off + lit * es, "index")
            elif cast and es:
                ii = strip(i)
                stride = es
                if ii.get("kind") == "BinaryOperator" and ii.get("opcode") == "*":
                    m = intlit(ii["inner"][1])
                    m = intlit(ii["inner"][0]) if m is None else m
                    if m:
                        stride = es * m
                self._add(n, parents, b, off, "index", indexed=True, stride=stride)
        elif k == "MemberExpr" and id(n) not in self.skip:
            self._member(n, parents)
        for c in n.get("inner", ()):
            self._visit(c, parents + [n])

    def _member(self, n, parents):
        """An outermost member access: fold `.a.b` and constant subscripts
        down to an arrow off a pointer."""
        path, off, e = [], 0, n
        while True:
            self.skip.add(id(e))
            if e.get("kind") == "MemberExpr":
                inner = e["inner"][0]
                rt = canon(qtype(strip(inner)))
                if e.get("isArrow"):
                    rt = rt[:-1] if rt.endswith("*") else rt
                rec = self.unit.records.get(rt)
                f = next((f for f in rec.fields if f.path == e["name"]), None) if rec else None
                if f is None:
                    return
                path.append(e["name"])
                off += f.offset
                if e.get("isArrow"):
                    b, boff, _ = self._resolve(inner)
                    self._add(n, parents, b, off + boff, "field",
                              field=f"{rt}." + ".".join(reversed(path)).replace(".[", "["))
                    return
                e = strip(inner)
            elif e.get("kind") == "ArraySubscriptExpr" and decays(e["inner"][0]):
                idx = intlit(e["inner"][1])
                es = sizeof(qtype(e), self.unit.records)
                if idx is None or not es:
                    return
                off += idx * es
                path.append(f"[{idx}]")
                e = strip(e["inner"][0])
            else:
                return


# ---------------------------------------------------------------- offsets

def select(unit, funcs, bases):
    for fn in unit.functions:
        if funcs and fn.name not in funcs:
            continue
        for a in fn.accesses:
            if bases and a.base not in bases:
                continue
            yield fn, a


def describe(a):
    w = "?" if a.width is None else a.width
    extra = f" [i]x{a.stride}" if a.indexed else ""
    name = f"  {a.field}" if a.field else ""
    return f"+0x{a.offset:X}{extra}", w, a.ctype, a.how, name


def cmd_offsets(args):
    unit = Unit(args.file)
    bases = set(args.base or ())
    funcs = set(args.func or ())
    if not args.merge:
        groups = collections.OrderedDict()
        for fn, a in select(unit, funcs, bases):
            if not args.all and a.kind == "field":
                continue
            groups.setdefault((fn.name, a.base), []).append(a)
        for (fname, base), acc in groups.items():
            d = acc[0].base_decl
            kind = "local" if acc[0].local else ("global" if d else "expression")
            print(f"{fname}  {base}  ({kind})")
            rows = collections.OrderedDict()
            for a in sorted(acc, key=lambda a: (a.offset, a.indexed)):
                rows.setdefault(describe(a), []).append(a.line)
            for (off, w, t, how, name), lines in rows.items():
                print(f"    {off:>12}  {w:>2}  {t:<18} {how:<5} x{len(lines):<3} L{' L'.join(map(str, lines[:8]))}{' ...' if len(lines) > 8 else ''}{name}")
        return
    if not bases:
        sys.exit("--merge needs --base")
    rows = collections.OrderedDict()
    for fn, a in select(unit, funcs, bases):
        rows.setdefault((a.offset, a.indexed), []).append((fn.name, a))
    for (off, indexed), items in sorted(rows.items()):
        kinds = collections.Counter(f"{a.width}:{a.ctype}" for _, a in items)
        fields = sorted({a.field for _, a in items if a.field})
        hows = collections.Counter(a.how for _, a in items)
        fns = sorted({f for f, _ in items})
        flag = "  CONFLICT" if len(kinds) > 1 else ""
        print(f"  +0x{off:<5X}{' [i]' if indexed else '    '} {', '.join(f'{k} x{c}' for k, c in kinds.items()):<34}"
              f" {', '.join(f'{h} {c}' for h, c in hows.items()):<22} {len(fns)} fn{'s' if len(fns) > 1 else ''}"
              f"{'  ' + ' '.join(fields) if fields else ''}{flag}")
    if args.propose:
        print()
        print(propose(args.propose, rows, unit.records))


def propose(name, rows, records):
    """A typedef from merged rows: fXX fields, padXX gaps, a comment where
    the evidence disagrees."""
    fields = []
    for (off, indexed), items in sorted(rows.items()):
        if indexed or off < 0:
            continue
        acc = [a for _, a in items if a.how != "addr" and a.width]
        if not acc:
            continue
        kinds = collections.Counter((a.width, a.ctype) for a in acc)
        (w, t), _ = kinds.most_common(1)[0]
        named = sorted({a.field.split(".")[-1] for a in acc if a.field})
        note = ""
        if len(kinds) > 1:
            note = " /* also " + ", ".join(f"{tt} ({ww})" for (ww, tt) in kinds if (ww, tt) != (w, t)) + " */"
        fields.append((off, w, t, named[0] if named else f"f{off:X}", note))
    lines = ["typedef struct {"]
    cur = 0
    for off, w, t, fname, note in fields:
        if off < cur:
            lines.append(f"    /* +0x{off:X} {t} {fname} overlaps the field before */")
            continue
        if off > cur:
            lines.append(f"    unsigned char pad{cur:X}[0x{off - cur:X}];")
        arr = parse_array(t)
        decl = f"{arr[0]} {fname}" + "".join(f"[{d}]" for d in arr[1]) if arr else f"{t} {fname}"
        lines.append(f"    {decl};{note}")
        cur = off + w
    lines.append(f"}} {name}; /* at least 0x{cur:X} bytes */")
    return "\n".join(lines)


# ---------------------------------------------------------------- retype

def apply(src, edits):
    out, last = [], 0
    for s, e, new in sorted(edits):
        out.append(src[last:s])
        out.append(new)
        last = e
    out.append(src[last:])
    return "".join(out)


def build_paths(path, region):
    stem = os.path.splitext(path)[0]
    return f"build/{region}/{stem}.c.o", f"build/{region}/{stem}.masm"


def assemble(path, region):
    """The unit's assembly from make's own rule, or None if it fails."""
    obj, masm = build_paths(path, region)
    env = dict(os.environ)
    if os.path.isdir(BINUTILS) and BINUTILS not in env.get("PATH", ""):
        env["PATH"] = BINUTILS + os.pathsep + env.get("PATH", "")
    r = subprocess.run(["make", "-s", obj], cwd=REPO, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        return None
    with open(os.path.join(REPO, masm)) as f:
        return f.read()


def ident(s):
    return re.fullmatch(r"[A-Za-z_]\w*", s) is not None


def plan(unit, args, records):
    """Edits by function: [(start, end, text, access)], the declaration
    edits for --declare, and the accesses left with the reason."""
    bases = set(args.base)
    funcs = set(args.func or ())
    tname = args.type
    by_fn = collections.OrderedDict()
    skipped = []
    decls = {}
    for fn in unit.functions:
        if funcs and fn.name not in funcs:
            continue
        edits, taken = [], []
        # a base name that is more than one variable here (a local in each
        # of two blocks) cannot be told apart by its text: leave them all
        ids = collections.defaultdict(set)
        for a in fn.accesses:
            if a.base in bases:
                ids[a.base].add(a.base_decl.get("id") if a.base_decl else None)
        for a in fn.accesses:
            if a.base not in bases:
                continue
            if len(ids[a.base]) > 1:
                skipped.append((a, f"{len(ids[a.base])} variables named {a.base} "
                                   f"in {fn.name}: rename one apart first"))
                continue
            if a.kind == "field":
                continue
            if a.indexed:
                skipped.append((a, "indexed"))
                continue
            path = find_field(records, tname, a.offset, a.width, a.ctype)
            if path is None:
                skipped.append((a, "no field of that width and type"))
                continue
            if any(s < a.end and a.start < e for s, e in taken):
                skipped.append((a, "inside another rewritten access"))
                continue
            taken.append((a.start, a.end))
            edits.append([a.start, a.end, path, a])
        if not edits:
            continue
        by_fn[fn.name] = (fn, edits)
    for name, (fn, edits) in by_fn.items():
        for ed in edits:
            ed[2] = text_for(ed[3], ed[2], tname, typed=False)
        if args.declare:
            decls[name] = declare_edit(fn, edits, tname)
    return by_fn, decls, skipped


def text_for(a, path, tname, typed):
    if typed:
        return f"{a.base}->{path}"
    base = a.base if ident(a.base) else f"({a.base})"
    return f"(({tname} *){base})->{path}"


def declare_edit(fn, edits, tname):
    """For --declare: (decl edit, rewritten access edits) when every use of
    a parameter or uninitialised local base was rewritten, else None."""
    a0 = edits[0][3]
    d = a0.base_decl
    if not d or not a0.local or not all(e[3].base == a0.base for e in edits):
        return None
    node = fn.locals.get(d.get("id"))
    if node is None or node.get("inner") or in_macro(node):
        return None
    if fn.refs[d["id"]] != len(edits):
        return None
    s, e = span(node)
    text = fn.unit.text(s, e)
    after = fn.unit.src[e:].lstrip()[:1]
    ends = (",", ")") if node.get("kind") == "ParmVarDecl" else (";",)
    if not re.fullmatch(r"[\w\s\*]+\b" + re.escape(d["name"]), text) or after not in ends:
        return None      # `int *p, *q` or anything unusual: leave it
    keep = "register " if text.startswith("register") else ""
    return (s, e, f"{keep}{tname} *{d['name']}"), [(x[0], x[1], text_for(x[3], x[2].split(")->", 1)[1], tname, True), x[3]) for x in edits], \
        node.get("kind") == "ParmVarDecl"


def prototypes(name, root=None):
    """(file, line, text) of every declaration of function `name` (a line
    that names it with a parameter list and ends in `;`) in include/ and src/."""
    root = root or REPO
    pat = re.compile(rf"^[^=(]*\b{re.escape(name)}\s*\([^)]*\)\s*;")
    out = []
    for top in ("include", "src"):
        for dirpath, _, files in os.walk(os.path.join(root, top)):
            for fname in sorted(files):
                if not fname.endswith((".h", ".c")):
                    continue
                path = os.path.join(dirpath, fname)
                for i, line in enumerate(open(path, encoding="latin-1"), 1):
                    if pat.search(line):
                        out.append((os.path.relpath(path, root), i, line.strip()))
    return out


def cmd_retype(args):
    unit = Unit(args.file)
    records = unit.records
    if canon(args.type) not in records:
        sys.exit(f"{args.type}: not a struct {args.file} can see")
    by_fn, decls, skipped = plan(unit, args, records)
    total = sum(len(e) for _, e in by_fn.values())
    print(f"{args.file}: {total} access(es) in {len(by_fn)} function(s) map to fields of {args.type}; {len(skipped)} left")
    if args.dry_run or args.verbose:
        for name, (fn, edits) in by_fn.items():
            for s, e, new, a in edits:
                print(f"  {name} L{a.line}: {unit.text(s, e)}  ->  {new}")
            if decls.get(name):
                print(f"  {name}: declare {decls[name][0][2]}")
    for a, why in skipped:
        print(f"  left  {a.func} L{a.line}: {unit.text(a.start, a.end)}  ({why})")
    if args.dry_run or not by_fn:
        return
    path = os.path.join(REPO, args.file)
    orig = unit.src
    ref = assemble(args.file, args.region)
    if ref is None:
        sys.exit(f"{args.file} does not build as it is; fix that first")
    compiles = [1]

    def holds(edits):
        with open(path, "w", encoding="latin-1") as f:
            f.write(apply(orig, edits))
        compiles[0] += 1
        return assemble(args.file, args.region) == ref

    def plain(edits):
        return [(s, e, new) for s, e, new, _ in edits]

    kept, reverted, declared, params = [], [], [], []
    try:
        everything = [x for _, ed in by_fn.values() for x in plain(ed)]
        if holds(everything):
            kept = everything
            fns_ok = list(by_fn)
        else:
            fns_ok = []
            for name, (fn, edits) in by_fn.items():
                if compiles[0] >= args.max_compiles:
                    reverted += [(a, "not tried: --max-compiles") for *_, a in edits]
                    continue
                if holds(kept + plain(edits)):
                    kept += plain(edits)
                    fns_ok.append(name)
                    continue
                for s, e, new, a in edits:
                    if compiles[0] >= args.max_compiles:
                        reverted.append((a, "not tried: --max-compiles"))
                    elif holds(kept + [(s, e, new)]):
                        kept.append((s, e, new))
                    else:
                        reverted.append((a, "changes the assembly"))
        for name in fns_ok:
            d = decls.get(name)
            if not d or compiles[0] >= args.max_compiles:
                continue
            fn_edits = {(s, e) for s, e, _, _ in by_fn[name][1]}
            rest = [x for x in kept if (x[0], x[1]) not in fn_edits]
            trial = rest + [d[0]] + [(s, e, new) for s, e, new, _ in d[1]]
            if holds(trial):
                kept = trial
                declared.append(d[0][2])
                if d[2]:
                    params.append(name)
    finally:
        with open(path, "w", encoding="latin-1") as f:
            f.write(apply(orig, kept))
        assemble(args.file, args.region)
    nacc = sum(1 for x in kept if "->" in x[2])
    print(f"kept {nacc} rewrite(s){', declared ' + ', '.join(declared) if declared else ''}; "
          f"{len(reverted)} reverted; {compiles[0]} compile(s); the unit's assembly is unchanged")
    for a, why in reverted:
        print(f"  reverted  {a.func} L{a.line}: {orig[a.start:a.end]}  ({why})")
    for name in params:
        for f, line, text in prototypes(name):
            print(f"  prototype {f}:{line}: {text}  (give the parameter the "
                  f"new type; run make, which builds every caller)")


# ---------------------------------------------------------------- dups

def strip_comments(s):
    """Comments blanked, their newlines kept, so offsets keep their lines."""
    s = re.sub(r"/\*.*?\*/", lambda m: " " + "\n" * m.group(0).count("\n"), s, flags=re.S)
    return re.sub(r"//[^\n]*", " ", s)


def struct_defs(root=None):
    """(name, file, line, fields) for every `typedef struct {...} Name;`
    (keyed Name) and every tagged `struct Tag {...}`, alone or declaring a
    variable (keyed `struct Tag`, C's other namespace), in include/ and src/.
    `typedef struct Tag {...} Name` gives both keys."""
    root = root or REPO
    out = []
    for top in ("include", "src"):
        for dirpath, _, files in os.walk(os.path.join(root, top)):
            for fname in sorted(files):
                if not fname.endswith((".h", ".c")):
                    continue
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, root)
                with open(full, encoding="latin-1") as f:
                    raw = f.read()
                text = strip_comments(raw)
                for m in re.finditer(r"\b(typedef\s+)?(?:extern\s+|static\s+)?(struct|union)\s*(\w*)\s*\{", text):
                    depth, i = 1, m.end()
                    while i < len(text) and depth:
                        depth += {"{": 1, "}": -1}.get(text[i], 0)
                        i += 1
                    body = text[m.end():i - 1]
                    tail = re.match(r"\s*(\w+)\s*;", text[i:])
                    keys = []
                    if m.group(1) and tail:
                        keys.append(tail.group(1))
                    if m.group(3):        # the tag: its own namespace
                        keys.append(f"{m.group(2)} {m.group(3)}")
                    if not keys or (not m.group(1) and not m.group(3)):
                        continue
                    if text[:m.start()].count("{") - text[:m.start()].count("}") > 0:
                        continue     # nested in another definition
                    line = text[:m.start()].count("\n") + 1
                    fields = fields_of(body)
                    for name in keys:
                        out.append((name, rel, line, fields))
    return out


DECLARATOR = r"(?P<stars>[\*\s]*)(?P<name>\w+)\s*(?P<dims>(?:\[[^\]]*\]\s*)*)(?::\s*(?P<bits>\w+))?"


def fields_of(body):
    """[(type, dims, bits)] for a struct body; a nested struct or union
    is one field whose type is its own field list."""
    nested = {}

    def fold(m):
        key = f"NESTED{len(nested)}"
        nested[key] = "{" + ";".join(f"{t}{list(d) if d else ''}" for t, d, _ in fields_of(m.group(1))) + "}"
        return " " + key + " "
    while "{" in body:
        body = re.sub(r"(?:struct|union)?\s*\w*\s*\{([^{}]*)\}", fold, body)
    fields = []
    for decl in body.split(";"):
        decl = " ".join(decl.split())
        if not decl:
            continue
        parts = [x.strip() for x in decl.split(",")]
        if "(" in decl:
            fields.append(("fnptr", (), None))
            continue
        m = re.match(r"^(?P<type>.+?)\s*" + DECLARATOR + "$", parts[0])
        if not m:
            continue
        base = m.group("type")
        decls = [m] + [re.match("^" + DECLARATOR + "$", x) for x in parts[1:]]
        for d in decls:
            if d is None:
                continue
            t = nested.get(base.split()[-1], None) or canon(base + "*" * d.group("stars").count("*"))
            if base.split()[-1] in nested and d.group("stars").count("*"):
                t += "*"
            dims = tuple(re.findall(r"\[([^\]]*)\]", d.group("dims")))
            fields.append((t, dims, d.group("bits")))
    return fields


def layout_sig(fields, sizes):
    sig, off = [], 0
    for t, dims, bits in fields:
        if bits is not None:
            return None
        n = 1
        for d in dims:
            try:
                n *= int(eval(d, {}, {}))     # 0x10 or 0x58 - 0x44
            except Exception:
                return None
        s = 4 if t.endswith("*") or t == "fnptr" else SCALAR.get(t, sizes.get(t))
        if s is None:
            return None
        al = min(s, 4) if s else 1
        off = (off + al - 1) // al * al
        sig.append((off, s * n))
        off += s * n
    return tuple(sig)


def find_dups(root=None):
    defs = struct_defs(root)
    by_name = collections.defaultdict(list)
    for name, f, line, fields in defs:
        by_name[name].append((f, line, tuple(fields)))
    names = {n: v for n, v in by_name.items() if len(v) > 1}
    differ = {n for n, v in names.items() if len({x[2] for x in v}) > 1}
    return defs, names, differ


def cmd_dups(args):
    defs, names, differ = find_dups()
    print(f"{len(defs)} struct definitions, {len({d[0] for d in defs})} names")
    print(f"\nDefined more than once: {len(names)} name(s), {len(differ)} with different bodies")
    for n, v in sorted(names.items()):
        print(f"  {n}{'  DIFFERENT' if n in differ else ''}")
        for f, line, _ in v:
            print(f"      {f}:{line}")
    sizes = {}
    for name, _, _, fields in defs:
        sig = layout_sig(fields, sizes)
        if sig:
            sizes.setdefault(name, sig[-1][0] + sig[-1][1] if sig else 0)
    shapes = collections.defaultdict(set)
    where = collections.defaultdict(list)
    seen = set()
    for name, f, line, fields in defs:
        if (f, line) in seen:
            continue          # `typedef struct T {...} T`: one definition, two keys
        seen.add((f, line))
        key = layout_sig(fields, sizes) if args.layout else tuple(fields)
        if not key or len(key) < 2:
            continue
        shapes[key].add(name)
        where[key].append(f"{name} ({f}:{line})")
    groups = [(k, v) for k, v in shapes.items() if len(v) > 1]
    what = "byte layout" if args.layout else "field types"
    print(f"\nSame {what} under different names: {len(groups)} group(s)")
    for k, v in sorted(groups, key=lambda kv: -len(kv[1])):
        print("  " + ", ".join(sorted(set(where[k]))))


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("offsets", help="raw offset accesses in a C file")
    o.add_argument("file")
    o.add_argument("--func", action="append")
    o.add_argument("--base", action="append", help="base expression, by its source text")
    o.add_argument("--merge", action="store_true", help="one table for --base across functions")
    o.add_argument("--propose", metavar="NAME", help="with --merge: a typedef from the table")
    o.add_argument("--all", action="store_true", help="also list field accesses (always in --merge)")
    l = sub.add_parser("layout", help="a struct's fields, offsets and sizes")
    l.add_argument("type")
    g = l.add_mutually_exclusive_group()
    g.add_argument("-p", "--program", choices=sorted(HEADERS), default="dat00")
    g.add_argument("--file", help="lay it out with this C file's includes")
    r = sub.add_parser("retype", help="rewrite offset accesses to fields, keeping only what matches")
    r.add_argument("file")
    r.add_argument("--type", required=True)
    r.add_argument("--base", action="append", required=True)
    r.add_argument("--func", action="append")
    r.add_argument("--declare", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--verbose", "-v", action="store_true")
    r.add_argument("--max-compiles", type=int, default=200)
    r.add_argument("--region", default="usa")
    d = sub.add_parser("dups", help="structs defined twice, or the same shape twice")
    d.add_argument("--layout", action="store_true")
    args = ap.parse_args(argv)
    {"offsets": cmd_offsets, "layout": cmd_layout, "retype": cmd_retype, "dups": cmd_dups}[args.cmd](args)


if __name__ == "__main__":
    main()
