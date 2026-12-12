#!/usr/bin/env python3
"""Check a repository's tracked files before they are pushed.

    tools/audit.py                 # the repository in the current directory
    tools/audit.py . tools         # the game repository and this submodule

Every file `git ls-files` lists is read from the working tree (a submodule is
a repository of its own: name it separately). Fails (exit 1), naming
file:line, on:

- disassembly: a .s, .S or .asm file, a `glabel` line, or a line in splat's
  listing form (`/* offset vram word */ insn`);
- a listing: LISTING_RUN or more consecutive lines (of a document, a script,
  a text file, or the comments of C and config files) that each start with
  a MIPS instruction, unless a person has read that exact text and recorded
  its hash under [[reviewed_listing]] in the repository's `.audit.toml` (the
  failure prints the hash). An instruction quoted inside a sentence is not a
  listing: the notes on the compiler quote short fragments on purpose;
- a binary file (game data, an image) that `.audit.toml` does not list under
  `binary_allow`;
- a secret: an API key or a private key block;
- a private name: a home directory path (`/Users/`), an email address, the
  private archive's name (the account name phoenix-nagase is fine), or a
  file of the private workflow (its notes, ledger and landing scripts),
  which does not exist in a public checkout;
- a relative markdown link whose target does not exist in the checkout;
- a term of the maintainer's own private list (below), in a file or in a
  commit;
- a commit not yet on any remote (`git log HEAD --not --remotes`) whose
  author or committer email is not a no-reply address
  (`...@users.noreply.github.com`, `noreply@...`), or whose message holds
  an email that is not one, a home directory path or a private term.

**Private terms.** Names that must never be published but cannot be
listed in a public file (a real name, a host name, private repositories
and folders) are read, one per line, from `$AUDIT_PRIVATE_TERMS`, by default
`~/.config/stagecoach/private-terms.txt`; `#` starts a comment, and a term
matches case-insensitively as a whole word. The file stays local: a
finding names the term by its line in the file, not by its text. Without
the file (in CI) only the built-in terms are checked.

`.audit.toml` at the repository's root can allow a term in named files:

    [[allow]]
    terms = ["asm-listing"]          # a term's name as printed, or "*"
    files = ["tests/test_showfn.py"] # fnmatch patterns, repository-relative
    reason = "..."

The configuration file itself is not checked. Warning, which never fails: names that contain "Phoenix" inside a longer word
(a class name, for example).
"""
import argparse
import fnmatch
import os
import re
import subprocess
import sys

CONFIG = ".audit.toml"

