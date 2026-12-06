#!/usr/bin/env python3
"""Name globals (and functions) with Claude through the Batch API or the Messages API.

    tools/llmname.py plan                                  # units, globals, estimate
    tools/llmname.py submit RUN --units <program>/<unit>,<program>/<unit>
    tools/llmname.py submit RUN --all --budget 10
    tools/llmname.py submit RUN --units <program>/<unit> --messages   # answer now, full price
    tools/llmname.py submit RUN --group <program>/<unit>,<program>/<unit>   # copies of one unit together
    tools/llmname.py submit RUN --kind func --all          # functions still func_
    tools/llmname.py submit RUN --kind unit --all          # file names
    tools/llmname.py submit RUN --kind field --all         # struct fields still f1C
    tools/structs.py rename-field --table <runs>/RUN/names.txt --check   # then apply
    tools/renameunit.py --table <runs>/RUN/names.txt --split   # then apply
    tools/llmname.py collect RUN [--wait]                  # fetch, check, write tables
    tools/llmname.py collect RUN --recheck                 # check again, no cost
    tools/rename.py --table <runs>/RUN/names.txt --split   # then apply
    tools/allregions.sh                                    # carry the names to every release

One request per unit (a C file under src/): the unit's whole source and the
globals it owns, still named after their address (`D_8XXXXXXX`). A global is
owned by the unit with the most uses of it, so each is asked for once. For
each the request gives its section, its size (the distance to the next symbol
in the linked ELF), its declaration and its uses elsewhere. The system prompt
is tools/llmname_prompt.md, the naming rules, followed by every real name in
the three programs (prefixes to reuse, names to avoid); it is the same in
every request and cached.

--kind func names the functions still called `func_XXXXXXXX` instead, each
asked of the unit that defines it (in C, or an INCLUDE_ASM stub, where only
its callers say what it does). rename.py carries a function's name to its
twins in the other programs.

--kind unit names the C files still named after their offset (70DCC.c). A
request holds the unit's opening comment and its function names, not its
source; the table it writes is for tools/renameunit.py --table.

--kind field names the struct fields still called after their offset
(`f1C`, `pad56`, `unk_20`, `field_C`) that the C reads or writes, one request
per struct (small structs of one program share one): the struct's
definition with its comment, the variables declared with it, each field's
type, offset and uses (read, written, updated, address taken) and the
functions that use them, whole or, past 120 lines, in excerpts around the
uses. Uses are found by tools/structs.py from clang's AST, so a struct's f1C
is not another's. The check asks lower snake_case, not a placeholder form, no
other field of the struct with the name (now or proposed), no macro of it;
names.txt then holds `program Struct field new` lines for
`tools/structs.py rename-field --table`. --structs picks structs by name.

--group puts the copies of one piece of code in several programs (the SDK,
the CD loader) in one request, asking for one name per global across the
copies; named a unit at a time, the copies' names disagreed.

The model answers a JSON array of {old, new, grade, why}, grades CERTAIN,
LIKELY or UNSURE. `collect` checks every answer: the old name must be one
that was asked, the new one a C identifier (lower snake_case is asked for;
the SDK's PsyQ names keep their capitals), not an address name or a C
keyword, not an identifier already in the code of src/ or include/
(comments aside) or a symbol in the ELFs, and not given twice in one program (the SDK copies in two programs
share names). `--recheck` checks a collected run again, against the tree as
it is now, without recording its cost again. It writes, in the run
directory:

  names.txt     CERTAIN and LIKELY names that passed, as `program old new
                # GRADE: why` lines for tools/rename.py --table;
  unsure.txt    UNSURE names and the rejected ones, with the reason;
  results.jsonl every answer with its verdict; raw.jsonl the responses.

Runs live outside the repository (they hold nothing for git, and
a worktree's ignored files go when it is removed), by default in
`<checkout>-runs/llmname/` beside the main checkout; --runs to change it.

The Batch API costs half and answers within 24 hours (usually minutes);
--messages sends the same requests to the Messages API at full price and
collects at once. Both use the key in $LLM_KEYS (never printed; see
tools/llmcost.py). `submit` refuses a run whose
estimate is over --budget (default $5) and prints the week's spend so far;
`collect` appends the real cost to the ledger $LLM_LEDGER, if it is set.
Read the linked ELFs: run make for usa first.

Only globals the ELF places in a section are asked for. A `D_` name the
linker gets as an absolute address (undefined_syms_auto: another program's
memory, the BIOS area, an address inside another object) is left; `plan`
counts them.
"""
import argparse
import bisect
import collections
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))
import llmcost  # noqa: E402
import structs  # noqa: E402
import project  # noqa: E402

P = project.load()
REF = P.reference

