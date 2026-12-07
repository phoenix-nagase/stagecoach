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
  - a stub in the wrong file goes to the right one with the comment on its
    line (`/* HASM: ... */`), and its path follows
  - any function in a unit's range with neither a definition nor a stub gets a
    stub, in address order
  - the destination gets the old file's includes, macros and declarations,
    minus any declaration of something it now defines
  - a file whose unit no longer exists is deleted once it is empty
  - what is inside an #if block (one release's code) stays where it is
  - a static helper goes with its callers when they all leave for one file;
    the destination takes only the macros and declarations it uses, and every
    file the run touched loses the ones it no longer uses
  - a function defined both in the wrong file and in the right one (a unit
    split on a branch, merged with a main that still has the old file) keeps
    one definition, the wrong file's if the two differ, and says so
  - an INCLUDE_RODATA stub whose assembly is no longer in that unit's directory
    is dropped (splat gives the unit that now owns the data a stub of its own);
    one a unit should have and lacks is reported, since where it goes decides
    the order of the file's read-only data

    make split && tools/rehome.py && make

With no argument it does every program stagecoach.toml lists; name
programs to do only those (`tools/rehome.py <program>`).

Idempotent: running it on files that are already right changes nothing.
"""
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

P = project.load()
REF = P.reference
# program -> (split configuration, symbol file, load address, C directory)
PROGRAMS = {p.name: (p.yaml, p.symbols, p.load, p.sources) for p in P.programs.values()}
# Set by use() for the program being done.
PROGRAM = CONFIG = SYMBOLS = LOAD_ADDR = SRC = None

RODATA_STUB = re.compile(r'^INCLUDE_RODATA\("([^"]+)",\s*(\w+)\);\n', re.M)
MACRO = re.compile(r"^(?:/\*[^\n]*\*/\n)?#define (?:[^\n]*\\\n)*[^\n]*\n", re.M)
# A stub, with any comment after it on its line (`/* HASM: ... */`).
STUB = re.compile(r'^INCLUDE_ASM\("([^"]+)",\s*(\w+)\);[^\n]*\n', re.M)
# A typedef or extern declaration, whole: a struct, union or enum body is
# carried with its braces, not cut at its first member.
BODY = r"\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}"
DECL = rf"(?:extern|typedef)\b(?:[^;{{}}]|{BODY})*;"


def own_functions(program):
    """include/<program>/functions.h, for a program with headers of its own."""
    d = P.own_include(program)
    return os.path.join(REPO, d, "functions.h") if d else None


def use(program):
    global PROGRAM, CONFIG, SYMBOLS, LOAD_ADDR, SRC
    config, symbols, LOAD_ADDR, src = PROGRAMS[program]
    PROGRAM = program
    CONFIG = os.path.join(REPO, "config", REF, config)
    SYMBOLS = os.path.join(REPO, "config", REF, symbols)
    SRC = os.path.join(REPO, src)


def definitions(text):
    """[(start, end, name)] of the function definitions at file scope.

    Found by matching braces, not by layout: a body on one line, a brace on
    the line after the signature and a label in the first column are all
    definitions like any other.
    """
    out, i, n, depth, last, cur = [], 0, len(text), 0, 0, None
    semis = [0]     # where each file-scope statement ended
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
                else:
                    # An old-style definition: its parameters' declarations
                    # end in semicolons, so look back past them.
                    for b in reversed(semis[-16:]):
                        plain = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)),
                                       text[b:i], flags=re.S)
                        m = re.search(r"(\w+)\s*\(\s*\w+(?:\s*,\s*\w+)*\s*\)\s*"
                                      r"(?:[A-Za-z_][\w \t*]*\w(?:\s*\[\d*\])?\s*;\s*)+$", plain)
                        if m and "=" not in plain and "}" not in plain:
                            cur = (b + len(plain) - len(plain.lstrip()), m.group(1))
                            break
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                j = text.find("\n", i)
                end = n if j < 0 else j + 1
                if text[i + 1:end].strip() == "":
                    if cur:
                        out.append((cur[0], end, cur[1]))
                    i = last = end
                    semis.append(last)
                    cur = None
                    continue
                cur = None
        elif c == ";" and depth == 0:
            last = i + 1
            semis.append(last)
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
    back to the previous item or a blank line before them; the file's first
    definition takes only a comment directly above it.
    """
    found = []
    for m in STUB.finditer(text):
        found.append((m.start(), m.end(), "stub", m.group(2)))
    for start, end, name in definitions(text):
        found.append((start, end, "defn", name))
    found.sort()
    out, prev_end = [], None
    for i, (s, e, kind, name) in enumerate(found):
        if kind == "stub":
            # A comment line directly above a stub is its own.
            lead = re.search(r"\n((?://[^\n]*|/\*[^\n]*\*/)\n)\Z", "\n" + text[prev_end or 0:s])
            if lead:
                s = s - len(lead.group(1))
        elif kind == "defn" and prev_end is None:
            # The file's first definition: only a comment directly above it is
            # its own; what comes before that is the file's.
            lead = re.search(r"\n(/\*(?:[^*]|\*(?!/))*\*/\n)\Z", "\n" + text[:s])
            if lead:
                s = s - len(lead.group(1))
        elif kind == "defn" and prev_end is not None:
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


