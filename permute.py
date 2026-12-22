#!/usr/bin/env python3
"""Run decomp-permuter on a draft that is close to matching.

The permuter makes thousands of small rewrites of a C function (declaration
order, temporaries, operand order, loop forms), compiles each one and keeps
those whose assembly is closer to the target. It fits the drafts in
drafts/parked.txt whose note says the registers or the order of a few
instructions differ; it does not fix a wrong type or a wrong structure.

Examples from Bellissima (programs main, dat00, dat01):

    tools/permute.py dat00 func_80052498                 # drafts/func_80052498.c
    tools/permute.py dat00 func_80052498 -j 8 --time 1800
    tools/permute.py dat00 hud_draw_main --draft aimed.c --time 46800 --best-only   # a long run
    tools/permute.py dat00 func_80052498 --draft my.c --prepare   # only build the directory
    tools/permute.py dat00 sup_order_layout --region fra   # drafts/fra/sup_order_layout.dat00.c
    tools/permute.py dat00 func_80052498 --reorder 57         # every order of the statements round line 57
    tools/permute.py dat00 func_80052498 --reorder all --reorder-max 5 --draft cand.c
    tools/permute.py --cc in.c out.o -G 8 [--expand-div]          # what compile.sh runs

It builds build/permute/<program>/<func>/ with what the permuter reads:
base.c (the draft after the preprocessor), target.o (the function's split
assembly, assembled), compile.sh (cpp, cc1, the assembler and its flags as the Makefile
builds the unit: its `COMPILER :=` (else the project file's `[build]
compiler`), the cpp defines that compiler implies, its `CC1FLAGS +=`, and
maspsx and gas -O0 or, for `ASSEMBLER := gas`, gas itself at -O2)
and settings.toml, then runs tools/decomp-permuter/permuter.py on it for
--time seconds. Each improvement lands in an output-<score>-<n>/ directory
there, with the changed source and a diff.txt; score 0 is a match. The best
one's diff is printed. It is against preprocessed source, so carry the change
to the draft by hand and confirm it with tools/trycc.py. A lower score that is
not 0 is a lead, not a result: the permuter's rewrites are often artificial
(a `new_var` pointer), and what they show is which value's lifetime or order
the compiler is sensitive to.

--time (default 900 seconds) is a hard limit: the permuter and every worker
it started are killed when it runs out, on Ctrl-C, or when this script is
stopped by SIGTERM or SIGALRM, so nothing is left searching. No outer
`timeout` is needed (macOS has none); where a caller wants one anyway,
`perl -e 'alarm N; exec @ARGV' tools/permute.py ...` stands in for it.

For a long run, --best-only keeps only new best scores (and ties with them);
otherwise every improvement on the base is saved, each a copy of the whole
preprocessed source. To aim the search at one part of a large function, wrap
that part of a copy of the draft in PERM_RANDOMIZE( ... ) and pass it with
--draft: the permuter then rewrites only there.

With --region the target is that release's split (asm/<region>), the draft
defaults to drafts/<region>/<func>.<program>.c, the release's REGION_ macro is
defined as the Makefile does, and the directory is
build/permute/<region>/<program>/<func>/. A draft without #include lines (the
release drafts hold the function alone) is compiled inside its unit's C:
base.c is the unit after the preprocessor with every other function's body
taken out, then the draft.

--reorder LINE searches the order of independent statements instead of using
the permuter (two lanes matched functions by trying orders by hand). It takes
the innermost block of the draft's function that holds line LINE of the draft,
and the run of statements there (the block's leading declarations stay, and
so does every statement that jumps or is jumped to: `return`, `goto`,
`break`, `continue`, `case`, a label, a preprocessor line; each splits the
block into runs). It compiles every order of that run as `make` builds the
unit (the permuter's compile step), scores each by the words of the function
against the target's (a word no run of equal words pairs up counts one; 0 is
a match), nearest the written order first, and prints the best with a diff of
the draft; the whole reordered draft is build/permute/.../reorder-best.c.
`--reorder all` does so for every run of every block of the function, last
block first, keeping each best order before the next; a run of more than
--reorder-max statements (default 6, which is 720 compiles) is skipped, or
with LINE cut to that many statements round the marked one. -j compiles in
parallel and --time stops the search. It works on a full candidate (--draft
with #include lines) as on the function alone. A score 0 is the code of the
target for these words only: carry the order to the draft and confirm it with
tools/trycc.py, which also checks the relocations.

A draft with GTE code assembles: the compile step puts include/gte_macros.inc
in front of cc1's output, because a game's include_asm.h leaves out under
PERMUTER the `.include` that brings the macros (`dpcs`, `rtps`, ...).

tools/decomp-permuter is cloned by tools/get_toolchain.sh.
"""
import argparse
import glob
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import project  # noqa: E402

