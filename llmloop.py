#!/usr/bin/env python3
"""Convert functions with a cheap model on OpenRouter, one small prompt per try.

    tools/batch.py <program> -n 25 | tools/llmloop.py -m z-ai/glm-5.3 -o out/glm
    tools/llmloop.py -m qwen/qwen3-coder-next -o out/q funcs.txt --rounds 6
    tools/llmloop.py -m claude-opus-5-5 --region fra --region-stubs -o out/fra

Each input line names a function as tools/batch.py prints it,

    <program>/<unit> <func> [<addr> <size> -G<n>]

(address, size and -G are read from the assembly and the Makefile when left
out), or as a line of drafts/parked.txt (`<program> <unit> <func> note`).

For each function every round is a fresh request, not a growing chat: the
compiler digest (tools/llmloop_prompt.md) as the system prompt, then the
assembly, the declarations in scope trimmed to the symbols the assembly uses,
and from the second round the previous candidate and how its compiled code
differs from the target. The model returns one C function; it is compiled and
compared with tools/trycc.py, whose exit status decides a match.

A match must also pass the project's own syntax and type check, as the build
runs it (the Makefile's SYNTAX_CHECK, a host `clang -fsyntax-only -Werror=...`
on the candidate with the unit's headers): the period compiler accepts a call
of an undeclared function or a pointer of the wrong type that the build
rejects, and such a candidate cannot be integrated as it stands. One that
fails it is a "matched but rejected" round: its status is `MATCH, rejected by
the host check: <first error>`, the check's errors go back to the model as the
next round's feedback (add the missing prototype or the cast), and a function
whose rounds end that way has `rejected` (the errors) in its results.jsonl
line and its last such candidate in <out>/rejected/<program>/<address>/<func>.c. The check is
left out where the Makefile has no SYNTAX_CHECK.

Matches are written to <out>/<program>/<address>/<func>.c (the model's code, ready to integrate by
hand), every function gets a JSON line in <out>/results.jsonl, and each
round's candidate and feedback are kept in <out>/work/<program>/<address>/. Nothing is
written into src/.

The key is read from openrouter.key in $LLM_KEYS (default ~/.config/stagecoach/)
and never printed (tools/llmcost.py).
Requests ask OpenRouter for providers that do not keep or train on prompts.

--region <tag> works on another release (not the reference): its split (asm/<region>), its
image, and trycc with that release's REGION_ macro; --region-stubs takes the
release's functions still in assembly (INCLUDE_REGION_ASM without HASM) as
input. The prompt then also shows the function's C as the unit has it (the
USA version) and the release's own draft in drafts/<region>/, if any.

A Claude model (`-m claude-sonnet-5-5`, ...) goes to the Messages API instead,
on the key in anthropic.key in the same directory (or the SDK's own
credentials), paid per token; the run's cost is appended to the ledger
$LLM_LEDGER if it is set (tools/llmcost.py).
Only that path needs the anthropic SDK (in .venv); the rest is standard
library.
"""
import argparse
import difflib
import json
import glob
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import looprun
from looprun import Spend
import batch  # noqa: E402  (gp_units, parked list)
import project  # noqa: E402
import twins  # noqa: E402  (syntax_check)

P = project.load()
REF = P.reference
import rename  # noqa: E402  (drafts_of)
from integrate import distance  # noqa: E402  (how far a round is from a match)

API = "https://openrouter.ai/api/v1/chat/completions"
# Keys are read from $LLM_KEYS (tools/llmcost.py) and never printed. Claude
# models (`-m claude-...`) go to the Messages API directly, paid per token.
import llmcost  # noqa: E402
KEY_FILE = llmcost.OPENROUTER_KEY_FILE
CLAUDE_KEY_FILE = llmcost.KEY_FILE
# Dollars per million tokens: input, output, cache read, cache write.
CLAUDE_PRICES = llmcost.PRICES
DIGEST = os.path.join(REPO, "tools", "llmloop_prompt.md")
PYTHON = os.path.join(REPO, ".venv", "bin", "python")
OBJDUMP = "mipsel-linux-gnu-objdump"
ANSI = re.compile(r"\033\[[0-9;]*m")
HOST_ERROR_LINES = 16
# What the feedback to a candidate the host check rejected starts with.
REJECTED = "It compiles to the target's instructions, but the build's own check rejects it"
BANNED = re.compile(r"\b(__asm__|asm|INCLUDE_ASM|INCLUDE_RODATA)\b|\.word\b")


# ---------------------------------------------------------------- inputs