# A declaration at file scope on its own: an extern or typedef, or a function
# prototype without `extern` ("Defined later in this file"), with a comment
# on its line and a tag comment (PROTO, ALIAS, FAKE) on the line above.
PROTO_DECL = r"(?!(?:static|typedef|extern|return|else)\b)[A-Za-z_][\w \t*]*\b\w+\s*\([^;{}()]*\)\s*;"
DECL_LINE = re.compile(rf"^(?:/\*\s*(?:PROTO|ALIAS|FAKE)\b[^\n]*\*/\n)?(?:{DECL}|{PROTO_DECL})[^\n]*\n",
                       re.M)


def decl_lines(text):
    return [m.group(0) for m in DECL_LINE.finditer(text)]


def decl_name(decl):
    """The name a declaration declares."""
    d = re.sub(r"/\*.*?\*/", "", decl, flags=re.S).strip()
    if d.startswith("typedef"):
        m = re.search(r"(\w+)\s*(?:\[[^\]]*\]\s*)*;\s*$", d)
        return m.group(1) if m else None
    m = (re.match(r"[^(]*\(\s*\*+\s*(\w+)\s*\)", d) or re.search(r"(\w+)\s*\(", d)
         or re.search(r"(\w+)\s*(?:\[[^\]]*\]\s*)*(?:=[^;]*)?;", d))
    return m.group(1) if m else None


def macro_name(macro):
    m = re.search(r"^#define (\w+)", macro, re.M)
    return m.group(1) if m else None