P = project.load()
REF = P.reference
TOOLCHAIN = P.toolchain()     # the project file's [build] compiler
PERMUTER = os.path.join(REPO, "tools", "decomp-permuter")
CROSS = "mipsel-linux-gnu-"


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **kw)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        import trycc
        sys.exit(trycc.failure_message(cmd, r))
    return r


def with_gte_macros(asm):
    """cc1's output with the GTE instruction macros (include/gte_macros.inc)
    in front, if the game has them. A game's include_asm.h leaves its
    `.include "macro.inc"` out under PERMUTER (the permuter compiles no
    assembly stubs), and that line is where a unit gets the macros that
    stand for `dpcs`, `rtps` and the other cop2 opcodes; without them gas
    answers `unrecognized opcode`."""
    if os.path.exists(os.path.join(REPO, "include", "gte_macros.inc")):
        return '.include "include/gte_macros.inc"\n' + asm
    return asm


def compile_c(src, obj, g, expand_div, compiler=None, assembler="maspsx", cc1_extra=(),
              quiet=False, gas_settings=None):
    """Preprocessed C -> object, the way the Makefile builds the unit:
    its compiler (default the project's), cc1 options and assembler. The
    return value is the status; quiet leaves the tools' messages out."""
    import trycc
    err = (lambda _: None) if quiet else sys.stderr.write
    toolchain = P.toolchain(compiler) if compiler else TOOLCHAIN
    s = obj + ".s"
    r = subprocess.run(trycc.cc1_cmd(os.path.join(toolchain, "cc1"), g, extra=cc1_extra)
                       + [src, "-o", s], capture_output=True, text=True)
    if r.returncode != 0:
        err(r.stderr)
        return 1
    try:
        with open(s) as f:
            asm = f.read()
        with open(s, "w") as f:
            f.write(with_gte_macros(asm))
        try:
            trycc.assemble(s, obj, g, assembler, expand_div, gas_settings=gas_settings)
        except SystemExit as e:      # trycc's tools exit with the failing tool's message
            err(f"{e.code}\n" if isinstance(e.code, str) else "")
            return 1
    finally:
        for f in (s, obj + ".masm", obj + ".gas.s"):
            if os.path.exists(f):
                os.remove(f)
    return 0


def unit_flags(program, unit):
    """(-G, whether EXPAND_DIV lists the unit) as the Makefile builds it."""
    from batch import gp_units
    g = str(gp_units().get(f"{program}/{unit}", 0))
    mk = open(os.path.join(REPO, "Makefile")).read()
    m = re.search(r"^EXPAND_DIV\s*:=\s*(.*)$", mk, re.M)
    rel = os.path.join(P.program(program).sources, unit + ".c")
    return g, bool(m and rel in m.group(1).split())


def unit_build(program, unit):
    """(compiler, assembler, extra cc1 options) the Makefile gives a unit:
    its `COMPILER :=`, `ASSEMBLER :=` and `CC1FLAGS +=` lines, else the
    project's compiler, maspsx and none."""
    import batch
    return (batch.unit_compiler(program, unit), batch.unit_assembler(program, unit),
            batch.unit_cc1_flags(program, unit))


def unit_source(program, unit):
    return os.path.join(REPO, P.program(program).sources, unit + ".c")


