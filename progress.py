#!/usr/bin/env python3
"""Report how much of each target is real C rather than included assembly.

Counted from the linked ELF rather than from the split assembly. splat skips
generating assembly for a function once it exists in C, so the assembly alone
no longer says what the whole set of functions is; the ELF does, with a size for
every function whichever source it came from.

A function counts as converted when it is defined in C rather than pulled in by
an INCLUDE_ASM stub. The build is byte-identical either way, by design, so this
measures conversion and not a green build.

A function counts as named when its symbol is anything but the address name
splat gives it (func_XXXXXXXX). Names come from the symbol files; see "Naming a
function" in docs/workflow.md.

    tools/progress.py [region]            # the report
    tools/progress.py [region] --list     # and the converted functions
    tools/progress.py [region] --readme   # rewrite the Status table in README.md

After the per-program lines (which other scripts parse, so they keep their
form) come the other measures of the work, each per program:

- left to convert: assembly stubs that are not parked as hand-written
  assembly or data ([asm:handwritten], [asm:data] rows of drafts/parked.txt;
  shown only where the parked list exists);
- data named: data addresses in the linked ELF (outside the code) with a name
  other than the D_XXXXXXXX that splat gives;
- types: struct definitions in the headers and sources, those still named
  after an address or Unk, and the raw offset accesses left in the C
  (`*(T *)(p + N)` and `((T *)p)[N]`, by text; tools/structs.py offsets
  lists them exactly);
- steering tags: the FAKE/ALIAS/PROTO tags in the source (docs/tags.md), which
  a clean-up pass brings down;
- releases: each other release: not started, configured, built or verifying,
  with the number of pieces that differ from USA (docs/regions.md) and, once
  configured, the functions still included as its own assembly.
"""
import argparse
import glob
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CROSS = "mipsel-linux-gnu-"
GREEN, BOLD, YELLOW, RESET = "\033[32m", "\033[1m", "\033[33m", "\033[0m"

# The code region of each program, its C sources; everything else in the one
# output section is read-only or writable data.
ADDRESS_NAME = re.compile(r"^func_[0-9A-Fa-f]{8}$")

# The other releases and the pieces of each that need a regional variant,
# from docs/regions.md ("Supporting another release"), in the recommended order.
RELEASES = [("eur", 58), ("fra", 110), ("ger", 110), ("jpn1", 132), ("jpn", 130)]
DATA_ADDRESS_NAME = re.compile(r"^(D_|jtbl_|jumptable_)[0-9A-Fa-f]{8}$")
# an address in a type name: a run of five or more hex characters with a
# digit in it (MdlFaceF's "dFaceF" is a word, S8005CABC an address)
ADDRESS_TYPE = re.compile(r"(?<![0-9A-Fa-f])(?=[0-9A-Fa-f]{5,})[A-Fa-f]*[0-9]|^(struct )?[Uu]nk")
RAW_OFFSET = re.compile(r"\*\s*\(\s*[\w ]+\*+\s*\)\s*\(\s*[\w>.-]+\s*\+\s*(?:0x[0-9A-Fa-f]+|\d+)\s*\)"
                        r"|\(\s*\(\s*[\w ]+\*+\s*\)\s*[\w>.-]+\s*\)\s*\[\s*(?:0x[0-9A-Fa-f]+|\d+)\s*\]")

# The row of README.md's Status table each program fills.
README_ROWS = {
    "main": "`SLUS_004.04` resident module",
    "dat00": "`ACE2.DAT` entry 0, `dat00` (the game)",
    "dat01": "`ACE2.DAT` entry 1, `dat01` (runs first)",
}

PROGRAMS = [
    ("main", (0x801CB60C, 0x801DCB38), "src/*.c"),
    ("dat00", (0x8001BF24, 0x800AA874), "src/dat00/*.c"),
    ("dat01", (0x80160CBC, 0x8016F938), "src/dat01/*.c"),
]


def functions(elf, text):
    """name -> size for every function symbol in the code region."""
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(r.stderr)
    out = {}
    for line in r.stdout.splitlines():
        cols = line.split()
        # Num: Value Size Type Bind Vis Ndx Name
        if len(cols) < 8 or cols[3] != "FUNC":
            continue
        addr, size, name = int(cols[1], 16), int(cols[2], 0), cols[7]
        if name.endswith(".NON_MATCHING") or size == 0:
            continue
        if text[0] <= addr < text[1]:
            out[name] = size
    return out


def data_symbols(elf, text):
    """(data addresses, named ones) in the linked ELF, outside the code."""
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
    by = {}
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) < 8 or c[3] not in ("OBJECT", "NOTYPE") or c[6] in ("UND", "ABS"):
            continue
        name, addr = c[7], int(c[1], 16)
        if text[0] <= addr < text[1] or name.endswith(".NON_MATCHING") \
                or name.startswith((".", "$", "_MACRO", "gcc2", "__gnu")) or re.match(r"^L[0-9A-F]{8}$", name):
            continue
        by.setdefault(addr, set()).add(name)
    named = sum(1 for names in by.values() if any(not DATA_ADDRESS_NAME.match(n) for n in names))
    return len(by), named


