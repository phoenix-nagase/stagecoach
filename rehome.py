#!/usr/bin/env python3
"""Move each function into the C file of the unit that contains it.

When code units are split or merged in the configuration, the C files no longer
line up with them. Splat creates a file for a new unit with a stub for every
function in its range, including ones already converted elsewhere, and it does
not regenerate a file that already exists, so a unit that absorbs another is
left without stubs for what it absorbed. Fixing that by hand is error-prone, so
this does it from the configuration:

  - every C file is considered, including ones whose unit no longer exists
  - a converted function in the wrong file goes to the right one, carrying its
    leading comment and the declarations immediately before it; it replaces its
    stub there, or is inserted in address order if there is none
  - a stub in the wrong file is dropped
  - any function in a unit's range with neither a definition nor a stub gets a
    stub, in address order
  - the destination gets the old file's includes, macros and declarations,
    minus any declaration of something it now defines
  - a file whose unit no longer exists is deleted once it is empty
  - a function defined both in the wrong file and in the right one (a unit
    split on a branch, merged with a main that still has the old file) keeps
    one definition, the wrong file's if the two differ, and says so
  - an INCLUDE_RODATA stub whose assembly is no longer in that unit's directory
    is dropped (splat gives the unit that now owns the data a stub of its own);
    one a unit should have and lacks is reported, since where it goes decides
    the order of the file's read-only data

    make split && tools/rehome.py && make

With no argument it does the boot module and both ACE2.DAT programs; name
programs to do only those (`tools/rehome.py dat00`).

Idempotent: running it on files that are already right changes nothing.
"""
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# program -> (split configuration, symbol file, load address, C directory)
PROGRAMS = {
    "main": ("main.yaml", "symbol_addrs.txt", 0x801C8000, "src"),
    "dat00": ("dat00.yaml", "symbol_addrs.dat00.txt", 0x80018000, "src/dat00"),
    "dat01": ("dat01.yaml", "symbol_addrs.dat01.txt", 0x80160000, "src/dat01"),
}
# Set by use() for the program being done.
PROGRAM = CONFIG = SYMBOLS = LOAD_ADDR = SRC = None

RODATA_STUB = re.compile(r'^INCLUDE_RODATA\("([^"]+)",\s*(\w+)\);\n', re.M)
MACRO = re.compile(r"^(?:/\*[^\n]*\*/\n)?#define (?:[^\n]*\\\n)*[^\n]*\n", re.M)
STUB = re.compile(r'^INCLUDE_ASM\("([^"]+)",\s*(\w+)\);\n', re.M)
# A typedef or extern declaration, whole: a struct, union or enum body is
# carried with its braces, not cut at its first member.
BODY = r"\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}"
DECL = rf"(?:extern|typedef)\b(?:[^;{{}}]|{BODY})*;"


def use(program):
    global PROGRAM, CONFIG, SYMBOLS, LOAD_ADDR, SRC
    config, symbols, LOAD_ADDR, src = PROGRAMS[program]
    PROGRAM = program
    CONFIG = os.path.join(REPO, "config", "usa", config)
    SYMBOLS = os.path.join(REPO, "config", "usa", symbols)
    SRC = os.path.join(REPO, src)


def definitions(text):
    """[(start, end, name)] of the function definitions at file scope.

    Found by matching braces, not by layout: a body on one line, a brace on
    the line after the signature and a label in the first column are all
    definitions like any other.
    """
    out, i, n, depth, last, cur = [], 0, len(text), 0, 0, None
    while i < n:
        c = text[i]
        if text.startswith("/*", i):
            j = text.find("*/", i)
            j = n if j < 0 else j + 2
            if depth == 0 and text[last:i].strip() == "":
                last = j
            i = j
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c in "\"'":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if depth == 0 and c == "#" and text[last:i].strip() == "":
            j = i
            while True:
                j = text.find("\n", j)
                if j < 0:
                    j = n
                    break
                if text[j - 1] != "\\":
                    break
                j += 1
            i = last = j
            continue
        if c == "{":
            if depth == 0:
                head = text[last:i]
                plain = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), head, flags=re.S)
                m = re.search(r"(\w+)\s*\([^;{]*\)\s*$", plain)
                if m and "=" not in plain and plain.strip():
                    start = last + len(plain) - len(plain.lstrip())
                    cur = (start, m.group(1))
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0 and cur:
                j = text.find("\n", i)
                end = n if j < 0 else j + 1
                if text[i + 1:end].strip() == "":
                    out.append((cur[0], end, cur[1]))
                    i = last = end
                    cur = None
                    continue
                cur = None
        elif c == ";" and depth == 0:
            last = i + 1
        i += 1
    return out