def strip_bodies(text, keep):
    """Preprocessed C with every function body but keep's replaced by ';'.
    A body is a top-level '{' after ')'; an initialiser's '{' follows '='.
    Braces inside string and character literals are skipped."""
    out, last, depth, start, i, n = [], 0, 0, 0, 0, len(text)
    decl = 0          # where the current top-level declaration began
    while i < n:
        c = text[i]
        if c in "\"'":
            i += 1
            while i < n and text[i] != c:
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            if depth == 0:
                start = i
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                head = text[decl:start]
                m = re.search(r"(\w+)\s*\((?:[^()]|\([^()]*\))*\)\s*$", head)
                if m and m.group(1) != keep:
                    out.append(text[last:start].rstrip() + ";")
                    last = i + 1
                decl = i + 1
        elif c == ";" and depth == 0:
            decl = i + 1
        i += 1
    out.append(text[last:])
    return "".join(out)


def preprocess(draft, d, program, unit, func, region, compiler, name="base.c", quiet=False):
    """The draft as the compiler sees it, without line markers, written to
    d/<name> (its path is returned; None if cpp fails and quiet is set). A draft of the function alone is
    compiled inside its unit: the unit's source after the preprocessor with
    every other function's body taken out, then the draft."""
    import trycc
    toolchain = P.toolchain(compiler)
    src = draft
    with open(draft) as f:
        text = f.read()
    whole = re.search(r"^\s*#\s*include\b", text, re.M)
    if not whole:
        src = os.path.join(d, "draft_in_unit.c" if name == "base.c" else name + ".in.c")
        with open(unit_source(program, unit)) as f:
            unit_text = f.read()
        with open(src, "w") as f:
            f.write(unit_text + "\n" + text)
    cpp = [os.path.join(toolchain, "cpp"), *project.cpp_flags(compiler), "-P"] + list(
           project.implied_defines(compiler)) + [
           "-DPERMUTER", trycc.region_def(region), "-I" + os.path.join(REPO, P.include_root),
           "-I" + os.path.dirname(os.path.abspath(draft))]
    base = os.path.join(d, name)
    if quiet:
        if subprocess.run(cpp + [src, base], capture_output=True).returncode != 0:
            return None
    else:
        run(cpp + [src, base])
    if not whole:
        with open(base) as f:
            text = strip_bodies(f.read(), func)
        with open(base, "w") as f:
            f.write(text)
        if name != "base.c":
            os.remove(src)
    return base


def prepare(program, func, draft, region=REF):
    import trycc
    hits = glob.glob(os.path.join(REPO, "asm", region, program, "nonmatchings", "*", func + ".s"))
    if len(hits) != 1:
        sys.exit(f"{func}: no split assembly in {program} for {region} "
                 "(already in C, or run make split)")
    unit = os.path.basename(os.path.dirname(hits[0]))
    g, expand_div = unit_flags(program, unit)
    compiler, assembler, cc1_extra = unit_build(program, unit)
    parts = ["build", "permute"] + ([] if region == REF else [region]) + [program, func]
    d = os.path.join(REPO, *parts)
    for old in glob.glob(os.path.join(d, "output-*")):
        shutil.rmtree(old)
    os.makedirs(d, exist_ok=True)

    base = preprocess(draft, d, program, unit, func, region, compiler)

    # target.o: the function's own assembly.
    tgt = os.path.join(d, "target.s")
    with open(tgt, "w") as f:
        f.write('.include "include/macro.inc"\n.set noat\n.set noreorder\n'
                '.section .text\n' + open(hits[0]).read())
    import trycc
    run(trycc.AS_CMD + ["-o", os.path.join(d, "target.o"), tgt], cwd=REPO)

    settings = trycc.gas_settings(program, unit, region) if assembler == "gas" else None
    sh = os.path.join(d, "compile.sh")
    with open(sh, "w") as f:
        f.write("#!/bin/sh\n"
                f'exec "{sys.executable}" "{os.path.abspath(__file__)}" --cc "$1" "$3" '
                f'-G {g}{" --expand-div" if expand_div else ""} --gcc {compiler} '
                f'--as {assembler}'
                + (" --gas-settings " + shlex.quote(json.dumps(settings)) if settings else "")
                + "".join(f" --cc1-flag={shlex.quote(f)}" for f in cc1_extra) + "\n")
    os.chmod(sh, 0o755)
    with open(os.path.join(d, "settings.toml"), "w") as f:
        f.write(f'func_name = "{func}"\ncompiler_type = "gcc"\n'
                f'objdump_command = "{CROSS}objdump -drz"\n')
    return d, unit, g, expand_div, compiler, assembler


