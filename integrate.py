#!/usr/bin/env python3
"""Integrate matched functions: candidate C files, or a directory of them.

    tools/integrate.py candidates                 # every <func>.c in the directory
    tools/integrate.py candidates/func_80012345.c # just these
    tools/integrate.py candidates --group 8 --dry-run

For each candidate: the stub `INCLUDE_ASM(..., func);` in its unit's C file is
replaced by the definition, the declarations the candidate brought are added
where the program keeps them, the function is pinned in the program's symbol
file, and its row in the parked list drafts/parked.txt and its draft
drafts/<func>.c go, where a checkout has them.

`trycc.py` compiles a candidate against its own declarations, not the unit's
(a callee declared `int` that the unit defines `unsigned char` adds a
zero-extension at the call), so a match can still break the image.

Where declarations go, for a program with headers of its own
(include/<program>/; stagecoach.toml lists the programs): a prototype in
functions.h and a typedef in structs.h, and the unit includes that header
if it did not (one that had only common.h, say: structs.h before the
program's other headers, functions.h after them; the first entry of an
empty header keeps the blank line above its #endif); a global in the unit, after its
#include lines (also when other C files use it: they are not edited, and the
notes name them and say where their declaration differs from the
candidate's); with --share-globals, when another C file of the program uses
it, in the header of globals tools/decls.py picks (home: the one named for
its prefix, or the project file's decl_headers entry for it), never in a
variables.h that only includes the subsystem headers, and another unit that
declared it the same way gives its line up to the header and includes it. The
unit includes the header of every global the candidate declares that a header
has. With --share-globals no header fitting refuses the candidate. The boot program's units declare everything
in their declaration block. docs/workflow.md, "Where a global is declared".

Candidates are applied in groups and `make` is run after each; a group
that fails is undone and its functions are retried one at a time, and one
that fails alone is left out and listed (with the first lines of the build's
complaint). Every file touched is restored from memory on failure; nothing is
stashed or reset.

A declaration the program already has is kept as it is. If it differs from
the candidate's (other than in parameter names) that is reported, with the
candidate's lines that use the name (they were written for the candidate's
type): the candidate compiled against the existing one in trycc, so it usually
just differs in spelling, and where it does not those lines are the ones to
look at when the syntax check or the build complains. A prototype that has a
function-pointer parameter (`void f(void (*cb)());`) is a function. Where a prototype for the function itself exists and
accepts other arguments than the definition, the definition's signature
replaces it (keeping any __attribute__), and its uses are listed, but only
where the prototype is an unprototyped `()`: a typed prototype is never
overwritten, the disagreement goes to stderr. Calls are looked for outside
comments and string literals only.

A candidate may define `static` (or `static inline`) helpers beside the
function; they are put in the unit file just above it. A helper the unit
already has is skipped if its text is the same, and stops the candidate if it
differs. Any other second definition is refused. A symbol the program's symbol
file already names is not pinned again.

A header the candidate includes (`#include "psyq/libgpu.h"`) that the unit
does not reach, directly or through another header, is included: a
program's own header where its others are, any other after the unit's last
`#include`.

A candidate's `#define`s go directly above the function (above its helpers)
when no other function of the unit uses a macro of that name, and to the top
of the unit's declaration block when one does. A macro the unit already has
with the same body is not added again; with another body the candidate is
refused. Everything placed outside the function (macros, helpers, typedefs,
declarations in the unit or the headers, `#include` lines) is listed at the
end, one line each: `placed  #define SETBOX at src/<program>/<unit>.c:743`.
"""
import argparse
import looprun
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import twins  # noqa: E402
from twins import REPO, top_level, decl_name, is_function, canon, Header  # noqa: E402
import rename  # noqa: E402  (addresses from the symbol files, not from names)
import project  # noqa: E402
from decls import add_include, add_unit_decls  # noqa: E402

PROJ = project.load()

STUB = r'^INCLUDE_ASM\("[^"]+",\s*{name}\);[ \t]*\n'
OK = "rebuilds byte-identical"


class Prog:
    """What twins.Header needs of a program: its name and address_of."""

    def __init__(self, name):
        self.name = name
        self.symfile = os.path.join(REPO, "config", PROJ.reference, twins.PROGRAMS[name][3])
        self.srcglob = twins.PROGRAMS[name][4]

        self.named = rename.symbols(name)

    def address_of(self, name):
        """From the symbol file, else what an address name says: a named
        function (printf) has its line there."""
        if name in self.named:
            return self.named[name]
        m = re.fullmatch(r"(func|D)_([0-9A-Fa-f]{8})", name or "")
        return int(m.group(2), 16) if m else None


def find_stub(func, prog=None):
    """(program, path) of the C file that has func's stub, or None. A real
    name (printf) can be a stub in more than one program: then the program
    must be given, and ValueError says so."""
    import glob
    found = []
    for p in PROJ.program_names() if prog is None else (prog,):
        for path in sorted(glob.glob(os.path.join(REPO, twins.PROGRAMS[p][4]))):
            if re.search(STUB.format(name=func), open(path).read(), re.M):
                found.append((p, path))
                break
    if len(found) > 1:
        raise ValueError(f"a stub in {', '.join(p for p, _ in found)}: pass --program")
    return found[0] if found else None


def parse_candidate(path, func):
    """(definition text, [declarations], [#define lines]) of a match file."""
    text = open(path).read()
    defines = [m.group(0) for m in re.finditer(
        r"^[ \t]*#[ \t]*define\b(?:[^\n]*\\\n)*[^\n]*", text, re.M)]
    items = top_level(text)
    defs = [it for it in items if it[0] == "def"]
    if func not in [d[1] for d in defs]:
        raise ValueError(f"no definition of {func}, got {[d[1] for d in defs]}")
    for h in defs:
        if h[1] != func and not is_helper(text[h[2]:h[3]], h[1]):
            raise ValueError(f"also defines {h[1]}, which is not static: only "
                             "static (or static inline) helpers are carried")
    d = next(d for d in defs if d[1] == func)
    body = text[d[2]:d[3]]
    # The comment block directly above the definition goes with it, except the
    # header record() puts on a closest candidate.
    com = twins.comment_above(text, d[2])
    if com and not re.search(r"\bround \d+ of \d+", com):
        body = com.rstrip("\n") + "\n" + body
    decls = [it[1] for it in items if it[0] == "decl" and it[1]]
    return body, decls, defines