def parse_line(line, asm_root, gp, notes, region=REF):
    """One input line -> dict, filling address, size and -G from the asm."""
    t = line.split()
    if not t or t[0].startswith("#"):
        return None
    if "/" in t[0]:
        prog, unit = t[0].split("/", 1)
        func, rest = t[1], t[2:]
    else:  # a drafts/parked.txt line
        prog, unit, func, rest = t[0], t[1], t[2], []
    path = os.path.join(asm_root, prog, "nonmatchings", unit, func + ".s")
    if not os.path.exists(path):
        # A parked or tried line names the unit the function was in when it
        # was written; a split since then has moved it.
        found = glob.glob(os.path.join(asm_root, prog, "nonmatchings", "*", func + ".s"))
        if len(found) != 1:
            sys.exit(f"no assembly for {func} at {path}")
        path = found[0]
        unit = os.path.basename(os.path.dirname(path))
    text = open(path).read()
    addr = size = G = None
    for tok in rest:
        if tok.startswith("-G"):
            G = int(tok[2:])
        elif tok.startswith("0x") and addr is None:
            addr = int(tok, 16)
        elif tok.startswith("0x"):
            size = int(tok, 16)
    if addr is None:
        addr = int(re.search(r"/\* [0-9A-F]+ ([0-9A-F]{8}) ", text).group(1), 16)
    if size is None:
        size = int(re.search(r"nonmatching \w+, (0x[0-9A-Fa-f]+)", text).group(1), 16)
    if G is None:
        G = gp.get(f"{prog}/{unit}", 0)
    return dict(prog=prog, unit=unit, func=func, addr=addr, size=size, G=G,
                asm_path=path, note=notes.get((prog, func)), region=region)


REGION_STUB = re.compile(r'^INCLUDE_REGION_ASM\("asm/(\w+)/(\w+)/nonmatchings/(\w+)", (\w+)\);(.*)$', re.M)


def region_stubs(region):
    """`<program>/<unit> <func>` lines for the release's functions still in
    assembly: its INCLUDE_REGION_ASM stubs, less those marked HASM (never C)."""
    out = []
    for path in sorted(glob.glob(os.path.join(REPO, "src", "**", "*.c"), recursive=True)):
        for m in REGION_STUB.finditer(open(path).read()):
            if m.group(1) == region and "HASM:" not in m.group(5):
                out.append(f"{m.group(2)}/{m.group(3)} {m.group(4)}")
    return out


def parked_notes():
    notes = {}
    path = os.path.join(REPO, "drafts", "parked.txt")
    if os.path.exists(path):
        with open(path) as f:
            for l in f:
                row = batch.parked_row(l)
                if row:
                    notes[row[:2]] = row[2]
    return notes


def show_asm(path):
    """The assembly as tools/showfn.sh prints it: address and instruction."""
    out = []
    for l in open(path):
        if not l.strip() or re.match(r"^(glabel|endlabel|nonmatching)\b", l):
            continue
        l = re.sub(r"/\* [0-9A-F]+ ([0-9A-F]{8}) [0-9A-F]{8} \*/ +", r"\1 ", l)
        out.append(re.sub(r" +", " ", l.rstrip()))
    return "\n".join(out)


def asm_symbols(path, func):
    text = open(path).read()
    syms = set(re.findall(r"\b(?:func|D|jtbl)_[0-9A-F]{8}\b", text))
    syms |= set(re.findall(r"\bj(?:al)?\s+([A-Za-z_]\w*)", text))
    syms |= set(re.findall(r"%(?:hi|lo|gp_rel)\(([A-Za-z_]\w*)", text))
    syms.add(func)
    return syms


# ---------------------------------------------------------- declarations

def header_path(name, prog):
    for d in (os.path.join(REPO, P.include_root),):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


def typedef_blocks(path):
    """name -> text of each typedef in a structs header."""
    blocks, cur, depth = {}, None, 0
    for l in open(path):
        if cur is None:
            if not l.startswith("typedef"):
                continue
            cur, depth = [], 0
        cur.append(l)
        depth += l.count("{") - l.count("}")
        if depth == 0 and l.rstrip().endswith(";"):
            text = "".join(cur).rstrip()
            m = re.search(r"\(\s*\*\s*(\w+)\s*\)\s*\(", text) \
                or re.search(r"(\w+)\s*(?:\[[^\]]*\])*\s*;$", text)
            if m:
                blocks[m.group(1)] = text
            cur = None
    return blocks


def decl_lines(path):
    """A header's declarations: externs, prototypes and commons (`int x;`)."""
    return [l.rstrip() for l in open(path)
            if ";" in l and (l.startswith("extern ") or (
                re.match(r"[A-Za-z_]", l) and not l.startswith(("typedef", "struct", "union", "enum"))
                and not l.rstrip().endswith("{")))]


def words(s):
    return set(re.findall(r"[A-Za-z_]\w*", s))


def unit_file(prog, unit):
    return os.path.join(REPO, P.program(prog).sources, unit + ".c")


