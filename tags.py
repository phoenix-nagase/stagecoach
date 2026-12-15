#!/usr/bin/env python3
"""List and lint the searchable comment tags that mark steering forms.

    tools/tags.py                       # every tag: file:line TAG(kind) function reason
    tools/tags.py --kind goto           # one kind (pad dead block goto expr var asm section link alias proto)
    tools/tags.py --program <program>   # one program (stagecoach.toml)
    tools/tags.py --count               # totals per tag and kind
    tools/tags.py --lint                # steering forms without a tag; exit 1 if any
    tools/tags.py --lint --drafts       # the same over drafts/ too
    tools/tags.py --drafts              # list drafts/ forms without a tag; never fails
    tools/tags.py --parked              # drafts/parked.txt rows by [pass:..] / [asm:..] tag
    tools/tags.py --parked --kind asm:handwritten
    tools/tags.py --stubs [--list]      # INCLUDE_ASM stubs against parked.txt rows; exit 1 if a stub has no row
    tools/tags.py --data                # HASM(data) and REGION(data): data that is not C, or not in every release
    tools/tags.py --perframe            # PERFRAME tags: file:line PERFRAME(kind) function reason
    tools/tags.py --perframe --count    # totals per kind, then per file
    tools/tags.py --perframe --candidates [--kind count|random|ease|countdown]
                                        # untagged lines that look like an amount per step; never fails

--parked and --stubs need the parked list, drafts/parked.txt, which a checkout
need not have; without it they say so and exit 0.

Some matched C functions hold forms that only steer the compiler (an unused
local that sizes the frame, a `do { } while (0)`, a goto that shapes a loop).
docs/tags.md defines one comment tag for each, written first inside the
comment: `/* FAKE(pad): frame size */`.  This lists them so a later naming pass
can start from the list, and --lint keeps new ones from going untagged.

A lint hit is a line that looks like a steering form (a local array named
pad/unused/gap/dummy, a local that is never used again, `while (0)`, goto,
`__asm__` (and HARD_REG and PART_ASM_NAME, which are `__asm__` in the matching build), a PART_NAME declaration, a section attribute, a `(volatile T *)` cast (but not one on a constant address, a register's type), `x |= 0;` and its kin, an unprototyped `()` declaration:
func_* names fail, other names are only a WARN)
with no tag on the same line, the line above (a multi-line comment ending
there counts; so does an earlier line of a run of volatile, __asm__ or PART_NAME lines), or, for goto, anywhere earlier in the same function.  A
`while (0)` also counts a tag on the line of its `do {`.  Lines inside a
#define are skipped, and so are the `.include` lines of splat's
include_asm.h (every split game has them).  config/tags_allow.txt lists the
rest: `path-glob:regex  # reason`, matched against the line's text.

--lint also fails on a struct name defined in more than one place with
different bodies (tools/structs.py dups lists every duplicate; only this
case is always a mistake, since which body a file sees depends on its
includes), and on a PERFRAME tag whose kind is not one of step ease timer
every chance emit pulse.

PERFRAME tags (docs/tags.md) are not steering tags: they mark the amounts per
step of the game's logic, for a port that steps it at another rate
(docs/delta-time.md).  --perframe lists them; a tag above a function,
outside it, is listed with that function.  --perframe --candidates lists the
lines of function bodies that look like such an amount and that no tag
covers.  A tag covers the rest of the block it is written in (the rest of
the function for one at its top level; the whole function for one above
it).  The patterns: count, a read of one of the step counts the project
file names ([perframe] counts); random, a call of one of its random number
functions ([perframe] random, default rand); ease, `x += (y - x) >> n` or
`/ n`; countdown, a name with timer, time, age, life, tick, delay, wait,
hold or frame in it stepped by one (++, --, += 1, -= 1), outside a for
loop's header (not "count": most counts are of things, a list's length).
It is a list to read, not a rule: a menu's timer is a countdown too.
"""
import argparse
import fnmatch
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import project  # noqa: E402
import batch  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = project.load()