def candidate_includes(path):
    """The headers a candidate includes (`#include "x.h"`, from the include
    root), in its order."""
    return re.findall(r'^[ \t]*#[ \t]*include[ \t]+"([^"]+)"', open(path).read(), re.M)


def reached_includes(text, seen=None):
    """The headers (from the include root) a unit's text includes, and those
    they include in turn."""
    seen = set() if seen is None else seen
    for inc in re.findall(r'^[ \t]*#[ \t]*include[ \t]+"([^"]+)"', text, re.M):
        if inc in seen:
            continue
        seen.add(inc)
        p = os.path.join(REPO, PROJ.include_root, inc)
        if os.path.exists(p):
            reached_includes(open(p, encoding="latin-1").read(), seen)
    return seen


def carry_includes(text, includes):
    """The unit's text with each header the candidate includes that the
    unit does not reach (directly or through another header): a program's
    own header where tools/decls.py puts it, any other after the unit's
    last #include, in the candidate's order. Returns (text, [added])."""
    reached = reached_includes(text)
    own = {os.path.relpath(q.include, PROJ.include_root) for q in PROJ.programs.values()
           if not q.boot}
    added = []
    for inc in includes:
        if inc in reached or not os.path.exists(os.path.join(REPO, PROJ.include_root, inc)):
            continue
        if os.path.dirname(inc) in own:
            text = add_include(text, os.path.join(PROJ.include_root, inc))
        else:
            lines = text.split("\n")
            at = [i for i, l in enumerate(lines) if re.match(r'[ \t]*#[ \t]*include\b', l)]
            k = at[-1] + 1 if at else 0
            lines[k:k] = [f'#include "{inc}"']
            text = "\n".join(lines)
        reached = reached_includes(text)
        added.append(inc)
    return text, added


def candidate_comments(path):
    """{item text: comment block directly above it} for the typedefs and
    #defines of a match file, so they keep their comment when moved. The
    header record() puts on a closest candidate is not one."""
    text = open(path).read()
    out = {}
    spots = [(it[1], text.find(it[1])) for it in top_level(text)
             if it[0] == "decl" and it[1].startswith("typedef")]
    spots += [(m.group(0).strip(), m.start()) for m in re.finditer(
        r"^[ \t]*#[ \t]*define\b(?:[^\n]*\\\n)*[^\n]*", text, re.M)]
    for item, at in spots:
        com = twins.comment_above(text, at) if at >= 0 else ""
        if com and not re.search(r"\bround \d+ of \d+", com):
            out[item] = block_comment(com) if com.lstrip().startswith("//") else com.rstrip("\n")
    return out


def block_comment(c):
    """A comment block as /* */: the headers only know that kind, and a run of
    // lines becomes one comment."""
    c = c.strip()
    if not c.startswith("//"):
        return c
    words = " ".join(re.sub(r"^\s*//+\s?", "", l).strip() for l in c.splitlines())
    return f"/* {words.strip()} */"


def decl_comments(path):
    """{name: comment block directly above its declaration} for the candidate's
    declarations other than typedefs (those are in candidate_comments), as /* */.
    The header record() puts on a closest candidate is not one."""
    text = open(path).read()
    out = {}
    for it in top_level(text):
        if it[0] != "decl" or not it[1] or it[1].startswith("typedef"):
            continue
        at = text.find(it[1])
        com = twins.comment_above(text, at) if at >= 0 else ""
        name = decl_name(it[1])
        if com and name and not re.search(r"\bround \d+ of \d+", com):
            out[name] = block_comment(com)
    return out


def with_comment(item, comments):
    """The item preceded by its comment block, if it had one."""
    return comments[item] + "\n" + item if item in comments else item


def is_helper(text, name):
    """Whether a definition's text is a static function (static inline too)."""
    head = text[:text.index("{")]
    return bool(re.match(r"\s*(?:(?:inline|__inline__|__inline)\s+)*static\b", head)
                and re.search(rf"\b{name}\s*\(", head))


def candidate_helpers(path, func):
    """[(name, text)] of the static helpers a candidate defines besides
    func, each with the comment block directly above it, in file order."""
    text = open(path).read()
    out = []
    for it in top_level(text):
        if it[0] == "def" and it[1] != func:
            body = text[it[2]:it[3]]
            com = twins.comment_above(text, it[2])
            out.append((it[1], (com.rstrip("\n") + "\n" if com else "") + body))
    return out


def squeeze(text):
    """Text without comments and whitespace, for comparing two definitions."""
    return re.sub(r"\s+", "", twins.blank_noncode(text))


def place_helpers(text, helpers, func, pre=""):
    """The unit text with the helpers it lacks put above func's stub, and `pre`
    (the macros only this function uses) directly above the first of them or
    the stub. Raises ValueError for a helper the unit has with other text."""
    src = twins.top_level(text)
    have = {it[1]: text[it[2]:it[3]] for it in src if it[0] == "def"}
    add = []
    for name, body in helpers:
        if name in have:
            if squeeze(have[name]) != squeeze(body):
                raise ValueError(f"helper {name} already exists in the unit with "
                                 "different text; rename it in the candidate or "
                                 "reconcile the two by hand")
            continue
        add.append(body)
    if not add and not pre:
        return text
    m = re.search(STUB.format(name=func), text, re.M)
    at = m.start()
    lead = twins.comment_above(text, at)
    if lead:
        at = text.rindex(lead, 0, m.start())
    block = (pre.rstrip("\n") + "\n" if pre else "") + "\n\n".join(add)
    # A blank line on both sides: `<blank>#define<blank>/* comment */ func`.
    block += "\n\n" if add else "\n"
    head = text[:at]
    if head.strip() and not head.endswith("\n\n"):
        head += "\n" if head.endswith("\n") else "\n\n"
    return head + block + text[at:]


DEFINE = r"^[ \t]*#[ \t]*define[ \t]+{name}\b(?:[^\n]*\\\n)*[^\n]*"


def define_name(d):
    m = re.match(r"\s*#\s*define\s+(\w+)", d)
    return m.group(1) if m else None


