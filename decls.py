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
  absolute   not a symbol the program's ELF places in a section: another
             program's memory, the BIOS area, an address inside an object,
             or a small common the linker script defines at retail's address.
             Moving the data does not touch these; typing the objects does.

Comments are ignored when counting uses. Reads the linked ELFs (run make).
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


def placed_symbols(prog, region=P.reference):
    """The names the program's ELF places in a section (not absolute)."""
    elf = os.path.join(REPO, "build", region, f"{prog}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no {os.path.relpath(elf, REPO)}: run make first")
    out = set()
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) >= 8 and c[6].isdigit():
            out.add(c[7])
    return out


HEADERS = {p.name: (p.variables, p.sources) for p in P.programs.values()}
DECL = re.compile(r"(\w+)\s*(?:\[[^\]]*\])*\s*;")
CLASSES = ("one unit", "several", "unused", "absolute")


def declarations(path):
    """[(name, 'extern' | 'common', line)] for the top-level declarations."""
    out = []
    for line in open(path):
        s = line.strip()
        if not s.endswith(";") or s.startswith(("#", "//", "/*", "*", "typedef", "struct", "}")):
            continue
        m = DECL.search(s)
        if m:
            out.append((m.group(1), "extern" if s.startswith("extern") else "common", s))
    return out


def classify(prog):
    """{(kind, class): [(name, units)]} for one program's header."""
    header, src = HEADERS[prog]
    defined = placed_symbols(prog)
    texts = {os.path.relpath(f, REPO): COMMENT.sub(" ", open(f).read())
             for f in sorted(glob.glob(os.path.join(REPO, src, "*.c")))}
    out = collections.defaultdict(list)
    for name, kind, _ in declarations(os.path.join(REPO, header)):
        pat = re.compile(r"\b%s\b" % re.escape(name))
        users = [f for f, t in texts.items() if pat.search(t)]
        cls = ("absolute" if name not in defined else
               "unused" if not users else "one unit" if len(users) == 1 else "several")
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