KINDS = ("pad", "dead", "block", "goto", "expr", "var", "asm", "section", "link")
TAG_RE = re.compile(r"^\s*\*?\s*(?:FAKE\((%s)\)|(ALIAS)|(PROTO)):\s*(.*)$" % "|".join(KINDS), re.S)
ROWTAG_RE = re.compile(r"\[((?:pass|asm):[\w-]+)\]")
# The amounts per step of the game's logic, for a port that steps it at
# another rate (docs/tags.md, docs/delta-time.md): not steering tags.
PERFRAME_KINDS = ("step", "ease", "timer", "every", "chance", "emit", "pulse")
PERFRAME_RE = re.compile(r"^\s*\*?\s*PERFRAME\((\w*)\):\s*(.*)$", re.S)


# ------------------------------------------------------------------ scanning

class Source:
    """A C file split into code (comments and string contents blanked, line
    numbers kept), its comments, its functions and its #define lines."""

    def __init__(self, text):
        self.raw = text.split("\n")
        self.code, self.comments = self._scan(text)
        self.macro = self._macro_lines()
        for i in range(len(self.code)):
            if self.macro[i]:
                self.code[i] = ""
        self.funcs = self._functions()
        self.tags = self._tags()
        self.perframe, self.perframe_bad = self._perframe()

    @staticmethod
    def _scan(text):
        out, comments = [], []
        cur = []
        line = 1
        i, n = 0, len(text)
        while i < n:
            c = text[i]
            two = text[i:i + 2]
            if two == "/*":
                j = text.find("*/", i + 2)
                j = n if j < 0 else j + 2
                body = text[i + 2:j - 2 if text[j - 2:j] == "*/" else j]
                end = line + text.count("\n", i, j)
                comments.append((line, end, body))
                for ch in text[i:j]:
                    if ch == "\n":
                        out.append("".join(cur)); cur = []
                    else:
                        cur.append(" ")
                line = end
                i = j
            elif two == "//":
                j = text.find("\n", i)
                j = n if j < 0 else j
                comments.append((line, line, text[i + 2:j]))
                cur.append(" " * (j - i))
                i = j
            elif c in "\"'":
                j = i + 1
                while j < n and text[j] != c and text[j] != "\n":
                    j += 2 if text[j] == "\\" else 1
                cur.append(c + " " * max(0, j - i - 1) + (c if j < n and text[j] == c else ""))
                i = j + 1 if j < n and text[j] == c else j
            elif c == "\n":
                out.append("".join(cur)); cur = []
                line += 1
                i += 1
            else:
                cur.append(c)
                i += 1
        out.append("".join(cur))
        while len(out) < len(text.split("\n")):
            out.append("")
        return out, comments

    def _macro_lines(self):
        flags = [False] * len(self.raw)
        on = False
        for i, l in enumerate(self.raw):
            if on or l.lstrip().startswith("#"):
                flags[i] = True
                on = l.rstrip().endswith("\\")
            else:
                on = False
        return flags

    def _functions(self):
        """[(name, first line, last line)], 1-based, from the brace structure;
        self.depth[i] is the brace depth at the start of line i + 1."""
        funcs = []
        self.depth = []
        depth = 0
        header = ""
        start = 0
        conds = []     # [depth at the #if, depth at the end of the first branch]
        for i, l in enumerate(self.code, 1):
            self.depth.append(depth)
            # The branches of a conditional are alternatives: each starts at
            # the depth its #if had, and after #endif the depth is the first
            # branch's, so a function written once per release with its
            # braces split over the branches closes once.
            d = re.match(r"\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b", self.raw[i - 1])
            if d:
                kw = d.group(1)
                if kw.startswith("if"):
                    conds.append([depth, None])
                elif conds:
                    if conds[-1][1] is None:
                        conds[-1][1] = depth
                    if kw == "endif":
                        depth = conds.pop()[1]
                    else:
                        depth = conds[-1][0]
                continue
            for ch in l:
                if ch == "{":
                    if depth == 0:
                        m = re.search(r"(\w+)\s*\(", header)
                        if m and "=" not in header and not re.match(r"\s*typedef\b", header):
                            start = i
                            funcs.append([m.group(1), i, None])
                        else:
                            start = 0
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        if start and funcs and funcs[-1][2] is None:
                            funcs[-1][2] = i
                        header = ""
                elif depth == 0:
                    if ch == ";":
                        header = ""
                    else:
                        header += ch
            if depth == 0:
                header += " "
        for f in funcs:
            if f[2] is None:
                f[2] = len(self.code)
        return [tuple(f) for f in funcs]

    def _tags(self):
        """[(start, end, kind, reason)] where kind is pad..asm, ALIAS or PROTO."""
        out = []
        for s, e, body in self.comments:
            m = TAG_RE.match(body)
            if m:
                kind = m.group(1) or m.group(2) or m.group(3)
                lines = [re.sub(r"^\s*\*\s?", "", l) for l in m.group(4).split("\n")]
                out.append((s, e, kind, " ".join(" ".join(lines).split())))
        return out

    def _perframe(self):
        """[(start, end, kind, reason)] of the PERFRAME tags, and [(line,
        kind)] of those whose kind is not one of PERFRAME_KINDS."""
        out, bad = [], []
        for s, e, body in self.comments:
            m = PERFRAME_RE.match(body)
            if not m:
                continue
            if m.group(1) not in PERFRAME_KINDS:
                bad.append((s, m.group(1)))
                continue
            lines = [re.sub(r"^\s*\*\s?", "", l) for l in m.group(2).split("\n")]
            out.append((s, e, m.group(1), " ".join(" ".join(lines).split())))
        return out, bad

    def perframe_scope(self, start, end):
        """(first, last) lines a PERFRAME tag at start..end covers: the rest
        of the block it is written in; at file scope, the function that
        follows it."""
        d = self.depth[end] if end < len(self.depth) else 0
        if d == 0:
            for name, s, e in self.funcs:
                if s > end:
                    return start, e
            return start, end
        for i in range(end + 1, len(self.code) + 1):
            if i < len(self.depth) and self.depth[i] < d:
                return start, i
        return start, len(self.code)

    def func_at(self, line):
        for name, s, e in self.funcs:
            if s <= line <= e:
                return name
        return "-"

    def func_span(self, line):
        for name, s, e in self.funcs:
            if s <= line <= e:
                return s, e
        return None

    def tagged(self, line, goto=False):
        """True when a tag is on the line, ends on the line above, or (goto)
        sits earlier in the same function."""
        for s, e, kind, _ in self.tags:
            if s <= line <= e or e == line - 1:
                return True
        if goto:
            span = self.func_span(line)
            if span:
                return any(kind == "goto" and span[0] <= s <= line
                           for s, e, kind, _ in self.tags)
        return False

    def open_line(self, line):
        """The line of the `{` that the `}` on `line` closes (else `line`)."""
        depth = 0
        for i in range(line, 0, -1):
            for ch in reversed(self.code[i - 1]):
                if ch == "}":
                    depth += 1
                elif ch == "{":
                    depth -= 1
                    if depth == 0:
                        return i
        return line