def split_macros(text, defines, func):
    """Sort the candidate's #defines: (top, local). `local` are macros used by
    no other function of the unit: they go directly above the function. `top`
    are those another function already uses (kept at the top of the unit). A
    macro the unit already has with the same body is skipped; with another
    body, ValueError."""
    top, local = [], []
    code = twins.blank_noncode(text)
    for d in defines:
        name = define_name(d)
        if not name:
            continue
        have = re.search(DEFINE.format(name=re.escape(name)), text, re.M)
        if have:
            if re.sub(r"\s+", " ", have.group(0).strip()) != re.sub(r"\s+", " ", d.strip()):
                raise ValueError(f"macro {name} already exists in the unit with a "
                                 "different body; rename it in the candidate or "
                                 "reconcile the two by hand")
            continue
        rest = re.sub(r"^[ \t]*#[ \t]*define\b(?:[^\n]*\\\n)*[^\n]*", "", code, flags=re.M)
        (top if re.search(rf"\b{re.escape(name)}\b", rest) else local).append(d.strip())
    return top, local


def late_macros(text, func, used):
    """[(name, line)] of the unit's own #defines that sit below func's stub and
    are used by `used` (the candidate's code): the definition would come after
    its first use, and the build fails with an undeclared name."""
    m = re.search(STUB.format(name=func), text, re.M)
    if not m:
        return []
    code = twins.blank_noncode(text)
    use = twins.blank_noncode(used)
    out = []
    for d in re.finditer(r"^[ \t]*#[ \t]*define[ \t]+(\w+)", code, re.M):
        if d.start() > m.start() and re.search(rf"\b{re.escape(d.group(1))}\b", use):
            out.append((d.group(1), text.count("\n", 0, d.start()) + 1))
    return out


def hoist_late_macros(text, func, used):
    """(text without them, [#define text with its comment], [names]): the
    unit's own macros that sit below func's stub and that `used` (the
    candidate's code, and so the macros it pulls in) needs, cut out so the
    caller can put them above the stub. A macro that another late macro uses
    comes along, in file order."""
    m = re.search(STUB.format(name=func), text, re.M)
    if not m:
        return text, [], []
    code = twins.blank_noncode(text)
    defs = {}
    for d in re.finditer(r"^[ \t]*#[ \t]*define[ \t]+(\w+)(?:[^\n]*\\\n)*[^\n]*", code, re.M):
        if d.start() > m.start():
            defs[d.group(1)] = (d.start(), d.end())
    need, grew = {}, True
    seen = twins.blank_noncode(used)
    while grew:
        grew = False
        for name, (a, b) in defs.items():
            if name not in need and re.search(rf"\b{re.escape(name)}\b", seen):
                need[name] = (a, b)
                seen += "\n" + code[a:b]
                grew = True
    out, cuts = [], []
    for name, (a, b) in sorted(need.items(), key=lambda kv: kv[1]):
        com = twins.comment_above(text, a)
        start = text.rindex(com, 0, a) if com else a
        out.append(text[start:b].strip("\n"))
        cuts.append((start, b))
    for a, b in reversed(cuts):
        text = text[:a] + text[b:].lstrip("\n") if text[:a].endswith("\n\n") else text[:a] + text[b:]
    return text, out, sorted(need, key=lambda n: need[n])


def late_things(text, func, used, known=lambda n: False):
    """[(name, line)] of the unit's typedefs, declarations and static
    functions below func's stub that `used` mentions: they cannot be hoisted
    safely, so the candidate is refused and they are named. A name that is
    declared above the stub, or that known(name) says a header declares, is
    no problem; nor is a non-static function defined below (a prototype above
    it serves)."""
    m = re.search(STUB.format(name=func), text, re.M)
    if not m:
        return []
    use = twins.blank_noncode(used)
    above = twins.blank_noncode(text[:m.start()])
    out = []
    for it in twins.top_level(text):
        if it[0] == "def":
            if it[2] <= m.start() or it[1] == func or not is_helper(text[it[2]:it[3]], it[1]):
                continue
            name, at = it[1], it[2]
        else:
            d = re.sub(r"/\*.*?\*/", "", it[1], flags=re.S).strip()
            at = text.find(it[1])
            if at <= m.start() or d.startswith("INCLUDE_"):
                continue
            if d.startswith("typedef"):
                mm = re.search(r"(\w+)\s*;\s*$", d)
                name = mm.group(1) if mm else None
            else:
                name = decl_name(d)
        if name and name != func and re.search(rf"\b{re.escape(name)}\b", use) \
                and not known(name) and not re.search(rf"\b{re.escape(name)}\b", above):
            out.append((name, text.count("\n", 0, at) + 1))
    return out


def array_dims(decl, name):
    """The array dimensions a declaration of `name` gives it: [] for a
    scalar, [None] for `[]`, [4] for `[4]`; None if they are not plain
    numbers or empty brackets."""
    s = re.sub(r"__asm__\s*\(\s*\"[^\"]*\"\s*\)", "", re.sub(r"/\*.*?\*/", "", decl, flags=re.S))
    m = re.search(rf"\b{re.escape(name)}\s*((?:\[[^\]]*\]\s*)*)[;,=]", s)
    if not m:
        return None
    dims = []
    for d in re.findall(r"\[([^\]]*)\]", m.group(1)):
        d = d.strip()
        if not d:
            dims.append(None)
        elif re.fullmatch(r"0[xX][0-9a-fA-F]+|\d+", d):
            dims.append(int(d, 0))
        else:
            return None
    return dims


def block_externs(body):
    """The `extern ...;` declarations inside a function body, as text."""
    code = twins.blank_noncode(body)
    start = code.find("{")
    out = []
    for m in re.finditer(r"^[ \t]+(extern\b[^;{}]*;)", body[start:], re.M):
        out.append(m.group(1))
    return out


def check_block_externs(body, func, prog, cpath, hdrs, notes):
    """A block-scope extern stays in the function. Against a file-scope
    declaration of the same name: an unsized array there that the block
    completes with a size is fine (noted); two different sizes are a
    `conflicting types` error in the compiler, so the candidate is refused."""
    for e in block_externs(body):
        name = decl_name(re.sub(r"__asm__\s*\(\s*\"[^\"]*\"\s*\)", "", e))
        if not name:
            continue
        have, where_ = existing_decl(name, prog, cpath, hdrs)
        if not have or is_function(have, name):
            continue
        a, b = array_dims(have, name), array_dims(e, name)
        if a is None or b is None or a == b or "__asm__" in e:
            continue
        rel = os.path.relpath(where_, REPO)
        if len(a) == len(b) and all(x is None or x == y for x, y in zip(a, b)):
            notes.append(f"{func}: block-scope `{twins.signature(e)}` completes the unsized "
                         f"`{twins.signature(have)}` in {rel}; left in the function")
        else:
            raise ValueError(f"block-scope `{twins.signature(e)}` conflicts with `{twins.signature(have)}` "
                             f"in {rel} (the compiler says `conflicting types for {name}`): give the "
                             "block-scope one its own name with __asm__(\"D_...\") and an ALIAS tag, or fix the size")