def parked_asm():
    """{(program, function)} parked as assembly for good, or None without
    the parked list."""
    path = os.path.join(REPO, "drafts", "parked.txt")
    if not os.path.exists(path):
        return None
    import tags
    with open(path) as f:
        return {(prog, func) for prog, func, t, _ in tags.parked_rows(f.read())
                if "asm:handwritten" in t or "asm:data" in t}


def raw_offsets(sources):
    n = 0
    for path in glob.glob(os.path.join(REPO, sources)):
        n += len(RAW_OFFSET.findall(open(path, errors="replace").read()))
    return n


def other_measures(region, extra):
    """The lines after the per-program ones: see the docstring."""
    import structs
    import tags
    progs = [p for p, _, _ in PROGRAMS if p in extra]
    head = "".join(f"{p if p != 'main' else 'boot':>17}" for p in progs)
    print(f"\n  {'':<20}{head}")
    asm = parked_asm()
    if asm is not None:
        row = "".join(f"{extra[p]['left']:>17,}" for p in progs)
        print(f"  {'left to convert':<20}{row}")
    row = "".join(f"{extra[p]['data'][1]:>8,} / {extra[p]['data'][0]:<6,}" for p in progs)
    print(f"  {'data named':<20}{row}")
    row = "".join(f"{extra[p]['raw']:>17,}" for p in progs)
    print(f"  {'raw offsets in C':<20}{row}")
    defs = structs.struct_defs(REPO)
    seen = {}
    for name, f, line, _ in defs:
        seen.setdefault((f, line), name)
    addr_named = sum(1 for n in seen.values() if ADDRESS_TYPE.search(n))
    print(f"  {'struct types':<20}{len(seen):>8,} defined, {addr_named:,} still named after an address or Unk")
    kinds = {}
    for t in tags.all_tags(tags.source_files()):
        k = f"FAKE({t[3]})" if t[2] == "FAKE" else t[2]
        kinds[k] = kinds.get(k, 0) + 1
    total = sum(kinds.values())
    print(f"  {'steering tags':<20}{total:>8,}  (" + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])) + ")")
    print(f"  {'releases':<20}{region} built")
    for rel, pieces in RELEASES:
        built = os.path.exists(os.path.join(REPO, "build", rel, "main.elf"))
        started = os.path.isdir(os.path.join(REPO, "config", rel))
        if not started:
            print(f"  {'':<20}{rel:<5} not started, {pieces} pieces need a regional variant")
            continue
        state = ("verifies" if release_verifies(rel) else "built, does not verify") if built else "configured"
        left = region_asm_left(rel)
        print(f"  {'':<20}{rel:<5} {state}, {pieces} pieces differ from USA, "
              f"{left} function(s) of its own still assembly")


def release_verifies(rel):
    """Whether every program image built for release rel equals the disc's
    (what tools/verify.py checks, without the executables' headers)."""
    disc = os.path.join(REPO, "disc", rel)
    wants = [os.path.join(disc, "main.text")] + sorted(glob.glob(os.path.join(disc, "dat[0-9][0-9].text")))
    for want in wants:
        got = os.path.join(REPO, "build", rel, os.path.basename(want))
        if not (os.path.exists(want) and os.path.exists(got)):
            return False
        if open(want, "rb").read() != open(got, "rb").read():
            return False
    return True


def region_macros(rel):
    """The REGION_ macros defined when building release rel
    (include/common.h)."""
    m = {f"REGION_{rel.upper()}"}
    if rel in ("eur", "fra", "ger"):
        m |= {"REGION_EUROPE", "REGION_PAL"}
    if rel in ("fra", "ger"):
        m.add("REGION_FRA_GER")
    if rel in ("jpn", "jpn1"):
        m.add("REGION_JAPAN")
    return m


