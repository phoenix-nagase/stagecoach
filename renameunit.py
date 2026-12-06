#!/usr/bin/env python3
"""Rename a unit (a C file under src/) everywhere the tree names it.

    tools/renameunit.py <program> 70DCC menu        # src/<program>/70DCC.c -> menu.c
    tools/renameunit.py --table units.txt           # `program old new` per line, # comments
    tools/renameunit.py --table units.txt --dry-run
    tools/renameunit.py --table units.txt --split   # then make split and make, every release

Units are named after their file offset when splat cuts them; a name says
what they hold. The unit's name is the C file's stem and splat's subsegment
name, so a rename changes:

- the file (git mv src/<program>/<old>.c to <new>.c; the boot module's units
  are src/<old>.c);
- the subsegments named <old> in config/<release>/<program>.yaml of every
  release (`[0x..., c, old]`, `[0x..., .rodata, old]`, ...);
- the Makefile: paths, and the bare names in the `<PROGRAM>_G0` list;
- the rows of drafts/parked.txt and drafts/tried.tsv (`program old func`);
- in src/, include/, docs/, drafts/, config/ and README.md: the forms that
  name the unit unambiguously, `<program>/<old>` (as in a path,
  `src/<program>/70DCC.c`, `asm/<release>/<program>/nonmatchings/70DCC`, or a
  `program/unit` reference) and, for the boot module, `src/<old>.c` and
  `main/<old>`; and `<old>.c` when no other program has a unit of that name.
  An offset name with a letter in it (`70DCC`, `A014`) is also rewritten as a
  bare word, since it names nothing else; a name of digits alone (`3610`)
  could be a number, so its bare uses are listed for a hand edit, as are any
  under tools/ (examples in docstrings, test fixtures).

Refused: a new name that is not lower snake_case, or that another unit of
the program already has. The generated files (asm/, the linker scripts) are
not edited: `make split` rewrites them, for every release (--split runs it
and make for each release with a split).
"""
import argparse
import glob
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

P = project.load()
PROGRAMS = {p.name: p.sources for p in P.programs.values()}
NEW_NAME = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
HEX_WITH_LETTER = re.compile(r"^(?=[0-9A-F]*[A-F])[0-9A-F]{3,}$")
TEXT_DIRS = ("src", "include", "docs", "drafts", "config")
SKIP_EXT = (".s", ".o", ".elf", ".bin", ".ld")


def units(prog):
    return {os.path.splitext(os.path.basename(p))[0]
            for p in glob.glob(os.path.join(REPO, PROGRAMS[prog], "*.c"))}


def text_files():
    out = [os.path.join(REPO, "README.md"), os.path.join(REPO, "Makefile")]
    for d in TEXT_DIRS:
        for root, _, files in os.walk(os.path.join(REPO, d)):
            if "/drafts/loop" in root:
                continue
            out += [os.path.join(root, f) for f in files if not f.endswith(SKIP_EXT)]
    return out


def patterns(prog, old, new, shared_stem):
    """[(regex, replacement)] for the forms that name the unit."""
    o = re.escape(old)
    pats = [
        # dat00/70DCC (src/dat00/..., asm/<r>/dat00/nonmatchings/... is the
        # next form), and the boot module's main/3610.
        (re.compile(r"(?<![\w$])(%s/)%s(?![\w])" % (prog, o)), r"\g<1>" + new),
        (re.compile(r"(\b%s/nonmatchings/)%s(?![\w])" % (prog, o)), r"\g<1>" + new),
        # splat: [0x70DCC, c, 70DCC] and its .rodata/.data/.bss entries.
        (re.compile(r"(\[0x[0-9A-Fa-f]+,\s*\.?\w+,\s*)%s(\s*\])" % o), r"\g<1>" + new + r"\g<2>"),
        # and its dictionary form: {start: 0x7930, type: .sdata, name: 70DCC, ...}.
        (re.compile(r"(\{\s*start:\s*0x[0-9A-Fa-f]+,[^}\n]*\bname:\s*)%s(?=\s*[,}])" % o), r"\g<1>" + new),
        # parked.txt / tried.tsv rows: `dat00 70DCC func`.
        (re.compile(r"(^%s[ \t]+)%s(?=[ \t])" % (prog, o), re.M), r"\g<1>" + new),
    ]
    if P.program(prog).boot:
        pats.append((re.compile(r"(?<![\w$/])(%s/)%s(?=\.c\b)" % (re.escape(PROGRAMS[prog]), o)),
                     r"\g<1>" + new))
    if not shared_stem:
        pats.append((re.compile(r"(?<![\w$])%s(?=\.c\b)" % o), new))
        if HEX_WITH_LETTER.match(old):
            pats.append((re.compile(r"(?<![\w$])%s(?![\w])" % o), new))
    return pats