def line_of(path, name, text=None):
    """1-based line of the first line of the file that declares or defines name."""
    lines = (text if text is not None else open(path).read()).splitlines()
    pats = (rf"^[ \t]*#[ \t]*define[ \t]+{re.escape(name)}\b",
            rf"^(?:extern|typedef|static|struct|union|enum)\b.*\b{re.escape(name)}\b",
            rf"\b{re.escape(name)}\b")
    for pat in pats:
        for i, l in enumerate(lines, 1):
            if re.search(pat, l):
                return i
    return 0


PLACED = []     # what apply() put outside the function, for main() to print
GONE = []       # drafts apply() removed (the function is in src/ now)


def placed(kind, name, path, text=None):
    PLACED.append((kind, name, path, line_of(path, name, text)))


def placed_line(entry, fresh):
    """`#define X at src/<program>/<unit>.c:12`; the line is looked up again in the
    file as it ended up (fresh), since later candidates move it."""
    kind, name, path, line = entry
    if fresh:
        line = line_of(path, name) or line
    return f"{kind} {name} at {os.path.relpath(path, REPO)}:{line}"


def has_symbol(text, name):
    """Whether a symbol file's text already has a line that defines `name`
    (whatever the spacing or the note after it)."""
    return bool(re.search(rf"^[ \t]*{re.escape(name)}[ \t]*=", text, re.M))


def pin(text, func, addr):
    """The symbol file's text with func's pin added, unless it has one."""
    if has_symbol(text, func):
        return text
    return text.rstrip("\n") + f"\n{func} = 0x{addr:08X}; // type:func\n"


def guarded_pin(text, func, addr):
    """(new text, note): pin() followed by the duplicate check. If the result
    has a duplicate that the text did not, the added line is dropped."""
    new = pin(text, func, addr)
    fresh = set(rename.duplicate_symbols(new)) - set(rename.duplicate_symbols(text))
    if fresh:
        return text, (f"{func}: left unpinned, the symbol file would define "
                      f"{', '.join(sorted(fresh))} twice")
    return new, None


def draft_disagreement(prog, name, d):
    """A note if a callee's own draft has another prototype than d, else None."""
    for p in rename.drafts_of(prog, name):
        sig = twins.defined_in(open(p).read(), name)
        if sig and twins.canon(sig) != twins.canon(d):
            return (f"{name}: declared `{twins.signature(d)}` but its own draft "
                    f"{os.path.relpath(p, REPO)} has `{twins.signature(sig)}`")
    return None


def warn(note):
    print("warning: " + note, file=sys.stderr)


class Files:
    """Text of every file a group touches, so a failed group can be undone."""

    def __init__(self):
        self.saved = {}

    def read(self, path):
        if path not in self.saved:
            self.saved[path] = open(path).read() if os.path.exists(path) else None
        return open(path).read()

    def write(self, path, text):
        self.read(path)
        open(path, "w").write(text)

    def touch_header(self, h):
        self.read(h.path)

    def undo(self):
        for path, text in self.saved.items():
            if text is None:
                os.remove(path)
            else:
                open(path, "w").write(text)
        self.saved = {}


def existing_decl(name, prog, cpath, hdrs):
    """The declaration of name already in scope for the unit, if any: the
    unit's own, one of the program's headers', or that of another header the
    unit includes (sdk_variables.h)."""
    srcs = [cpath]
    if PROJ.program(prog).boot:
        srcs += [os.path.join(REPO, PROJ.boot.variables)]
    elif os.path.exists(cpath):
        own = {os.path.normpath(h.path) for h in (hdrs or {}).values()}
        for inc in re.findall(r'^#include "([^"]+)"', open(cpath).read(), re.M):
            p = os.path.normpath(os.path.join(REPO, PROJ.include_root, inc))
            if p not in own and os.path.exists(p) and not inc.startswith("psyq/"):
                srcs.append(p)
    for p in srcs:
        d = twins.CSource(p).declaration(name)
        if d and decl_name(d) == name:
            return d, p
    if hdrs:
        for h in hdrs.values():
            e = h.find(name)
            if e:
                return e["text"], h.path
    return None, None


def program_definition(prog, name):
    """The prototype a function defined in one of the program's C files has
    there, as a declaration; None if it is not in C."""
    import glob
    for path in sorted(glob.glob(os.path.join(REPO, twins.PROGRAMS[prog][4]))):
        d = twins.defined_in(open(path).read(), name)
        if d and not d.startswith("extern"):
            return "extern " + d
    return None


def objects(paths):
    """Remove the build's objects that depend on these files. macOS make
    compares timestamps to the second, so a file rewritten within the second
    of the last build is not rebuilt otherwise."""
    import glob
    for p in paths:
        rel = os.path.relpath(p, REPO)
        if rel.startswith("src/") and rel.endswith(".c"):
            hits = [os.path.join(REPO, "build", PROJ.reference, rel + ".o")]
        elif rel.startswith(PROJ.include_root + "/"):
            # A program's own header: that program's objects; any other, all.
            q = PROJ.program(PROJ.program_of_path(rel))
            own = not q.boot and rel.startswith(q.include + "/")
            pat = os.path.join(q.sources, "*.c.o") if own else "**/*.c.o"
            hits = glob.glob(os.path.join(REPO, "build", PROJ.reference, pat), recursive=True)
        else:
            continue
        for h in hits:
            if os.path.exists(h):
                os.remove(h)


def unit_decl_insert(text, lines):
    """Add declarations to a boot-module unit's block: after the last extern
    above the first stub or definition, else after the includes."""
    first = re.search(r"^(INCLUDE_ASM|[A-Za-z_][\w \*]*\([^;]*\)\s*\{)", text, re.M)
    head = text[:first.start()] if first else text
    ext = list(re.finditer(r"^extern [^\n]*;[ \t]*\n", head, re.M))
    if ext:
        at = ext[-1].end()
    else:
        inc = list(re.finditer(r"^#include [^\n]*\n", head, re.M))
        at = inc[-1].end() if inc else 0
        lines = [""] + lines
    return text[:at] + "".join(l + "\n" for l in lines) + text[at:]


