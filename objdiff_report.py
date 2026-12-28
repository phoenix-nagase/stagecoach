#!/usr/bin/env python3
"""Write a progress report in objdiff's JSON format from the linked build.

    tools/objdiff_report.py [region] [-o FILE]   # default: the reference release, to stdout

Progress trackers (decmp.dev, ByteMatch) read the report that
`objdiff-cli report generate -f json` writes. Every build here already
rebuilds the retail bytes, so the report counts what splat-based projects
that use objdiff count when they compare the matching build with itself
(Silent Hill's and FF7's decompilations, for example), in objdiff's format
(report.proto in objdiff-core, version 2):

- a unit for each C file, named `<program>/<file>`, with the
  functions its object defines; functions of the code region that no C file
  defines go into a unit `<program>/asm`. Only individually reviewed
  spans listed in config/<region>/hasm.<program>.tsv receive credit;
- a function is matched (fuzzy match 100) when it is written in C, and
  unmatched (0) while the file includes it as assembly (`INCLUDE_ASM`, read
  from the file's selected assembler input, so a release's own assembly under
  `#if` counts for that release only);
- except that assembly which was never C counts as matched, as splat's
  `hasm` (hand-written assembly) segments do in those projects: Sony's
  hand-written library routines and the data islands in the code, each
  marked in the C file by a comment on its line,
  `INCLUDE_ASM(...); /* HASM: hand-written assembly */`;
- data is the allocated, non-code sections of each object, cleared ones
  (`.sbss`, `.bss`, NOBITS) included, as objdiff's report counts them
  (`SectionKind::Data | SectionKind::Bss`). Compiler data counts as matched.
  Nonmatching symbols identify included assembly in C objects.
  The raw data splits that splat still emits as assembly
  (`asm/<region>/<program>/data/*.s`, not yet owned by a C file) are units of
  their own, `<program>/data/<name>`, and count as unmatched data, except a
  split the splat config marks `# HASM(data): ...` above its line (the tables
  of a hand-written routine), which is matched as its routine is;
- a unit is complete when all its code and data are matched;
- one category per program (its `category` in stagecoach.toml).

Needs a build of the release (`make REGION=<region>`); readelf from the
MIPS binutils must be in PATH. tools/progress.py reports C coverage separately.
"""
from collections import Counter
import argparse
import glob
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from progress import CROSS  # noqa: E402

import batch  # noqa: E402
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


def symbols(path, raw=None):
    """[(name, address, size)] of the FUNC symbols an object or ELF defines."""
    r = subprocess.run([CROSS + "readelf", "-sW", path], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(r.stderr)
    out = []
    if raw is not None:
        raw.update(raw_sizes(r.stdout))
    for line in r.stdout.splitlines():
        cols = line.split()
        if len(cols) < 8 or cols[3] != "FUNC" or cols[6] == "UND":
            continue
        out.append((cols[7], int(cols[1], 16), int(cols[2], 0)))
    return out


def raw_sizes(table):
    """Count assembly-owned data from object symbols, including tables inside stubs."""
    sections, marks, objects = {}, {}, {}
    for line in table.splitlines():
        c = line.split()
        if len(c) < 8 or not c[0].endswith(":") or not c[6].isdigit():
            continue
        name, section = c[7], c[6]
        if c[3] == 'SECTION':
            sections[section] = name
        if c[3] == 'OBJECT':
            if name.endswith('.NON_MATCHING'):
                marks[name.removesuffix('.NON_MATCHING')] = (section, int(c[1], 16))
            else:
                objects[name] = (section, int(c[1], 16), int(c[2], 0))
    raw = Counter()
    ends = {}
    for name, (section, start) in sorted(marks.items(), key=lambda pair: pair[1]):
        key = sections[section]
        if key == '.text':
            continue
        if name not in objects:
            raise ValueError(f"missing assembly data symbol for {name}")
        sec, pos, size = objects[name]
        if (section, start) != (sec, pos) or size <= 0 or start < ends.get(section, 0):
            raise ValueError(f"invalid assembly data extent for {name}")
        ends[section] = start + size
        raw[key] += size
    return raw


def owned_data(sections, raw):
    """Separate assembly byte ranges from the C portion of each unit."""
    unknown = set(raw) - {section for section, _ in sections}
    if unknown:
        raise ValueError(f"unknown data sections: {sorted(unknown)}")
    for section, size in sections:
        included = raw.get(section, 0)
        if included > size:
            raise ValueError(f"assembly data exceeds {section}")
        if size > included:
            yield section, size - included, True
        if included:
            yield section + " (assembly)", included, False


def assembler_input(base, prog, stem, region=P.reference):
    """Follow the active unit rule even if both intermediates are on disk."""
    return base + (".gas.s" if batch.unit_assembler(prog, stem, region) == "gas" else ".masm")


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
    for src in project.source_paths(REPO, sources):
        rel = os.path.relpath(src, REPO)
        stem = os.path.basename(rel)[:-len(".c")]
        name = f"{prog}/{stem}"
        base = os.path.join(build, os.path.dirname(rel), stem)
        out.append((name, rel, base + ".c.o", assembler_input(base, prog, stem, os.path.basename(build))))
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


def standalone_asm(path, rest):
    """Credit exact standalone ELF identities. Never cover an entire object by default."""
    spans = set()
    if os.path.isfile(path):
        available = set(rest)
        with open(path, encoding="utf-8") as stream:
            if stream.readline().rstrip("\n") != "address\tname\tsize\tevidence":
                raise ValueError(f"{path}: invalid assembly review header")
            for line, row in enumerate(stream, 2):
                fields = row.rstrip("\n").split("\t")
                if len(fields) != 4 or not fields[3].strip():
                    raise ValueError(f"{path}:{line}: expected a reviewed span with evidence")
                address, name, size, _ = fields
                span = (int(address, 0), name, int(size))
                if span not in available or span in spans:
                    raise ValueError(f"{path}:{line}: duplicate or stale standalone span {span}")
                spans.add(span)
    return [(name, addr, size, (addr, name, size) in spans) for addr, name, size in rest]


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
        if not os.path.isfile(masm):
            sys.exit(f"missing assembler input {os.path.relpath(masm, REPO)}; rebuild first")
        with open(masm) as stream:
            asm = set(INCLUDE.findall(stream.read()))
        hasm = set(HASM.findall(open(os.path.join(REPO, src)).read()))
        funcs = []
        raw = Counter()
        for name, _, _ in symbols(obj, raw):
            if name in by_name and by_name[name][0] not in seen:
                addr, size = by_name[name]
                seen.add(addr)
                funcs.append((name, addr, size, name not in asm or name in hasm))
        data = list(owned_data(data_sections(obj), raw))
        if funcs or data:
            units.append((unit, src, sorted(funcs, key=lambda f: f[1]), data))
    rest = sorted((addr, name, size) for addr, (name, size) in linked.items() if addr not in seen)
    region = os.path.basename(build)
    path = os.path.join(REPO, "config", region, f"hasm.{prog}.tsv")
    standalone = standalone_asm(path, rest)
    if standalone:
        units.append((prog + "/asm", None, standalone, []))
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
    for prog, text, sources in P.program_ranges(region):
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