CROSS = "mipsel-linux-gnu-"
PROMPT = os.path.join(REPO, "tools", "llmname_prompt.md")
PROGRAMS = {p.name: p.sources for p in P.programs.values()}
DATA_NAME = re.compile(r"\bD_8[0-9A-F]{7}\b")
FUNC_NAME = re.compile(r"\bfunc_8[0-9A-F]{7}\b")
UNIT_OFFSET_NAME = re.compile(r"^[0-9A-F]+$")      # a unit splat named by offset
UNIT_NAME = re.compile(r"^[a-z][a-z0-9_]{1,31}$")  # tools/renameunit.py's rule
# A function defined in a unit: its C definition (a top-level line that opens
# a parameter list and does not end in `;`) or its INCLUDE_ASM stub.
FUNC_DEF = re.compile(r"^[A-Za-z_][\w \*]*\b(func_8[0-9A-F]{7})\s*\([^;]*$|"
                      r"^INCLUDE(?:_REGION)?_ASM\(.*\b(func_8[0-9A-F]{7})\b", re.M)
ADDRESS_NAME = re.compile(r"^(?:func|D|jtbl|jpt)_[0-9A-Fa-f]{8}$|^L[0-9A-F]{8}$")
NOT_A_NAME = re.compile(r"^[.$]|\.NON_MATCHING$|^_MACRO|^gcc2|^__gnu")
# Game names are lower snake_case (the prompt asks for it); the SDK keeps
# PsyQ's own names, which may have capitals or a leading underscore.
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
NEW_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{1,39}$")
GRADES = ("CERTAIN", "LIKELY", "UNSURE")
C_WORDS = set("""auto break case char const continue default do double else enum
extern float for goto if int long register return short signed sizeof static
struct switch typedef union unsigned void volatile while asm inline""".split())
SECTION = re.compile(r"\[\s*(\d+)\]\s+(\S+)\s+\S+\s+([0-9a-f]{8})\s+[0-9a-f]+\s+([0-9a-f]+)")
DEFAULT_MODEL = "claude-opus-5-5"


def main_checkout():
    r = subprocess.run(["git", "-C", REPO, "rev-parse", "--path-format=absolute",
                        "--git-common-dir"], capture_output=True, text=True)
    common = r.stdout.strip()
    return os.path.dirname(common) if common else REPO


def default_runs():
    return os.path.join(os.path.dirname(main_checkout()),
                        os.path.basename(main_checkout()) + "-runs", "llmname")


# ---------------------------------------------------------------- the tree

def elf_globals(prog, region=REF):
    """{name: (addr, section, size)} for the symbols the program's ELF defines."""
    elf = os.path.join(REPO, "build", region, f"{prog}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no {os.path.relpath(elf, REPO)}: run make first")
    sec = {}
    for m in SECTION.finditer(subprocess.run([CROSS + "readelf", "-SW", elf],
                                             capture_output=True, text=True).stdout):
        sec[m.group(1)] = (m.group(2), int(m.group(3), 16), int(m.group(4), 16))
    syms, addrs = {}, collections.defaultdict(set)
    for line in subprocess.run([CROSS + "readelf", "-sW", elf],
                               capture_output=True, text=True).stdout.splitlines():
        c = line.split()
        if len(c) < 8 or c[6] not in sec:
            continue
        name, addr = c[7], int(c[1], 16)
        addrs[c[6]].add(addr)
        syms.setdefault(name, (addr, c[6]))
    order = {ndx: sorted(a) for ndx, a in addrs.items()}
    out = {}
    for name, (addr, ndx) in syms.items():
        sname, start, size = sec[ndx]
        i = bisect.bisect_right(order[ndx], addr)
        end = order[ndx][i] if i < len(order[ndx]) else start + size
        out[name] = (addr, sname, end - addr)
    return out


def units():
    """[(program, unit, path)] for every C file."""
    out = []
    for prog, d in PROGRAMS.items():
        for path in sorted(glob.glob(os.path.join(REPO, d, "*.c"))):
            out.append((prog, os.path.splitext(os.path.basename(path))[0], path))
    return out


def declarations(name, unit_text, headers):
    """Top-level lines that declare `name`, from the headers and the unit."""
    pat = re.compile(r"\b%s\b" % re.escape(name))
    out = []
    for text in headers + [unit_text]:
        for line in text.splitlines():
            if line and not line[0].isspace() and pat.search(line) and line.rstrip().endswith(";"):
                out.append(line.strip())
    return out[:3]