def prototype(sig):
    """A definition's signature as the extern prototype the header gets:
    `inline` and `static` belong to the definition, never to the prototype."""
    sig = re.sub(r"\b(?:static|inline|__inline__|__inline)\s+", "", sig)
    return sig if sig.startswith("extern") else "extern " + sig


def placeholder(decl, func):
    """Whether a prototype says nothing about the arguments (`f();`), so a
    typed one may fill it in. A typed prototype is not ours to overwrite."""
    return twins.arity(decl, func) is None and "..." not in decl


def alias_sort_name(d, name, P):
    """The name whose address places a declaration in a header: for an
    `__asm__("D_XXXXXXXX")` alias that has no address of its own, the label."""
    m = re.search(r'__asm__\s*\(\s*"(D_[0-9A-Fa-f]{8})"\s*\)', d)
    return m.group(1) if m and P.address_of(name) is None else name


def existing_typedef(name, cpath):
    """The typedef of `name` the unit file itself has, if any."""
    t = twins.CSource(cpath).typedefs.get(name)
    return t[1] if t else None


def typedef_clash(d, name, have, where_, prog, cpath, func):
    """A message if the candidate's typedef `d` names something the target
    already defines differently (a header's entry, a typedef of the unit, or
    another draft still in drafts/); else None. Two typedefs are the same when
    they agree apart from spacing and comments."""
    other = None
    if have and have.lstrip().startswith("typedef"):
        other = (have, os.path.relpath(where_, REPO))
    elif not have:
        t = existing_typedef(name, cpath)
        if t:
            other = (t, os.path.relpath(cpath, REPO))
    if other and squeeze(other[0]) != squeeze(d):
        return (f"typedef {name} clashes with the one in {other[1]}: "
                f"`{twins.signature(d)}` (candidate) vs `{twins.signature(other[0])}`; "
                "rename one of them or make them equal, then integrate again")
    return None


def other_draft_typedef_clashes(func, d, name):
    """[draft path] of other drafts that typedef `name` differently than `d`."""
    import glob
    out = []
    for path in sorted(glob.glob(os.path.join(REPO, "drafts", "**", "*.c"), recursive=True)):
        if os.path.basename(path).split(".")[0] == func:
            continue
        try:
            items = top_level(open(path).read())
        except (ValueError, IndexError):
            continue
        for it in items:
            if it[0] == "decl" and it[1].startswith("typedef"):
                m = re.search(r"(\w+)\s*;\s*$", it[1])
                if m and m.group(1) == name and squeeze(it[1]) != squeeze(d):
                    out.append(os.path.relpath(path, REPO))
    return out


def candidate_uses(path, name, limit=4):
    """['line N: code', ...] of the candidate's lines that use `name`, outside
    comments and literals, at most `limit` (then '...')."""
    with open(path) as f:
        text = f.read()
    lines = text.split("\n")
    out = []
    for n, code in enumerate(twins.blank_noncode(text).split("\n"), 1):
        if re.search(rf"\b{re.escape(name)}\b", code) and not code.lstrip().startswith(("extern", "typedef")):
            out.append(f"line {n}: {lines[n - 1].strip()[:70]}")
    return out[:limit] + (["..."] if len(out) > limit else [])