# ---------------------------------------------------------------------------
# --reorder: the order of the statements of a block, by brute force.
#
# C source is parsed only as far as statements go: a statement ends at the
# `;` outside brackets, a compound one at its `}`, `if`/`for`/`while`/`switch`
# take the statement that follows their parentheses (and `else`'s), `do` its
# `while (...);`. A block's leading declarations stay where they are, and so
# does every statement that jumps or is jumped to (`return`, `goto`, `break`,
# `continue`, `case`, `default`, a label) or is a preprocessor line: such a
# statement ends the run of statements that are permuted together.

_WORD = re.compile(r"[A-Za-z_]\w*")
_DECL = re.compile(r"(?:(?:static|register|volatile|const|extern|auto|unsigned|signed|struct|"
                   r"union|enum|typedef)\b|[A-Za-z_]\w*(?:\s+|\s*\*+\s*)\**[A-Za-z_]\w*"
                   r"\s*[=;,\[])")


class Stmt:
    def __init__(self, kind, start, end, blocks=()):
        self.kind, self.start, self.end, self.blocks = kind, start, end, list(blocks)


class Blk:
    def __init__(self, open_, close, stmts):
        self.open, self.close, self.stmts = open_, close, stmts

    def runs(self, text):
        """The runs of statements that are permuted together: what follows
        the leading declarations, cut at every barrier; a run of one is left
        out."""
        out, cur, decls = [], [], True
        for st in self.stmts:
            if decls and st.kind == "simple" and _DECL.match(text, st.start):
                continue
            decls = False
            if st.kind == "barrier":
                out.append(cur)
                cur = []
            else:
                cur.append(st)
        out.append(cur)
        return [r for r in out if len(r) > 1]


def skip_blank(t, i):
    """The index of the first character at or after i that is neither
    whitespace nor in a comment."""
    n = len(t)
    while i < n:
        if t[i].isspace():
            i += 1
        elif t.startswith("/*", i):
            j = t.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif t.startswith("//", i):
            j = t.find("\n", i)
            i = n if j < 0 else j + 1
        else:
            break
    return i


def _skip_literal(t, i):
    c = t[i]
    i += 1
    while i < len(t) and t[i] != c:
        i += 2 if t[i] == "\\" else 1
    return i + 1


