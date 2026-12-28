#!/usr/bin/env python3
"""List the next functions to convert, as a batch for one worker.

    tools/batch.py <program> --units <unit>,<unit> --max-size 0x140 -n 25

Prints one line per function, smallest first:

    <program>/<unit> <function> <addr> <size> -G<n> calls=<n>

which is what tools/showfn.sh and tools/trycc.py take. Left out:

- functions already in C (only INCLUDE_ASM stubs are listed);
- functions in drafts/parked.txt, tried and set aside (or data, kept as
  assembly); --parked lists them, marked `parked` (a row is
  `<program> <unit> <function> note`, or `<function> <program>: note`);
- hand-written assembly: BIOS call stubs (`jr $t2`), functions that call
  the BIOS inline (`jalr $t2`) and functions that jump through a pointer kept
  in writable memory (splat names such a pointer `jtbl_`, but it is not a
  switch: the SDK's kernel patches); and stubs holding words that do not
  decode as instructions (data islands); and what splat marks `Handwritten
  function` in its .s file or the "Hand-written, stays assembly" table of
  docs/workflow.md lists (a count of those goes to stderr);
- functions using a jump table whose unit does not own the read-only slice
  the table is in: a C file can only own it once the unit is known to be one
  object (docs/workflow.md, "Converting a switch"). --all lists them too,
  marked `needs-jtbl`. Where the split config gives the unit that slice
  (`[offset, .rodata, <unit>]` covering every table of the function), the
  function is listed, marked `switch`: its C is a `switch`, and its strings are
  literals. A count of the functions left out for that reason goes to stderr
  (`needs a rodata cut`), so a function whose stub remains but is not listed
  can be found. A function that reads strings or constants is listed,
  marked `own-strings` if its own .s holds them (a unit that owns the
  read-only slice: the function's C writes string literals, and needs no
  other change), or `own-rodata` if what it holds is not all strings; marked
  `rodata-by-name` if they sit elsewhere: its C reaches them as `extern`
  symbols while the slice is still assembly (docs/workflow.md, "Strings and
  other read-only data");
- functions the cheap-model loop already tried without a match
  (drafts/tried.tsv, written by tools/integrate.py). --tried lists those
  instead, for the next tier, and --not-by MODEL leaves out the ones a model
  whose name contains MODEL has tried.
"""
import argparse
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

P = project.load()
REF = P.reference
# Read-only data of each program: [load address, start of code).
RODATA = {p.name: p.rodata for p in P.programs.values()}


def _targets(line, region):
    """Map literal Make object paths to the selected program and unit."""
    rel = P.releases.get(region)
    selected = rel.sources if rel else {}
    for path in re.findall(r"\bsrc/(?:[\w-]+/)*[\w-]+\.c(?=\.o)", line):
        stem = os.path.basename(path)[:-2]
        for name, paths in selected.items():
            if path in paths:
                yield f"{name}/{stem}"
        parts = path.split("/")
        if len(parts) <= 3:
            name = parts[1] if len(parts) == 3 else P.boot.name
            if name not in selected:
                yield f"{name}/{stem}"


def gp_units(region=REF):
    """{program/unit: -G} for the C files the Makefile builds with a non-zero -G.

    Either named one by one on a `...: SDATA_G := <n>` line, or, for a program
    with a `<PROGRAM>_G0 := units` line, every unit of it not named there (at
    the -G of the line that names the rest, else the program's sdata_g).
    """
    units = {}
    text = open(os.path.join(REPO, "Makefile")).read().replace("\\\n", " ")
    for line in text.splitlines():
        g = re.search(r"SDATA_G\s*:=\s*(\d+)", line)
        if g and int(g.group(1)) and not line.startswith("#"):
            for key in _targets(line, region):
                units[key] = int(g.group(1))
        m = re.match(r"(\w+)_G0\s*:=\s*(.*)", line)
        if m:
            program, g0 = m.group(1).lower(), set(m.group(2).split())
            if program not in P.programs:
                continue
            if P.program(program).only and region not in P.program(program).only:
                continue
            rest = re.search(r"filter-out \$\(%s_G0\b.*SDATA_G\s*:=\s*(\d+)" % m.group(1), text)
            n = int(rest.group(1)) if rest else P.programs[program].sdata_g
            for path in project.source_paths(REPO, P.region_sources(program, region)):
                unit = os.path.basename(path)[:-2]
                if unit not in g0 and n:
                    units[f"{program}/{unit}"] = n
    return units