def apply(func, cand, files, notes, prog=None, share_globals=False):
    """Put one candidate in place. Raises ValueError if it cannot be.
    A global used by other units too is declared in the function's own unit
    and their text is left alone, unless share_globals: then it goes to the
    header of globals and each unit that declared it the same way includes
    it instead (twins.place_global)."""
    where = find_stub(func, prog)
    if not where:
        raise ValueError("no stub (already converted?)")
    prog, cpath = where
    P = Prog(prog)
    # structs.h, functions.h and the headers of globals (variables.h, or a
    # header per subsystem beside it), or None for the boot program
    hdrs = None if PROJ.program(prog).boot else twins.program_headers(P)
    body, decls, defines = parse_candidate(cand, func)
    sig = twins.defined_in(body, func)
    helpers = candidate_helpers(cand, func)
    comments = candidate_comments(cand)
    dcom = decl_comments(cand)
    helper_names = {n for n, _ in helpers}
    used = body + "\n" + "\n".join(b for _, b in helpers)
    stub = files.read(cpath)
    late = late_things(stub, func, used,
                       lambda n: bool(hdrs) and any(h.find(n) for h in hdrs.values()))
    if late:
        at = re.search(STUB.format(name=func), stub, re.M).start()
        raise ValueError(
            "uses " + ", ".join(f"{n} (at {os.path.relpath(cpath, REPO)}:{ln})" for n, ln in late)
            + f" below its stub (line {stub.count(chr(10), 0, at) + 1}): move the declaration, "
              "typedef or helper above the stub, then integrate again")
    check_block_externs(body, func, prog, cpath, hdrs, notes)

    unit_new = []
    pend = []       # (kind, name, header or None for the unit) placed outside the function
    need = set()    # headers of globals (from the root) the unit must include
    for d in decls:
        d = re.sub(r"/\*.*?\*/", "", d, flags=re.S).strip()
        if d.startswith("typedef"):
            m = re.search(r"(\w+)\s*;\s*$", d)
            name = m.group(1) if m else None
        else:
            name = decl_name(d)
        if not name or name == func or name in helper_names:
            continue
        have, where_ = existing_decl(name, prog, cpath, hdrs)
        if d.startswith("typedef"):
            clash = typedef_clash(d, name, have, where_, prog, cpath, func)
            if clash:
                raise ValueError(clash)
            have = have or existing_typedef(name, cpath)
            if not have:
                for dp in other_draft_typedef_clashes(func, d, name)[:3]:
                    notes.append(f"{func}: typedef {name} differs from the one in draft {dp}")
        defn = program_definition(prog, name) if is_function(d, name) else None
        if defn and not have:
            # Already in C: its definition, not the candidate's guess.
            if canon(defn) != canon(d):
                notes.append(f"{func}: declared {name} as its definition "
                             f"`{twins.signature(defn)}` (candidate: `{twins.signature(d)}`)")
            d = defn
        if have and not is_function(d, name) and canon(have) != canon(d) \
                and twins.unqualified(have) == twins.unqualified(d) \
                and "volatile" in d and "volatile" not in have:
            # The candidate matched with the reloads volatile gives: take it.
            new = d if d.startswith("extern") else "extern " + d
            h = twins.find_global(hdrs, name)
            if h:
                files.touch_header(h); h.replace(name, new)
                need.add(os.path.relpath(h.path, REPO))
            else:
                t = files.read(where_)
                files.write(where_, t.replace(have.rstrip(";") + ";", new, 1))
            notes.append(f"{func}: made {name} volatile (`{twins.signature(new)}`)")
            continue
        if have and not is_function(d, name) and have.startswith("extern ") \
                and not d.startswith(("extern", "typedef")) \
                and canon(have[len("extern "):]) == canon(d):
            # The candidate declares it a common, which a -G 8 unit reaches
            # through $gp where an extern gets lui (docs/toolchain.md, "Small
            # data and $gp"): make the declaration one.
            h = twins.find_global(hdrs, name)
            if h:
                files.touch_header(h); h.replace(name, d)
                need.add(os.path.relpath(h.path, REPO))
            else:
                t = files.read(where_)
                files.write(where_, t.replace(have.rstrip(";") + ";", d.rstrip(";") + ";", 1))
            notes.append(f"{func}: made {name} a common (`{twins.signature(d)}`)")
            continue
        if have:
            h = twins.find_global(hdrs, name)
            if h and where_ == h.path:
                need.add(os.path.relpath(h.path, REPO))
            elif hdrs and where_ in (hdrs["structs"].path, hdrs["functions"].path):
                need.add(os.path.relpath(where_, REPO))
            if canon(have) != canon(d) and not d.startswith("typedef"):
                msg = (f"{func}: kept {os.path.relpath(where_, REPO)}'s "
                       f"`{twins.signature(have)}` (candidate: `{twins.signature(d)}`)")
                uses = candidate_uses(cand, name) if not is_function(d, name) else []
                if uses:
                    msg += f"; written for the candidate's type: {'; '.join(uses)}"
                notes.append(msg)
            continue
        if not d.startswith(("extern", "typedef")) and "(" not in d \
                and (re.search(r"\[\s*\]", d) or "=" in d):
            # A bare global is a common, kept as one; but an unsized array
            # would become a one-element common, and an initialiser defines it.
            d = "extern " + d
        if is_function(d, name):
            dn = draft_disagreement(prog, name, d)
            if dn:
                notes.append(dn)
                warn(dn)
        if hdrs:
            if d.startswith("typedef"):
                files.touch_header(hdrs["structs"])
                hdrs["structs"].append_type(with_comment(d, comments))
                need.add(os.path.relpath(hdrs["structs"].path, REPO))
                pend.append(("typedef", name, hdrs["structs"]))
            elif is_function(d, name):
                h = hdrs["functions"]
                files.touch_header(h); h.insert(with_comment(d, {d: dcom[name]} if name in dcom else {}), alias_sort_name(d, name, P))
                need.add(os.path.relpath(h.path, REPO))
                pend.append(("declaration", name, h))
            else:
                # A global: in the unit when no other C file uses it, else in
                # the header of globals its prefix or its users pick
                # (twins.place_global, decls.home).
                h, d, why = twins.place_global(hdrs, prog, name, d, cpath, files.read, files.write,
                                               dcom.get(name), alias_sort_name(d, name, P),
                                               share=share_globals)
                notes += [f"{func}: {w}" for w in why]
                if h is None:
                    unit_new.append(with_comment(d, {d: dcom[name]} if name in dcom else {}))
                else:
                    files.touch_header(h)       # saved before h.save() below
                    need.add(os.path.relpath(h.path, REPO))
                pend.append(("declaration", name, h))
        else:
            unit_new.append(with_comment(d, comments if d.startswith("typedef")
                                         else ({d: dcom[name]} if name in dcom else {})))
            pend.append(("typedef" if d.startswith("typedef") else "declaration", name, None))

    # The function's own prototype, where the program has one: the
    # definition's, or `()` where some call passes another number of arguments
    # (a pass-through), which a full prototype would break.
    new = prototype(sig)
    want = twins.arity(new, func)
    odd = [(w, k) for w, k in twins.call_arities(P, func) if want is not None and k != want]
    com = None
    if odd:
        passed = sorted({k for _, k in odd})
        com = (f"/* Defined with {want} argument{'s' * (want != 1)}; callers pass "
               f"{' or '.join(map(str, passed))}. */")
        new = re.sub(rf"\b{func}\s*\(.*\)\s*;$", f"{func}();", new)
    if hdrs:
        e = hdrs["functions"].find(func)
        if e and canon(e["text"]) != canon(new) and not placeholder(e["text"], func):
            msg = (f"{func}: kept prototype `{twins.signature(e['text'])}` "
                   f"(definition: `{twins.signature(new)}`)")
            notes.append(msg)
            warn(msg)
        elif e and canon(e["text"]) != canon(new):
            attr = re.search(r"__attribute__\s*\(\(.*?\)\)", e["text"])
            if attr:
                new = new[:-1] + " " + attr.group(0) + ";"
            files.touch_header(hdrs["functions"])
            hdrs["functions"].replace(func, (com + "\n" if com else "") + new)
            notes.append(f"{func}: prototype `{twins.signature(e['text'])}` -> "
                         f"`{twins.signature(new)}`" + (f"; calls pass {', '.join(f'{w} ({k})' for w, k in odd)}" if odd else ""))
    else:
        # A boot-module unit declares its own callees: a declaration of this
        # function above its stub must agree with the definition.
        t = files.read(cpath)
        m = re.search(rf"^(?:extern\s+)?[A-Za-z_][\w \*]*\b{func}\s*\([^;{{]*\)\s*;[^\n]*$", t, re.M)
        old = m.group(0).split(";")[0] + ";" if m else ""
        if m and twins.canon(old) != twins.canon(new) and not placeholder(old, func):
            msg = (f"{func}: kept in-file declaration `{twins.signature(old)}` "
                   f"(definition: `{twins.signature(new)}`)")
            notes.append(msg)
            warn(msg)
        elif m and twins.signature(m.group(0).split(";")[0]) != twins.signature(new):
            files.write(cpath, t[:m.start()] + (com + "\n" if com else "") + new + t[m.end():])
            notes.append(f"{func}: in-file declaration `{twins.signature(m.group(0).split(';')[0])}` -> "
                         f"`{twins.signature(new)}`")

    text = files.read(cpath)
    text, hoisted, hoisted_names = hoist_late_macros(text, func, used)
    for n in hoisted_names:
        notes.append(f"{func}: moved macro {n} from below the stub to above it")
    m = re.search(STUB.format(name=func), text, re.M)
    if body.startswith("/*") and m:
        lead = twins.comment_above(text, m.start())
        c0 = body[:body.index("*/") + 2]
        if lead.strip() == c0.strip():      # the unit already has it above the stub
            body = body[len(c0):].lstrip("\n")
    top_defs, local_defs = split_macros(text, defines, func)
    new_helpers = [n for n, _ in helpers if n not in
                   {it[1] for it in twins.top_level(text) if it[0] == "def"}]
    text = place_helpers(text, helpers, func,
                         "\n".join(hoisted + [with_comment(d, comments) for d in local_defs]))
    text = re.sub(STUB.format(name=func), lambda m: body + "\n", text, count=1, flags=re.M)
    if hdrs:
        for h in sorted(need):
            text = add_include(text, h)
    text, carried = carry_includes(text, candidate_includes(cand))
    if hdrs:
        if top_defs:
            text = unit_decl_insert(text, [with_comment(d, comments) for d in top_defs])
        if unit_new:
            text = add_unit_decls(text, unit_new, cpath)
    elif unit_new or top_defs:
        text = unit_decl_insert(text, [with_comment(d, comments) for d in top_defs] + unit_new)
    files.write(cpath, text)
    if hdrs:
        for h in hdrs.values():
            h.save()
    for inc in carried:
        placed("#include", inc, cpath, text)
    for d in top_defs + local_defs:
        placed("#define", define_name(d), cpath, text)
    for n in hoisted_names:
        placed("#define", n, cpath, text)
    for n in new_helpers:
        placed("helper", n, cpath, text)
    for kind, name, h in pend:
        placed(kind, name, h.path if h else cpath, None if h else text)

    sym = P.symfile
    st = files.read(sym)
    if not has_symbol(st, func):
        addr = rename.lookup(prog, func)
        if addr is None:
            raise ValueError("no address for it in the symbol file or the assembly")
        newst, why = guarded_pin(st, func, addr)
        if why:
            notes.append(why)
            warn(why)
        else:
            files.write(sym, newst)

    for draft in rename.drafts_of(prog, func):
        files.read(draft)           # kept in memory: a failed build restores it
        os.remove(draft)
        GONE.append(os.path.relpath(draft, REPO))

    parked = os.path.join(REPO, "drafts", "parked.txt")
    if os.path.exists(parked):
        pt = files.read(parked)
        npt = re.sub(rf"^(?:{prog}\s+\S+\s+{func}\b|{func}\s+{prog}:).*\n", "", pt, flags=re.M)
        if npt != pt:
            files.write(parked, npt)
    return prog, cpath