# ------------------------------------------------------------------ files

def source_files(drafts=False):
    pats = ["src/**/*.c", "include/**/*.h"]
    if drafts:
        pats += ["drafts/*.c", "drafts/loop/*.c"]
    out = []
    for p in pats:
        out += glob.glob(os.path.join(REPO, p), recursive=True)
    return sorted(set(out))


def program_of(rel):
    if rel.split("/")[0] == "drafts":
        m = re.search(r"\.(%s)\.c$" % "|".join(P.programs), rel)
        return m.group(1) if m else "?"
    return P.program_of_path(rel)


def load(path):
    with open(path, errors="replace") as f:
        return Source(f.read())


# ------------------------------------------------------------------ listing

def all_tags(files):
    """[(rel, line, tag, kind, function, reason)]"""
    out = []
    for path in files:
        rel = os.path.relpath(path, REPO)
        src = load(path)
        for s, e, kind, reason in src.tags:
            tag = kind if kind in ("ALIAS", "PROTO") else "FAKE"
            out.append((rel, s, tag, kind if tag == "FAKE" else "", src.func_at(s), reason))
    return out


def tag_text(tag, kind):
    return "FAKE(%s)" % kind if tag == "FAKE" else tag


def kind_matches(want, tag, kind):
    want = want.lower()
    return want in (kind, tag.lower())