def units():
    """[(start offset, name)] for the code units, in order, plus the end. An
    assembly segment is listed with the name None: nothing in it is C."""
    text = open(CONFIG).read()
    out = [(int(o, 16), n if kind == "c" else None) for o, kind, n in
           re.findall(r"^\s*- \[0x([0-9A-Fa-f]+),\s*(c|asm)\b(?:,\s*(\w+))?\]",
                      text, re.M)]
    nxt = [int(o, 16) for o, kind in
           re.findall(r"^\s*- \[0x([0-9A-Fa-f]+),\s*(\w+)", text, re.M)
           if kind == "data"]
    return sorted(out), min(nxt) if nxt else None


def addresses():
    out = {}
    for line in open(SYMBOLS):
        m = re.match(r"\s*(\w+)\s*=\s*(0x[0-9A-Fa-f]+);", line)
        if m:
            out[m.group(1)] = int(m.group(2), 16)
    return out


def address_of(name, named):
    m = re.fullmatch(r"func_([0-9A-F]{8})", name)
    if m:
        return int(m.group(1), 16)
    return named.get(name)


def unit_for(addr, unit_list, end):
    off = addr - LOAD_ADDR
    owner = None
    for start, name in unit_list:
        if off >= start:
            owner = name
    if end is not None and off >= end:
        return None
    return owner


def items(text):
    """[(start, end, kind, name)] for every stub and definition, in order.

    A definition's span includes the comment and declarations directly above it,
    back to the previous item or a blank line before them.
    """
    found = []
    for m in STUB.finditer(text):
        found.append((m.start(), m.end(), "stub", m.group(2)))
    for start, end, name in definitions(text):
        found.append((start, end, "defn", name))
    found.sort()
    out, prev_end = [], None
    for i, (s, e, kind, name) in enumerate(found):
        if kind == "defn" and prev_end is not None:
            # Walk back over the preamble: comments and declarations that
            # belong to this function, stopping at the previous item.
            before = text[prev_end:s]
            lead = re.search(rf"(?:\n\n)((?:(?:/\*(?:[^*]|\*(?!/))*\*/|{DECL})\s*\n)+)\Z",
                             "\n\n" + before)
            if lead:
                s = s - len(lead.group(1))
        out.append((s, e, kind, name))
        prev_end = e
    return out


def declarations(text):
    return re.findall(rf"^{DECL}\n", text, re.M)


def expected_stubs(unit):
    """Functions splat split out as assembly for this unit."""
    out = []
    for path in glob.glob(os.path.join(REPO, "asm", "usa", PROGRAM, "nonmatchings",
                                       unit, "*.s")):
        m = re.search(r"^nonmatching (\S+), 0x", open(path).read(), re.M)
        if m:
            out.append(m.group(1))
    return out


def expected_rodata(unit):
    """Read-only data splat split out for this unit on its own, not attached
    to a function's assembly."""
    out = []
    for path in glob.glob(os.path.join(REPO, "asm", "usa", PROGRAM, "nonmatchings",
                                       unit, "*.s")):
        if not re.search(r"^nonmatching \S+, 0x", open(path).read(), re.M):
            out.append(os.path.basename(path)[:-2])
    return out


def prototypes(program, texts, moved):
    """Give the program's shared header a prototype for every function this
    run moved that is now used in another C file and not declared there.

    A function used only below its definition in the same file needs no
    prototype until a split puts the two in different files. Only for a
    program that keeps its declarations in include/<program>/functions.h.
    """
    path = os.path.join(REPO, "include", program, "functions.h")
    if not moved or not os.path.exists(path):
        return []
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import twins

    named = addresses()

    class Prog:
        name = program

        @staticmethod
        def address_of(name):
            # A named function (printf) has its address in the symbol file.
            if name in named:
                return named[name]
            m = re.fullmatch(r"(?:func|D)_([0-9A-Fa-f]{8})", name or "")
            return int(m.group(1), 16) if m else None

    header = twins.Header(path, Prog)
    declared = set(re.findall(r"\b(\w+)\s*\(", "\n".join(header.lines)))
    added = []
    for unit, text in sorted(texts.items()):
        for start, end, name in definitions(text):
            if name not in moved or name in declared:
                continue
            sig = " ".join(text[start:text.index("{", start)].split())
            if sig.startswith("static"):
                continue
            use = re.compile(rf"\b{name}\b")
            if any(use.search(t) for u, t in texts.items() if u != unit):
                header.insert(sig + ";", name)
                declared.add(name)
                added.append(name)
    header.save()
    return added