def _makefile_lists(text):
    """{NAME: words} for each plain `NAME := words` line of a Makefile
    (continuations already joined), a `$(OTHER:%=pattern)` in the words
    written out."""
    lists = {}
    for line in text.splitlines():
        m = re.match(r"(\w+)\s*:?=\s*(.*)", line)
        if m:
            lists[m.group(1)] = _expand_lists(m.group(2), lists)
    return lists


def _expand_lists(text, lists):
    """text with each `$(NAME:%=pattern)` replaced by the pattern applied to
    NAME's words, and each `$(NAME)` of a known list by its words."""
    def subst(m):
        return " ".join(m.group(2).replace("%", w) for w in lists.get(m.group(1), "").split())
    text = re.sub(r"\$\((\w+):%=((?:[^()]|\$\(\w+\))*)\)", subst, text)
    return re.sub(r"\$\((\w+)\)", lambda m: lists.get(m.group(1), m.group(0)), text)


def unit_settings(name, append=False, region=REF):
    """{program/unit: value} for the C units the Makefile gives their own
    value of a variable, on `<objects>: NAME := <value>` lines (with append,
    on `<objects>: NAME += <rest of the line>` lines, the values of a unit's
    lines joined by a space). The objects are written out
    (`$(BUILD)/src/<program>/<unit>.c.o`) or come from lists
    (`$(LIST:%=$(BUILD)/src/%.c.o)`, or a variable holding such). Used for a
    unit's compiler (COMPILER), assembler (ASSEMBLER) and extra cc1 options
    (CC1FLAGS +=); -G has gp_units."""
    path = os.path.join(REPO, "Makefile")
    if not os.path.exists(path):
        return {}
    text = open(path).read().replace("\\\n", " ")
    lists = _makefile_lists(text)
    units = {}
    op = r"\+=\s*([^#]*?)\s*(?:#.*)?$" if append else r":=\s*(\S+)"
    for line in text.splitlines():
        m = re.match(r"([^#:=+]+):\s*%s\s*%s" % (re.escape(name), op), line)
        if m:
            for key in _targets(_expand_lists(m.group(1), lists), region):
                units[key] = (units[key] + " " + m.group(2)) if append and key in units else m.group(2)
    return units


def unit_compiler(program, unit, region=REF):
    """The compiler build the Makefile builds a unit with (`...: COMPILER :=
    gcc-<version>` on its object), else the project's ([build] compiler)."""
    return unit_settings("COMPILER", region=region).get(f"{program}/{unit}", P.compiler)


def unit_cc1_flags(program, unit, region=REF):
    """The cc1 options the Makefile adds for a unit beyond the project's
    ([build] cc1_flags): `...: CC1FLAGS += -fno-common` on its object. Words
    that name a make variable are left out."""
    import shlex
    return [w for w in shlex.split(unit_settings("CC1FLAGS", append=True, region=region)
                                   .get(f"{program}/{unit}", "")) if "$" not in w]


def unit_assembler(program, unit, region=REF):
    """What assembles a unit's compiled code: "gas" where the Makefile says
    `...: ASSEMBLER := gas` for its object (gas itself, filling delay slots:
    tools/gasprep.py), else "maspsx"."""
    return unit_settings("ASSEMBLER", region=region).get(f"{program}/{unit}", "maspsx")


def subsegments(program, region=REF):
    """[(address, kind, name or None)] of the program's split config
    (config/<region>/<program>.yaml), in its order: each `- [offset, kind,
    name]` line, the offset as an address."""
    path = os.path.join(REPO, "config", region, P.program(program).yaml)
    if not os.path.exists(path):
        return []
    lo = P.region_program(program, region).load
    # Splat paths are relative to src_path. Project unit keys are the
    # unique basenames of the selected files, even with a nested path.
    with open(path) as stream:
        rows = re.findall(
            r"^\s*- \[0x([0-9A-Fa-f]+),\s*([.\w]+)(?:,\s*(?:[\w-]+/)*([\w-]+))?\]",
            stream.read(), re.M)
    return [(lo + int(o, 16), kind, name or None) for o, kind, name in rows]


def unit_at(program, addr, region=REF):
    """The unit (C or assembly) whose code holds addr, by the split config;
    None outside the program's code or where the config names none."""
    text = P.region_program(program, region).text
    if not text[0] <= addr < text[1]:
        return None
    unit = None
    for a, kind, name in subsegments(program, region):
        if a > addr:
            break
        unit = name if kind in ("c", "asm", "hasm") else None
    return unit


def unit_g(program, unit, region=REF):
    """The -G the Makefile builds a unit with (gp_units; 0 if it names none)."""
    return gp_units(region).get(f"{program}/{unit}", 0)