def list_tags(args):
    rows = []
    for r in all_tags(source_files(drafts=True)):
        if args.program and program_of(r[0]) != args.program:
            continue
        if args.kind and not kind_matches(args.kind, r[2], r[3]):
            continue
        rows.append(r)
    if args.count:
        counts = {}
        for r in rows:
            counts[(r[2], r[3])] = counts.get((r[2], r[3]), 0) + 1
        for (tag, kind), n in sorted(counts.items(), key=lambda kv: (kv[0][0], KINDS.index(kv[0][1]) if kv[0][1] else 0)):
            print("%5d  %s" % (n, tag_text(tag, kind)))
        print("%5d  total" % len(rows))
        return 0
    for rel, line, tag, kind, func, reason in rows:
        print("%s:%d %s %s %s" % (rel, line, tag_text(tag, kind), func, reason))
    return 0


# ------------------------------------------------------------------ data

DATA_TAG = re.compile(r"\b(HASM|REGION)\(data\):\s*(.*)")


def list_data(args):
    """The two tags on data that is not (or not everywhere) C: HASM(data)
    in a splat config, on a raw split that was never C; REGION(data) in a C
    file, on definitions only some releases build (docs/tags.md)."""
    files = sorted(glob.glob(os.path.join(REPO, "config", P.reference, "*.yaml"))) + source_files()
    n = 0
    for path in files:
        rel = os.path.relpath(path, REPO)
        if args.program and (program_of(rel) if rel.startswith(("src", "include"))
                             else os.path.basename(rel).split(".")[0]) != args.program:
            continue
        with open(path, encoding="latin-1") as f:
            for i, line in enumerate(f, 1):
                m = DATA_TAG.search(line)
                if m:
                    n += 1
                    print("%s:%d %s(data) %s" % (rel, i, m.group(1), m.group(2).rstrip(" */")))
    if args.count:
        print("%5d  total" % n)
    return 0


# ------------------------------------------------------------------ perframe

def all_perframe(files):
    """[(rel, line, kind, function, reason)] of the PERFRAME tags; a tag
    above a function, outside it, is that function's."""
    out = []
    for path in files:
        rel = os.path.relpath(path, REPO)
        src = load(path)
        for s, e, kind, reason in src.perframe:
            func = src.func_at(s)
            if func == "-":
                func = src.func_at(src.perframe_scope(s, e)[1])
            out.append((rel, s, kind, func, reason))
    return out


# What a timer of the game's logic is likely to be: a name with one of
# these words, stepped by one (++, --, += 1, -= 1). Not "count": most counts
# so named are of things (a list's length), not of steps.
COUNTDOWN_NAME = re.compile(r"(?i)(?:timer|time|age|life|tick|delay|wait|hold|frame)")
STEP_BY_ONE = re.compile(r"(?:\+\+|--)\s*([A-Za-z_][\w.>\[\]-]*)|([A-Za-z_][\w.>\[\]-]*?)\s*(?:\+\+|--|[+-]=\s*1\b)")
# x += (target - x) >> n, or / n: a share of what is left, each step.
EASE_RE = re.compile(r"([A-Za-z_][\w.>\[\]-]*)\s*\+=\s*\(\s*[^;]*?-\s*\1\s*\)\s*(?:>>|/)")