def gather_decls(fn):
    """(prelude, in-scope declarations, suggested declarations, typedefs)."""
    src = unit_file(fn["prog"], fn["unit"])
    text = open(src).read() if os.path.exists(src) else ""
    includes = re.findall(r'^#include "([^"]+)"', text, re.M)
    own = P.own_include(fn["prog"])
    if not includes:
        includes = list(P.shared_headers) + ["psyq/libgpu.h"] + (
            ["variables.h"] if own is None else
            P.headers(fn["prog"])[len(P.shared_headers):])
    prelude = "".join(f'#include "{i}"\n' for i in includes)
    syms = asm_symbols(fn["asm_path"], fn["func"])

    # The program's headers of globals: variables.h and, where declarations
    # are split by subsystem, a header per subsystem (variables.h then only
    # includes them). What the unit's includes reach is in scope.
    globals_ = {os.path.relpath(h, P.include_root): os.path.join(REPO, h)
                for h in P.variable_headers(fn["prog"])}
    in_scope, typedefs, seen = [], {}, set()
    for inc in includes:
        p = header_path(inc, fn["prog"])
        if not p:
            continue
        if inc.endswith("structs.h"):
            typedefs.update(typedef_blocks(p))
            continue
        reach = [(inc, p)]
        if inc in globals_:
            reach += [(i, globals_[i]) for i in re.findall(r'^#include "([^"]+)"', open(p).read(), re.M)
                      if i in globals_ and i != inc]
        for i, q in reach:
            if i not in seen:
                seen.add(i)
                in_scope += [l for l in decl_lines(q) if words(l) & syms]
    if own is None:
        typedefs.update(typedef_blocks(os.path.join(REPO, P.boot.structs)))

    suggested = []
    scope_names = set().union(*(words(l) & syms for l in in_scope)) if in_scope else set()
    # The unit's own top-level externs (not its function bodies).
    for l in text.splitlines():
        if l.startswith("extern ") and ";" in l and (words(l) & syms) - scope_names:
            suggested.append(l.rstrip())
    # The program's other headers of globals, which the unit does not include.
    for i, q in globals_.items():
        if i not in seen and os.path.exists(q):
            have = scope_names | set().union(*(words(l) & syms for l in suggested))
            suggested += [l for l in decl_lines(q) if (words(l) & syms) - have]
    # The boot module's recovered prototypes are for drafting only, not in scope.
    if own is None and "functions.h" not in includes:
        have = scope_names | set().union(*(words(l) & syms for l in suggested)) \
            if suggested else scope_names
        for l in decl_lines(os.path.join(REPO, P.boot.functions)):
            if (words(l) & syms) - have:
                suggested.append(l)

    # Typedefs the chosen declarations use, and those they use in turn.
    need, used = set(), words("\n".join(in_scope + suggested))
    while True:
        new = {n for n in typedefs if n in used and n not in need}
        if not new:
            break
        need |= new
        used = set().union(*(words(typedefs[n]) for n in need))
    tdefs = [typedefs[n] for n in sorted(need)]
    return prelude, in_scope, suggested, tdefs


# ---------------------------------------------------------------- prompt

# Read-only data of each program: [load address, start of code).
RODATA = {p.name: p.rodata for p in P.programs.values()}


def rodata_notes(fn, asm):
    """One line per read-only symbol the assembly names: what it holds, so the
    model knows to reach it by name and what the string says."""
    lo, hi = RODATA[fn["prog"]]
    img = os.path.join(REPO, "disc", fn.get("region", REF), fn["prog"] + ".text")
    if not os.path.exists(img):
        return []
    data = open(img, "rb").read()
    out = []
    for name in sorted(set(re.findall(r"\bD_([0-9A-F]{8})\b", asm))):
        a = int(name, 16)
        if not lo <= a < hi:
            continue
        raw = data[a - lo:a - lo + 64]
        end = raw.find(b"\0")
        text = raw[:end] if end > 0 else b""
        if len(text) >= 2 and all(32 <= c < 127 or c in (9, 10) for c in text):
            out.append(f"D_{name}: the string {json.dumps(text.decode())}")
        else:
            out.append(f"D_{name}: constant data, first bytes {raw[:16].hex(' ')}")
    return out


def region_draft(fn):
    """A release's own draft: drafts/<region>/<func>.<program>.c."""
    if fn.get("region", REF) == REF:
        return []
    p = os.path.join(REPO, "drafts", fn["region"], f"{fn['func']}.{fn['prog']}.c")
    return [p] if os.path.exists(p) else []


def usa_lead(fn):
    """For another release: the function's C as the unit has it, which
    matches USA (and the releases whose #if branches it holds)."""
    if fn.get("region", REF) == REF:
        return None
    src = unit_file(fn["prog"], fn["unit"])
    if not os.path.exists(src):
        return None
    text = open(src).read()
    m = re.search(r"^[A-Za-z_][\w \*]*\b%s\s*\([^;{]*\)\s*\n\{.*?^\}" % re.escape(fn["func"]),
                  text, re.M | re.S)
    return m.group(0) if m else None


def earlier_draft(fn):
    """The closest candidate an earlier attempt left (the release's own draft,
    a parked draft, else the loop's), without its header lines."""
    # drafts/<func>.c, or drafts/<func>.<program>.c for a real name.
    for p in region_draft(fn) + rename.drafts_of(fn["prog"], fn["func"]):
        if os.path.exists(p):
            text = open(p).read()
            first = text.split("\n", 1)[0]
            status = first.strip("/* ") if first.startswith("/*") and "\n" in text else ""
            body = "\n".join(l for l in text.split("\n")[1 if status else 0:]
                             if not l.startswith("#include"))
            return status, body.strip()
    return None


def unit_prompt(fn):
    """Use the same per-object settings as the candidate compiler."""
    unit = fn["prog"], fn["unit"]
    compiler = batch.unit_compiler(*unit)
    flags = [*P.cc1_flags, *batch.unit_cc1_flags(*unit), f"-G{fn['G']}"]
    assembler = batch.unit_assembler(*unit)
    if assembler == "maspsx":
        assembler = " ".join([assembler, *P.maspsx_flags])
    return f"Compiler {compiler} {' '.join(flags)}. Assembler {assembler}."