# (name, regex). The name is what [[allow]] terms refer to.
TERMS = [
    ("/Users/", re.compile(r"/Users/")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("Phoenix", re.compile(r"\bphoenix\b(?!-nagase)", re.I)),
    ("api-key", re.compile(r"\bsk-(?:ant|or)-[A-Za-z0-9_-]{16,}")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    # The private workflow's files: a public text that names one points at
    # something its readers do not have.
    ("workflow", re.compile(r"orchestration\.md|api-runs|apirun|apispend|phoenix-workflow"
                            r"|\bland\.sh\b|\bworktree\.sh\b|first-function\.md|practice\.md"
                            r"|decomp\.?me\b|decompme", re.I)),
]
PHOENIX_IN_NAME = re.compile(r"\w*phoenix\w*", re.I)
EMAIL = TERMS[1][1]
NOREPLY = re.compile(r"(?:@users\.noreply\.github\.com|^noreply@[\w.-]+)$", re.I)
PRIVATE_TERMS = os.path.join("~", ".config", "stagecoach", "private-terms.txt")


def private_terms(path=None):
    """[(line number, compiled regex)] of the maintainer's private list."""
    path = os.path.expanduser(path or os.environ.get("AUDIT_PRIVATE_TERMS") or PRIVATE_TERMS)
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            term = line.split("#", 1)[0].strip()
            if term:
                out.append((n, re.compile(r"(?<!\w)%s(?!\w)" % re.escape(term), re.I)))
    return out

ASM_EXT = (".s", ".S", ".asm")
GLABEL = re.compile(r"^\s*glabel\s+\S")
SPLAT_LINE = re.compile(r"/\*\s*[0-9A-Fa-f]+\s+[0-9A-Fa-f]{8}\s+[0-9A-Fa-f]{8}\s*\*/\s*\S")

REG = r"(?:zero|at|v[01]|a[0-3]|t[0-9]|s[0-8]|k[01]|gp|sp|fp|ra)\b"
MNEMONICS = ("addiu addu subu addi add sub lui ori andi xori and or xor nor sll srl sra sllv srlv "
             "srav slt slti sltu sltiu lw lh lhu lb lbu sw sh sb lwl lwr swl swr beq bne beqz "
             "bnez blez bgtz bltz bgez beql bnel jr jalr mult multu div divu mflo mfhi mtlo mthi "
             "move li la negu neg mfc0 mtc0 mfc2 mtc2 cfc2 ctc2 lwc2 swc2").split()
# An instruction: a mnemonic and a register written `$v0`, or `v0,` (objdump's
# and the notes' form; the comma keeps prose such as "or at least" out), or a
# jump to a label.
INSN = re.compile(r"\b(?:%s)\s+(?:\$(?:%s|[0-9]{1,2}\b)|%s\s*,)" % ("|".join(MNEMONICS), REG, REG)
                  + r"|\b(?:jr|jalr|mflo|mfhi)\s+\$?" + REG
                  + r"|\b(?:jal|j|b)\s+(?:\.L|func_|D_)\w+")
# A line that is an instruction rather than a sentence mentioning one: after
# a comment marker, a list dash, a label and an opening backtick, the line
# starts with one.
INSN_LINE = re.compile(r"^\s*(?:(?:#|//|/\*|\*|-|>)\s*)*(?:[\w.$]+:\s*)?`?(?:%s)" % INSN.pattern)
LISTING_RUN = 3
LINK = re.compile(r"!?\[(?:[^\]\\]|\\.)*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")


class Finding:
    def __init__(self, path, line, what):
        self.path, self.line, self.what = path, line, what

    def __str__(self):
        return "%s:%d: %s" % (self.path, self.line, self.what) if self.line else \
            "%s: %s" % (self.path, self.what)


def load_config(repo):
    p = os.path.join(repo, CONFIG)
    if not os.path.exists(p):
        return {}
    import tomllib
    with open(p, "rb") as f:
        return tomllib.load(f)


def listing_hash(lines):
    """Hash of a run of listing lines, as recorded in .audit.toml: sha1 of
    the stripped lines joined by newlines, first 12 hex digits."""
    import hashlib
    return hashlib.sha1("\n".join(l.strip() for l in lines).encode()).hexdigest()[:12]


def comment_lines(rel, lines):
    """Indexes of the lines a listing scan looks at: all of a document, a
    script or a text file; the comment lines of C and of config files."""
    ext = os.path.splitext(rel)[1]
    if ext in (".c", ".h", ".inc"):
        return [i for i, l in enumerate(lines)
                if "/*" in l or "//" in l or l.lstrip().startswith("*")]
    if ext in (".yaml", ".yml", ".toml", ".ld", ".mk") or os.path.basename(rel) == "Makefile":
        return [i for i, l in enumerate(lines) if "#" in l]
    return range(len(lines))


def listing_runs(rel, lines):
    """[(first index, last index)] of runs of LISTING_RUN or more consecutive
    scanned lines that each start with an instruction."""
    runs, cur = [], []
    scanned = set(comment_lines(rel, lines))
    for i, l in enumerate(lines):
        if i in scanned and INSN_LINE.search(l):
            cur.append(i)
            continue
        if len(cur) >= LISTING_RUN:
            runs.append((cur[0], cur[-1]))
        cur = []
    if len(cur) >= LISTING_RUN:
        runs.append((cur[0], cur[-1]))
    return runs


def reviewed(config, rel, h):
    return any(r.get("hash") == h and r.get("file") == rel
               for r in config.get("reviewed_listing", []))


def allowed(config, rel, term):
    for a in config.get("allow", []):
        if (term in a.get("terms", []) or "*" in a.get("terms", [])) and any(
                fnmatch.fnmatchcase(rel, p) for p in a.get("files", [])):
            return True
    return False


def is_binary(data):
    if b"\0" in data[:8192]:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def is_external(link):
    return bool(re.match(r"^[a-z][a-z0-9+.-]*:", link, re.I)) or link.startswith(("#", "/"))


def link_exists(repo, rel, link):
    path = link.split("#", 1)[0].split("?", 1)[0]
    if not path:
        return True
    resolved = os.path.normpath(os.path.join(os.path.dirname(rel), path))
    return not resolved.startswith("..") and os.path.exists(os.path.join(repo, resolved))


def audit_file(config, repo, rel, data, errors, warnings, where=None):
    """Append the findings for one file; `rel` is repository-relative."""
    where = where or rel
    if rel.endswith(ASM_EXT):
        errors.append(Finding(where, 0, "assembly file (%s)" % os.path.splitext(rel)[1]))
    if PHOENIX_IN_NAME.search(rel):
        warnings.append(Finding(where, 0, "path contains 'Phoenix'"))
    if is_binary(data):
        if rel not in config.get("binary_allow", []):
            errors.append(Finding(where, 0, "binary file not allowed by %s" % CONFIG))
        return
    if rel == CONFIG:
        return  # it names what it allows
    lines = data.decode("utf-8").split("\n")
    for i, l in enumerate(lines, 1):
        for name, rx in TERMS:
            m = rx.search(l)
            if m and not allowed(config, rel, name):
                errors.append(Finding(where, i, "private term %r (%s): %s" % (m.group(0), name, l.strip()[:120])))
        for n, rx in config.get("_private", []):
            if rx.search(l):
                errors.append(Finding(where, i, "private term (line %d of the private list)" % n))
        for m in PHOENIX_IN_NAME.finditer(l):
            w = m.group(0)
            if w.lower() != "phoenix" and not w.lower().startswith("phoenix_nagase") \
                    and not allowed(config, rel, "Phoenix"):
                warnings.append(Finding(where, i, "name contains 'Phoenix': %s" % w))
        if (GLABEL.search(l) or SPLAT_LINE.search(l)) and not allowed(config, rel, "asm-listing"):
            errors.append(Finding(where, i, "assembly listing line: %s" % l.strip()[:120]))
        if rel.endswith(".md"):
            for m in LINK.finditer(l):
                link = m.group(1)
                if not is_external(link) and not link_exists(repo, rel, link):
                    errors.append(Finding(where, i, "link target missing: %s" % link))
    if allowed(config, rel, "asm-listing"):
        return
    for a, b in listing_runs(rel, lines):
        h = listing_hash(lines[a:b + 1])
        if not reviewed(config, rel, h):
            errors.append(Finding(where, a + 1, "listing of %d instruction lines (to %d), not reviewed; "
                                  "if it is not game code, record hash %s under [[reviewed_listing]] in %s"
                                  % (b - a + 1, b + 1, h, CONFIG)))


def tracked(repo):
    """Repository-relative paths of the tracked regular files (no submodules)."""
    r = subprocess.run(["git", "-C", repo, "ls-files", "-z", "-s"], capture_output=True, check=True)
    out = []
    for e in r.stdout.decode().split("\0"):
        if not e:
            continue
        meta, path = e.split("\t", 1)
        if meta.split()[0] != "160000":
            out.append(path)
    return sorted(out)


def unpushed_commits(repo):
    """[(sha, author email, committer email, message)] of the commits on
    HEAD that no remote-tracking branch has."""
    r = subprocess.run(["git", "-C", repo, "log", "HEAD", "--not", "--remotes",
                        "--format=%H%x1f%ae%x1f%ce%x1f%B%x1e"], capture_output=True, text=True)
    if r.returncode:
        return []  # no commits yet
    out = []
    for rec in r.stdout.split("\x1e"):
        rec = rec.strip("\n")
        if rec:
            sha, ae, ce, msg = rec.split("\x1f", 3)
            out.append((sha, ae, ce, msg))
    return out


def audit_commits(repo, private, where):
    """Findings for the commits `git push` would publish."""
    errors = []
    for sha, ae, ce, msg in unpushed_commits(repo):
        at = "%scommit %s" % (where, sha[:10])
        for role, email in (("author", ae), ("committer", ce)):
            if not NOREPLY.search(email):
                errors.append(Finding(at, 0, "%s email %r is not a no-reply address" % (role, email)))
        for i, l in enumerate(msg.split("\n"), 1):
            for m in EMAIL.finditer(l):
                if not NOREPLY.search(m.group(0)):
                    errors.append(Finding(at, i, "email in the message: %s" % m.group(0)))
            if TERMS[0][1].search(l):
                errors.append(Finding(at, i, "home directory path in the message"))
            for n, rx in private:
                if rx.search(l):
                    errors.append(Finding(at, i, "private term in the message (line %d of the private list)" % n))
    return errors


def audit_repo(repo, files=None, private=None):
    """-> (errors, warnings) for the tracked files of `repo` (or `files`)
    and its unpushed commits."""
    config = load_config(repo)
    config["_private"] = private_terms() if private is None else private
    errors, warnings = [], []
    prefix = "" if os.path.abspath(repo) == os.getcwd() else os.path.relpath(repo) + "/"
    for rel in (files if files is not None else tracked(repo)):
        p = os.path.join(repo, rel)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        with open(p, "rb") as f:
            audit_file(config, repo, rel, f.read(), errors, warnings, prefix + rel)
    if files is None:
        errors += audit_commits(repo, config["_private"], prefix)
    return errors, warnings


def report(errors, warnings, out=sys.stdout):
    if warnings:
        print("WARN: names containing 'Phoenix':", file=out)
        for w in warnings:
            print("  " + str(w), file=out)
    for e in errors:
        print("FAIL " + str(e), file=out)
    print("audit: %d failure(s)" % len(errors), file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("repos", nargs="*", default=["."], help="repositories (default: .)")
    args = ap.parse_args(argv)
    errors, warnings = [], []
    for repo in args.repos:
        e, w = audit_repo(repo)
        errors += e
        warnings += w
    report(errors, warnings)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _venv
    _venv.reexec()
    sys.exit(main())