def region_asm_left(rel):
    """Functions of release rel still included as its own assembly
    (INCLUDE_REGION_ASM, docs/regions.md): the lines that the release's
    #if/#ifdef on REGION_ macros keep. A condition on anything else is taken
    to be true."""
    macros = region_macros(rel)

    def holds(cond):
        cond = cond.split("/*")[0].split("//")[0].strip()
        if not re.search(r"\bREGION_\w+", cond):
            return cond != "0"
        expr = re.sub(r"defined\s*\(\s*(\w+)\s*\)|defined\s+(\w+)",
                      lambda mm: str((mm.group(1) or mm.group(2)) in macros), cond)
        expr = re.sub(r"\bREGION_\w+\b", lambda mm: str(mm.group(0) in macros), expr)
        expr = expr.replace("||", " or ").replace("&&", " and ").replace("!", " not ")
        return bool(eval(expr))

    n = 0
    for path in glob.glob(os.path.join(REPO, "src", "**", "*.c"), recursive=True):
        stack = []          # (this branch active, some branch taken) per level
        for line in open(path, encoding="utf-8", errors="replace"):
            t = line.strip()
            active = all(a for a, _ in stack)
            if t.startswith("#ifdef"):
                v = holds(f"defined({t.split()[1]})")
                stack.append((v, v))
            elif t.startswith("#ifndef"):
                name = t.split()[1]
                v = not name.startswith("REGION_") or name not in macros
                stack.append((v, v))
            elif t.startswith("#if"):
                v = holds(t[3:])
                stack.append((v, v))
            elif t.startswith("#elif") and stack:
                taken = stack[-1][1]
                v = not taken and holds(t[5:])
                stack[-1] = (v, taken or v)
            elif t.startswith("#else") and stack:
                taken = stack[-1][1]
                stack[-1] = (not taken, True)
            elif t.startswith("#endif") and stack:
                stack.pop()
            elif active and t.startswith("INCLUDE_REGION_ASM("):
                n += 1
    return n


# Parameter declarations between `)` and `{` of an old-style (K&R) definition,
# as in tools/twins.py: `int printf(fmt, a1) char *fmt; int a1; {`.
OLD_STYLE = r"(?:[A-Za-z_][\w \*,]*;\s*)*"


def converted(sources):
    names = set()
    for path in glob.glob(os.path.join(REPO, sources)):
        text = open(path).read()
        stubs = set(re.findall(r'INCLUDE_ASM\("[^"]+",\s*(\w+)\)', text))
        for name in re.findall(r"^[A-Za-z_][\w \*]*?\b(\w+)\s*\([^;{]*\)\s*" + OLD_STYLE + r"\{",
                               text, re.M):
            if name not in stubs:
                names.add(name)
    return names


def write_readme(stats):
    """Rewrite the In C and Named cells of the Status table from `stats`."""
    path = os.path.join(REPO, "README.md")
    text = open(path).read()
    for prog, (done_fn, total_fn, done_by, total_by, named_fn) in stats.items():
        row = re.compile(r"^(\| " + re.escape(README_ROWS[prog]) + r" \| [^|]+ \| ✅ \|).*$", re.M)
        cells = (f" {done_fn:,} / {total_fn:,} functions, {done_by:,} / {total_by:,} bytes"
                 f" | {named_fn:,} / {total_fn:,} functions |")
        text, n = row.subn(lambda m: m.group(1) + cells, text)
        if n != 1:
            sys.exit(f"README.md: no Status row for {prog}")
    open(path, "w").write(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("region", nargs="?", default="usa")
    ap.add_argument("--list", action="store_true", help="list converted functions")
    ap.add_argument("--brief", action="store_true", help="only the per-program lines")
    ap.add_argument("--readme", action="store_true",
                    help="rewrite the Status table in README.md")
    args = ap.parse_args()

    print(f"{BOLD}Ace Combat 2 [{args.region}]{RESET}")
    done, stats, extra = {}, {}, {}
    for prog, text, sources in PROGRAMS:
        elf = os.path.join(REPO, "build", args.region, f"{prog}.elf")
        if not os.path.exists(elf):
            if prog == "main":
                sys.exit(f"{YELLOW}no linked ELF at {os.path.relpath(elf, REPO)}; "
                         f"run `make` first{RESET}")
            continue
        sizes = functions(elf, text)
        names = converted(sources)
        mine = {n: s for n, s in sizes.items() if n in names}
        if prog == "main":
            done = mine
        total_fn, total_by = len(sizes), sum(sizes.values())
        done_fn, done_by = len(mine), sum(mine.values())
        label = "" if prog == "main" else f"{prog}  "
        print(f"  {label}functions  {done_fn:>5} / {total_fn:<5} "
              f"{GREEN}{100 * done_fn / total_fn:5.1f}%{RESET}")
        print(f"  {label}bytes      {done_by:>6} / {total_by:<6} "
              f"{GREEN}{100 * done_by / total_by:5.1f}%{RESET}")
        named_fn = sum(1 for n in sizes if not ADDRESS_NAME.match(n))
        print(f"  {label}named      {named_fn:>5} / {total_fn:<5} "
              f"{GREEN}{100 * named_fn / total_fn:5.1f}%{RESET}")
        stats[prog] = (done_fn, total_fn, done_by, total_by, named_fn)
        asm = parked_asm()
        stubs = [n for n in sizes if n not in names]
        extra[prog] = {
            "left": None if asm is None else sum(1 for n in stubs if (prog, n) not in asm),
            "data": data_symbols(elf, text),
            "raw": raw_offsets(sources),
        }
    if not args.brief:
        other_measures(args.region, extra)
    if args.readme:
        write_readme(stats)
    if args.list:
        for name in sorted(done, key=lambda n: -done[n]):
            print(f"    {name:<24} {done[name]:>6} bytes")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