CODE_NOISE = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:[^"\\\n]|\\.)*"', re.S)


def uses(text, name, without, decls=True):
    """Whether name appears in text outside the span `without`, other than in
    a comment or a string or as a member (`.name`, `->name`); with decls
    false, outside the file-scope declarations too (a parameter's name)."""
    text = text.replace(without, "", 1)
    if not decls:
        text = DECL_LINE.sub("", text)
    code = CODE_NOISE.sub(" ", text)
    return re.search(rf"(?<![.>\w]){re.escape(name)}\b", code) is not None


def prune(text):
    """Drop the file-scope declarations and macros whose names the rest of the
    file no longer uses, and repeated declarations, until nothing changes.
    Neither changes what the file compiles to."""
    # A one-line comment heading declarations goes when they all have.
    heads = set(re.findall(rf"^(/\*[^\n]*\*/\n)(?={DECL_LINE.pattern[1:]})", text, re.M))
    while True:
        seen, out = set(), text
        for decl in decl_lines(text):
            key = " ".join(decl.split())
            name = decl_name(decl)
            if key in seen:
                out = out.replace(decl, "", 1)
            elif name:
                rest = out
                for d in decl_lines(out):
                    if decl_name(d) == name:
                        rest = rest.replace(d, "", 1)
                if not uses(rest, name, ""):
                    out = out.replace(decl, "", 1)
            seen.add(key)
        for macro in MACRO.findall(out):
            name = macro_name(macro)
            if name and not uses(out, name, macro):
                out = out.replace(macro, "", 1)
        for head in heads:
            out = re.sub(rf"^{re.escape(head)}(?=\n|\Z)", "", out, flags=re.M)
        if out == text:
            return re.sub(r"\n{3,}", "\n\n", out)
        text = out


def expected_stubs(unit):
    """Functions splat split out as assembly for this unit."""
    out = []
    for path in glob.glob(os.path.join(REPO, "asm", REF, PROGRAM, "nonmatchings",
                                       unit, "*.s")):
        m = re.search(r"^nonmatching (\S+), 0x", open(path).read(), re.M)
        if m:
            out.append(m.group(1))
    return out


def expected_rodata(unit):
    """Read-only data splat split out for this unit on its own, not attached
    to a function's assembly."""
    out = []
    for path in glob.glob(os.path.join(REPO, "asm", REF, PROGRAM, "nonmatchings",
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
    path = own_functions(program)
    if not moved or not path or not os.path.exists(path):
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
            if any(uses(t, name, "", decls=False)
                   and name not in {decl_name(d) for d in decl_lines(t)}
                   for u, t in texts.items() if u != unit):
                header.insert(sig + ";", name)
                declared.add(name)
                added.append(name)
    header.save()
    return added


def local_prototypes(texts, moved):
    """For a program whose sources keep their own declarations (the boot
    module): an extern in each file that uses a moved function defined in
    another file and does not declare it. Changes texts in place."""
    added = []
    for unit, text in sorted(texts.items()):
        for start, end, name in definitions(text):
            if name not in moved:
                continue
            sig = " ".join(text[start:text.index("{", start)].split())
            sig = re.sub(r"^(?:/\*.*?\*/\s*)+", "", sig)
            if sig.startswith("static"):
                continue
            for other, t in sorted(texts.items()):
                if other == unit or not uses(t, name, "", decls=False):
                    continue
                if name in {decl_name(d) for d in decl_lines(t)}:
                    continue
                if name in {n for _, _, n in definitions(t)}:
                    continue
                anchor = list(re.finditer(r'^#include "[^"]+"\n', t, re.M))[-1].end()
                texts[other] = t[:anchor] + f"extern {sig};\n" + t[anchor:]
                added.append(f"{name} in {other}.c")
    return added


def data_definitions(text):
    """The file-scope definitions of data in text (`int x = 1;`, `T t[4];`):
    what a file whose functions have all gone may still hold."""
    code = CODE_NOISE.sub(" ", DECL_LINE.sub("", MACRO.sub("", text)))
    code = re.sub(r"^#[^\n]*\n", "", code, flags=re.M)
    return re.findall(r"^(?!extern|typedef|static\s+__inline__)[A-Za-z_][^;(]*(?:=|;)",
                      code, re.M)


def conditional_spans(text):
    """[(start, end)] of the outermost #if/#ifdef/#ifndef blocks: code that
    only some releases build, whose names need not be USA addresses (a
    function only France and Germany have), so rehome leaves it alone."""
    out, depth, start = [], 0, 0
    for m in re.finditer(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|endif)\b", text, re.M):
        if m.group(1) == "endif":
            depth -= 1
            if depth == 0:
                out.append((start, m.end()))
        else:
            if depth == 0:
                start = m.start()
            depth += 1
    return out


def insert_in_order(text, chunk, addr, named):
    """Insert chunk before the first item with a higher address."""
    for s, e, kind, name in items(text):
        a = address_of(name, named)
        if a is not None and a > addr:
            return text[:s] + chunk + "\n" + text[s:]
    return text.rstrip("\n") + "\n\n" + chunk


def rehome(program):
    use(program)
    if not os.path.exists(CONFIG) or not os.path.isdir(os.path.join(REPO, "asm", REF, program)):
        return 0        # not extracted, or not split yet
    unit_list, end = units()
    named = addresses()
    unit_names = {name for _, name in unit_list if name}
    paths = {os.path.basename(p)[:-2]: p
             for p in glob.glob(os.path.join(SRC, "*.c"))}
    texts = {n: open(p).read() for n, p in paths.items()}

    moves = []      # (from, to, kind, name, chunk, start, end)
    for src_unit, text in texts.items():
        cond = conditional_spans(text)
        for s, e, kind, name in items(text):
            if any(a <= s < b for a, b in cond):
                continue    # one release's code, placed by hand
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
        if kind == "stub":
            # A stub moves with its comment, pointing at its new directory;
            # one the destination has already (splat's, bare) gives way to it.
            if dst not in texts:
                texts[dst] = '#include "common.h"\n'
            chunk = re.sub(r'(nonmatchings/)\w+(")', rf"\g<1>{dst}\2", chunk, count=1)
            text = texts[dst]
            there = [m for m in STUB.finditer(text) if m.group(2) == name]
            if there:
                texts[dst] = text[:there[0].start()] + chunk + text[there[0].end():]
            else:
                texts[dst] = insert_in_order(text, chunk, address_of(name, named), named)
            continue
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
        stub = re.search(rf'^INCLUDE_ASM\("[^"]+",\s*{name}\);[^\n]*\n', text, re.M)
        # splat writes an empty function into a new file as C, not as a stub.
        same = [d for d in definitions(text) if d[2] == name]
        if stub:
            texts[dst] = text[:stub.start()] + chunk.lstrip("\n") + text[stub.end():]
        elif same:
            texts[dst] = text[:same[0][0]] + chunk.lstrip("\n") + text[same[0][1]:]
        else:
            texts[dst] = insert_in_order(text, chunk.lstrip("\n"),
                                         address_of(name, named), named)

    # A static function (an inline helper) goes with its users once they have
    # all left its file for one other, above the first of them there.
    def movable_static(src_unit):
        for s, e, kind, name in items(texts[src_unit]):
            chunk = texts[src_unit][s:e]
            if kind != "defn" or address_of(name, named) is not None \
                    or not re.match(r"(?:/\*.*?\*/\s*)*static\b", chunk.lstrip(), re.S):
                continue
            rest = texts[src_unit][:s] + texts[src_unit][e:]
            users = [u for u in texts if u != src_unit and uses(texts[u], name, "", decls=False)]
            if not uses(rest, name, "", decls=False) and len(users) == 1:
                return name, chunk, rest, users[0], s, e
        return None

    for src_unit in sorted({m[0] for m in moves}):
        while True:
            found = movable_static(src_unit)
            if not found:
                break
            name, chunk, rest, dst, s, e = found
            first = min(i[0] for i in items(texts[dst]) if i[2] in ("defn", "stub")
                        and uses(texts[dst][i[0]:i[1]], name, ""))
            texts[dst] = texts[dst][:first] + chunk.lstrip("\n") + "\n" + texts[dst][first:]
            texts[src_unit] = re.sub(r"\n{3,}", "\n\n", rest)
            moves.append((src_unit, dst, "static", name, chunk, s, e))

    # The destination takes the old file's includes, and the macros and
    # declarations of the names it uses (the source the most functions came
    # from first, so that its declaration is the one taken when two differ).
    pairs = {}
    for m in moves:
        pairs[(m[0], m[1])] = pairs.get((m[0], m[1]), 0) + (m[2] == "defn")
    for src_unit, dst in sorted(pairs, key=lambda p: (p[1], -pairs[p], p[0])):
        old, new = texts[src_unit], texts[dst]
        incs = "".join(inc for inc in re.findall(r'^#include "[^"]+"\n', old, re.M)
                       if inc not in new)
        new = re.sub(r'(^#include "common.h"\n)', lambda m: m.group(1) + incs, new,
                     count=1, flags=re.M)
        # Macros the old file defines for itself, with the comment above each.
        have = {macro_name(m) for m in MACRO.findall(new)}
        macros = [m for m in MACRO.findall(old)
                  if macro_name(m) not in have and uses(new, macro_name(m), "")]
        if macros:
            anchor = list(re.finditer(r'^#include "[^"]+"\n', new, re.M))[-1].end()
            new = new[:anchor] + "\n" + "".join(macros) + new[anchor:]
        # A function defined here needs its declaration only if it is used
        # above its definition.
        code = CODE_NOISE.sub(lambda m: " " * len(m.group(0)), DECL_LINE.sub(
            lambda m: " " * len(m.group(0)), new))
        defined = set()
        for start, _, n in definitions(new):
            hit = re.search(rf"(?<![.>\w]){re.escape(n)}\b", code)
            if not hit or hit.start() >= start:
                defined.add(n)
        declared = {decl_name(d) for d in decl_lines(new)}
        missing = []
        while True:     # a typedef that only a carried declaration uses
            more = [d for d in decl_lines(old) if d not in missing
                    and decl_name(d) and decl_name(d) not in defined | declared
                    and (uses(new, decl_name(d), "")
                         or any(uses(x, decl_name(d), "") for x in missing))]
            if not more:
                break
            missing += more
            declared |= {decl_name(d) for d in more}
        missing = [d for d in decl_lines(old) if d in missing]
        if missing:
            anchor = list(re.finditer(r'^#include "[^"]+"\n', new, re.M))[-1].end()
            new = new[:anchor] + "\n" + "".join(missing) + new[anchor:]
        texts[dst] = new
    for unit in {m[0] for m in moves} | {m[1] for m in moves}:
        texts[unit] = prune(texts[unit])

    # A stub for a function splat no longer produces (a boundary moved and it
    # merged into a neighbour, or turned out to be data) would fail to include.
    existing = {os.path.basename(p)[:-2] for p in glob.glob(os.path.join(
        REPO, "asm", REF, PROGRAM, "nonmatchings", "*", "*.s"))}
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
            stub = f'INCLUDE_ASM("asm/{REF}/{PROGRAM}/nonmatchings/{unit}", {name});\n'
            texts[unit] = insert_in_order(texts[unit], stub,
                                          address_of(name, named) or 0, named)
            added += 1

    moved = [m for m in moves if m[2] == "defn"]
    if not (own_functions(program) and os.path.exists(own_functions(program))):
        units_texts = {n: t for n, t in texts.items() if n in unit_names}
        local = local_prototypes(units_texts, {m[3] for m in moved})
        texts.update(units_texts)
        if local:
            print(f"{program}: added {len(local)} extern(s): " + ", ".join(local))

    removed = []
    for name, text in texts.items():
        path = paths.get(name, os.path.join(SRC, f"{name}.c"))
        if name not in unit_names and not items(text) and not conditional_spans(text) \
                and not data_definitions(text):
            if os.path.exists(path):
                os.remove(path)
                removed.append(name)
            continue
        if name not in unit_names:
            print(f"  {name}.c has no unit but still holds functions, #if blocks "
                  "(one release's code) or data definitions: move them by hand",
                  file=sys.stderr)
        if not os.path.exists(path) or open(path).read() != text:
            open(path, "w").write(text)

    protos = prototypes(program, {n: t for n, t in texts.items() if n in unit_names},
                        {m[3] for m in moved})
    if protos:
        print(f"{program}: added {len(protos)} prototype(s) to include/{program}/functions.h: "
              + ", ".join(protos))
    if not (moves or added or removed or dropped or rodata):
        print(f"{program}: every function is already in its unit's file")
        return 0
    print(f"{program}: moved {len(moved)} converted function(s) and "
          f"{sum(m[2] == 'stub' for m in moves)} stub(s), "
          f"{sum(m[2] == 'static' for m in moves)} static helper(s), "
          f"added {added} missing stub(s), "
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
    if {"-h", "--help"} & set(sys.argv[1:]):
        print(__doc__.strip())
        return 0
    programs = sys.argv[1:] or list(PROGRAMS)
    for program in programs:
        if program not in PROGRAMS:
            sys.exit(f"unknown program {program}; one of {', '.join(PROGRAMS)}")
    return max(rehome(program) for program in programs)


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