def perframe_candidates(src, counts, random):
    """[(line, pattern, text)]: lines of the function bodies that look like
    an amount per step and that no PERFRAME tag's scope covers. The
    patterns: `count` (a read of one of the project's step counts),
    `random` (a call of one of its random number functions), `ease`
    (x += (y - x) >> n), `countdown` (a name like a timer's stepped by one,
    outside a for loop's header)."""
    covered = set()
    for s, e, _, _ in src.perframe:
        a, b = src.perframe_scope(s, e)
        covered.update(range(a, b + 1))
    count_re = re.compile(r"\b(?:%s)\b" % "|".join(map(re.escape, counts))) if counts else None
    random_re = re.compile(r"\b(?:%s)\s*\(" % "|".join(map(re.escape, random))) if random else None
    out = []
    for name, first, last in src.funcs:
        for i in range(first, last + 1):
            l = src.code[i - 1]
            if i in covered or not l.strip():
                continue
            found = []
            if count_re and count_re.search(l):
                found.append("count")
            if random_re and random_re.search(l):
                found.append("random")
            if EASE_RE.search(l):
                found.append("ease")
            if not re.search(r"\bfor\s*\(", l):
                for m in STEP_BY_ONE.finditer(l):
                    target = m.group(1) or m.group(2)
                    field = [f for f in re.split(r"->|\.|\[", target) if re.match(r"[A-Za-z_]", f)]
                    if field and COUNTDOWN_NAME.search(field[-1]):
                        found.append("countdown")
                        break
            for pattern in found:
                out.append((i, pattern, src.raw[i - 1].strip()))
    return out


CANDIDATE_PATTERNS = ("count", "random", "ease", "countdown")


