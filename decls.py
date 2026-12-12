#!/usr/bin/env python3
"""Where the declarations in each program's headers of globals are used.

    tools/decls.py                 # the table, per program
    tools/decls.py --headers       # the same, per header
    tools/decls.py --list one      # the declarations only one unit uses
    tools/decls.py --list several -p <program>

A program's headers of globals are its variables.h and, for a program with a
header directory of its own (include/<program>/, as stagecoach.toml says),
every other header there but structs.h and functions.h: the shared
declarations split by subsystem (project.py, variable_headers). Each
`extern` and each common in them is put in one of four classes:

  one unit   used by a single C file: once that file defines the object (the
             data moved out of the raw splits), the header line can go;
  several    used by more than one file: stays in a header, ideally one per
             subsystem;
  unused     declared and used nowhere;
  absolute   used, but not a symbol any release's ELF places in a section:
             another program's memory, the BIOS area, an address inside an
             object, or a small common the linker script defines at retail's
             address. Moving the data does not touch these; typing the
             objects does.

A declaration only some releases build (under `#if`) is placed if any
release's ELF places it, and a name counts once per program: its
`#ifdef`/`#else` variants are one row, the first's header's. --list gives
each declaration's header after its users; --headers puts the externs and
commons of a header in one row. Only top-level declarations count: the
members of a struct written in the header are not declarations of their own,
and neither is a struct or union definition with no declarator.

Comments are ignored when counting uses. Reads the linked ELFs of every
release that is built (run make, or tools/allregions.sh).
This measures the header half of moving the data into C (README roadmap).

The tools that add a declaration (integrate.py, twins.py --transplant,
idioms.py) place it with this module: in the unit when no other C file of
the program uses the name, else in the header home() picks: the one named
for the name's prefix (hud_x: hud.h) or that the project file's
[programs.<name>.decl_headers] gives it, else the one the users' file names
give, else the one more than half of them include. A variables.h that only
includes the subsystem headers (umbrella()) gets none (docs/workflow.md,
"Where a global is declared"). A unit's own block of them is under the
heading "Used by this file alone; defined in another." (heading()), which
adds "(a common in commons.c)" where a commons.c is beside the unit; either
wording is recognised. add_include() puts a program's structs.h before its
other headers and its functions.h after them.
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
CROSS = "mipsel-linux-gnu-"
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


def placed_symbols(prog, regions=None):
    """The names the program's ELF places in a section (not absolute), in
    the reference release's ELF and every other release's that is built."""
    regions = regions or [P.reference] + [r for r in P.releases if r != P.reference]
    elfs = [os.path.join(REPO, "build", r, f"{prog}.elf") for r in regions]
    if not os.path.exists(elfs[0]):
        sys.exit(f"no {os.path.relpath(elfs[0], REPO)}: run make first")
    out = set()
    for elf in elfs:
        if not os.path.exists(elf):
            continue
        r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            c = line.split()
            if len(c) >= 8 and c[6].isdigit():
                out.add(c[7])
    return out


HEADERS = {p.name: (P.variable_headers(p.name), p.sources) for p in P.programs.values()}
DECL = re.compile(r"(\w+)\s*(?:\[[^\]]*\])*\s*;")
# a function pointer (or a pointer to one, or an array of them):
# `void (**name)(void);`, the statement's first parenthesis opening the
# declarator, so a prototype's parameters (`int f(int (*cb)(void));`) are not
FUNC_PTR = re.compile(r"^[^(]*\(\s*\*+\s*(?:(?:const|volatile)\s+)*(\w+)\s*(?:\[[^\]]*\])*\s*\)\s*\(")
CLASSES = ("one unit", "several", "unused", "absolute")


BODY = re.compile(r"\{[^{}]*\}")
NO_DECLARATOR = re.compile(r"\}\s*;$")


def statements(text):
    """The top-level statements of a header (comments and preprocessor
    lines left out), each on one line, with struct bodies emptied (`{}`)."""
    out, cur, depth = [], [], 0
    for line in COMMENT.sub(" ", text).splitlines():
        s = line.strip()
        if not s or (depth == 0 and not cur and s.startswith("#")):
            continue
        cur.append(s)
        depth += s.count("{") - s.count("}")
        if depth == 0 and s.endswith(";"):
            st = " ".join(cur)
            while BODY.search(st):         # innermost first
                st = BODY.sub("@", st)
            st = st.replace("@", "{}")
            out.append(re.sub(r"\s+", " ", st).strip())
            cur = []
    return out


# PART_NAME(type, name, target), PART_ASM_NAME(type, name, "sym", target),
# PART_ASM_NAME_N(type, name, n, "sym", target): a name for part of another
# object (docs/workflow.md, "C a port can compile"), an `extern` declaration
# in the matching build
PART = re.compile(r"^PART_(?:NAME\(\s*[^,]+,\s*(\w+),|ASM_NAME\(\s*[^,]+,\s*(\w+),"
                  r"\s*\"(\w*)|ASM_NAME_N\(\s*[^,]+,\s*(\w+),\s*[^,]+,\s*\"(\w*))")


def part(statement):
    """(name, symbol) of a PART_NAME declaration: the symbol the link places
    is the name, or PART_ASM_NAME's assembler name (up to a `+`); None for
    another statement."""
    m = PART.match(statement)
    if not m:
        return None
    name, asm_name, sym, asm_name_n, sym_n = m.groups()
    return (name, name) if name else (asm_name or asm_name_n, sym or sym_n)


def declarations(path):
    """[(name, 'extern' | 'common', statement)] for the top-level declarations."""
    out = []
    for s in statements(open(path).read()):
        if s.startswith("typedef") or NO_DECLARATOR.search(s):
            continue
        p = part(s)
        if p:
            out.append((p[0], "extern", s))
            continue
        m = FUNC_PTR.match(s) or DECL.search(s)
        if m:
            out.append((m.group(1), "extern" if s.startswith("extern") else "common", s))
    return out


def uses(text):
    """The parts of a C file (comments removed) that use a name rather than
    declare or define it: function bodies (and their signatures), the
    initialisers of top-level definitions, and preprocessor lines (a macro
    may reach it). The declarators of top-level statements, `extern` lines
    a macro call that defines a name (`ALIAS_AT(name, base, 4);`) and the
    name a `PART_NAME` declares (its target is a use) are left out, so a file that only defines an object (a commons.c) does not
    count as one of its users. Each branch of an `#if` starts at the brace
    depth the `#if` had (a function's two signatures under `#if`/`#else`)."""
    out, cur, depth, body, stack = [], [], 0, False, []
    text = re.sub(r"\\\n", " ", text)    # a macro's continuation lines
    text = re.sub(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'', '""', text)
    for line in text.splitlines():
        pp = re.match(r"\s*#\s*(\w+)", line)
        if pp:
            out.append(line)
            d = pp.group(1)
            if d.startswith("if"):
                stack.append((depth, body))
            elif d in ("elif", "else") and stack:
                depth, body = stack[-1]
            elif d == "endif" and stack:
                stack.pop()
            continue
        for ch in line + "\n":
            if depth == 0 and ch == "{" and not body:
                if "".join(cur).rstrip().endswith(")"):
                    body = True          # a function definition
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            cur.append(ch)
            if depth == 0 and (ch == ";" or (ch == "}" and body)):
                st = "".join(cur)
                if body:
                    out.append(st)
                elif part(st.strip()):
                    # the target is a use (the port's initialiser), the
                    # declared name is not
                    n = 4 if "PART_ASM_NAME_N" in st else 3 if "PART_ASM" in st else 2
                    out.append(st.split(",", n)[-1])
                else:
                    eq = re.search(r"(?<![=!<>])=(?!=)", st)
                    if eq:
                        out.append(st[eq.end():])
                cur, body = [], False
    return "\n".join(out + cur)


def rows(prog):
    """[(header, name, kind, class, units)] for one program's headers of
    globals, header by header, each in its order; a name once, where it is
    first declared."""
    headers, src = HEADERS[prog]
    defined = placed_symbols(prog)
    texts = {os.path.relpath(f, REPO): uses(COMMENT.sub(" ", open(f).read()))
             for f in sorted(glob.glob(os.path.join(REPO, src, "*.c")))}
    out, seen = [], set()
    for header in headers:
        for name, kind, st in declarations(os.path.join(REPO, header)):
            # once per program: a name declared once per #if branch
            # (`#ifdef REGION_X` / `#else`), or in two headers, is one row
            if name in seen:
                continue
            seen.add(name)
            pat = re.compile(r"\b%s\b" % re.escape(name))
            users = [f for f, t in texts.items() if pat.search(t)]
            symbol = (part(st) or (name, name))[1]
            cls = ("unused" if not users else "absolute" if symbol not in defined else
                   "one unit" if len(users) == 1 else "several")
            out.append((header, name, kind, cls, users))
    return out


def classify(prog, header=None):
    """{(kind, class): [(name, units)]} for one program's headers, or for
    the one header given (a path from the root)."""
    out = collections.defaultdict(list)
    for h, name, kind, cls, users in rows(prog):
        if header is None or os.path.normpath(h) == os.path.normpath(header):
            out[(kind, cls)].append((name, users))
    return out


def per_header(found):
    """{header: Counter(class)} of rows(), externs and commons together."""
    out = collections.OrderedDict()
    for h, _, _, cls, _ in found:
        out.setdefault(h, collections.Counter())[cls] += 1
    return out



# ------------------------------------------------------------------ placing
#
# Where a new declaration goes (integrate.py, twins.py, idioms.py): in the
# unit when no other C file of the program uses the name, else in the header
# of globals home() picks. The program's variables.h, where it only includes
# the subsystem headers (umbrella()), never gets one.

# The heading of a unit's own declarations of globals defined elsewhere. A
# program with a commons.c (where the commons are defined: docs/workflow.md,
# "Cleared data") says so; any line that starts like HEADING is taken for one.
HEADING = "/* Used by this file alone; defined in another. */"
COMMONS_HEADING = "/* Used by this file alone; defined in another (a common in commons.c). */"
_HEADING_RE = re.compile(r"/\* Used by this file alone; defined in another\b.*\*/$")


def heading(unit=None):
    """The heading a unit's new block of declarations gets: COMMONS_HEADING
    when a commons.c is beside the unit (its program defines its commons
    there), else HEADING."""
    if unit and os.path.exists(os.path.join(os.path.dirname(unit), "commons.c")):
        return COMMONS_HEADING
    return HEADING


def heading_at(lines):
    """Index of the unit's heading line (either wording), or None."""
    return next((i for i, l in enumerate(lines) if _HEADING_RE.match(l)), None)


def umbrella(header, headers=None):
    """Whether a header of globals (a path from the root) declares nothing
    and includes another of its program's (`headers`, default the
    program's): a variables.h that only gathers the subsystem headers."""
    path = os.path.join(REPO, header)
    if not os.path.exists(path) or declarations(path):
        return False
    if headers is None:
        headers = HEADERS[P.program_of_path(header)][0]
    incs = re.findall(r'^\s*#\s*include\s*"([^"]+)"', COMMENT.sub(" ", open(path).read()), re.M)
    return any(os.path.normpath(os.path.join(P.include_root, i)) in
               {os.path.normpath(h) for h in headers if h != header} for i in incs)


def targets(prog):
    """The headers of globals a new declaration of the program can go in:
    every one but an umbrella."""
    hs = HEADERS[prog][0]
    return [h for h in hs if not umbrella(h, hs)]


def unit_texts(prog):
    """{C file from the root: its uses()} for every C file of the program."""
    return {os.path.relpath(f, REPO): uses(COMMENT.sub(" ", open(f, encoding="latin-1").read()))
            for f in sorted(glob.glob(os.path.join(REPO, HEADERS[prog][1], "*.c")))}


def users(prog, name, texts=None):
    """The C files (from the root) of the program that use `name`."""
    pat = re.compile(r"\b%s\b" % re.escape(name))
    return [f for f, t in (texts if texts is not None else unit_texts(prog)).items()
            if pat.search(t)]


def keyed(prog, name):
    """The header (from the root) a name's prefix gives: the project file's
    [programs.<prog>] decl_headers entry for the longest key that is the name
    or starts it before a `_`, else the header named for the part of the
    name before its first `_` (hud_x: hud.h)."""
    p = P.program(prog)
    table = dict(p.decl_headers)
    keys = [k for k in table if name == k or name.startswith(k + "_")]
    if keys:
        return os.path.join(p.include, table[max(keys, key=len)])
    return os.path.join(p.include, name.split("_")[0] + ".h")


def _one(counts):
    top = counts.most_common(2)
    if top and (len(top) == 1 or top[0][1] > top[1][1]):
        return top[0][0]
    return None


def home(prog, name, units):
    """The header of globals (from the root) for a declaration of `name`
    that the C files `units` (from the root) share, or None when nothing
    decides: the header its prefix gives (keyed()), else the one the users'
    file names give the most of them (menu_select.c: menu.h), else the one
    more than half of them include; a program with a single header that is not an
    umbrella, that one."""
    hs = targets(prog)
    own = keyed(prog, name)
    if own in hs:
        return own
    stems = collections.Counter(keyed(prog, os.path.splitext(os.path.basename(u))[0])
                                for u in units)
    got = _one(collections.Counter({h: n for h, n in stems.items() if h in hs}))
    if got:
        return got
    inc = collections.Counter()
    for u in units:
        if not os.path.exists(os.path.join(REPO, u)):
            continue
        text = COMMENT.sub(" ", open(os.path.join(REPO, u), encoding="latin-1").read())
        for i in set(re.findall(r'^\s*#\s*include\s*"([^"]+)"', text, re.M)):
            h = os.path.join(P.include_root, i)
            if h in hs:
                inc[h] += 1
    got = _one(inc)
    if got and inc[got] * 2 > len(units):
        return got
    return hs[0] if len(hs) == 1 else None


def include_end(lines):
    """Index of the line after the unit's opening `#include` lines: where
    declarations go so that everything below sees them."""
    end = 0
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("#include"):
            end = i + 1
        elif s and not s.startswith(("#", "/*", "*", "//")):
            break
    return end


def add_unit_decls(text, block, unit=None):
    """A unit's text with block (declaration lines) after its #include
    lines, under its heading (appended to the block already there; a new one
    is heading(unit), unit being the file's path)."""
    lines = text.split("\n")
    h = heading_at(lines)
    if h is not None:
        k = h + 1
        while k < len(lines) and lines[k].strip():
            k += 1
        new = lines[:k] + block + lines[k:]
    else:
        k = include_end(lines)
        new = lines[:k] + ["", heading(unit)] + block + lines[k:]
    return "\n".join(new)


INCLUDE = re.compile(r'^#include "([^"]+)"')


def add_include(text, header):
    """A unit's text with `#include "<header>"` (header from the root), if it
    lacks it. Its program's structs.h goes before the program's other
    headers, its functions.h after them, else after the last #include; a
    header of globals in name order among the program's others, else after
    its structs.h, else before its functions.h, else after the last
    #include."""
    inc = os.path.relpath(header, P.include_root)
    lines = text.split("\n")
    found = [(i, INCLUDE.match(l).group(1)) for i, l in enumerate(lines) if INCLUDE.match(l)]
    if any(f == inc for _, f in found):
        return text
    d = os.path.dirname(inc)
    mine = [(i, f) for i, f in found if os.path.dirname(f) == d]
    peers = [(i, f) for i, f in mine
             if os.path.basename(f) not in ("structs.h", "functions.h", "common.h")]
    if os.path.basename(inc) == "structs.h" and d:
        others = [i for i, f in mine if os.path.basename(f) != "common.h"]
        at = others[0] if others else (found[-1][0] + 1 if found else 0)
    elif os.path.basename(inc) == "functions.h" and d:
        at = (mine[-1][0] + 1) if mine else (found[-1][0] + 1 if found else 0)
    elif peers:
        later = [i for i, f in peers if f > inc]
        at = later[0] if later else peers[-1][0] + 1
    elif any(os.path.basename(f) == "structs.h" for _, f in mine):
        at = [i for i, f in mine if os.path.basename(f) == "structs.h"][-1] + 1
    elif any(os.path.basename(f) == "functions.h" for _, f in mine):
        at = [i for i, f in mine if os.path.basename(f) == "functions.h"][0]
    else:
        at = found[-1][0] + 1 if found else 0
    lines[at:at] = [f'#include "{inc}"']
    return "\n".join(lines)


def _code_lines(text):
    """Each line of text with comments and literals blanked, and whether it
    starts at brace depth 0."""
    blank = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'',
                   lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    out, depth = [], 0
    for line in blank.split("\n"):
        out.append((line, depth == 0))
        depth += line.count("{") - line.count("}")
    return out


# a one-line declaration: of a global, a prototype or a PART_NAME (no definition)
ONE_LINE_DECL = re.compile(r"^(?!static\b|typedef\b)[A-Za-z_][^={};]*;\s*(/\*.*\*/)?$")
# the heading of a unit's block of definitions or commons (datac.py)
BLOCK_HEADING = re.compile(r"^/\*\s*\w+'s\s")


def _empty_heading(lines, h):
    """Whether nothing is left under the heading (at lines[h]): the line after it
    is blank and, past blank lines and comments, the next is no one-line
    declaration, or comes under the heading of another block (`/* <unit>'s
    uninitialised data ...`)."""
    if h + 1 < len(lines) and lines[h + 1].strip():
        return False
    for line in lines[h + 1:]:
        s = line.strip()
        if BLOCK_HEADING.match(s):
            return True
        if not s or s.startswith(("/*", "*", "//")) or s.endswith("*/"):
            continue
        return not ONE_LINE_DECL.match(s)
    return True


def drop_unit_decl(text, name):
    """(text without it, [its comment lines and line]) for a unit's own
    one-line file-scope declaration of `name` (`extern T name;` or a common
    `T name;`, not a definition), with the whole-line comment directly above
    it when nothing else is under that comment; (text, None) when the unit
    has none. The heading goes when its block is left empty."""
    lines = text.split("\n")
    code = _code_lines(text)
    pat = re.compile(r"^(?:extern\s+)?(?!static\b|typedef\b)[A-Za-z_][\w \t\*]*?"
                     r"(?:\(\s*\*+\s*)?\b%s\b\s*(?:\[[^\]]*\])*\s*\)?\s*(?:\([^;]*\))?\s*;\s*$"
                     % re.escape(name))
    for i, (c, top) in enumerate(code):
        if not top or not pat.match(c.rstrip()) or c[:1].isspace():
            continue
        if re.search(r"\b%s\s*\(" % re.escape(name), c):
            continue        # a prototype: not a global's declaration
        k = i
        prev = lines[i - 1].strip() if i else ""
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        alone_below = not nxt or nxt.startswith(("/*", "//", "#"))
        if prev.endswith("*/") and alone_below and not _HEADING_RE.match(lines[i - 1]):
            j = i - 1
            while j > 0 and "/*" not in lines[j]:
                j -= 1
            if lines[j].strip().startswith("/*") and heading_at(lines[j:i]) is None:
                k = j
        taken = lines[k:i + 1]
        rest = lines[:k] + lines[i + 1:]
        h = heading_at(rest)
        if h is not None and _empty_heading(rest, h):
            cut = h - 1 if h > 0 and not rest[h - 1].strip() else h
            rest = rest[:cut] + rest[h + 1:]
        return "\n".join(rest), taken
    return text, None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-p", "--program", choices=sorted(HEADERS))
    ap.add_argument("--list", choices=("one", "several", "unused", "absolute"),
                    help="list the declarations of one class")
    ap.add_argument("--headers", action="store_true",
                    help="the table per header (externs and commons together)")
    args = ap.parse_args(argv)
    progs = [args.program] if args.program else list(HEADERS)
    if args.list:
        cls = "one unit" if args.list == "one" else args.list
        for prog in progs:
            found = sorted((r for r in rows(prog) if r[3] == cls), key=lambda r: (r[2], r[0]))
            for h, name, kind, _, users in found:
                print(f"{prog} {kind:<6} {name:<32} {' '.join(users)}  [{h}]")
        return 0
    if args.headers:
        print(f"{'':<32}" + "".join(f"{c:>10}" for c in CLASSES))
        for prog in progs:
            for h, got in per_header(rows(prog)).items():
                print(f"{h:<32}" + "".join(f"{got[c]:>10,}" for c in CLASSES))
        return 0
    print(f"{'':<8}{'':<8}" + "".join(f"{c:>10}" for c in CLASSES))
    for prog in progs:
        got = classify(prog)
        for kind in ("extern", "common"):
            print(f"{prog:<8}{kind:<8}" + "".join(f"{len(got[(kind, c)]):>10,}" for c in CLASSES))
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