TRIED = os.path.join(REPO, "drafts", "tried.tsv")
TRIED_HEAD = ("# Functions the conversion loop tried without a match: program, unit, function,\n"
              "# model, rounds, closest result. Written by tools/integrate.py; tools/batch.py\n"
              "# leaves these out unless --tried. The closest candidate is drafts/loop/<function>.c\n"
              "# (<function>.<program>.c for a real name).\n")


def distance(status):
    """How far a candidate's result is from a match: words that differ when
    the size is right, and anything with the wrong size, no code or no
    compile as further off than that."""
    if status.startswith("MATCH"):
        return 0
    m = re.search(r"retail (\d+), built (\d+)", status)
    if m:
        return 1000 + abs(int(m.group(1)) - int(m.group(2)))
    m = re.search(r"(\d+) (?:word|instruction)", status)
    if m:
        return int(m.group(1))
    return 10 ** 6


def record(dirs):
    """Note what the loop tried and did not match (drafts/tried.tsv), and keep
    each function's closest candidate (drafts/loop/<function>.c), so the next
    tier starts from it and no tier pays for the same function twice."""
    import json
    rows = {}
    if os.path.exists(TRIED):
        for l in open(TRIED):
            c = l.rstrip("\n").split("\t")
            if len(c) >= 6 and not l.startswith("#"):
                rows[(c[0], c[2], c[3])] = c

    def best_of(prog, func):
        return min((distance(c[5]) for (p, f, _), c in rows.items()
                    if (p, f) == (prog, func)), default=10 ** 9)
    added = 0
    for d in dirs:
        res = os.path.join(d, "results.jsonl")
        if not os.path.isdir(d) or not os.path.exists(res):
            continue
        for line in open(res):
            r = json.loads(line)
            if r.get("matched") or not r.get("rounds"):
                continue
            try:
                where = find_stub(r["func"], r.get("prog"))
            except ValueError:
                where = None
            if not where:
                continue        # converted since, or a trial on a known function
            hist = r.get("history") or []
            k = min(range(len(hist)), key=lambda i: distance(hist[i]))
            before = best_of(r["prog"], r["func"])
            key = (r["prog"], r["func"], r["model"])
            if key not in rows or distance(hist[k]) < distance(rows[key][5]):
                rows[key] = [r["prog"], r["unit"], r["func"], r["model"], str(r["rounds"]),
                             re.sub(r"\s+", " ", hist[k])[:80]]
                added += 1
            work = os.path.join(d, "work", looprun.directory(r) or r["func"])
            cand = next((c for c in (os.path.join(work, f"r{k + 1}_full.c"),
                                     os.path.join(work, f"r{k + 1}.c")) if os.path.exists(c)), None)
            if cand and distance(hist[k]) < min(before, 10 ** 6):
                os.makedirs(os.path.join(REPO, "drafts", "loop"), exist_ok=True)
                open(rename.draft_path(r["prog"], r["func"], True), "w").write(
                    f"/* {r['model']}, round {k + 1} of {r['rounds']}: {hist[k][:100]} */\n"
                    + open(cand).read())
    if added:
        body = sorted(rows.values(), key=lambda c: (c[0], c[1], c[2], c[3]))
        open(TRIED, "w").write(TRIED_HEAD + "".join("\t".join(c) + "\n" for c in body))
    return added


def tried_rows(prog, func):
    """Lines of drafts/tried.tsv that are this function's."""
    if not os.path.exists(TRIED):
        return []
    return [l for l in open(TRIED)
            if not l.startswith("#") and l.split("\t")[:3:2] == [prog, func]]


def own_drafts(prog, func):
    """The draft files of this one function (parked, then the loop's)."""
    return rename.drafts_of(prog, func)