def insert_in_order(text, chunk, addr, named):
    """Insert chunk before the first item with a higher address."""
    for s, e, kind, name in items(text):
        a = address_of(name, named)
        if a is not None and a > addr:
            return text[:s] + chunk + "\n" + text[s:]
    return text.rstrip("\n") + "\n\n" + chunk


def rehome(program):
    use(program)
    if not os.path.exists(CONFIG) or not os.path.isdir(os.path.join(REPO, "asm", "usa", program)):
        return 0        # not extracted, or not split yet
    unit_list, end = units()
    named = addresses()
    unit_names = {name for _, name in unit_list if name}
    paths = {os.path.basename(p)[:-2]: p
             for p in glob.glob(os.path.join(SRC, "*.c"))}
    texts = {n: open(p).read() for n, p in paths.items()}

    moves = []      # (from, to, kind, name, chunk, start, end)
    for src_unit, text in texts.items():
        for s, e, kind, name in items(text):
            addr = address_of(name, named)
            if addr is None:
                continue
            dst = unit_for(addr, unit_list, end)
            if dst and dst != src_unit:
                moves.append((src_unit, dst, kind, name, text[s:e], s, e))

    for src_unit in {m[0] for m in moves}:
        text = texts[src_unit]
        for m in sorted((m for m in moves if m[0] == src_unit), key=lambda m: -m[5]):
            text = text[:m[5]] + text[m[6]:]
        texts[src_unit] = re.sub(r"\n{3,}", "\n\n", text)

    duplicates, replaced = [], []
    for _, dst, kind, name, chunk, _, _ in moves:
        if kind != "defn":
            continue
        if dst not in texts:
            texts[dst] = '#include "common.h"\n'
        text = texts[dst]
        # Already defined where it belongs (the unit was split on a branch
        # and the old file came back in a merge): one copy is enough. If they
        # differ, the one from the old file is taken, since that is the file
        # other work has been editing, and it is reported.
        there = [(s, e) for s, e, k, n in items(text) if k == "defn" and n == name]
        if there:
            s, e = there[0]
            # Compare from the signature on: the span of a file's first
            # definition leaves out the comment above it.
            mine = [d for d in definitions(text) if d[2] == name]
            theirs = [d for d in definitions(chunk) if d[2] == name]
            if mine and theirs:
                (ms, me, _), (ts, te, _) = mine[0], theirs[0]
                if text[ms:me] != chunk[ts:te]:
                    texts[dst] = text[:ms] + chunk[ts:te] + text[me:]
                    replaced.append((name, dst))
            duplicates.append(name)
            continue
        stub = re.search(rf'^INCLUDE_ASM\("[^"]+",\s*{name}\);\n', text, re.M)
        # splat writes an empty function into a new file as C, not as a stub.
        same = [d for d in definitions(text) if d[2] == name]
        if stub:
            texts[dst] = text[:stub.start()] + chunk.lstrip("\n") + text[stub.end():]
        elif same:
            texts[dst] = text[:same[0][0]] + chunk.lstrip("\n") + text[same[0][1]:]
        else:
            texts[dst] = insert_in_order(text, chunk.lstrip("\n"),
                                         address_of(name, named), named)

    for src_unit, dst in {(m[0], m[1]) for m in moves}:
        old, new = texts[src_unit], texts[dst]
        incs = "".join(inc for inc in re.findall(r'^#include "[^"]+"\n', old, re.M)
                       if inc not in new)
        new = re.sub(r'(^#include "common.h"\n)', lambda m: m.group(1) + incs, new,
                     count=1, flags=re.M)
        # Macros the old file defines for itself, with the comment above each.
        macros = [m for m in MACRO.findall(old) if m not in new]
        if macros:
            anchor = list(re.finditer(r'^#include "[^"]+"\n', new, re.M))[-1].end()
            new = new[:anchor] + "\n" + "".join(macros) + new[anchor:]
        defined = {n for _, _, k, n in items(new) if k == "defn"}
        missing = []
        for decl in declarations(old):
            names = (re.findall(r"\b(\w+)\s*\(", decl)
                     or re.findall(r"(\w+)\s*(?:\[\])?;", decl))
            if names and names[0] in defined:
                continue
            if decl not in new:
                missing.append(decl)
        if missing:
            anchor = list(re.finditer(r'^#include "[^"]+"\n', new, re.M))[-1].end()
            new = new[:anchor] + "\n" + "".join(missing) + new[anchor:]
        texts[dst] = new

    # A stub for a function splat no longer produces (a boundary moved and it
    # merged into a neighbour, or turned out to be data) would fail to include.
    existing = {os.path.basename(p)[:-2] for p in glob.glob(os.path.join(
        REPO, "asm", "usa", PROGRAM, "nonmatchings", "*", "*.s"))}
    dropped = 0
    for name in list(texts):
        def keep(m):
            nonlocal dropped
            if m.group(2) in existing:
                return m.group(0)
            dropped += 1
            return ""
        texts[name] = STUB.sub(keep, texts[name])

    # Read-only data stubs follow the data: one whose assembly has left the
    # unit's directory belongs to another unit now.
    rodata = 0

    def keep_rodata(m):
        nonlocal rodata
        if os.path.exists(os.path.join(REPO, m.group(1), m.group(2) + ".s")):
            return m.group(0)
        rodata += 1
        return ""
    for name in list(texts):
        kept = RODATA_STUB.sub(keep_rodata, texts[name])
        if kept != texts[name]:
            texts[name] = re.sub(r"\n{3,}", "\n\n", kept)
    for unit in sorted(unit_names):
        have = {m.group(2) for m in RODATA_STUB.finditer(texts.get(unit, ""))}
        for name in sorted(set(expected_rodata(unit)) - have):
            if unit in texts:
                print(f"  {program}: {unit}.c has no INCLUDE_RODATA for {name}; add it "
                      f"where its address falls among the file's read-only data",
                      file=sys.stderr)

    added = 0
    for unit in unit_names:
        if unit not in texts:
            continue
        present = {n for _, _, _, n in items(texts[unit])}
        for name in expected_stubs(unit):
            if name in present:
                continue
            stub = f'INCLUDE_ASM("asm/usa/{PROGRAM}/nonmatchings/{unit}", {name});\n'
            texts[unit] = insert_in_order(texts[unit], stub,
                                          address_of(name, named) or 0, named)
            added += 1

    removed = []
    for name, text in texts.items():
        path = paths.get(name, os.path.join(SRC, f"{name}.c"))
        if name not in unit_names and not items(text):
            if os.path.exists(path):
                os.remove(path)
                removed.append(name)
            continue
        if name not in unit_names:
            print(f"  {name}.c has no unit but still holds functions", file=sys.stderr)
        if not os.path.exists(path) or open(path).read() != text:
            open(path, "w").write(text)

    moved = [m for m in moves if m[2] == "defn"]
    protos = prototypes(program, {n: t for n, t in texts.items() if n in unit_names},
                        {m[3] for m in moved})
    if protos:
        print(f"{program}: added {len(protos)} prototype(s) to include/{program}/functions.h: "
              + ", ".join(protos))
    if not (moves or added or removed or dropped or rodata):
        print(f"{program}: every function is already in its unit's file")
        return 0
    print(f"{program}: moved {len(moved)} converted function(s), dropped "
          f"{len(moves) - len(moved)} stale stub(s), added {added} missing stub(s), "
          f"dropped {dropped} for functions that no longer exist"
          + (f", dropped {rodata} read-only data stub(s) now another unit's"
             if rodata else "")
          + (f", removed {', '.join(r + '.c' for r in removed)}" if removed else ""))
    for src_unit, dst, kind, name, *_ in moved:
        if name not in duplicates:
            print(f"  {name}: {src_unit}.c -> {dst}.c")
    if duplicates:
        print(f"  {len(duplicates)} of them were already defined in their unit's file; "
              f"the second copy is dropped")
    for name, dst in replaced:
        print(f"  {name}: {dst}.c's copy differed and was replaced by the moved one")
    return 0


def main():
    programs = sys.argv[1:] or list(PROGRAMS)
    for program in programs:
        if program not in PROGRAMS:
            sys.exit(f"unknown program {program}; one of {', '.join(PROGRAMS)}")
    return max(rehome(program) for program in programs)


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