def build_prompt(fn, decls, asm, prev=None, feedback=None):
    prelude, in_scope, suggested, tdefs = decls
    region = fn.get("region", REF)
    s = [f"Function `{fn['func']}` in program `{fn['prog']}`, unit `{fn['unit']}`: "
         f"{fn['size']} bytes at 0x{fn['addr']:08X}, compiled at -G{fn['G']}."
         + (f" This is the {region} release's version, built with -DREGION_{region.upper()}."
            if region != REF else ""), ""]
    s += [unit_prompt(fn), "", "Headers included before your code:", "```c", prelude.rstrip(), "```"]
    if tdefs:
        s += ["", "Types from those headers that the declarations use:", "```c",
              "\n\n".join(tdefs), "```"]
    if in_scope:
        s += ["", "Declarations already in scope (do not redeclare differently):",
              "```c", "\n".join(in_scope), "```"]
    if suggested:
        s += ["", "Suggested declarations, NOT in scope: copy the ones you use into "
              "your answer, correcting them if the assembly disagrees:",
              "```c", "\n".join(suggested), "```"]
    if fn.get("note"):
        s += ["", f"An earlier attempt was set aside with this note: {fn['note']}"]
    ro = rodata_notes(fn, asm)
    if ro:
        labels = set(re.findall(r"^dlabel\s+(\w+)", asm.split(".section .text", 1)[0], re.M))
        s += ["", "Read-only data references"]
        for item in ro:
            owned = item.split(":", 1)[0] in labels and ": the string " in item
            rule = "owned string, use a literal" if owned else "reference by symbol"
            s.append(f"- {item} ({rule})")
    s += ["", "Target assembly:", "```", asm, "```"]
    lead = usa_lead(fn)
    if lead:
        s += ["", f"The C the source has for this function, which matches the {REF} "
              "release (and any release its #if branches cover). The target above is "
              f"the {region} release's: write the {region} version, changing only "
              "what its assembly shows is different:", "```c", lead, "```"]
    draft = earlier_draft(fn) if prev is None else None
    if draft:
        s += ["", "An earlier attempt's closest candidate" +
              (f" ({draft[0]})" if draft[0] else "") +
              ". It does not match; use it as a starting point if it helps:",
              "```c", draft[1], "```"]
    if prev is not None:
        rejected = feedback.startswith(REJECTED)
        s += ["", "Your previous attempt:", "```c", prev.strip(), "```",
              "", ("What the build's check says about it:" if rejected
                   else "How its compiled code differs from the target:"), "```",
              feedback.strip(), "```",
              "", "Return a corrected version."]
    s += ["", "Answer with one ```c block: any extern declarations needed, then the "
          "function."]
    return "\n".join(s)


def extract_c(content):
    blocks = re.findall(r"```(?:c|C)?[ \t]*\n(.*?)```", content or "", re.S)
    code = max(blocks, key=len) if blocks else (content or "")
    # The prelude has the includes; drop any the model adds.
    return "\n".join(l for l in code.splitlines()
                     if not l.lstrip().startswith("#include")).strip() + "\n"


# ---------------------------------------------------------------- compare