def list_perframe(args):
    files = source_files()
    if args.candidates:
        n = 0
        counts = {}
        for path in files:
            rel = os.path.relpath(path, REPO)
            if args.program and program_of(rel) != args.program:
                continue
            src = load(path)
            for line, pattern, text in perframe_candidates(src, P.step_counts, P.random_functions):
                if args.kind and args.kind != pattern:
                    continue
                n += 1
                counts[pattern] = counts.get(pattern, 0) + 1
                if not args.count:
                    print("%s:%d candidate(%s) %s %s" % (rel, line, pattern, src.func_at(line), text))
        if args.count:
            for pattern in CANDIDATE_PATTERNS:
                if pattern in counts:
                    print("%5d  candidate(%s)" % (counts[pattern], pattern))
            print("%5d  total" % n)
        return 0
    rows = [r for r in all_perframe(files)
            if (not args.program or program_of(r[0]) == args.program)
            and (not args.kind or r[2] == args.kind)]
    if args.count:
        kinds = {}
        by_file = {}
        for rel, _, kind, _, _ in rows:
            kinds[kind] = kinds.get(kind, 0) + 1
            by_file.setdefault(rel, {})
            by_file[rel][kind] = by_file[rel].get(kind, 0) + 1
        for kind in PERFRAME_KINDS:
            if kind in kinds:
                print("%5d  PERFRAME(%s)" % (kinds[kind], kind))
        print("%5d  total, in %d files" % (len(rows), len(by_file)))
        for rel, by in sorted(by_file.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
            print("%5d  %s (%s)" % (sum(by.values()), rel,
                                    ", ".join("%s %d" % (k, by[k]) for k in PERFRAME_KINDS if k in by)))
        return 0
    for rel, line, kind, func, reason in rows:
        print("%s:%d PERFRAME(%s) %s %s" % (rel, line, kind, func, reason))
    return 0


# ------------------------------------------------------------------ parked

def parked_rows(text):
    """[(program, function, [tags], line)] of each row of drafts/parked.txt."""
    out = []
    for l in text.split("\n"):
        row = batch.parked_row(l)
        if row:
            out.append((row[0], row[1], ROWTAG_RE.findall(l), l))
    return out


PARKED = os.path.join("drafts", "parked.txt")


def no_parked_list(what):
    """The message for --parked or --stubs in a checkout without the list."""
    print("%s: no parked list (%s) in this checkout; nothing to %s. `make progress` "
          "counts the functions still in assembly." % (
              "--" + what, PARKED, "list" if what == "parked" else "check"))
    return 0


def list_parked(args):
    path = os.path.join(REPO, PARKED)
    if not os.path.exists(path):
        return no_parked_list("parked")
    with open(path) as f:
        rows = parked_rows(f.read())
    counts = {}
    shown = []
    for prog, func, tags, _ in rows:
        if args.program and prog != args.program:
            continue
        if args.kind and args.kind not in tags:
            continue
        shown.append((prog, func, tags))
        for t in tags:
            counts[t] = counts.get(t, 0) + 1
    if args.count:
        for t, n in sorted(counts.items()):
            print("%5d  [%s]" % (n, t))
        print("%5d  rows" % len(shown))
        return 0
    for prog, func, tags in shown:
        if tags or args.kind:
            print("%s %s %s" % (prog, func, " ".join("[%s]" % t for t in tags)))
    return 0


# ------------------------------------------------------------------ lint

CHAIN = ("volatile", "asm", "alias")   # a run of consecutive lines needs one tag
KEYWORDS = {"return", "goto", "break", "continue", "else", "case", "default", "do",
            "typedef", "sizeof", "extern", "switch", "if", "while", "for"}
DECL_RE = re.compile(r"^\s*((?:\w+\s+)*\w+)\s+([*\s]*\w+(?:\s*\[[^\]]*\])*\s*(?:=[^;]*|,[^;]*)?)\s*;\s*$")
PAD_NAME = re.compile(r"(?:pad|unused|gap|dummy)\w*$")
# An unprototyped declaration (or definition) `T name();`: a type before the name, so a
# call statement `name();` and `else name();` are not one.  Any identifier.
PROTO_RE = re.compile(r"^\s*(?:extern\s+)?(?!(?:return|else|do|goto|case|default|typedef|sizeof)\b)"
                      r"(?:[A-Za-z_]\w*[\s*]+)+([A-Za-z_]\w*)\(\s*\)\s*[;{]?\s*$")
FUNC_NAME = re.compile(r"func_[0-9A-Fa-f]{8}$")
# A statement that changes nothing: `x |= 0;`, `x &= ~0;`, `x *= 1;`.
NOOP_RE = re.compile(r"(?:\|=|\^=|\+=|-=|<<=|>>=)\s*0[uUlL]*\s*;|&=\s*(?:~0[uUlL]*|-1|0xFFFFFFFF[uU]?)\s*;|[*/]=\s*1[uUlL]*\s*;")
SECTION_RE = re.compile(r"__attribute__\s*\(\(\s*section\b")
# A section attribute that names a cleared section: a definition that stands
# in for the linker's allocation of a common (FAKE(link)).
CLEARED_SECTION_RE = re.compile(r'section\s*\(\s*"\.s?bss"')
VOLATILE_RE = re.compile(r"\(\s*(?:\w+\s+)*volatile\b[^()]*\)")
# The same cast on a constant address is a hardware register's type, which is
# what it says: `volatile u32 *gp0 = (volatile u32 *)0x1F801810;`.
REGISTER_CAST = re.compile(VOLATILE_RE.pattern + r"\s*0x[0-9A-Fa-f]+\b")


def local_decls(src, first, last):
    """[(line, name, is_array)] of the local declarations of a function body,
    leaving out the members of a local struct or union and initializer lists."""
    out = []
    stack = []
    for i in range(first, last + 1):
        l = src.code[i - 1]
        inside = any(stack[1:]) if stack else False
        if not inside and stack:
            m = DECL_RE.match(l)
            if m and m.group(1).split()[0] not in KEYWORDS:
                decl = m.group(2)
                parts = [decl] if "=" in decl else decl.split(",")
                for p in parts:
                    nm = re.match(r"[*\s]*(\w+)\s*(\[)?", p)
                    if nm:
                        out.append((i, nm.group(1), bool(nm.group(2))))
        pos = 0
        for ch in l:
            if ch == "{":
                prefix = l[:pos]
                stack.append(bool(re.search(r"\b(?:struct|union|enum)\b[^;{}()]*$|=\s*$", prefix)))
            elif ch == "}" and stack:
                stack.pop()
            pos += 1
    return out


# Accepted in every game: splat writes include_asm.h, whose __asm__ lines
# feed the macro files to the assembler.
DEFAULT_ALLOW = [("*include_asm.h", re.compile(r'^__asm__\(".include'),
                  "splat's INCLUDE_ASM support")]


def load_allow():
    path = os.path.join(REPO, "config", "tags_allow.txt")
    out = list(DEFAULT_ALLOW)
    if os.path.exists(path):
        for l in open(path):
            l = l.rstrip("\n")
            if not l.strip() or l.lstrip().startswith("#"):
                continue
            spec, _, why = l.rpartition(" # ")
            glob_, _, pat = spec.partition(":")
            if not spec or not pat:
                raise SystemExit("config/tags_allow.txt: bad line: " + l)
            out.append((glob_.strip(), re.compile(pat.strip()), why))
    return out


def lint_source(src, rel, allow):
    """[(line, kind, text)] of the steering forms with no tag."""
    hits = []
    covered = set()

    def add(line, kind, goto=False, also=(), text=None):
        raw = src.raw[line - 1].strip()
        if (kind in CHAIN and any((k, line - 1) in covered for k in CHAIN)) or src.tagged(line, goto) \
                or any(src.tagged(a) for a in also) \
                or any(fnmatch.fnmatch(rel, g) and p.search(raw) for g, p, _ in allow):
            covered.add((kind, line))
            return
        hits.append((line, kind, text and "%s: %s" % (text, raw) or raw))

    for i, l in enumerate(src.code, 1):
        if not l.strip():
            continue
        if re.search(r"\bwhile\s*\(\s*0\s*\)", l):
            do = src.open_line(i) if l.lstrip().startswith("}") else i
            add(i, "while0", also=(do,))
        if re.search(r"\bgoto\b", l):
            add(i, "goto", goto=True)
        # HARD_REG and PART_ASM_NAME are __asm__ in the matching build;
        # PART_NAME is a second name for part of an object (docs/tags.md)
        if "__asm__" in l or re.search(r"\b(?:HARD_REG|PART_ASM_NAME(?:_N)?)\s*\(", l):
            add(i, "asm")
        elif re.search(r"\bPART_NAME\s*\(", l):
            add(i, "alias")
        if SECTION_RE.search(l):
            add(i, "link" if CLEARED_SECTION_RE.search(src.raw[i - 1]) else "section")
        if VOLATILE_RE.search(REGISTER_CAST.sub("", l)):
            add(i, "volatile")
        pm = PROTO_RE.match(l)
        if pm:
            add(i, "proto" if FUNC_NAME.match(pm.group(1)) else "proto-named")
        if NOOP_RE.search(l):
            add(i, "noop")
    macros = "\n".join(l for l, m in zip(src.raw, src.macro) if m)
    for name, s, e in src.funcs:
        unused = {}
        for line, var, arr in local_decls(src, s, e):
            if arr and PAD_NAME.match(var):
                add(line, "pad")
                continue
            body = "\n".join(src.code[s - 1:e]) + "\n" + macros
            if len(re.findall(r"\b%s\b" % re.escape(var), body)) < 2:
                unused.setdefault(line, []).append(var)
        for line, names in unused.items():
            add(line, "unused", text="unused: " + ", ".join(names))
    return sorted(hits)


WARN_KINDS = ("proto-named",)   # reported under WARN, never fail the lint (see docs/tags.md)


def lint(args):
    allow = load_allow()
    bad, warn = 0, []
    for path in source_files(drafts=args.drafts):
        rel = os.path.relpath(path, REPO)
        if args.program and program_of(rel) != args.program:
            continue
        src = load(path)
        for line, kind in src.perframe_bad:
            print("%s:%d: perframe-kind: PERFRAME(%s) is not one of %s  [%s]"
                  % (rel, line, kind, " ".join(PERFRAME_KINDS), src.func_at(line)))
            bad += 1
        for line, kind, text in lint_source(src, rel, allow):
            row = "%s:%d: %s: %s  [%s]" % (rel, line, kind, text, src.func_at(line))
            if kind in WARN_KINDS:
                warn.append(row)
                continue
            print(row)
            bad += 1
    if not args.program:
        import structs
        _, names, differ = structs.find_dups(REPO)
        for name in sorted(differ):
            where = ", ".join("%s:%d" % (f, line) for f, line, _ in names[name])
            print("%s: struct-redefined: %s is defined with different bodies (%s); "
                  "see tools/structs.py dups" % (names[name][0][0], name, where))
            bad += 1
    if warn:
        print("WARN: %d unprototyped declaration(s) of named (non func_*) functions without a "
              "PROTO tag or allowlist entry (not a failure; see docs/tags.md):" % len(warn))
        for row in warn:
            print("  " + row)
    if bad:
        print("%d steering form(s) without a tag; see docs/tags.md" % bad, file=sys.stderr)
        return 1
    return 0


def main():
    import _venv
    _venv.reexec()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", help="one kind: pad dead block goto expr var asm section link alias proto "
                    "(with --parked: a row tag such as asm:handwritten)")
    ap.add_argument("--program", help=", ".join(P.programs))
    ap.add_argument("--count", action="store_true", help="totals per tag and kind")
    ap.add_argument("--lint", action="store_true", help="steering forms without a tag; exit 1 if any")
    ap.add_argument("--drafts", action="store_true",
                    help="alone: list the untagged steering forms in drafts/ (exit 0); with --lint: include drafts/")
    ap.add_argument("--parked", action="store_true", help="list drafts/parked.txt rows by tag")
    ap.add_argument("--stubs", action="store_true",
                    help="every INCLUDE_ASM stub has one parked row, no stale rows; "
                    "with --list the names, with --program one program")
    ap.add_argument("--list", action="store_true", help="--stubs: the names in each class")
    ap.add_argument("--data", action="store_true",
                    help="list HASM(data) (splat configs) and REGION(data) (C) tags")
    ap.add_argument("--perframe", action="store_true",
                    help="list the PERFRAME tags (--kind step, timer, ...; --count: per kind and file)")
    ap.add_argument("--candidates", action="store_true",
                    help="with --perframe: lines that look like an amount per step with no tag over "
                    "them (--kind count, random, ease, countdown); never fails")
    args = ap.parse_args()
    if args.candidates and not args.perframe:
        ap.error("--candidates goes with --perframe")
    if args.perframe:
        return list_perframe(args)
    if args.lint:
        return lint(args)
    if args.drafts:
        lint(args)
        return 0
    if args.stubs:
        try:
            import stubs
        except ImportError:
            stubs = None
        if stubs is None or not os.path.exists(os.path.join(REPO, PARKED)):
            return no_parked_list("stubs")
        return stubs.run(args.program, args.list)
    if args.parked:
        return list_parked(args)
    if args.data:
        return list_data(args)
    return list_tags(args)


if __name__ == "__main__":
    sys.exit(main())