class Tree:
    def __init__(self, kind="data"):
        self.kind = kind
        pattern = DATA_NAME if kind == "data" else FUNC_NAME  # (unit: unused)
        self.defs = {}          # address name -> (program, addr, section, size)
        self.names = set()      # every real symbol name
        self.elf_names = set()
        for prog in PROGRAMS:
            for name, (addr, sname, size) in elf_globals(prog).items():
                self.elf_names.add(name)
                if pattern.fullmatch(name):
                    self.defs.setdefault(name, (prog, addr, sname, size))
                elif not ADDRESS_NAME.match(name) and not NOT_A_NAME.search(name):
                    self.names.add(name)
        self.units = units()
        self.text = {(p, u): open(path).read() for p, u, path in self.units}
        self.paths = {(p, u): path for p, u, path in self.units}
        self.headers = [open(h).read() for h in
                        sorted(glob.glob(os.path.join(REPO, "include", "**", "*.h"), recursive=True))]
        self.idents = set(self.elf_names)
        for t in list(self.text.values()) + self.headers:
            # Comments do not count: `// name?: guess` notes hold the names
            # a run is likely to give.
            self.idents.update(re.findall(r"\b[A-Za-z_]\w*\b", COMMENT.sub(" ", t)))
        self.definer = {}
        for key, t in self.text.items():
            for m in FUNC_DEF.finditer(t):
                self.definer.setdefault(m.group(1) or m.group(2), key)
        uses = collections.defaultdict(collections.Counter)
        for key, t in self.text.items():
            for name in pattern.findall(t):
                uses[name][key] += 1
        self.uses = uses
        self.owned = collections.defaultdict(list)   # (prog, unit) -> [names]
        self.undefined = []
        if kind == "unit":
            # A unit still named after its file offset is asked as `program/unit`.
            for p, u, _ in self.units:
                if UNIT_OFFSET_NAME.match(u):
                    self.defs[f"{p}/{u}"] = (p, 0, "", 0)
                    self.owned[(p, u)].append(f"{p}/{u}")
            self.idents = {u for _, u, _ in self.units}
            return
        for name in sorted(uses):
            if name not in self.defs:
                self.undefined.append(name)
                continue
            owner = sorted(uses[name].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            if kind == "func":
                # A function belongs to the unit that defines it.
                owner = self.definer.get(name)
                if owner is None:
                    continue
            self.owned[owner].append(name)

    def unit_summary(self, key):
        """For a file name: the unit's opening comment, its functions and the
        globals it declares, not its whole source."""
        prog, unit = key
        text = self.text[key]
        head = re.match(r"\s*((?:/\*.*?\*/|//[^\n]*\n\s*)+)", text, re.S)
        funcs = [m.group(1) for m in re.finditer(
            r"^[A-Za-z_][\w \*]*\b(\w+)\s*\([^;]*$", text, re.M)] + [
            m.group(1) for m in re.finditer(r"^INCLUDE(?:_REGION)?_ASM\(.*?,\s*(\w+)\)", text, re.M)]
        rel = os.path.relpath(self.paths[key], REPO)
        return (f"Unit: {rel} (program {prog}; asked as `{prog}/{unit}`), "
                f"{len(text) // 1024} KB of C\n\n"
                + (f"Its opening comment:\n\n{head.group(1).strip()[:3000]}\n\n" if head else "")
                + f"Its functions, in order ({len(funcs)}): {', '.join(funcs)}\n")

    def unit_block(self, key):
        """The globals a unit owns, then its source."""
        if self.kind == "unit":
            return self.unit_summary(key)
        prog, unit = key
        text = self.text[key]
        lines = []
        for name in self.owned[key]:
            dprog, addr, sname, size = self.defs[name]
            here = self.uses[name][key]
            other = [f"{p}/{u} {n}" for (p, u), n in self.uses[name].most_common() if (p, u) != key]
            if self.kind == "func":
                asm = re.search(r"INCLUDE(?:_REGION)?_ASM\(.*\b%s\b" % name, text)
                lines.append(f"- {name}: program {dprog}, 0x{size:X} bytes"
                             + (", still assembly (only its callers say what it does)" if asm else ", in C")
                             + f"; mentions here {here}"
                             + (f", called from {', '.join(other[:6])}" if other else ""))
                continue
            lines.append(f"- {name}: program {dprog}, {sname}, size <= 0x{size:X}; "
                         f"uses here {here}" + (f", elsewhere {', '.join(other[:6])}" if other else ""))
            for d in declarations(name, text, self.headers):
                lines.append(f"    declared: {d}")
        rel = os.path.relpath(self.paths[key], REPO)
        what = "Globals" if self.kind == "data" else "Functions"
        return (f"Unit: {rel} (program {prog})\n\n## {what} to name ({len(self.owned[key])})\n\n"
                + "\n".join(lines) + f"\n\n## The unit\n\n```c\n{text}\n```\n")

    def request(self, keys, model, effort, system):
        """One request for a group of units: one unit, or the copies of one
        piece of code in several programs, named together."""
        blocks = [self.unit_block(k) for k in keys]
        if len(keys) > 1:
            what = {"data": "global", "func": "function", "unit": "unit"}[self.kind]
            head = (f"These {len(keys)} units are copies of the same code, one in each "
                    "program (each program links its own copy; the copies may differ a "
                    f"little). A {what} and its counterpart in another copy are the same "
                    f"{what} in each program: give them the same name, the PsyQ "
                    f"library's own name where you know it. Name every {what} listed, in "
                    "every unit.\n\n")
            user = head + "\n".join(f"# Copy {i + 1}\n\n{b}" for i, b in enumerate(blocks))
        else:
            user = blocks[0]
        params = {"model": model, "max_tokens": 32000 if len(keys) == 1 else 64000,
                  "system": system, "messages": [{"role": "user", "content": user}]}
        if effort:
            params["output_config"] = {"effort": effort}
        # The Batch API takes ^[a-zA-Z0-9_-]{1,64}$ as an id.
        cid = "__".join(f"{p}-{u}" for p, u in keys)
        if len(cid) > 64:
            cid = cid[:55] + "-" + hashlib.sha1(cid.encode()).hexdigest()[:8]
        return {"custom_id": cid, "params": params}

    def system(self):
        rules = open(PROMPT).read()
        names = ", ".join(sorted(self.names))
        return [{"type": "text",
                 "text": rules + "\n## Names already in the tree\n\n" + names + "\n",
                 "cache_control": {"type": "ephemeral"}}]


def estimate(req, model, batch, n=None):
    """Rough dollars: 3.2 characters a token in, thinking and answer out
    (n names asked; by default the `- D_` lines counted)."""
    chars = len(req["params"]["system"][0]["text"]) + len(req["params"]["messages"][0]["content"])
    if n is None:
        n = req["params"]["messages"][0]["content"].count("\n- D_")
    usage = {"input_tokens": chars / 3.2, "output_tokens": 6000 + 120 * n}
    return llmcost.cost(model, usage, batch)


# ---------------------------------------------------------------- fields

FIELD_WHOLE_LINES = 120     # a longer function is shown in excerpts
FIELD_CONTEXT = 6           # lines around each use in an excerpt
FIELD_GROUP_BYTES = 60000   # small structs share a request up to this much text
FIELD_SMALL = 3             # a struct with this many fields or fewer is small


class FieldTree:
    """For --kind field: the struct fields still named after their offset
    (`f1C`, `pad56`) that the C uses, by struct. A key is (program, struct);
    what is asked is `Struct.field` (a dotted path for a field of a nested
    anonymous record)."""
    kind = "field"

    def __init__(self, index=None):
        self.index = index or structs.FieldIndex(structs.c_files(drafts=False), (REF,))
        ix = self.index
        self.owned = collections.defaultdict(list)
        self.fkeys = {}            # (program, "Struct.path") -> field key
        self.recs = {}             # (program, struct) -> Rec
        self.unused = 0            # placeholders nothing reads or writes
        self.units = []
        self.undefined = []
        self.idents = set()
        for key, f in sorted(ix.fields.items()):
            rec = f.record
            name = structs.record_name(rec)
            if not structs.PLACEHOLDER.match(f.name) or name is None \
                    or not rec.key[0].startswith(("include/", "src/")) \
                    or rec.key[0].startswith("include/psyq/"):
                continue
            if not ix.refs.get(key):
                self.unused += 1
                continue
            prog = structs.program_of(rec.key[0])
            k = (prog, name)
            self.recs[k] = rec
            self.owned[k].append(f"{name}.{f.path}")
            self.fkeys[(prog, f"{name}.{f.path}")] = key
        self.text = {k: self.struct_block(k) for k in self.owned}

    # -- what a request shows

    def source(self, file):
        if not hasattr(self, "_src"):
            self._src = {}
        if file not in self._src:
            with open(os.path.join(REPO, file), encoding="latin-1") as f:
                self._src[file] = f.read()
        return self._src[file]

    def definition(self, rec):
        """The struct's definition with the comment above it."""
        src = self.source(rec.key[0])
        start = src.rfind("\n", 0, rec.begin) + 1
        end = src.find("\n", rec.end)
        end = len(src) if end < 0 else end
        lines = src[:start].split("\n")[:-1]
        above = []
        while lines and (lines[-1].strip().startswith(("/*", "*", "//")) or
                         lines[-1].rstrip().endswith("*/")):
            above.insert(0, lines.pop())
        return "\n".join(above + [src[start:end]])

    def layout(self, prog, name):
        if not hasattr(self, "_layouts"):
            self._layouts = {}
        if prog not in self._layouts:
            names = sorted({n for (p, n) in self.owned if p == prog})
            self._layouts[prog] = structs.probe_layouts(
                "".join(f'#include "{h}"\n' for h in structs.HEADERS[prog]),
                [n for n in names if self.recs[(prog, n)].key[0].startswith("include/")
                 and self.recs[(prog, n)].names[0] == n])
        return self._layouts[prog].get(structs.canon(name))

    def field_line(self, k, asked):
        """`- Struct.f1C: int, +0x1C; read 3, written 1, in fn (unit), ...`"""
        key = self.fkeys[(k[0], asked)]
        f = self.index.fields[key]
        lay = self.layout(*k)
        off = next((x.offset for x in lay.fields if x.path == f.path), None) if lay else None
        refs = self.index.refs[key]
        how = collections.Counter(r.how for r in refs)
        where = collections.Counter((r.func, r.unit) for r in refs if r.func)
        return (f"- {asked}: {f.type}" + (f", +0x{off:X}" if off is not None else "")
                + "; " + ", ".join(f"{h} {n}" for h, n in sorted(how.items()))
                + "; in " + ", ".join(f"{fn} ({u})" for (fn, u), _ in where.most_common(8))
                + (f" and {len(where) - 8} more" if len(where) > 8 else ""))

    def function_text(self, unit, func, lines_used, whole=True):
        """A function's source, or excerpts around the lines that use the
        fields when it is long."""
        span = self.index.funcs.get((unit, func))
        if span is None:
            return None
        src = self.source(unit)
        first = src.count("\n", 0, span[0]) + 1
        body = src[src.rfind("\n", 0, span[0]) + 1:span[1] + 1].split("\n")
        if whole and len(body) <= FIELD_WHOLE_LINES:
            return "\n".join(body)
        keep = {0, len(body) - 1}
        for ln in lines_used:
            for i in range(ln - first - FIELD_CONTEXT, ln - first + FIELD_CONTEXT + 1):
                if 0 <= i < len(body):
                    keep.add(i)
        out, last = [], -1
        for i in sorted(keep):
            if i != last + 1:
                out.append("    ...")
            out.append(body[i])
            last = i
        return "\n".join(out)

    def struct_block(self, k, whole=True):
        prog, name = k
        rec = self.recs[k]
        lay = self.layout(prog, name)
        size = f", 0x{lay.size:X} bytes" if lay else ""
        out = [f"## Struct {name} ({rec.key[0]}, program {prog}{size})", "",
               "```c", self.definition(rec), "```", ""]
        decls = []
        for h in sorted(glob.glob(os.path.join(REPO, "include", "**", "*.h"), recursive=True)):
            if "/psyq/" in h:
                continue
            for line in self.source(os.path.relpath(h, REPO)).splitlines():
                if re.search(r"\b%s\b" % re.escape(name), line) and line.rstrip().endswith(";") \
                        and not line.startswith((" ", "\t", "}", "typedef")):
                    decls.append(line.strip())
        if decls:
            out += ["Declared with this type:", ""] + [f"    {d}" for d in decls[:12]] + [""]
        out += [f"Fields to name ({len(self.owned[k])}):", ""]
        out += [self.field_line(k, a) for a in self.owned[k]] + [""]
        uses = collections.defaultdict(set)      # (unit, func) -> lines
        for a in self.owned[k]:
            for r in self.index.refs[self.fkeys[(prog, a)]]:
                if r.func:
                    uses[(r.unit, r.func)].add(structs.line_of(*r.exp))
        out += [f"### The functions that use them ({len(uses)})", ""]
        for (unit, func), lines in sorted(uses.items()):
            text = self.function_text(unit, func, lines, whole)
            if text:
                out += [f"{func} ({unit}):", "", "```c", text, "```", ""]
        return "\n".join(out)

    # -- requests

    def select(self, args):
        keys = sorted(self.owned, key=lambda k: (k[0], self.recs[k].key))
        if getattr(args, "structs", None):
            want = args.structs.split(",")
            got = [k for k in keys if k[1] in want or f"{k[0]}/{k[1]}" in want]
            missing = [w for w in want if not any(w in (k[1], f"{k[0]}/{k[1]}") for k in got)]
            if missing:
                sys.exit(f"no placeholder fields to name in: {', '.join(missing)}")
            keys = got
        elif not getattr(args, "all", True):
            sys.exit("name --structs or --all")
        groups, small = [], []
        for k in keys:
            if len(self.owned[k]) <= FIELD_SMALL and len(self.text[k]) < FIELD_GROUP_BYTES // 2:
                if small and (small[-1][0][0] != k[0] or
                              sum(len(self.text[x]) for x in small[-1]) + len(self.text[k]) > FIELD_GROUP_BYTES):
                    groups.append(small.pop())
                if not small:
                    small.append([])
                small[-1].append(k)
            else:
                groups.append([k])
        return groups + small

    def request(self, keys, model, effort, system):
        blocks = []
        for k in keys:
            b = self.text[k]
            if len(b) > 3 * FIELD_GROUP_BYTES:
                b = self.struct_block(k, whole=False)
            blocks.append(b)
        head = (f"Name the placeholder fields of {len(keys)} struct"
                f"{'s' if len(keys) > 1 else ''} of program {keys[0][0]}. "
                "Answer `old` as given (`Struct.f1C`) and `new` as the bare field name.\n\n")
        params = {"model": model, "max_tokens": 32000, "system": system,
                  "messages": [{"role": "user", "content": head + "\n".join(blocks)}]}
        if effort:
            params["output_config"] = {"effort": effort}
        cid = "field__" + "__".join(f"{p}-{n}" for p, n in keys)
        cid = re.sub(r"[^a-zA-Z0-9_-]", "_", cid)
        if len(cid) > 64:
            cid = cid[:55] + "-" + hashlib.sha1(cid.encode()).hexdigest()[:8]
        return {"custom_id": cid, "params": params}

    def system(self):
        return [{"type": "text", "text": open(PROMPT).read(),
                 "cache_control": {"type": "ephemeral"}}]

    # -- answers

    def siblings(self, prog, asked):
        """The other names at the field's level of its struct, as they are now."""
        ix = self.index
        f = ix.fields[self.fkeys[(prog, asked)]]
        return {ix.fields[k].name for k in f.record.fields
                if k != f.key and ix.fields[k].rkey == f.rkey}


def check_field(old, new, grade, asked, seen, tree, taken, macros, program):
    """"ok", or why the answer is not kept, for a field: a lower snake_case
    name no other field of its struct has or is given, and no macro's."""
    verdict = "ok"
    if old not in asked:
        verdict = "not asked"
    elif old in seen:
        verdict = "answered twice"
    elif (program, old) not in tree.fkeys:
        verdict = "no longer a placeholder"
    else:
        struct = old.split(".", 1)[0]
        verdict = structs.check_field_name(new, old.rsplit(".", 1)[-1],
                                           tree.siblings(program, old), macros)
        if verdict == "ok" and (program, struct, new) in taken:
            verdict = f"also proposed for {taken[(program, struct, new)]}"
        elif verdict == "ok" and grade not in GRADES:
            verdict = "no grade"
    seen.add(old)
    if verdict == "ok":
        taken[(program, old.split(".", 1)[0], new)] = old
    return verdict


def make_tree(kind):
    return FieldTree() if kind == "field" else Tree(kind)


# ---------------------------------------------------------------- commands

def select(tree, args):
    """[[key, ...], ...]: the groups of units (or structs) to ask, one
    request each."""
    if tree.kind == "field":
        return tree.select(args)
    keys = sorted(k for k in tree.owned if tree.owned[k])
    by_name = {f"{p}/{u}": (p, u) for p, u, _ in tree.units}

    def parse(spec):
        want = spec.split(",")
        missing = [w for w in want if w not in by_name]
        if missing:
            sys.exit(f"no such unit: {', '.join(missing)}")
        # A copy with nothing left to name is left out of its group.
        got = [by_name[w] for w in want if tree.owned.get(by_name[w])]
        if not got:
            sys.exit(f"nothing to name in: {spec}")
        return got
    groups = [parse(g) for g in getattr(args, "group", None) or []]
    if getattr(args, "units", None):
        groups += [[k] for k in parse(args.units)]
    if not groups:
        if not getattr(args, "all", True):
            sys.exit("name --units, --group or --all")
        groups = [[k] for k in keys]
    return groups


def cmd_plan(args):
    tree = make_tree(args.kind)
    system = tree.system()
    total = 0.0
    groups = select(tree, args)
    for group in groups:
        req = tree.request(group, args.model, args.effort, system)
        usd = estimate(req, args.model, batch=True, n=sum(len(tree.owned[k]) for k in group))
        total += usd
        print(f"{'+'.join(f'{p}/{u}' for p, u in group):<8} "
              f"{sum(len(tree.owned[k]) for k in group):>4} names  "
              f"{len(req['params']['messages'][0]['content']) // 1024:>4} KB  ~${usd:.2f}")
    n = sum(len(v) for v in tree.owned.values())
    if tree.kind == "field":
        n = sum(len(tree.owned[k]) for g in groups for k in g)
        print(f"{n} fields to name in {sum(len(g) for g in groups)} structs, {len(groups)} requests; "
              f"batch estimate ~${total:.2f} ({args.model}); {tree.unused} placeholders "
              "nothing uses (left)")
        return 0
    print(f"{n} to name in {len(tree.owned)} units; batch estimate ~${total:.2f} "
          f"({args.model}); {len(tree.undefined)} address names in C not defined in an ELF")
    return 0


def cmd_submit(args):
    run = os.path.join(args.runs, args.run)
    if os.path.exists(os.path.join(run, "batch.json")):
        sys.exit(f"{run} already submitted")
    tree = make_tree(args.kind)
    system = tree.system()
    groups = select(tree, args)
    reqs = [tree.request(g, args.model, args.effort, system) for g in groups]
    est = sum(estimate(r, args.model, batch=not args.messages,
                       n=sum(len(tree.owned[k]) for k in g)) for r, g in zip(reqs, groups))
    week = llmcost.spent_this_week()
    print(f"{len(reqs)} requests, {sum(len(tree.owned[k]) for g in groups for k in g)} names; "
          f"estimate ${est:.2f}; spent this week (ledger) ${week:.2f}")
    if est > args.budget:
        sys.exit(f"estimate over --budget ${args.budget:.2f}")
    os.makedirs(run, exist_ok=True)
    meta = {r["custom_id"]: {"program": g[0][0], "unit": g[0][1],
                             "label": "+".join(f"{p}/{u}" for p, u in g),
                             "globals": [n for k in g for n in tree.owned[k]]}
            for r, g in zip(reqs, groups)}
    json.dump(meta, open(os.path.join(run, "meta.json"), "w"), indent=1)
    client = llmcost.client(max_retries=6, timeout=900)
    info = {"model": args.model, "kind": args.kind, "mode": "messages" if args.messages else "batch",
            "submitted": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "estimate": est}
    if args.messages:
        def one(r):
            with client.messages.stream(**r["params"]) as s:
                m = s.get_final_message()
            return raw_line(r["custom_id"], m)
        with ThreadPoolExecutor(args.jobs) as ex:
            lines = list(ex.map(one, reqs))
        with open(os.path.join(run, "raw.jsonl"), "w") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")
        info["id"] = None
        json.dump(info, open(os.path.join(run, "batch.json"), "w"), indent=1)
        return finish(run, info)
    b = client.messages.batches.create(requests=reqs)
    info["id"] = b.id
    json.dump(info, open(os.path.join(run, "batch.json"), "w"), indent=1)
    print(f"batch {b.id} submitted; tools/llmname.py collect {args.run} [--wait]")
    return 0


def raw_line(custom_id, msg):
    text = "".join(b.text for b in msg.content if b.type == "text")
    u = msg.usage
    usage = {k: getattr(u, k, 0) or 0 for k in ("input_tokens", "output_tokens",
                                                "cache_read_input_tokens",
                                                "cache_creation_input_tokens")}
    return {"custom_id": custom_id, "status": "succeeded", "stop_reason": msg.stop_reason,
            "text": text, "usage": usage}


def cmd_collect(args):
    run = os.path.join(args.runs, args.run)
    info = json.load(open(os.path.join(run, "batch.json")))
    if info.get("collected"):
        if args.recheck:
            return finish(run, info, record=False)
        print(f"already collected: {run}/names.txt (--recheck to check it again)")
        return 0
    if info["mode"] == "batch":
        client = llmcost.client(max_retries=6)
        while True:
            b = client.messages.batches.retrieve(info["id"])
            if b.processing_status == "ended" or not args.wait:
                break
            time.sleep(60)
        c = b.request_counts
        if b.processing_status != "ended":
            print(f"batch {b.id}: {b.processing_status}, {c.processing} processing, "
                  f"{c.succeeded} done")
            return 0
        with open(os.path.join(run, "raw.jsonl"), "w") as f:
            for res in client.messages.batches.results(b.id):
                if res.result.type == "succeeded":
                    line = raw_line(res.custom_id, res.result.message)
                else:
                    line = {"custom_id": res.custom_id, "status": res.result.type,
                            "error": str(getattr(res.result, "error", ""))[:300]}
                f.write(json.dumps(line) + "\n")
    return finish(run, info)


def parse_answer(text):
    m = re.findall(r"```json\s*(.*?)```", text, re.S)
    body = m[-1] if m else text[text.find("["):text.rfind("]") + 1]
    return json.loads(body)


def check(old, new, grade, asked, seen, idents, taken, program=P.default_program):
    """"ok", or why the answer is not kept; records it in seen and taken.

    A name may repeat across programs (each has its own copy of the SDK, and
    rename.py gives twins one name), not within one: taken is keyed by
    (program, name)."""
    verdict = "ok"
    if old not in asked:
        verdict = "not asked"
    elif old in seen:
        verdict = "answered twice"
    elif (not NEW_NAME.match(new) or ADDRESS_NAME.match(new) or new in C_WORDS
          or ("/" in old and not UNIT_NAME.match(new))):
        verdict = "bad form"
    elif new in idents:
        verdict = "name in use"
    elif (program, new) in taken:
        verdict = f"also proposed for {taken[(program, new)]}"
    elif grade not in GRADES:
        verdict = "no grade"
    seen.add(old)
    if verdict == "ok":
        taken[(program, new)] = old
    return verdict


def finish(run, info, record=True):
    """Check the answers, write the tables, record the cost (once)."""
    kind = info.get("kind", "data")
    tree_names = make_tree(kind)
    macros = structs.macro_names() if kind == "field" else set()
    with open(os.path.join(run, "meta.json")) as f:
        meta = json.load(f)
    with open(os.path.join(run, "raw.jsonl")) as f:
        raws = f.read().splitlines()
    taken = {}
    results, usd, failed = [], 0.0, []
    for line in raws:
        raw = json.loads(line)
        if raw["status"] != "succeeded":
            failed.append(f"{raw['custom_id']}: {raw['status']} {raw.get('error', '')}")
            continue
        usd += llmcost.cost(info["model"], raw["usage"], batch=info["mode"] == "batch")
        m = meta[raw["custom_id"]]
        label = m.get("label", f"{m['program']}/{m['unit']}")
        asked = set(m["globals"])
        try:
            answers = parse_answer(raw["text"])
        except (ValueError, json.JSONDecodeError) as e:
            failed.append(f"{raw['custom_id']}: unreadable answer ({e}; stop {raw['stop_reason']})")
            continue
        seen = set()
        for a in answers:
            old, new = a.get("old", ""), a.get("new", "")
            grade = str(a.get("grade", "")).upper()
            if kind == "field":
                prog = m["program"]
                verdict = check_field(old, new, grade, asked, seen, tree_names, taken,
                                      macros, prog)
                results.append({"unit": label, "program": prog, "old": old,
                                "new": new, "grade": grade, "why": a.get("why", ""),
                                "verdict": verdict})
                continue
            prog = tree_names.defs[old][0] if old in tree_names.defs else m["program"]
            if "/" in old:       # --kind unit: `program/unit`
                prog = old.split("/", 1)[0]
            verdict = check(old, new, grade, asked, seen, tree_names.idents, taken, prog)
            results.append({"unit": label, "program": prog, "old": old,
                            "new": new, "grade": grade, "why": a.get("why", ""),
                            "verdict": verdict})
        for old in sorted(asked - seen):
            results.append({"unit": label, "old": old,
                            "verdict": "not answered"})
    with open(os.path.join(run, "results.jsonl"), "w") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")
    keep = [r for r in results if r["verdict"] == "ok" and r["grade"] in ("CERTAIN", "LIKELY")]
    rest = [r for r in results if r not in keep]
    with open(os.path.join(run, "names.txt"), "w") as f:
        for r in keep:
            why = r["why"].replace("#", "").replace("\n", " ")
            old = r["old"].split("/")[-1]
            if kind == "field":      # `program Struct field new` for structs.py rename-field
                old = old.replace(".", " ", 1)
            f.write(f"{r['program']} {old} {r['new']}  # {r['grade']}: {why}\n")
    with open(os.path.join(run, "unsure.txt"), "w") as f:
        for r in rest:
            f.write(f"{r.get('program', '-')} {r['old']} {r.get('new', '-')}  "
                    f"# {r.get('grade', '-')} [{r['verdict']}]: {r.get('why', '')}\n")
    count = collections.Counter(r["verdict"] if r["verdict"] != "ok" else r["grade"] for r in results)
    progs = "+".join(sorted({u.split("/")[0] for m in meta.values()
                             for u in m.get("label", m["program"] + "/").split("+")}))
    if record and not info.get("collected"):
        units = sum(len(m.get("label", "x").split("+")) for m in meta.values())
        llmcost.record(info["model"], progs,
                        f"{units} {'structs' if kind == 'field' else 'units'}",
                        f"{len(keep)} of {len(results)} names", usd,
                        note=f"llmname {info['mode']} {info.get('id') or ''} {os.path.basename(run)}".strip())
    info["collected"] = True
    info["usd"] = round(usd, 4)
    with open(os.path.join(run, "batch.json"), "w") as f:
        json.dump(info, f, indent=1)
    print(f"{len(keep)} names to apply in {run}/names.txt; "
          + ", ".join(f"{k} {v}" for k, v in count.most_common()) + f"; ${usd:.2f}")
    for line in failed:
        print("failed:", line)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "submit", "collect"):
        p = sub.add_parser(name)
        p.add_argument("--runs", default=default_runs(), help="where runs are kept")
        if name in ("plan", "submit"):
            p.add_argument("--units", help="program/unit,... (default for plan: all)")
            p.add_argument("--group", action="append",
                           help="program/unit,... copies of one piece of code, named in one request")
            p.add_argument("--model", default=DEFAULT_MODEL)
            p.add_argument("--effort", help="low | medium | high | xhigh | max")
            p.add_argument("--kind", choices=("data", "func", "unit", "field"), default="data",
                           help="name globals (D_), functions (func_), units (C files "
                                "named by offset) or struct fields (f1C)")
            p.add_argument("--structs", help="with --kind field: Struct,... or program/Struct,...")
        if name != "plan":
            p.add_argument("run", help="run name (a directory under --runs)")
    sp = sub.choices["submit"]
    sp.add_argument("--all", action="store_true", help="every unit with globals to name")
    sp.add_argument("--budget", type=float, default=5.0, help="refuse an estimate above this")
    sp.add_argument("--messages", action="store_true", help="Messages API at full price, now")
    sp.add_argument("-j", "--jobs", type=int, default=4, help="parallel requests with --messages")
    sub.choices["collect"].add_argument("--wait", action="store_true", help="poll until it ends")
    sub.choices["collect"].add_argument("--recheck", action="store_true",
                                        help="check a collected run again (after a tree change)")
    args = ap.parse_args(argv)
    return {"plan": cmd_plan, "submit": cmd_submit, "collect": cmd_collect}[args.cmd](args)


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
