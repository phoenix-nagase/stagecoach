#!/usr/bin/env python3
"""Write a progress report in objdiff's JSON format from the linked build.

    tools/objdiff_report.py [region] [-o FILE]   # default: usa, to stdout

Progress trackers (decmp.dev, among others) read the report that
`objdiff-cli report generate -f json` writes. This project does not use
objdiff: every build already rebuilds the retail bytes, so the measure that
matters is which functions are C and which are still assembly. This tool
writes that measure in objdiff's format (report.proto in objdiff-core):

- a unit for each C file, named `<program>/<file>` (`dat00/3F24`), whose
  functions are those its object defines; functions of the code region that
  no C file defines go into a unit `<program>/asm`;
- a function counts as matched (fuzzy match 100) when it is written in C and
  as unmatched (0) while the file includes it as assembly (`INCLUDE_ASM`,
  read from the file's preprocessed `.masm`, so a release's own assembly
  under `#if` counts for that release only);
- a unit is complete when all its functions are C;
- one category per program (main, dat00, dat01); format version 2;
- data is not measured (total_data 0): the data is rebuilt exactly whether
  or not the code that owns it is C.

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

# The boot file of each release, the version a tracker shows.
VERSIONS = {"usa": "SLUS_004.04", "eur": "SCES_006.99", "fra": "SCES_009.01", "ger": "SCES_009.02"}
CATEGORIES = {"main": "Boot module", "dat00": "dat00 (the game)", "dat01": "dat01 (runs first)"}
# objdiff's report format version (2: unit counts in the measures). Readers
# treat a report without one as the oldest format and recompute its measures.
REPORT_VERSION = 2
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


def unit_files(build, sources):
    """[(unit name, source path, object, masm)] for the C files of a program."""
    out = []
    for src in sorted(glob.glob(os.path.join(REPO, sources))):
        rel = os.path.relpath(src, REPO)
        stem = rel[len("src/"):-len(".c")]
        name = stem if "/" in stem else "main/" + stem
        base = os.path.join(build, os.path.dirname(rel), os.path.basename(stem))
        out.append((name, rel, base + ".c.o", base + ".masm"))
    return out


def measures(funcs):
    """objdiff Measures of [(name, address, size, in_c)], code only."""
    total = sum(f[2] for f in funcs)
    matched = sum(f[2] for f in funcs if f[3])
    n, done = len(funcs), sum(1 for f in funcs if f[3])
    pct = lambda a, b: 100.0 * a / b if b else 100.0
    return {"fuzzy_match_percent": pct(matched, total), "total_code": total, "matched_code": matched,
            "matched_code_percent": pct(matched, total), "total_data": 0, "matched_data": 0,
            "matched_data_percent": 100.0, "total_functions": n, "matched_functions": done,
            "matched_functions_percent": pct(done, n), "complete_code": total if done == n else 0,
            "complete_code_percent": 100.0 if done == n else 0.0, "complete_data": 0,
            "complete_data_percent": 100.0, "total_units": 1, "complete_units": 1 if done == n else 0}


def add(a, b):
    """Sum of two Measures, percentages recomputed."""
    out = {k: a[k] + b[k] for k in a if not k.endswith("percent")}
    pct = lambda x, y: 100.0 * x / y if y else 100.0
    out["matched_code_percent"] = out["fuzzy_match_percent"] = pct(out["matched_code"], out["total_code"])
    out["matched_functions_percent"] = pct(out["matched_functions"], out["total_functions"])
    out["complete_code_percent"] = pct(out["complete_code"], out["total_code"])
    out["matched_data_percent"] = out["complete_data_percent"] = 100.0
    return out


def program_units(build, prog, text, sources):
    """[(unit name, source path or None, [(name, address, size, in_c)])]."""
    elf = os.path.join(build, prog + ".elf")
    if not os.path.exists(elf):
        sys.exit("no linked ELF at %s; run make first" % os.path.relpath(elf, REPO))
    linked = {}
    for name, addr, size in symbols(elf):
        if text[0] <= addr < text[1] and size and not name.endswith(".NON_MATCHING"):
            linked.setdefault(addr, (name, size))
    by_name = {name: (addr, size) for addr, (name, size) in linked.items()}
    seen, units = set(), []
    for unit, src, obj, masm in unit_files(build, sources):
        if not os.path.exists(obj):
            sys.exit("no object %s; run make first" % os.path.relpath(obj, REPO))
        asm = set(INCLUDE.findall(open(masm).read())) if os.path.exists(masm) else set()
        funcs = []
        for name, _, _ in symbols(obj):
            if name in by_name and by_name[name][0] not in seen:
                addr, size = by_name[name]
                seen.add(addr)
                funcs.append((name, addr, size, name not in asm))
        if funcs:
            units.append((unit, src, sorted(funcs, key=lambda f: f[1])))
    rest = sorted((addr, name, size) for addr, (name, size) in linked.items() if addr not in seen)
    if rest:
        units.append((prog + "/asm", None, [(n, a, s, False) for a, n, s in rest]))
    return units


def report(region):
    build = os.path.join(REPO, "build", region)
    units, cats = [], []
    total = None
    for prog, text, sources in PROGRAMS:
        if prog != "main" and not os.path.exists(os.path.join(build, prog + ".elf")):
            continue
        m_prog = None
        for unit, src, funcs in program_units(build, prog, text, sources):
            m = measures(funcs)
            m_prog = m if m_prog is None else add(m_prog, m)
            meta = {"complete": m["complete_units"] == 1, "module_name": prog,
                    "progress_categories": [prog]}
            if src:
                meta["source_path"] = src
            else:
                meta["auto_generated"] = True
            units.append({
                "name": unit, "measures": m, "sections": [],
                "functions": [{"name": n, "size": s, "fuzzy_match_percent": 100.0 if c else 0.0,
                               "metadata": {"virtual_address": a}} for n, a, s, c in funcs],
                "metadata": meta})
        cats.append({"id": prog, "name": CATEGORIES[prog], "measures": m_prog})
        total = m_prog if total is None else add(total, m_prog)
    return {"measures": total, "units": units, "version": REPORT_VERSION, "categories": cats}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("region", nargs="?", default="usa", choices=sorted(VERSIONS))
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
