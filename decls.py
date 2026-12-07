#!/usr/bin/env python3
"""Where the declarations in each program's variables.h are used.

    tools/decls.py                 # the table, per program
    tools/decls.py --list one      # the declarations only one unit uses
    tools/decls.py --list several -p <program>

Each `extern` and each common in each program's variables.h (include/ and
include/<program>/, as stagecoach.toml says) is put in one of four classes:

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
release's ELF places it. Only top-level declarations count: the members of a
struct written in the header are not declarations of their own, and neither
is a struct or union definition with no declarator.

Comments are ignored when counting uses. Reads the linked ELFs of every
release that is built (run make, or tools/allregions.sh).
This measures the header half of moving the data into C (README roadmap).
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


HEADERS = {p.name: (p.variables, p.sources) for p in P.programs.values()}
DECL = re.compile(r"(\w+)\s*(?:\[[^\]]*\])*\s*;")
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
        m = DECL.search(s)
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


def classify(prog):
    """{(kind, class): [(name, units)]} for one program's header."""
    header, src = HEADERS[prog]
    defined = placed_symbols(prog)
    texts = {os.path.relpath(f, REPO): uses(COMMENT.sub(" ", open(f).read()))
             for f in sorted(glob.glob(os.path.join(REPO, src, "*.c")))}
    out = collections.defaultdict(list)
    for name, kind, st in declarations(os.path.join(REPO, header)):
        pat = re.compile(r"\b%s\b" % re.escape(name))
        users = [f for f, t in texts.items() if pat.search(t)]
        symbol = (part(st) or (name, name))[1]
        cls = ("unused" if not users else "absolute" if symbol not in defined else
               "one unit" if len(users) == 1 else "several")
        out[(kind, cls)].append((name, users))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("-p", "--program", choices=sorted(HEADERS))
    ap.add_argument("--list", choices=("one", "several", "unused", "absolute"),
                    help="list the declarations of one class")
    args = ap.parse_args(argv)
    progs = [args.program] if args.program else list(HEADERS)
    if args.list:
        cls = "one unit" if args.list == "one" else args.list
        for prog in progs:
            for (kind, c), items in sorted(classify(prog).items()):
                if c == cls:
                    for name, users in items:
                        print(f"{prog} {kind:<6} {name:<32} {' '.join(users)}")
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
