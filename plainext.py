#!/usr/bin/env python3
"""The "plain extern" list: small variables reached with lui, not $gp.

config/<region>/plain_externs.txt names symbols whose `.extern sym, size` line
the build drops from a -G 8 unit, so the assembler reaches them with lui (see
tools/ungpopt.py and docs/toolchain.md). One entry per line, `#` starts a
comment:

    D_800B71A8                    every unit
    D_800B8104 @dat00/51B54       that unit only

The scope is `@<program>/<unit>`: program main, dat00 or dat01, unit the
source file's stem (src/dat00/51B54.c is `dat00/51B54`, src/5AF4.c is
`main/5AF4`). An entry may carry several scopes, one per line. Everything that
reads the list goes through names_for(), so the build, tools/trycc.py,
tools/asmdiff.py, tools/permute.py and tools/ungpopt.py agree.

    tools/plainext.py <program>/<unit>        print the names for a unit
    tools/plainext.py --addr <program> 0x...  print the unit owning an address
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Where each program's image loads (tools/trycc.py PROGRAMS).
LOAD = {"main": 0x801C8000, "dat00": 0x80018000, "dat01": 0x80160000}
SCOPE = re.compile(r"@(main|dat00|dat01)/(\w+)$")


def list_path(region="usa"):
    return os.path.join(REPO, "config", region, "plain_externs.txt")


def read_entries(path):
    """[(name, scope)] from a list file; scope is None or `program/unit`."""
    out = []
    for n, line in enumerate(open(path), 1):
        toks = line.split("#", 1)[0].split()
        if not toks:
            continue
        if len(toks) > 2 or (len(toks) == 2 and not SCOPE.fullmatch(toks[1])):
            sys.exit(f"{path}:{n}: expected `name` or `name @program/unit`")
        out.append((toks[0], toks[1][1:] if len(toks) == 2 else None))
    return out


def names_for(program, unit, region="usa", path=None):
    """Names whose `.extern` is dropped in the given unit. With no unit
    (program or unit None) only the project-wide entries count."""
    path = path or list_path(region)
    if not os.path.exists(path):
        return set()
    here = f"{program}/{unit}" if program and unit else None
    return {name for name, scope in read_entries(path) if scope is None or scope == here}


def unit_of_path(path):
    """(program, unit) for a source file: src/dat00/51B54.c, src/5AF4.c, and
    the same without the extension or under build/ (a Makefile stem)."""
    p = os.path.relpath(os.path.abspath(path), REPO) if os.path.isabs(path) else path
    p = re.sub(r"\.c(\.o)?$", "", p)
    m = re.search(r"(?:^|/)src/(?:(dat00|dat01)/)?(\w+)$", p)
    return (m.group(1) or "main", m.group(2)) if m else (None, None)


def unit_at(program, addr, region="usa"):
    """The C unit whose text holds the address, from the split config, or None
    (assembly segment, or past the code)."""
    text = open(os.path.join(REPO, "config", region, program + ".yaml")).read()
    subs = [(int(o, 16), kind, name) for o, kind, name in re.findall(
        r"^\s*- \[0x([0-9A-Fa-f]+),\s*([.\w]+)(?:,\s*(\w+))?\]", text, re.M)]
    off, owner = addr - LOAD[program], None
    for start, kind, name in sorted(subs, key=lambda s: s[0]):
        if start > off:
            break
        if kind == "c":
            owner = name
        elif kind in ("asm", "data", "bin"):
            owner = None
    return owner


def resolve(program, unit, addr, region="usa"):
    """The unit to use: the one given, else the one owning addr."""
    if unit:
        return unit
    return unit_at(program, addr, region) if addr is not None else None


def main():
    a = sys.argv[1:]
    if len(a) == 3 and a[0] == "--addr":
        print(unit_at(a[1], int(a[2], 0)))
    elif len(a) == 1 and "/" in a[0]:
        p, u = a[0].split("/", 1)
        print("\n".join(sorted(names_for(p, u))))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