def prune_tried(done, dry=False):
    """Remove the integrated functions' own rows in drafts/tried.tsv and their
    drafts. Nothing else is touched, however stale it is. `done` is a list of
    (program, function). Returns what was (or with dry, would be) removed."""
    removed = []
    rows = {l for prog, f in done for l in tried_rows(prog, f)}
    if rows:
        removed.append(f"{len(rows)} row{'s' * (len(rows) != 1)} of drafts/tried.tsv "
                       f"({', '.join(sorted({r.split(chr(9))[2] for r in rows}))})")
        if not dry:
            keep = [l for l in open(TRIED) if l not in rows]
            open(TRIED, "w").write("".join(keep))
    for prog, f in done:
        for p in own_drafts(prog, f):
            removed.append(os.path.relpath(p, REPO))
            if not dry:
                os.remove(p)
    return removed


ERROR_LINE = re.compile(r"error[: ]|undefined reference|multiple definition|incomplete type|"
                        r"isn't known|unknown size|cannot find|\bFAIL|differ|No such file|"
                        r"not declared|undeclared|cc1 .*(?:signal|exit)", re.I)


def build_failure(out, limit=6):
    """The first lines of a failed build's output that say why: compiler and
    linker errors (an unsized array, an undefined data symbol), not make's own
    `*** Error 1`, which is only what is left when there are none."""
    lines = [l.strip()[:200] for l in out.split("\n") if l.strip()]
    why = [l for l in lines if ERROR_LINE.search(l) and not l.startswith("make")]
    return "\n".join(why[:limit]) or "\n".join(
        [l for l in lines if l.startswith("make")][:2] or lines[-4:])


def build():
    r = subprocess.run(["make"], cwd=REPO, capture_output=True, text=True)
    out = r.stdout + r.stderr
    if r.returncode == 0 and OK in out:
        return True, ""
    return False, build_failure(out)


def candidates(inputs):
    cands = []
    progs = {}      # candidate path -> program, from a loop directory's results
    for i in inputs:
        if os.path.isdir(i):
            cands += sorted(os.path.join(i, f) for f in os.listdir(i)
                            if re.fullmatch(r"[A-Za-z_]\w*\.c", f))
            res = os.path.join(i, "results.jsonl")
            if os.path.exists(res):
                import json
                for line in open(res):
                    r = json.loads(line)
                    if r.get("prog"):
                        scope = looprun.directory(r)
                        path = os.path.join(i, scope, r["func"] + ".c")
                        if scope and r.get("matched"):
                            if not os.path.isfile(path):
                                raise ValueError("missing match " + path)
                            cands.append(path)
                        if path in progs and progs[path] != r["prog"]:
                            raise ValueError("ambiguous program for " + path)
                        progs[path] = r["prog"]
        else:
            cands.append(i)
    return list(dict.fromkeys(cands)), progs


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inputs", nargs="+", help="output directories or <func>.c files")
    ap.add_argument("--record-only", action="store_true",
                    help="only record the directories' unmatched functions; integrate nothing")
    ap.add_argument("--group", type=int, default=6, help="candidates per make")
    ap.add_argument("--dry-run", action="store_true", help="apply all, build once, undo")
    ap.add_argument("--program", choices=PROJ.program_names(),
                    help="the program, for a name that is a stub in several "
                         "(read from results.jsonl for a loop directory)")
    ap.add_argument("--share-globals", action="store_true",
                    help="a global that other units use too goes to the header of globals, "
                         "and the units that declared it give their line up and include "
                         "it (by default it is declared in the function's own unit and no "
                         "other unit is edited)")
    args = ap.parse_args()

    if args.record_only:
        print(f"recorded {record(args.inputs)} unmatched in drafts/tried.tsv")
        return 0
    cands, progs = candidates(args.inputs)
    ok, failed, notes = [], [], []
    done = []       # (program, function) of what was integrated

    def attempt(group):
        files = Files()
        applied, mine = [], []
        mark, gmark = len(PLACED), len(GONE)
        for c in group:
            func = os.path.basename(c)[:-2]
            try:
                p = apply(func, c, files, notes, args.program or progs.get(c),
                          args.share_globals)[0]
                applied.append(c)
                mine.append((p, func))
            except ValueError as e:
                failed.append((func, str(e)))
        if not applied:
            return []
        # Arguments of another pointer or integer type than a prototype that
        # changed: clang names them, and the cast changes no code.
        import glob
        tprogs = set()
        for t in files.saved:
            rel = os.path.relpath(t, REPO)
            q = PROJ.program(PROJ.program_of_path(rel))
            if os.path.dirname(rel) in (q.sources, q.include):
                tprogs.add(q.name)
        cfiles = sorted(f for p in tprogs for f in glob.glob(os.path.join(REPO, twins.PROGRAMS[p][4])))
        for f in cfiles:
            files.read(f)
        for where, ty in twins.fix_casts(cfiles):
            notes.append(f"{where}: argument cast to ({ty})")
        touched = list(files.saved)
        objects(touched)
        good, why = build()
        if good and not args.dry_run:
            done.extend(mine)
            return applied
        files.undo()
        objects(touched)
        if not good:
            del PLACED[mark:], GONE[gmark:]
        if good:
            done.extend(mine)       # a dry run: undone, but report what it would remove
            return applied
        if len(applied) == 1:
            failed.append((os.path.basename(applied[0])[:-2], "build: " + why))
            return []
        out = []
        for c in applied:
            out += attempt([c])
        return out

    for k in range(0, len(cands), args.group):
        ok += attempt(cands[k:k + args.group])
    if not args.dry_run:
        n = record([i for i in args.inputs if os.path.isdir(i)])
        for r in dict.fromkeys(GONE + prune_tried(done)):
            print(f"  removed  {r}")
        if n:
            print(f"recorded {n} unmatched in drafts/tried.tsv (closest drafts in drafts/loop/)")
    if args.dry_run:
        print("dry run: nothing kept")
        for r in dict.fromkeys(GONE + prune_tried(done, dry=True)):
            print(f"  would remove  {r}")
    subprocess.run(["make"], cwd=REPO, capture_output=True)  # leave the build current
    print(f"integrated {len(ok)} of {len(cands)}")
    for c in ok:
        print(f"  ok    {os.path.basename(c)[:-2]}")
    for f, why in failed:
        print(f"  left  {f}: {why}")
    for e in PLACED:
        print(f"  placed  {placed_line(e, not args.dry_run)}")
    for n in notes:
        print(f"  note  {n}")
    return 0 if not failed else 1


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