def makefile_list(text, old, new, prog=None):
    """The bare unit names of the program's `<PROGRAM>_G0 :=` line (its units
    built with -G0; tools/batch.py reads it), or of any such line."""
    var = re.escape(prog.upper()) if prog else r"\w+"
    return re.sub(r"^(%s_G0\s*:=.*)$" % var,
                  lambda m: re.sub(r"(?<![\w])%s(?![\w])" % re.escape(old), new, m.group(1)),
                  text, flags=re.M)


def plan(entries):
    have = {p: units(p) for p in PROGRAMS}
    out = []
    for prog, old, new in entries:
        if prog not in PROGRAMS:
            sys.exit(f"unknown program {prog}")
        if old not in have[prog]:
            sys.exit(f"{prog}: no unit {old} ({PROGRAMS[prog]}/{old}.c)")
        if not NEW_NAME.match(new):
            sys.exit(f"{prog} {old}: {new!r} is not lower snake_case")
        if new in have[prog]:
            sys.exit(f"{prog}: a unit is already called {new}")
        have[prog].discard(old)
        have[prog].add(new)
        shared = any(old in units(q) for q in PROGRAMS if q != prog)
        out.append((prog, old, new, shared))
    return out


def apply(prog, old, new, shared, dry_run):
    pats = patterns(prog, old, new, shared)
    changed, leftover = [], []
    bare = re.compile(r"(?<![\w$])%s(?![\w])" % re.escape(old))
    for path in text_files():
        try:
            text = open(path).read()
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        new_text = text
        for rx, rep in pats:
            new_text = rx.sub(rep, new_text)
        if os.path.basename(path) == "Makefile":
            new_text = makefile_list(new_text, old, new, prog)
        if new_text != text:
            changed.append(os.path.relpath(path, REPO))
            if not dry_run:
                open(path, "w").write(new_text)
        for n, line in enumerate(new_text.splitlines(), 1):
            if bare.search(line) and not re.search(r"0x%s|_8?0*%s" % (re.escape(old), re.escape(old)), line):
                leftover.append(f"{os.path.relpath(path, REPO)}:{n}: {line.strip()[:100]}")
    for path in glob.glob(os.path.join(REPO, "tools", "**", "*.py"), recursive=True):
        for n, line in enumerate(open(path), 1):
            if re.search(r"(?<![\w$])%s/%s(?![\w])|(?<![\w$])%s\.c\b" % (prog, re.escape(old), re.escape(old)), line):
                leftover.append(f"{os.path.relpath(path, REPO)}:{n}: {line.strip()[:100]}")
    src = os.path.join(PROGRAMS[prog], old + ".c")
    dst = os.path.join(PROGRAMS[prog], new + ".c")
    if not dry_run:
        subprocess.run(["git", "-C", REPO, "mv", src, dst], check=True)
    return changed, leftover


def split_and_build():
    for region in sorted(os.listdir(os.path.join(REPO, "config"))):
        if not os.path.isdir(os.path.join(REPO, "asm", region)):
            continue
        subprocess.run(["make", "-C", REPO, "split", f"REGION={region}"],
                       stdout=subprocess.DEVNULL, check=True)
        r = subprocess.run(["make", "-C", REPO, "-j8", f"REGION={region}"],
                           capture_output=True, text=True)
        print((r.stdout.strip().splitlines() or ["(no output)"])[-1])


def read_table(path):
    out = []
    for n, line in enumerate(open(path), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        t = line.split()
        if len(t) != 3:
            sys.exit(f"{path}:{n}: want `program old new`, got {line!r}")
        out.append(tuple(t))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("program", nargs="?")
    ap.add_argument("old", nargs="?")
    ap.add_argument("new", nargs="?")
    ap.add_argument("--table", help="file of `program old new` lines")
    ap.add_argument("--dry-run", action="store_true", help="say what would change")
    ap.add_argument("--split", action="store_true",
                    help="then make split and make for every release with a split")
    args = ap.parse_args(argv)
    entries = read_table(args.table) if args.table else []
    if args.program:
        if not (args.old and args.new):
            ap.error("give program, old and new")
        entries.append((args.program, args.old, args.new))
    if not entries:
        ap.error("nothing to rename")
    for prog, old, new, shared in plan(entries):
        changed, leftover = apply(prog, old, new, shared, args.dry_run)
        print(f"{prog} {old} -> {new}: {len(changed)} files"
              + (" (another program has a unit of that name: bare file names left)" if shared else ""))
        for line in leftover:
            print(f"  left  {line}")
    if args.dry_run:
        print("dry run: nothing written")
    elif args.split:
        split_and_build()
    return 0


if __name__ == "__main__":
    sys.exit(main())