def match_close(t, i):
    """The index after the bracket that closes the one at i."""
    depth, n = 0, len(t)
    while i < n:
        c = t[i]
        if c in "\"'":
            i = _skip_literal(t, i)
            continue
        if t.startswith("/*", i) or t.startswith("//", i):
            i = skip_blank(t, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced brackets")


def _scan_to(t, i, stop):
    """The index after the first `stop` character outside brackets, literals
    and comments (a `:` after a `?` does not count)."""
    n, q = len(t), 0
    while i < n:
        c = t[i]
        if c in "\"'":
            i = _skip_literal(t, i)
            continue
        if t.startswith("/*", i) or t.startswith("//", i):
            i = skip_blank(t, i)
            continue
        if c in "([{":
            i = match_close(t, i)
            continue
        if c == "?":
            q += 1
        elif c == stop and q == 0:
            return i + 1
        elif c == ":" and q:
            q -= 1
        i += 1
    raise ValueError(f"no {stop!r}")


def parse_stmt(t, i):
    i = skip_blank(t, i)
    if i >= len(t):
        raise ValueError("a statement was expected")
    s, c = i, t[i]
    if c == "#":
        e = t.find("\n", i)
        while e > 0 and t[e - 1] == "\\":
            e = t.find("\n", e + 1)
        return Stmt("barrier", s, len(t) if e < 0 else e)
    if c == "{":
        b = parse_block(t, i)
        return Stmt("compound", s, b.close + 1, [b])
    if c == ";":
        return Stmt("simple", s, i + 1)
    m = _WORD.match(t, i)
    if m:
        w, j = m.group(), m.end()
        k = skip_blank(t, j)
        if w in ("if", "while", "for", "switch") and t[k:k + 1] == "(":
            body = parse_stmt(t, match_close(t, k))
            blocks, end = list(body.blocks), body.end
            if w == "if":
                m2 = re.compile(r"else\b").match(t, skip_blank(t, end))
                if m2:
                    alt = parse_stmt(t, m2.end())
                    blocks, end = blocks + alt.blocks, alt.end
            return Stmt(w, s, end, blocks)
        if w == "do":
            body = parse_stmt(t, j)
            k = skip_blank(t, body.end)
            if not t.startswith("while", k):
                raise ValueError("`do` without its `while`")
            e = _scan_to(t, match_close(t, skip_blank(t, k + 5)), ";")
            return Stmt("do", s, e, body.blocks)
        if w in ("return", "goto", "break", "continue"):
            return Stmt("barrier", s, _scan_to(t, j, ";"))
        if w in ("case", "default"):
            return Stmt("barrier", s, _scan_to(t, j, ":"))
        if t[k:k + 1] == ":" and t[k + 1:k + 2] != ":":
            return Stmt("barrier", s, k + 1)       # a label
    return Stmt("simple", s, _scan_to(t, i, ";"))


def parse_block(t, open_):
    """The block whose `{` is at open_."""
    i, stmts = open_ + 1, []
    while True:
        i = skip_blank(t, i)
        if i >= len(t):
            raise ValueError("unbalanced braces")
        if t[i] == "}":
            return Blk(open_, i, stmts)
        st = parse_stmt(t, i)
        stmts.append(st)
        i = st.end


def all_blocks(blk):
    """blk and every block inside it, outermost first."""
    yield blk
    for st in blk.stmts:
        for b in st.blocks:
            yield from all_blocks(b)


def function_body(text, func):
    """The block of function `func`'s definition in text."""
    for m in re.finditer(r"\b%s\s*\(" % re.escape(func), text):
        try:
            k = skip_blank(text, match_close(text, m.end() - 1))
        except ValueError:
            continue
        if text[k:k + 1] == "{":
            return parse_block(text, k)
    raise ValueError(f"no definition of {func} in the draft")


def line_offset(text, line):
    """The offset of the first character on 1-based `line` that is not blank."""
    off = 0
    for _ in range(line - 1):
        off = text.find("\n", off) + 1
        if off == 0:
            raise ValueError(f"the draft has no line {line}")
    while off < len(text) and text[off] in " \t":
        off += 1
    return off


def run_at(text, body, offset):
    """(block, run) of the innermost block holding offset: the run of
    statements that holds the statement at offset. ValueError says why none."""
    inside = [b for b in all_blocks(body) if b.open < offset < b.close]
    if not inside:
        raise ValueError("that line is outside the function's body")
    blk = max(inside, key=lambda b: b.open)
    for run in blk.runs(text):
        if run[0].start <= offset < run[-1].end:
            return blk, run
    raise ValueError("that line is in the block's declarations, in a statement that jumps "
                     "or is jumped to, or in a block of one statement: nothing to reorder")


def inversions(perm):
    return sum(1 for i in range(len(perm)) for j in range(i + 1, len(perm)) if perm[i] > perm[j])


def orders(n):
    """Every order of n statements, the ones nearest the written order
    (fewest pairs swapped) first."""
    import itertools
    return sorted(itertools.permutations(range(n)), key=inversions)


def reordered(text, run, perm):
    """text with the statements of `run` written in the order perm (indexes
    into run); what lies between them (blanks, comments) stays in place."""
    parts, last = [], run[0].start
    parts.append(text[:last])
    for k, idx in enumerate(perm):
        parts.append(text[run[idx].start:run[idx].end])
        if k + 1 < len(run):
            parts.append(text[run[k].end:run[k + 1].start])
    parts.append(text[run[-1].end:])
    return "".join(parts)


def function_words(obj, func=None):
    """The words of the object's code: of function `func` (the code under
    its label) if given, else all of .text."""
    r = subprocess.run([CROSS + "objdump", "-d", obj], capture_output=True, text=True,
                       errors="replace")
    if r.returncode != 0:
        return None
    words, inside = [], func is None
    for line in r.stdout.splitlines():
        m = re.match(r"[0-9a-f]+ <([^>]+)>:", line)
        if m:
            inside = func is None or m.group(1) == func
        elif inside:
            m = re.match(r"\s*[0-9a-f]+:\s+([0-9a-f]{8})\s", line)
            if m:
                words.append(m.group(1))
    return words or None


def score_words(want, got):
    """How far got is from want: the words that no run of equal words pairs
    up (a missing, extra or changed instruction counts one each, a shifted
    run none). 0 is a match."""
    import difflib
    sm = difflib.SequenceMatcher(None, want, got, autojunk=False)
    return max(len(want), len(got)) - sum(b.size for b in sm.get_matching_blocks())


class Reorder:
    """Scores drafts by compiling them as `make` builds the unit and
    comparing the function with the target's words."""

    def __init__(self, program, func, draft, region, d, jobs):
        self.program, self.func, self.draft, self.region, self.d = program, func, draft, region, d
        self.jobs = jobs
        hits = glob.glob(os.path.join(REPO, "asm", region, program, "nonmatchings", "*",
                                      func + ".s"))
        self.unit = os.path.basename(os.path.dirname(hits[0]))
        self.g, self.expand_div = unit_flags(program, self.unit)
        self.compiler, self.assembler, self.cc1_extra = unit_build(program, self.unit)
        import trycc
        self.gas_settings = (trycc.gas_settings(program, self.unit, region)
                             if self.assembler == "gas" else None)
        self.want = function_words(os.path.join(d, "target.o"))
        self.work = os.path.join(d, "reorder")
        shutil.rmtree(self.work, ignore_errors=True)
        os.makedirs(self.work)
        self.compiles = 0

    def score(self, text):
        """The score of a draft's text, or None if it does not build."""
        import tempfile
        tmp = tempfile.mkdtemp(dir=self.work)
        try:
            cand = os.path.join(tmp, "cand.c")
            with open(cand, "w") as f:
                f.write(text)
            base = preprocess(cand, tmp, self.program, self.unit, self.func, self.region,
                              self.compiler, quiet=True)
            obj = os.path.join(tmp, "cand.o")
            if base is None or compile_c(base, obj, self.g, self.expand_div, self.compiler,
                                         self.assembler, self.cc1_extra, quiet=True,
                                         gas_settings=self.gas_settings):
                return None
            got = function_words(obj, self.func)
            return None if got is None else score_words(self.want, got)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def scan(self, text, run, deadline, report):
        """Try the orders of one run; (best order, best score, orders tried)."""
        from concurrent.futures import ThreadPoolExecutor
        seen, jobs, best, tried = set(), [], None, 0
        for perm in orders(len(run)):
            cand = reordered(text, run, perm)
            if cand not in seen:
                seen.add(cand)
                jobs.append((perm, cand))
        with ThreadPoolExecutor(max_workers=self.jobs) as pool:
            for i in range(0, len(jobs), self.jobs * 2):
                if time.time() > deadline:
                    break
                chunk = jobs[i:i + self.jobs * 2]
                for (perm, _), sc in zip(chunk, pool.map(lambda j: self.score(j[1]), chunk)):
                    tried += 1
                    if sc is not None and (best is None or sc < best[1]):
                        best = (perm, sc)
                        report(perm, sc)
                if best and best[1] == 0:
                    break
        return (best[0], best[1], tried) if best else (None, None, tried)


def line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def reorder(program, func, draft, region, where, max_stmts, jobs, limit):
    """The --reorder mode: see the module docstring. `where` is a line
    number of the draft or "all"; returns the exit status."""
    d, unit, g, expand_div, compiler, assembler = prepare(program, func, draft, region)
    print(f"{func}: unit {unit}, -G{g}{', --expand-div' if expand_div else ''}, "
          f"{compiler}, {assembler}; {os.path.relpath(d, REPO)}")
    with open(draft) as f:
        text = f.read()
    original = text
    try:
        body = function_body(text, func)
        if where == "all":
            # Last block first: permuting a block moves only what is inside
            # it, so the blocks still to do keep their places.
            todo = sorted((b.open for b in all_blocks(body)), reverse=True)
        else:
            blk, _ = run_at(text, body, line_offset(text, int(where)))
            todo = [blk.open]
    except ValueError as e:
        sys.exit(f"--reorder: {e}")
    rs = Reorder(program, func, draft, region, d, jobs)
    if rs.want is None:
        sys.exit("the target object has no code")
    base = rs.score(text)
    if base is None:
        sys.exit("the draft does not compile as it is; see tools/trycc.py")
    print(f"as written: score {base} ({len(rs.want)} words in the target)")
    deadline = time.time() + limit
    best_score = base
    for open_ in todo:
        blk = next(b for b in all_blocks(function_body(text, func)) if b.open == open_)
        runs = blk.runs(text)
        if where != "all":
            off = line_offset(text, int(where))
            _, one = run_at(text, function_body(text, func), off)
            if len(one) > max_stmts:
                # Too many for every order: the statements round the marked one.
                at = next(k for k, st in enumerate(one) if st.start <= off < st.end)
                lo = min(max(at - max_stmts // 2, 0), len(one) - max_stmts)
                print(f"the run has {len(one)} statements: trying the {max_stmts} from line "
                      f"{line_of(text, one[lo].start)} (--reorder-max)")
                one = one[lo:lo + max_stmts]
            runs = [one]
        for run in sorted(runs, key=lambda r: -r[0].start):
            first, last = line_of(text, run[0].start), line_of(text, run[-1].end)
            if len(run) > max_stmts:
                print(f"lines {first}-{last}: {len(run)} statements, over --reorder-max "
                      f"{max_stmts}; skipped")
                continue
            if time.time() > deadline:
                print(f"lines {first}-{last}: not tried, --time is up")
                continue
            perm, sc, tried = rs.scan(text, run, deadline, lambda p, s, a=first, b=last: p == tuple(sorted(p)) or print(
                f"  lines {a}-{b}: order {list(p)} scores {s}", flush=True))
            if perm is not None and sc < best_score:
                text, best_score = reordered(text, run, perm), sc
                print(f"lines {first}-{last}: {len(run)} statements, {tried} orders tried: "
                      f"order {list(perm)} scores {sc}")
            else:
                print(f"lines {first}-{last}: {len(run)} statements, {tried} orders tried: "
                      f"none beats the written order")
            if best_score == 0:
                break
        if best_score == 0:
            break
    shutil.rmtree(rs.work, ignore_errors=True)
    out = os.path.join(d, "reorder-best.c")
    with open(out, "w") as f:
        f.write(text)
    print(f"best score: {best_score} (written: {base})")
    if text != original:
        import difflib
        print("".join(difflib.unified_diff(original.splitlines(True), text.splitlines(True),
                                           "draft", "reordered")))
        print(f"the whole draft: {os.path.relpath(out, REPO)}; "
              + ("it matched the target here: confirm it with tools/trycc.py"
                 if best_score == 0 else "carry the order to the draft and confirm with trycc"))
    else:
        print("no order beats the written one")
    return 0


def best(d):
    outs = []
    for p in glob.glob(os.path.join(d, "output-*")):
        m = re.match(r"output-(\d+)-(\d+)$", os.path.basename(p))
        if m:
            outs.append((int(m.group(1)), int(m.group(2)), p))
    return min(outs) if outs else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("program", nargs="?")
    ap.add_argument("func", nargs="?")
    ap.add_argument("--draft", help="C file holding the function (default drafts/<func>.c, "
                    "or drafts/<region>/<func>.<program>.c with --region)")
    ap.add_argument("--region", default=REF,
                    help=f"release whose assembly is the target (default {REF})")
    ap.add_argument("-j", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--time", type=int, default=900, help="seconds to search (default 900)")
    ap.add_argument("--prepare", action="store_true", help="build the directory, do not search")
    ap.add_argument("--best-only", action="store_true",
                    help="save only new best scores (for long runs)")
    ap.add_argument("--reorder", metavar="LINE|all",
                    help="instead of the permuter, try every order of the statements of the "
                         "innermost block that holds line LINE of the draft, or of every "
                         "block of the function ('all'); compile each, report the best")
    ap.add_argument("--reorder-max", type=int, default=6, metavar="N",
                    help="the most statements in a run to try every order of (default 6: "
                         "720 compiles; N statements make N! orders)")
    ap.add_argument("--cc", nargs=2, metavar=("IN", "OUT"), help=argparse.SUPPRESS)
    ap.add_argument("-G", default="0", help=argparse.SUPPRESS)
    ap.add_argument("--expand-div", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--gcc", help=argparse.SUPPRESS)
    ap.add_argument("--as", dest="assembler", default="maspsx", help=argparse.SUPPRESS)
    ap.add_argument("--gas-settings", type=json.loads, help=argparse.SUPPRESS)
    ap.add_argument("--cc1-flag", action="append", default=[], help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.cc:
        sys.exit(compile_c(args.cc[0], args.cc[1], args.G, args.expand_div, args.gcc,
                           args.assembler, args.cc1_flag, gas_settings=args.gas_settings))
    if not (args.program and args.func):
        ap.error("program and function are required")
    if not os.path.isdir(PERMUTER):
        sys.exit("tools/decomp-permuter is missing; run tools/get_toolchain.sh")
    if args.region != REF and not args.draft:
        args.draft = os.path.join(REPO, "drafts", args.region, f"{args.func}.{args.program}.c")
    draft = args.draft or os.path.join(REPO, "drafts", args.func + ".c")
    if not os.path.exists(draft):
        alt = os.path.join(REPO, "drafts", f"{args.func}.{args.program}.c")
        draft = alt if os.path.exists(alt) else sys.exit(f"no draft at {draft}")
    if args.reorder:
        if args.reorder != "all" and not args.reorder.isdigit():
            ap.error("--reorder wants a line number or 'all'")
        return reorder(args.program, args.func, draft, args.region, args.reorder,
                       args.reorder_max, args.j, args.time)
    d, unit, g, expand_div, compiler, assembler = prepare(args.program, args.func, draft,
                                                          args.region)
    print(f"{args.func}: unit {unit}, -G{g}{', --expand-div' if expand_div else ''}, "
          f"{compiler}, {assembler}; {os.path.relpath(d, REPO)}")
    if args.prepare:
        return
    cmd = [sys.executable, os.path.join(PERMUTER, "permuter.py"), d,
           "-j", str(args.j), "--stop-on-zero"] + (["--best-only"] if args.best_only else [])
    log = open(os.path.join(d, "permuter.log"), "w")
    # The permuter runs until stopped: --time is the hard limit, so no
    # `timeout` around this is needed (macOS has none). It and its workers
    # run in a process group of their own, and the whole group is killed at
    # the limit, on Ctrl-C, or when this script is itself stopped (SIGTERM,
    # or SIGALRM from `perl -e 'alarm N; exec @ARGV'`, a caller's own limit),
    # rather than left searching with no parent.
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    stopped = []

    def stop():
        if stopped:
            return
        stopped.append(1)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass            # the group is gone already
        proc.wait()

    for sig in (signal.SIGTERM, signal.SIGALRM, signal.SIGHUP):
        signal.signal(sig, lambda n, _: (stop(), sys.exit(128 + n)))
    try:
        proc.wait(timeout=args.time)
    except subprocess.TimeoutExpired:
        pass
    finally:
        stop()
    log.close()
    text = open(os.path.join(d, "permuter.log")).read()
    m = re.search(r"base score = (\d+)", text)
    if m:
        print("base score:", m.group(1))
    else:
        # The draft did not compile: say why (usually a declaration of its own
        # that a later header change conflicts with).
        err = [l.split(": ", 1)[-1] for l in text.splitlines()
               if re.match(r".*\.c:\d+: ", l) and "warning" not in l
               and "previous declaration" not in l]
        print("base score: ? the draft does not compile:", "; ".join(err[:3]) or "see permuter.log")
    b = best(d)
    if not b:
        print("no improvement found")
        return
    print(f"best score: {b[0]}  ({os.path.relpath(b[2], REPO)})")
    diff = os.path.join(b[2], "diff.txt")
    if os.path.exists(diff):
        print(open(diff).read()[:6000])

if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