def owned_slices(program, region=REF):
    """unit -> [(lo, hi)]: the read-only data the split config marks as each
    C file's own (`[offset, .rodata, <unit>]`), as addresses. A slice runs to
    the next subsegment."""
    _, hi = P.region_program(program, region).rodata
    subs = subsegments(program, region)
    out = {}
    for (addr, kind, name), nxt in zip(subs, subs[1:] + [(hi, None, None)]):
        if kind == ".rodata" and name:
            out.setdefault(name, []).append((addr, min(nxt[0], hi)))
    return out


def stub_folder(folder, unit):
    """Preserve a nested stub path while substituting the selected release."""
    sub = folder.partition("/nonmatchings/")[2]
    if os.path.basename(sub) == unit and re.fullmatch(r"(?:[\w-]+/)*[\w-]+", sub):
        return sub
    return unit


def parked_row(line):
    """(program, function, note) of a drafts/parked.txt line, None for a
    comment or a blank. Two forms are read: `<program> <unit> <function>
    <note>` (the form tools/integrate.py and docs/new-game.md name) and
    `<function> <program>: <note>`."""
    t = line.split(None, 3)
    if len(t) < 3 or line.startswith("#"):
        return None
    if t[1].endswith(":") and t[1][:-1] in P.programs:
        return t[1][:-1], t[0], line.split(":", 1)[1].strip()
    return t[0], t[2], t[3].strip() if len(t) > 3 else ""


def parked():
    """(program, function) of each drafts/parked.txt line (parked_row). By
    program: a real name (printf) is a function in all three."""
    path = os.path.join(REPO, "drafts", "parked.txt")
    if not os.path.exists(path):
        return set()
    with open(path) as f:
        return {r[:2] for r in map(parked_row, f) if r}


def workflow_doc(tools=os.path.dirname(os.path.abspath(__file__)), repo=None):
    """docs/workflow.md beside the tools when they are a repository of their
    own (a submodule at tools/), else the one in the game repository's docs/;
    None if neither exists."""
    for d in (tools, repo or REPO):
        p = os.path.join(d, "docs", "workflow.md")
        if os.path.exists(p):
            return p
    return None


def handwritten():
    """(program, function) of each row of the "Hand-written, stays assembly"
    table in docs/workflow.md: the programs in its first column ("all" is
    every one), the backticked names in its second (not those in brackets)."""
    path = workflow_doc()
    if path is None:
        return set()
    text = open(path).read()
    sec = text.split("### Hand-written, stays assembly", 1)[-1].split("\n#", 1)[0]
    out = set()
    for line in sec.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) < 3 or set(cells[0]) <= set("-"):
            continue
        progs = sorted(RODATA) if cells[0] == "all" else re.findall(r"\w+", cells[0])
        names = re.findall(r"`(\w+)`", re.sub(r"\(.*?\)", "", cells[1]))
        out |= {(p, n) for p in progs if p in RODATA for n in names}
    return out


def rodata_use(text, code, lo, hi):
    """How a function's assembly reaches read-only data: "" if it does not,
    "own-strings" if every symbol it takes from [lo, hi) is defined in a
    .rodata section of its own .s and holds only strings, "own-rodata" if
    defined there and not all strings, else "rodata-by-name" (the data is in a
    piece of the unit's or another's: its C names the symbols)."""
    refs = {a for a in re.findall(r"\bD_([0-9A-F]{8})\b", code) if lo <= int(a, 16) < hi}
    if not refs:
        return ""
    head = text[:text.index(".section .text")] if ".section .text" in text else ""
    blocks = {m.group(1): m.group(2) for m in re.finditer(
        r"^dlabel D_([0-9A-F]{8})\n(.*?)^enddlabel", head, re.M | re.S)}
    if not refs <= set(blocks):
        return "rodata-by-name"
    return "own-strings" if all(".asciz" in blocks[a] or ".ascii" in blocks[a]
                                for a in refs) else "own-rodata"