def disasm(hexwords):
    """Hex strings as trycc prints them (file byte order) -> instruction text."""
    data = bytes.fromhex("".join(hexwords))
    if not data:
        return []
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
        f.write(data)
    try:
        r = subprocess.run([OBJDUMP, "-D", "-z", "-b", "binary", "-m", "mips:3000", "-EL",
                            f.name], capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    out = {}
    for l in r.stdout.splitlines():
        m = re.match(r"^\s*([0-9a-f]+):\s+[0-9a-f]{8}\s+(.*)$", l)
        if m:
            out[int(m.group(1), 16)] = re.sub(r"\s+", " ", m.group(2)).strip()
    return [out.get(i * 4, "?") for i in range(len(data) // 4)]


def host_check(fn, cand):
    """(ok, errors): the project's own syntax and type check on the candidate
    file, as the Makefile's SYNTAX_CHECK runs it on every C file before cc1,
    with the unit's headers (the candidate starts with the unit's #includes).
    The period compiler takes what the build rejects (a call of a function
    nothing declares, a pointer of the wrong type), so a candidate that matches
    can still not integrate. No SYNTAX_CHECK in the Makefile: nothing to fail."""
    cmd = twins.syntax_check(fn.get("region", REF))
    if not cmd:
        return True, ""
    if "-fsyntax-only" in cmd:
        cmd = cmd + ["-Werror=return-type"]
    r = subprocess.run(cmd + [cand], cwd=REPO, capture_output=True, text=True, errors="replace")
    if r.returncode == 0:
        return True, ""
    out = ANSI.sub("", r.stdout + r.stderr).replace(cand, "cand.c")
    # What clang says, without its include trail.
    keep = [l.rstrip() for l in out.splitlines()
            if l.strip() and not l.startswith("In file included")]
    return False, "\n".join(keep[:HOST_ERROR_LINES])


def trycc(fn, cand, verbose=False):
    cmd = [PYTHON, os.path.join(REPO, "tools", "trycc.py"), "-p", fn["prog"],
           "--region", fn.get("region", REF),
           "-G", str(fn["G"]), cand, f"0x{fn['addr']:08X}", str(fn["size"])]
    if verbose:
        cmd.append("-v")
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    return r.returncode, ANSI.sub("", r.stdout), ANSI.sub("", r.stderr)


def retail_lines(path):
    """Address -> the split assembly's text for that instruction."""
    out = {}
    for l in open(path):
        m = re.match(r"\s*/\* [0-9A-F]+ ([0-9A-F]{8}) [0-9A-F]{8} \*/\s+(.*)$", l)
        if m:
            out[int(m.group(1), 16)] = re.sub(r"\s+", " ", m.group(2)).strip()
    return out


def retail_kind(text):
    if "%hi(" in text:
        return "R_MIPS_HI16"
    if "%gp_rel(" in text:
        return "R_MIPS_GPREL16"
    if "%lo(" in text:
        return "R_MIPS_LO16"
    if re.match(r"j(al)? ", text):
        return "R_MIPS_26"
    return None


def masked(text, kind, base):
    """objdump text with the linker-filled field replaced, so that retail and
    built words compare equal when only that field differs."""
    if kind == "R_MIPS_HI16":
        return re.sub(r",[-0-9a-fx]+$", ",%hi", text)
    if kind in ("R_MIPS_LO16", "R_MIPS_GPREL16"):
        tag = "%gp_rel" if kind == "R_MIPS_GPREL16" else "%lo"
        t = re.sub(r",[-0-9a-fx]+\((\w+)\)$", rf",{tag}(\1)", text)
        return t if t != text else re.sub(r",[-0-9a-fx]+$", "," + tag, text)
    if kind == "R_MIPS_26":
        m = re.match(r"(j|jal) (0x[0-9a-f]+)$", text)
        if m and m.group(1) == "jal":
            return "jal <callee>"
        if m:
            return f"j 0x{int(m.group(2), 16) - base:x}"
    return text


REGS = re.compile(r"\b(zero|at|v[01]|a[0-3]|t[0-9]|s[0-8]|k[01]|gp|sp|fp|ra)\b")


def pretty(text, addr):
    """Built instruction in the split assembly's spelling: $ registers, and
    branch targets as the .L labels of the target's addresses."""
    m = re.match(r"((?:b\w*|j) .*?)(0x[0-9a-f]+)$", text)
    if m and not text.startswith("jal"):
        text = f"{m.group(1)}.L{addr + int(m.group(2), 16):08X}"
    return REGS.sub(r"$\1", text).replace(",", ", ")


def feedback_for(fn, cand):
    """Run trycc; return (matched, status, feedback text)."""
    rc, out, err = trycc(fn, cand)
    if rc == 0 and "inline assembly" in out:
        # The answer got asm past BANNED (token pasting, say).
        return False, "inline asm", "Inline assembly is not allowed; write the function in C."
    if rc == 0:
        status = out.strip().splitlines()[-1] if out.strip() else "MATCH"
        ok, err = host_check(fn, cand)
        if ok:
            return True, status, ""
        first = next((l for l in err.splitlines() if "error" in l), err.split("\n")[0])
        first = re.sub(r"^cand\.c:\d+:\d+: ", "", first)
        return False, f"MATCH, rejected by the host check: {first[:100]}", (
            f"{REJECTED} (the host compiler's syntax check the Makefile runs on every "
            f"file, with the unit's headers):\n{err}\n"
            "Change only what the check names: declare the missing prototype (extern, with "
            "the types the assembly shows) above the function, or add the cast. Keep the "
            "function's statements, their order and the types of its variables and "
            "arguments, so it compiles to the same instructions.")
    if "retail" not in out:
        msg = "\n".join(l.replace(cand, "cand.c") for l in err.strip().splitlines()[:30])
        return False, "compile error", "It did not compile:\n" + msg
    rc, out, err = trycc(fn, cand, verbose=True)
    summary = [l.strip() for l in out.splitlines()
               if "size differs" in l or "differ" in l and "word" in l]
    rows, wrong = [], []
    for l in out.splitlines():
        m = re.match(r"^\s+([+-]\d+)\s+(\S+)\s+(\S+)\s*(.*)$", l)
        if m:
            k = re.search(r"\[(R_MIPS_\w+)\]", m.group(4))
            rows.append((m.group(2), m.group(3), k.group(1) if k else None))
            # A reference that links to another address than retail's: the
            # aligned listing below masks the field, so say it separately.
            w = re.search(r"wrong address: (.*?)\s*\[R_MIPS", m.group(4))
            if w:
                wrong.append((int(m.group(1)), w.group(1)))
    retail = [w for w, _, _ in rows if w != "--"]
    built = [(g, k) for _, g, k in rows if g != "--"]
    sym = retail_lines(fn["asm_path"])
    R, B = [], []
    for i, t in enumerate(disasm(retail)):
        s = sym.get(fn["addr"] + 4 * i, t)
        R.append((masked(t, retail_kind(s), fn["addr"] & 0x0FFFFFFF), s))
    for (g, k), t in zip(built, disasm([g for g, _ in built])):
        B.append(masked(t, k, 0))
    lines = []
    sm = difflib.SequenceMatcher(None, [r[0] for r in R], B, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        for k in range(max(i2 - i1, j2 - j1)):
            r = R[i1 + k][1] if i1 + k < i2 else ""
            b = pretty(B[j1 + k], fn["addr"]) if j1 + k < j2 else ""
            where = (f"{fn['addr'] + 4 * (i1 + k):08X}" if r
                     else f"(before {fn['addr'] + 4 * i2:08X})")
            lines.append(f"{where:<17} target: {r or '-':<34} yours: {b or '-'}")
    LIMIT = 40
    text = "\n".join(lines[:LIMIT])
    if len(lines) > LIMIT:
        text += f"\n... {len(lines) - LIMIT} more differing lines"
    text = ("Instructions that differ, target against yours, aligned (yours is "
            "disassembled: linker-filled fields show as %hi/%lo/%gp_rel and calls as "
            "<callee>; your branch labels are the addresses your code would have):\n"
            + (text or "(none besides the references below)"))
    if wrong:
        text += ("\n\nReferences that link to a different address than the target's "
                 "(wrong symbol, or wrong offset into it):\n" + "\n".join(
                     f"{fn['addr'] + off:08X}  target: {sym.get(fn['addr'] + off, '?'):<34} "
                     f"yours: {what}" for off, what in wrong))
    text += "\n" + "\n".join(summary)
    status = summary[-1] if summary else "differs"
    return False, status, text


# ---------------------------------------------------------------- API

def ask_claude(key, args, system, user):
    """One request to the Claude API, returned in the OpenRouter shape the
    loop reads (choices, usage with cost, provider)."""
    import anthropic
    # With no key file, the SDK finds credentials itself: ANTHROPIC_API_KEY, or
    # the profile `ant auth login` stores under ~/.config/anthropic/.
    extra = {"api_key": key} if key else {}
    client = anthropic.Anthropic(timeout=args.timeout, max_retries=0, **extra)
    kw = dict(model=args.model, max_tokens=args.max_tokens,
              # The digest is the same in every request: cache it.
              system=[{"type": "text", "text": system,
                       "cache_control": {"type": "ephemeral"}}],
              messages=[{"role": "user", "content": user}])
    if args.effort == "none":
        # Haiku 5.5 takes disabled thinking; Sonnet 5.5 calls it between_tools;
        # Opus 5.5 and Fable cannot switch it off, so they get effort low.
        if "sonnet" in args.model:
            kw["thinking"] = {"type": "between_tools"}
        elif "haiku" in args.model:
            kw["thinking"] = {"type": "disabled"}
        else:
            kw["output_config"] = {"effort": "low"}
    elif args.effort:
        kw["output_config"] = {"effort": args.effort}
    try:
        with client.messages.stream(**kw) as stream:
            msg = stream.get_final_message()
    except anthropic.APIError as e:
        raise RuntimeError(f"claude: {str(e)[:300]}")
    text = "".join(b.text for b in msg.content if b.type == "text")
    u = msg.usage
    cr = getattr(u, "cache_read_input_tokens", 0) or 0
    cw = getattr(u, "cache_creation_input_tokens", 0) or 0
    pi, po, pr, pw = CLAUDE_PRICES[args.model]
    cost = (u.input_tokens * pi + u.output_tokens * po + cr * pr + cw * pw) / 1e6
    finish = {"max_tokens": "length", "end_turn": "stop"}.get(msg.stop_reason, msg.stop_reason)
    return {"provider": "anthropic", "choices": [{"message": {"content": text},
                                                  "finish_reason": finish}],
            "usage": {"prompt_tokens": u.input_tokens + cr + cw,
                      "completion_tokens": u.output_tokens, "cost": cost,
                      "cache_read_tokens": cr}}


def ask(key, args, system, user):
    if args.model.startswith("claude-"):
        return ask_claude(key, args, system, user)
    body = {
        "model": args.model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "max_tokens": args.max_tokens,
        "temperature": args.temperature,
        "usage": {"include": True},
        "provider": {"data_collection": "deny"},
    }
    # OpenRouter otherwise picks among a model's providers by its own
    # balance of price and speed, which can be several times the cheapest's
    # output price. --provider pins the endpoints to use, in order, with no
    # fallback to others.
    if args.provider:
        body["provider"]["order"] = args.provider
        body["provider"]["allow_fallbacks"] = False
    # Leaving `reasoning` out lets the model reason as long as it likes, so
    # `none` has to switch it off explicitly. A token budget, where the model
    # takes one, bounds reasoning more firmly than an effort level, which some
    # providers ignore.
    if args.reasoning_tokens:
        body["reasoning"] = {"max_tokens": args.reasoning_tokens}
    elif args.effort == "none":
        body["reasoning"] = {"enabled": False}
    elif args.effort:
        body["reasoning"] = {"effort": args.effort}
    data = json.dumps(body).encode()
    # A lost response can still be billed. Leave the request pending.
    req = urllib.request.Request(API, data=data, headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=args.timeout) as r:
        resp = json.load(r)
    if "error" in resp and not resp.get("choices"):
        raise RuntimeError(str(resp["error"])[:300])
    return resp


# ---------------------------------------------------------------- loop

def convert(fn, key, args, system, spend, out_dir, log):
    scope = looprun.identity(fn)
    work = os.path.join(out_dir, "work", scope)
    os.makedirs(work, exist_ok=True)
    decls = gather_decls(fn)
    asm = show_asm(fn["asm_path"])
    rec = dict(layout=2, region=fn.get("region", REF), func=fn["func"], prog=fn["prog"], unit=fn["unit"],
               addr=f"0x{fn['addr']:08X}", size=fn["size"], G=fn["G"],
               model=args.model, rounds=0, matched=False, prompt_tokens=0,
               completion_tokens=0, cost=0.0, history=[])
    t0 = time.time()
    prev = feedback = rejected_code = None
    best, stale = None, 0
    for rnd in range(1, args.rounds + 1):
        user = build_prompt(fn, decls, asm, prev, feedback)
        resp = spend.request(os.path.join(work, f"r{rnd}.receipt"), system, user,
                             lambda: ask(key, args, system, user))
        if resp is None:
            rec["stopped"] = "budget"
            break
        u = resp["usage"]
        cost = float(u["cost"])
        rec["rounds"] = rnd
        rec["prompt_tokens"] += u.get("prompt_tokens") or 0
        rec["completion_tokens"] += u.get("completion_tokens") or 0
        rec["cost"] += cost
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        code = extract_c(msg.get("content"))
        looprun.atomic(os.path.join(work, f"r{rnd}.c"), code)
        looprun.atomic(os.path.join(work, f"r{rnd}.json"), json.dumps(dict(
            provider=resp.get("provider"), finish=choice.get("finish_reason"),
            usage=u), indent=1))
        if not code.strip() and choice.get("finish_reason") == "length":
            matched, status, fb = False, "out of tokens", (
                "The answer ran out of tokens before any code. Think less, answer sooner.")
        elif not code.strip() or fn["func"] not in code:
            matched, status, fb = False, "no function", (
                f"The answer held no definition of {fn['func']}.")
        elif BANNED.search(code):
            matched, status, fb = False, "inline asm", (
                "Inline assembly is not allowed; write the function in C.")
        else:
            cand = os.path.join(work, f"r{rnd}_full.c")
            looprun.atomic(cand, decls[0] + "\n" + code)
            matched, status, fb = feedback_for(fn, cand)
        looprun.atomic(os.path.join(work, f"r{rnd}.txt"), status + "\n" + fb)
        rec["history"].append(status)
        log(f"{args.model} {fn['func']} r{rnd}: {status}  ${rec['cost']:.4f}")
        if matched:
            rec["matched"] = True
            rec.pop("rejected", None)
            looprun.atomic(os.path.join(out_dir, scope, fn["func"] + ".c"), code)
            break
        if status.startswith("MATCH, rejected"):
            # Matched under the period compiler, not integrable as it stands:
            # its own status, with the error, and a round to fix it.
            rec["rejected"] = fb.split(":\n", 1)[-1].split("\nChange only", 1)[0]
            rec["rejections"] = rec.get("rejections", 0) + 1
            rejected_code = code
        prev, feedback = code, fb
        d = distance(status)
        if best is None or d < best:
            best, stale = d, 0
        else:
            stale += 1
        if args.patience and stale >= args.patience:
            rec["stopped"] = "stalled"
            break
    if rec.get("rejected") and not rec["matched"]:
        # Kept apart from the matches: it needs a prototype or a cast by hand.
        looprun.atomic(os.path.join(out_dir, "rejected", scope, fn["func"] + ".c"), rejected_code)
    rec["seconds"] = round(time.time() - t0, 1)
    rec["cost"] = round(rec["cost"], 6)
    return rec


def split_all(dest):
    """Split every program again into <dest>, with every function as assembly,
    converted ones included: input for retrying functions whose answer is known
    (--asm-root <dest>/asm). The repository's own split is not touched."""
    keep = os.path.join(REPO, "include", "include_asm.h")
    saved = open(keep).read()  # splat rewrites this one in place
    dest = os.path.abspath(dest)
    try:
        for prog in P.program_names():
            text = open(os.path.join(REPO, "config", REF, prog + ".yaml")).read()
            paths = {"base_path": REPO, "asm_path": f"{dest}/asm/{prog}",
                     "src_path": f"{dest}/src/{prog}", "build_path": f"{dest}/build",
                     "ld_script_path": f"{dest}/{prog}.ld", "elf_path": f"{dest}/{prog}.elf",
                     "undefined_funcs_auto_path": f"{dest}/uf_{prog}.txt",
                     "undefined_syms_auto_path": f"{dest}/us_{prog}.txt"}
            for k, v in paths.items():
                text = re.sub(rf"^(\s*{k}:).*$", rf"\g<1> {v}", text, flags=re.M)
            os.makedirs(dest, exist_ok=True)
            cfg = os.path.join(dest, prog + ".yaml")
            open(cfg, "w").write(text)
            r = subprocess.run([PYTHON, "-m", "splat", "split", cfg],
                               capture_output=True, text=True)
            if r.returncode:
                sys.exit(r.stdout[-2000:] + r.stderr[-2000:])
            print(f"{prog}: {dest}/asm/{prog}")
    finally:
        open(keep, "w").write(saved)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inputs", nargs="*", help="files of function lines (default stdin)")
    ap.add_argument("-m", "--model")
    ap.add_argument("-o", "--out", help="output directory")
    ap.add_argument("--split-all", metavar="DIR",
                    help="only split every program into DIR, converted functions included")
    ap.add_argument("--rounds", type=int, default=7,
                    help="tries per function (default 7: the eighth found 2 matches in "
                         "185 tries in round 3)")
    ap.add_argument("--patience", type=int, default=3,
                    help="stop a function after this many rounds without getting closer "
                         "(size gap, then differing words); 0 never (default 3)")
    ap.add_argument("-j", "--jobs", type=int, default=1, help="functions in parallel")
    ap.add_argument("--budget", type=float, help="cumulative USD limit including earlier rounds")
    ap.add_argument("--reserve-usd", type=float, help="upper estimate per request, required with --budget")
    ap.add_argument("--resume", action="store_true", help="continue the same batch in a journaled directory")
    ap.add_argument("--max-tokens", type=int, default=6000,
                    help="per answer, reasoning included (default 6000)")
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--effort", choices=["low", "medium", "high", "none"], default="low",
                    help="reasoning effort, for models that reason (default low: "
                         "left alone, they think until max-tokens and answer nothing; "
                         "none switches reasoning off)")
    ap.add_argument("--reasoning-tokens", type=int,
                    help="reasoning budget in tokens, instead of --effort; keep it well "
                         "under --max-tokens so there is room left for the answer")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--provider", type=lambda v: [x for x in v.split(",") if x],
                    help="OpenRouter endpoints to use, in order, with no fallback "
                         "(comma-separated slugs as the model's endpoints list them, "
                         "e.g. relace/fp4)")
    ap.add_argument("--region", default=REF,
                    help=f"release ({', '.join(P.release_tags())}): its image, split and "
                         "REGION_ macro")
    ap.add_argument("--region-stubs", action="store_true",
                    help="take as input the release's functions still in assembly "
                         "(INCLUDE_REGION_ASM lines without a HASM marker)")
    ap.add_argument("--asm-root",
                    help="split assembly root (default asm/<region>; another split's, "
                         "to retry converted functions)")
    ap.add_argument("--no-notes", action="store_true",
                    help="leave out the drafts/parked.txt note")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the first prompt of each function and stop")
    args = ap.parse_args()
    if args.split_all:
        return split_all(args.split_all)
    if not (args.model and args.out) and not args.dry_run:
        ap.error("-m and -o are required")

    gp = batch.gp_units()
    notes = {} if args.no_notes else parked_notes()
    asm_root = args.asm_root or os.path.join(REPO, "asm", args.region)
    lines = []
    if args.region_stubs:
        lines = region_stubs(args.region)
    for src in args.inputs or ([] if args.region_stubs else ["-"]):
        lines += (sys.stdin if src == "-" else open(src)).read().splitlines()
    funcs = [f for f in (parse_line(l, asm_root, gp, notes, args.region) for l in lines) if f]
    funcs = looprun.batch(funcs)
    system = open(DIGEST).read()

    if args.dry_run:
        for fn in funcs:
            p = build_prompt(fn, gather_decls(fn), show_asm(fn["asm_path"]))
            print(p)
            print(f"--- ~{(len(system) + len(p)) // 4} tokens with the digest\n")
        return 0

    kf = CLAUDE_KEY_FILE if (args.model or "").startswith("claude-") else KEY_FILE
    if not args.dry_run and not os.path.exists(kf) and kf == KEY_FILE:
        sys.exit(f"no key in {kf}")
    key = open(kf).read().strip() if os.path.exists(kf) else ""
    if args.model.startswith("claude-") and args.model not in CLAUDE_PRICES:
        ap.error("unknown Claude prices")
    if args.rounds < 1 or args.max_tokens < 1:
        ap.error("rounds and max-tokens must be positive")
    manifest = {k: vars(args)[k] for k in ("region", "model", "provider", "effort",
                "reasoning_tokens", "max_tokens", "temperature", "rounds", "patience", "no_notes")}
    manifest["layout"] = 2
    manifest["budgeted"] = args.budget is not None
    manifest["batch"] = [{k: f[k] for k in ("prog", "unit", "func", "addr", "size", "G")}
                         for f in funcs]
    with looprun.run(args.out, args.resume, manifest) as root:
        return execute(root, funcs, args, system, key)


def execute(root, funcs, args, system, key):
    spend = Spend(args.budget, args.reserve_usd, root)
    results = root / "results.jsonl"
    records = {}
    for fn in funcs:
        task = looprun.identity(fn)
        checkpoint = root / "work" / task / "result.json"
        if checkpoint.exists():
            records[task] = json.loads(checkpoint.read_text())

    def export():
        looprun.atomic(results, "".join(json.dumps(records[k]) + "\n" for k in sorted(records)))

    todo = [fn for fn in funcs if looprun.identity(fn) not in records or
            records[looprun.identity(fn)].get("stopped") == "budget"]
    lock = threading.Lock()
    completed = 0

    def one(fn):
        nonlocal completed
        rec = convert(fn, key, args, system, spend, str(root), lambda s: print(s, flush=True))
        task = looprun.identity(fn)
        looprun.atomic(root / "work" / task / "result.json", json.dumps(rec))
        with lock:
            records[task] = rec
            completed += 1
            if completed % 25 == 0:
                export()

    try:
        with ThreadPoolExecutor(max(1, args.jobs)) as ex:
            list(ex.map(one, todo))
    finally:
        export()
        if args.model.startswith("claude-") and spend.calls:
            progs = "+".join(sorted({f["prog"] for f in funcs}))
            llmcost.record(args.model, progs, f"{spend.calls} requests", "loop",
                           spend.total - spend.initial, note=f"llmloop {args.region} -o {args.out}",
                           turns=spend.calls)
    n = sum(r["matched"] for r in records.values())
    paused = sum(r.get("stopped") == "budget" for r in records.values())
    print(f"{args.model}: {n}/{len(records)} matched, {paused} budget-paused, "
          f"{spend.calls} new requests, ${spend.total:.6f} cumulative")
    return 0


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
