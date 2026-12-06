#!/usr/bin/env python3
"""Write a progress report in objdiff's JSON format from the linked build.

    tools/objdiff_report.py [region] [-o FILE]   # default: the reference release, to stdout

Progress trackers (decmp.dev, ByteMatch) read the report that
`objdiff-cli report generate -f json` writes. Every build here already
rebuilds the retail bytes, so the report counts what splat-based projects
that use objdiff count when they compare the matching build with itself
(Silent Hill's and FF7's decompilations, for example), in objdiff's format
(report.proto in objdiff-core, version 2):

- a unit for each C file, named `<program>/<file>` (`dat00/flt_main`), with the
  functions its object defines; functions of the code region that no C file
  defines go into a unit `<program>/asm`;
- a function is matched (fuzzy match 100) when it is written in C, and
  unmatched (0) while the file includes it as assembly (`INCLUDE_ASM`, read
  from the file's preprocessed `.masm`, so a release's own assembly under
  `#if` counts for that release only);
- except that assembly which was never C counts as matched, as splat's
  `hasm` (hand-written assembly) segments do in those projects: Sony's
  hand-written library routines and the data islands in the code, each
  marked in the C file by a comment on its line,
  `INCLUDE_ASM(...); /* HASM: hand-written assembly */`;
- data is the allocated, non-code sections of each object, cleared ones
  (`.sbss`, `.bss`, NOBITS) included, as objdiff's report counts them
  (`SectionKind::Data | SectionKind::Bss`). A C file's data is
  matched; the raw data splits that splat still emits as assembly
  (`asm/<region>/<program>/data/*.s`, not yet owned by a C file) are units of
  their own, `<program>/data/<name>`, and count as unmatched data, except a
  split the splat config marks `# HASM(data): ...` above its line (the tables
  of a hand-written routine), which is matched as its routine is;
- a unit is complete when all its code and data are matched;
- one category per program (its `category` in stagecoach.toml).

Needs a build of the release (`make REGION=<region>`); readelf from the
MIPS binutils must be in PATH. The numbers agree with tools/progress.py.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from progress import CROSS, PROGRAMS  # noqa: E402

import project  # noqa: E402

P = project.load()
# The version of each release a tracker shows: its boot file, or the
# project file's `version` where two releases share one.
VERSIONS = {t: P.release(t).version for t in P.release_tags()}
CATEGORIES = {p.name: p.category for p in P.programs.values()}
# objdiff's report format version (2: unit counts in the measures). Readers
# treat a report without one as the oldest format and recompute its measures.
REPORT_VERSION = 2
HASM = re.compile(r'^\s*INCLUDE(?:_REGION)?_ASM\(\s*"[^"]*"\s*,\s*(\w+)\s*\);\s*/\*\s*HASM:', re.M)
# A section header of `readelf -SW`: name, type, size, flags.
SECTION = re.compile(r"\]\s+(\S+)\s+(\S+)\s+[0-9a-f]+\s+[0-9a-f]+\s+([0-9a-f]+)\s+[0-9a-f]+\s+([A-Za-z]*)\s+\d+")
# A raw data split that was never C: its yaml line follows a comment that
# says so, `# HASM(data): the tables of a hand-written routine` (docs/tags.md).
# The line is a list (`- [0xFB40, data, name]`) or, for a cleared piece, a
# mapping with a name (`- {start: ..., type: sbss, vram: ..., name: name}`).
HASM_DATA = re.compile(r"((?:^[ \t]*#[^\n]*\n)+)[ \t]*- (?:\[0x[0-9A-Fa-f]+,\s*\w+,\s*(\w+)\]"
                       r"|\{[^}\n]*\bname:\s*(\w+)[^}\n]*\})", re.M)


def hasm_data(yaml_text):
    """Names of the raw splits of a splat config marked HASM(data)."""
    return {listed or mapped for comment, listed, mapped in HASM_DATA.findall(yaml_text)
            if "HASM(data):" in comment}


INCLUDE = re.compile(r'^\s*\.include\s+"asm/[^"]*/nonmatchings/[^"]*/(\w+)\.s"', re.M)


def symbols(path):
    """[(name, address, size)] of the FUNC symbols an object or ELF defines."""
    r = subprocess.run([CROSS + "readelf", "-sW", path], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(r.stderr)
    out = []
    for line in r.stdout.splitlines():
        cols = line.split()
        if len(cols) < 8 or cols[3] != "FUNC" or cols[6] == "UND":
            continue
        out.append((cols[7], int(cols[1], 16), int(cols[2], 0)))
    return out


def data_sections(path):
    """[(section, size)] of an object's allocated sections that are not code."""
    r = subprocess.run([CROSS + "readelf", "-SW", path], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(r.stderr)
    return image_data(r.stdout)


def image_data(section_headers):
    """data_sections from the text of `readelf -SW`: data and cleared
    (NOBITS) sections, as objdiff counts both as data."""
    out = []
    for m in SECTION.finditer(section_headers):
        name, typ, size, flags = m.group(1), m.group(2), int(m.group(3), 16), m.group(4)
        if "A" in flags and "X" not in flags and typ in ("PROGBITS", "NOBITS") and size \
                and not name.startswith((".reginfo", ".MIPS", ".pdr", ".gnu")):
            out.append((name, size))
    return out


def unit_files(build, sources, prog=None):
    """[(unit name, source path, object, masm)] for the C files of a program
    (by default the one whose files `sources` matches)."""
    prog = prog or P.program_of_path(os.path.join(os.path.dirname(sources), "x.c"))
    out = []
    for src in sorted(glob.glob(os.path.join(REPO, sources))):
        rel = os.path.relpath(src, REPO)
        stem = os.path.basename(rel)[:-len(".c")]
        name = f"{prog}/{stem}"
        base = os.path.join(build, os.path.dirname(rel), stem)
        out.append((name, rel, base + ".c.o", base + ".masm"))
    return out


def pct(a, b):
    return 100.0 * a / b if b else 100.0


def percents(m):
    """Fill in the percentages of Measures m from its counts."""
    m["matched_code_percent"] = m["fuzzy_match_percent"] = pct(m["matched_code"], m["total_code"])
    m["matched_data_percent"] = pct(m["matched_data"], m["total_data"])
    m["matched_functions_percent"] = pct(m["matched_functions"], m["total_functions"])
    m["complete_code_percent"] = pct(m["complete_code"], m["total_code"])
    m["complete_data_percent"] = pct(m["complete_data"], m["total_data"])
    return m


def measures(funcs, data=()):
    """objdiff Measures of one unit: funcs [(name, address, size, matched)],
    data [(section, size, matched)]."""
    code, done_code = sum(f[2] for f in funcs), sum(f[2] for f in funcs if f[3])
    dat, done_dat = sum(d[1] for d in data), sum(d[1] for d in data if d[2])
    complete = done_code == code and done_dat == dat
    return percents({
        "fuzzy_match_percent": 0.0, "total_code": code, "matched_code": done_code,
        "matched_code_percent": 0.0, "total_data": dat, "matched_data": done_dat,
        "matched_data_percent": 0.0, "total_functions": len(funcs),
        "matched_functions": sum(1 for f in funcs if f[3]), "matched_functions_percent": 0.0,
        "complete_code": code if complete else 0, "complete_code_percent": 0.0,
        "complete_data": dat if complete else 0, "complete_data_percent": 0.0,
        "total_units": 1, "complete_units": 1 if complete else 0})


def add(a, b):
    """Sum of two Measures, percentages recomputed."""
    return percents({k: a[k] + b[k] for k in a if not k.endswith("percent")} |
                    {k: 0.0 for k in a if k.endswith("percent")})


def program_units(build, prog, text, sources):
    """[(unit name, source path or None, funcs, data)]: funcs
    [(name, address, size, matched)], data [(section, size, matched)]."""
    elf = os.path.join(build, prog + ".elf")
    if not os.path.exists(elf):
        sys.exit("no linked ELF at %s; run make first" % os.path.relpath(elf, REPO))
    linked = {}
    for name, addr, size in symbols(elf):
        if text[0] <= addr < text[1] and size and not name.endswith(".NON_MATCHING"):
            linked.setdefault(addr, (name, size))
    by_name = {name: (addr, size) for addr, (name, size) in linked.items()}
    seen, units = set(), []
    for unit, src, obj, masm in unit_files(build, sources, prog):
        if not os.path.exists(obj):
            sys.exit("no object %s; run make first" % os.path.relpath(obj, REPO))
        asm = set(INCLUDE.findall(open(masm).read())) if os.path.exists(masm) else set()
        hasm = set(HASM.findall(open(os.path.join(REPO, src)).read()))
        funcs = []
        for name, _, _ in symbols(obj):
            if name in by_name and by_name[name][0] not in seen:
                addr, size = by_name[name]
                seen.add(addr)
                funcs.append((name, addr, size, name not in asm or name in hasm))
        data = [(s, n, True) for s, n in data_sections(obj)]
        if funcs or data:
            units.append((unit, src, sorted(funcs, key=lambda f: f[1]), data))
    rest = sorted((addr, name, size) for addr, (name, size) in linked.items() if addr not in seen)
    if rest:
        units.append((prog + "/asm", None, [(n, a, s, False) for a, n, s in rest], []))
    region = os.path.basename(build)
    # Only the splits this link uses: a split that a C file has since taken
    # over, or that was cut differently, leaves a stale object in build/.
    script = os.path.join(REPO, "config", region, P.program(prog).ld)
    linked_objs = open(script).read() if os.path.exists(script) else None
    config = os.path.join(REPO, "config", region, prog + ".yaml")
    never_c = hasm_data(open(config).read()) if os.path.exists(config) else set()
    for obj in sorted(glob.glob(os.path.join(build, "asm", region, prog, "data", "*.s.o"))):
        if linked_objs is not None and os.path.relpath(obj, REPO) + "(" not in linked_objs:
            continue
        name = os.path.basename(obj).split(".")[0]
        data = [(s, n, name in never_c) for s, n in data_sections(obj)]
        if data:
            units.append(("%s/data/%s" % (prog, os.path.basename(obj)[:-len(".s.o")]), None, [], data))
    return units


def report(region):
    build = os.path.join(REPO, "build", region)
    units, cats = [], []
    total = None
    for prog, text, sources in PROGRAMS:
        if not P.program(prog).boot and not os.path.exists(os.path.join(build, prog + ".elf")):
            continue
        m_prog = None
        for unit, src, funcs, data in program_units(build, prog, text, sources):
            m = measures(funcs, data)
            m_prog = m if m_prog is None else add(m_prog, m)
            meta = {"complete": m["complete_units"] == 1, "module_name": prog,
                    "progress_categories": [prog]}
            if src:
                meta["source_path"] = src
            else:
                meta["auto_generated"] = True
            units.append({
                "name": unit, "measures": m,
                "sections": [{"name": s, "size": n, "fuzzy_match_percent": 100.0 if ok else 0.0}
                             for s, n, ok in data],
                "functions": [{"name": n, "size": s, "fuzzy_match_percent": 100.0 if c else 0.0,
                               "metadata": {"virtual_address": a}} for n, a, s, c in funcs],
                "metadata": meta})
        cats.append({"id": prog, "name": CATEGORIES[prog], "measures": m_prog})
        total = m_prog if total is None else add(total, m_prog)
    return {"measures": total, "units": units, "version": REPORT_VERSION, "categories": cats}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("region", nargs="?", default=P.reference, choices=sorted(VERSIONS))
    ap.add_argument("-o", "--out", help="file to write (default: stdout)")
    args = ap.parse_args(argv)
    text = json.dumps(report(args.region), indent=0, sort_keys=False) + "\n"
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