def tried():
    """(program, function) -> set of models the loop tried it with, from
    drafts/tried.tsv."""
    path = os.path.join(REPO, "drafts", "tried.tsv")
    out = {}
    if os.path.exists(path):
        for l in open(path):
            c = l.rstrip("\n").split("\t")
            if len(c) >= 4 and not l.startswith("#"):
                out.setdefault((c[0], c[2]), set()).add(c[3])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("program", choices=list(RODATA))
    ap.add_argument("--region", default=REF, choices=P.release_tags())
    ap.add_argument("--units", help="comma-separated units (default: all)")
    ap.add_argument("--exclude-units", default="", help="comma-separated units to skip")
    ap.add_argument("--min-size", type=lambda s: int(s, 0), default=0)
    ap.add_argument("--max-size", type=lambda s: int(s, 0), default=1 << 30)
    ap.add_argument("-n", type=int, default=25, help="how many (default 25)")
    ap.add_argument("--all", action="store_true",
                    help="include switch functions whose unit owns no .rodata slice")
    ap.add_argument("--parked", action="store_true",
                    help="also list the functions with a row in drafts/parked.txt, marked "
                         "`parked` (left out by default)")
    ap.add_argument("--tried", action="store_true",
                    help="list the functions the loop tried and failed, not the untried")
    ap.add_argument("--not-by", metavar="MODEL",
                    help="with --tried: leave out functions a model matching MODEL tried")
    ap.add_argument("--skip-marked", action="store_true",
                    help="also leave out the functions splat marks Handwritten; off by default, "
                         "since splat also marks compiled functions that use GTE macros "
                         "(Bellissima's dat00/flt_main)")
    args = ap.parse_args()

    if args.program not in {p.name for p in P.region_programs(args.region)}:
        ap.error(f"{args.program} is not available in {args.region}")
    sources = P.region_sources(args.program, args.region)
    want = set(args.units.split(",")) if args.units else None
    skip = set(filter(None, args.exclude_units.split(",")))
    lo, hi = P.region_program(args.program, args.region).rodata
    gp = gp_units(args.region)
    slices = owned_slices(args.program, args.region)
    held = parked()
    seen = tried()
    by_doc = handwritten()
    skipped = {"splat": 0, "docs": 0, "jtbl": 0}

    rows = []
    for path in project.source_paths(REPO, sources):
        unit = os.path.basename(path)[:-2]
        if (want and unit not in want) or unit in skip:
            continue
        G = gp.get(f"{args.program}/{unit}", 0)
        for folder, fn in re.findall(r'INCLUDE_ASM\("([^"]+)", (\w+)\)', open(path).read()):
            key = (args.program, fn)
            if key in held and not args.parked:
                continue
            if args.tried != (key in seen):
                continue
            if args.not_by and any(args.not_by in m for m in seen.get(key, ())):
                continue
            asm = os.path.join(REPO, "asm", args.region, args.program, "nonmatchings",
                               stub_folder(folder, unit), fn + ".s")
            if not os.path.exists(asm):
                continue
            text = open(asm).read()
            if "Handwritten function" in text.split("\n", 1)[0] and args.skip_marked:
                skipped["splat"] += 1
                continue
            if key in by_doc:
                skipped["docs"] += 1
                continue
            # Read-only data splat attached to the function (its jump tables
            # and strings, when the unit owns their slice) comes first.
            code = text[text.index(".section .text"):] if ".section .text" in text else text
            m = re.search(r"nonmatching \w+, (0x[0-9A-Fa-f]+)", code)
            size = int(m.group(1), 16)
            if not args.min_size <= size <= args.max_size:
                continue
            m = re.search(r"/\* [0-9A-F]+ ([0-9A-F]{8}) ", code)
            addr = int(m.group(1), 16)
            tables = {int(a, 16) for a in re.findall(r"\bjtbl_([0-9A-F]{8})\b", code)}
            if tables and not any(lo <= a < hi for a in tables):
                continue  # jumps through a pointer in writable memory: hand-written
            jt = bool(tables)
            own = jt and all(any(s <= a < e for s, e in slices.get(unit, ()))
                             for a in tables)
            ro = rodata_use(text, code, lo, hi)
            if jt and not own and not args.all:
                skipped["jtbl"] += 1
                continue
            if re.search(r"\bj(?:al)?r\s+\$t2\b|\bsyscall\b", code):
                continue  # a BIOS call or syscall stub: hand-written, stays assembly
            if re.search(r"^\s*/\*.*\*/\s+\.word\b", code, re.M):
                continue  # does not decode as code: a data island
            calls = len(re.findall(r"\bjal\b", code))
            rows.append((size, addr, unit, fn, G, calls,
                         "parked" if key in held else
                         "switch" if own else "needs-jtbl" if jt else ro))

    print(f"skipped {skipped['splat'] + skipped['docs']} hand-written "
          f"({skipped['splat']} marked by splat, {skipped['docs']} only in docs/workflow.md)",
          file=sys.stderr)
    if skipped["jtbl"]:
        print(f"left out {skipped['jtbl']} that need a rodata cut (a jump table in a slice the "
              f"unit does not own; --all lists them, marked needs-jtbl)", file=sys.stderr)
    rows.sort()
    for size, addr, unit, fn, G, calls, ro in rows[:args.n]:
        print(f"{args.program}/{unit} {fn} 0x{addr:08X} 0x{size:X} -G{G} calls={calls}"
              + ("  " + ro if ro else ""))
    if not rows:
        sys.exit("nothing left in that range")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
