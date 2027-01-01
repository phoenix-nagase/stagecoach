#!/usr/bin/env python3
"""Map the USA build's addresses onto another release, and write that
release's configuration from it.

    tools/regionmap.py eur                    # per program: what maps, what does not
    tools/regionmap.py eur --pieces           # the pieces that need a regional variant
    tools/regionmap.py eur --lookup NAME|ADDR # one symbol's address in both builds
    tools/regionmap.py eur --write            # config/eur/: yaml, symbol files, gp.ld

A subsegment start the mapping gets wrong is fixed in
config/<region>/regionmap.txt, which can also name the release's own data
after another release's split (see region_config).

The pieces of both builds are aligned as in tools/analysis/regions.py. Code
maps through the aligned pieces: an address in a piece paired with an
identical one keeps its offset, one in a changed piece is carried through the
instruction alignment. Data maps through the relocated fields of paired
instructions (tools/twins.py's masking): each pair of instructions that reach
an address gives a USA address and its counterpart. A data address no
instruction reaches takes the offset of the nearest reached address below it,
when the nearest above agrees; where they disagree, the bytes decide
(the offset under which the word at the address and its neighbours are equal
in both images), then a pointer to it (a data word an instruction reaches
that holds the address, where the counterpart holds the address under that
offset), and failing that the address is reported as unmapped.
Two equal images (Japan's dat01 and USA's) map every address to itself.

"USA" below is the reference release ([game] reference in stagecoach.toml;
Bellissima's is USA), config/usa/ its configuration.

--write turns config/usa/<program>.yaml into config/<region>/<program>.yaml
by mapping every subsegment's start (and, for a piece of cleared data, its
`vram:` address, and the segment's `bss_size:`), and writes symbol_addrs.<program>.txt for
the release: every symbol of the USA ELF (the names in config/usa's symbol
files with their attributes, and the func_/D_ names the C reaches), at its
address in the release, so the shared C links against the release's split
under the same names. A name the own-symbols section gives (a USA function
the release rewrote, at its own address) wins over the generated one. Reads build/usa/*.elf: run `make` first.

--write also reads splits (asm/<release>/, undefined_syms_auto): this
release's own (the names its assembly functions use; the names it made up,
where a `names-from` name would collide) and the `names-from` release's.
Its output is a function of the checked-out files only when those splits
were made from them: tools/allregions.sh splits each release (and its
`names-from` release) before mapping it; with `names-from` a missing split
is an error.
A made-up name counts at the address it labels, not by its spelling, so a
name an earlier run wrote elsewhere does not hide it (bellissima#55).
"""
import argparse
import bisect
import collections
import difflib
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "analysis"))
sys.path.insert(0, HERE)
import regions  # noqa: E402
import twins  # noqa: E402
import trycc  # noqa: E402

CROSS = "mipsel-linux-gnu-"
SYMFILE = {p.name: p.symbols for p in twins.P.programs.values()}
# The reference release: the one the C is written for, mapped onto the others.
REF = twins.P.reference
OWN_MARKER = "// --- own symbols of this release ---"
# A symbol the generated linker script defines: <program>_DATA_END, and
# <program>_bss_VRAM for the program's cleared (NOLOAD) output section.
LINKER_NAME = re.compile(r"^(%s)_(bss_)?[A-Z_]+$" % "|".join(twins.P.programs))
ADDRESS_NAME = re.compile(r"^(D|func)_[0-9A-Fa-f]{8}$")
SYMLINE = re.compile(r"^\s*([A-Za-z_.$][\w.$]*)\s*=\s*(0x[0-9A-Fa-f]+)\s*;(.*)$")


def elf_symbols(prog):
    """[(addr, name, type, size)] of the USA ELF's global symbols that lie in
    the program's address space (image and cleared data)."""
    elf = os.path.join(REPO, "build", REF, f"{prog}.elf")
    if not os.path.exists(elf):
        sys.exit(f"no {os.path.relpath(elf, REPO)}; run make first")
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
    out = []
    for line in r.stdout.splitlines():
        c = line.split()
        if len(c) < 8 or c[4] != "GLOBAL" or c[3] not in ("FUNC", "OBJECT", "NOTYPE"):
            continue
        name = c[7]
        if name.endswith(".NON_MATCHING") or name.startswith(("_gp", "__")):
            continue
        out.append((int(c[1], 16), name, c[3], int(c[2], 0)))
    return out


def elf_statics(prog):
    """The names of the USA ELF's local data symbols: statics a C file
    defines. Each object reaches its own, so no other release's link needs
    one supplied."""
    elf = os.path.join(REPO, "build", REF, f"{prog}.elf")
    r = subprocess.run([CROSS + "readelf", "-sW", elf], capture_output=True, text=True)
    return static_names(r.stdout)


def asm_static(name, statics, asm):
    """Whether a static the C defines (statics: elf_statics) needs a label
    in this release: its object reaches it, but an assembly function here
    that names it does not see a local symbol (a crt0 that clears from the
    first static of the cleared data), so the linker gets the address."""
    return name in statics and name in asm


def static_names(readelf_symbols):
    out = set()
    for line in readelf_symbols.splitlines():
        c = line.split()
        if len(c) >= 8 and c[4] == "LOCAL" and c[3] in ("OBJECT", "NOTYPE") and c[6].isdigit():
            out.add(c[7])
    return out


def function_offsets(image, text, relocations):
    """Yield aligned candidate byte offsets for one compiled function.

    Pass only the function's bytes and its {byte offset: R_MIPS_* name}
    relative to the start of those bytes. Only linker-owned bits may vary.
    All placements, including duplicates, need a final link and comparison.
    """
    if not text or len(text) % 4:
        raise ValueError("expected a nonempty sequence of MIPS words")
    # Search for the longest run of fixed words before checking each field.
    fixed = []
    start = 0
    for off, kind in sorted(relocations.items()):
        if off % 4 or not 0 <= off < len(text) or kind not in trycc.RELOC_FIELD:
            raise ValueError(f"unsupported relocation {kind} at {off}")
        fixed.append((start, text[start:off]))
        start = off + 4
    fixed.append((start, text[start:]))
    delta, anchor = max(fixed, key=lambda pair: len(pair[1]))
    if not anchor:
        raise ValueError("no fixed instruction to anchor the search")
    pos = image.find(anchor, delta)
    while pos >= 0:
        base = pos - delta
        if base + len(text) > len(image):
            break
        if (base % 4 == 0
                and all(image.startswith(chunk, base + off) for off, chunk in fixed if chunk)
                and all(trycc.reloc_only(image[base+i:base+i+4], text[i:i+4], kind)
                        for i, kind in relocations.items())):
            yield base
        pos = image.find(anchor, pos + 1)


def call_targets(votes):
    """Return unambiguous callees and contested evidence, keyed by source PC.

    A source with several candidates or a target claimed by multiple
    sources needs review even if one pairing has higher weight.
    """
    owners = collections.defaultdict(set)
    for src, targets in votes.items():
        for dest in targets:
            owners[dest].add(src)
    unique, conflicts = {}, {}
    for src, targets in votes.items():
        if len(targets) == 1 and len(owners[next(iter(targets))]) == 1:
            unique[src] = next(iter(targets))
        elif targets:
            conflicts[src] = targets
    return unique, conflicts


class Mapping:
    """USA -> release addresses for one program."""

    def __init__(self, region, prog, base=REF):
        self._init_builds(regions.Build(base, prog), regions.Build(region, prog))

    @classmethod
    def from_builds(cls, reference, target):
        """Align prepared Build objects, e.g. a shared library in a new launcher.

        Use for address lookups only. Configuration generation expects the same
        program in both releases.
        """
        mapping = cls.__new__(cls)
        mapping._init_builds(reference, target)
        return mapping

    def _init_builds(self, reference, target):
        self.region, self.prog = target.region, reference.prog
        self.usa, self.other = reference, target
        self.rows = regions.compare(self.usa, self.other)
        # The same image (Japan's dat01 is USA's): every address maps to itself.
        self.identical = self.usa.load == self.other.load and self.usa.words == self.other.words
        self.code = {}           # usa piece index -> (other piece index, kind)
        for kind, ui, oj, _ in self.rows:
            if ui is not None and oj is not None and kind in ("same", "gp", "changed", "moved"):
                self.code[ui] = (oj, kind)
        self.ustarts = [a for a, _ in self.usa.pieces]
        self._shapes = {}
        self.pairs = collections.defaultdict(collections.Counter)
        self.calls = collections.defaultdict(collections.Counter)
        self._collect()
        self._data_keys = sorted(a for a in self.pairs if not self.in_code(a))

    # --- code ---------------------------------------------------------------

    def in_code(self, a):
        return self.usa.code_start <= a < self.usa.code_end

    def shape(self, build, piece):
        key = (id(build), piece)
        if key not in self._shapes:
            start, size = build.pieces[piece]
            self._shapes[key] = twins.analyse(regions._Shim(build), start, size)
        return self._shapes[key]

    def piece_of(self, a):
        i = bisect.bisect_right(self.ustarts, a) - 1
        if i < 0:
            return None
        start, size = self.usa.pieces[i]
        return i if a < start + size else None

    def align(self, ui, oj):
        """{usa instruction index: other instruction index} for a pair."""
        us, ot = self.shape(self.usa, ui)[0], self.shape(self.other, oj)[0]
        if us == ot:
            return {k: k for k in range(len(us))}
        sm = difflib.SequenceMatcher(None, us, ot, autojunk=False)
        out = {}
        for blk in sm.get_matching_blocks():
            for k in range(blk.size):
                out[blk.a + k] = blk.b + k
        return out

    def code_addr(self, a):
        """The release's address of USA code address a, or None."""
        ui = self.piece_of(a)
        if ui is None or ui not in self.code:
            return None
        oj, kind = self.code[ui]
        ustart = self.usa.pieces[ui][0]
        ostart = self.other.pieces[oj][0]
        if a == ustart:
            return ostart
        k = (a - ustart) // 4
        m = self.align(ui, oj).get(k)
        return None if m is None else ostart + 4 * m + (a - ustart) % 4

    # --- data ---------------------------------------------------------------

    def _collect(self):
        for ui, (oj, kind) in self.code.items():
            m = self.align(ui, oj)
            urel = self.shape(self.usa, ui)[3]
            orel = self.shape(self.other, oj)[3]
            # A changed piece's alignment can pair two different variables;
            # an identical piece's cannot, so its pairs outvote any number of
            # those.
            weight = 1 if kind == "changed" else 1000
            for k, j in m.items():
                if not urel[k] or not orel[j]:
                    continue
                if urel[k][0] == orel[j][0] == "func":
                    self.calls[urel[k][1]][orel[j][1]] += weight
                elif urel[k][0] != "func":
                    self.pairs[urel[k][1]][orel[j][1]] += weight

    def direct(self, a):
        c = self.pairs.get(a)
        return c.most_common(1)[0][0] if c else None

    def bytes_agree(self, a, b, n=4):
        """Words around a (USA) and b (release) equal: n words from each."""
        ua, ob = self.usa, self.other
        if not (ua.load <= a < ua.load + 4 * len(ua.words)) or \
                not (ob.load <= b < ob.load + 4 * len(ob.words)):
            return False
        i, j = (a - ua.load) // 4, (b - ob.load) // 4
        return ua.words[i:i + n] == ob.words[j:j + n]

    def pointed_to(self, a, dl):
        """A word of USA data that an instruction reaches holds a, and its
        counterpart holds a + dl: a table's address in a pointer, where the
        table's own words are code addresses that differ."""
        ua, ob = self.usa, self.other
        if not hasattr(self, "_holders"):
            self._holders = collections.defaultdict(list)
            for i, w in enumerate(ua.words):
                p = ua.load + 4 * i
                if not self.in_code(p):
                    self._holders[w].append(p)
        for p in self._holders.get(a, ()):
            q = self.direct(p)
            if q is None:
                continue
            j = (q - ob.load) // 4
            if 0 <= j < len(ob.words) and ob.words[j] == (a + dl) & 0xFFFFFFFF:
                return True
        return False

    def data_addr(self, a):
        """(address, how) for USA data address a: how is 'direct', 'offset',
        'bytes' or None when unmapped."""
        d = self.direct(a)
        if d is not None:
            return d, "direct"
        keys = self._data_keys
        i = bisect.bisect_left(keys, a)
        below = keys[i - 1] if i > 0 else None
        above = keys[i] if i < len(keys) else None
        deltas = []
        for k in (below, above):
            if k is not None:
                deltas.append(self.direct(k) - k)
        if deltas and all(x == deltas[0] for x in deltas):
            return a + deltas[0], "offset"
        image_end = self.usa.load + 4 * len(self.usa.words)
        if a < image_end:
            for dl in deltas:
                if self.bytes_agree(a & ~3, (a + dl) & ~3):
                    return a + dl, "bytes"
            for dl in deltas:
                if self.pointed_to(a, dl):
                    return a + dl, "pointer"
            return None, None
        # cleared data: no bytes to compare; the offset of the nearer side.
        if below is not None and above is not None:
            near = below if a - below <= above - a else above
            return a + self.direct(near) - near, "nearer"
        return (a + deltas[0], "nearer") if deltas else (None, None)

    def addr(self, a):
        if self.identical:
            return a, "identical"
        if self.in_code(a):
            b = self.code_addr(a)
            return b, ("code" if b is not None else None)
        return self.data_addr(a)


# --- yaml ---------------------------------------------------------------------

# A subsegment, as a list `- [0x98, .rodata, cd_loader]` or a dictionary
# `- {start: 0x22A40, type: .sdata, name: cd_loader, ...}`.
SUBSEG = re.compile(r"^(\s*- (?:\[|\{\s*start:\s*))(0x[0-9A-Fa-f]+)(.*)$")


def region_config(region):
    """config/<region>/regionmap.txt, # comments allowed:
    `subsegment <program> <usa offset> <offset here> [<unit>]` fixes a
    subsegment start the mapping gets wrong (with a unit, only that unit's
    piece: for two USA pieces at one offset, one of them empty there); `names-from <release>` names this release's
    data that USA lacks after that release's split (both built from one C);
    `vram <program> <usa address> <address here>` fixes the address of a
    piece of cleared data (a subsegment with `vram:`);
    `raw <program> <usa offset>` keeps as assembly here a piece of data that
    a C file owns in USA (its definitions are under `#ifdef REGION_USA`,
    tagged REGION(data): docs/workflow.md, "Moving data into C")."""
    out = {"subsegment": {}, "names-from": None, "raw": set(), "vram": {}}
    path = os.path.join(REPO, "config", region, "regionmap.txt")
    if os.path.exists(path):
        for line in open(path):
            c = line.split("#", 1)[0].split()
            if len(c) in (4, 5) and c[0] == "subsegment":
                key = int(c[2], 16) if len(c) == 4 else (int(c[2], 16), c[4])
                out["subsegment"][(c[1], key)] = int(c[3], 16)
            elif len(c) == 2 and c[0] == "names-from":
                out["names-from"] = c[1]
            elif len(c) == 3 and c[0] == "raw":
                out["raw"].add((c[1], int(c[2], 16)))
            elif len(c) == 4 and c[0] == "vram":
                out["vram"][(c[1], int(c[2], 16))] = int(c[3], 16)
    return out


def subsegment_text(prefix, offset, rest, raw=False):
    """A subsegment line with its start moved to `offset`. raw: a C file's
    piece of data (`[.., .data, unit]` or the dictionary form) becomes a raw
    `data` split, which this release assembles from its own image."""
    if raw:
        indent = prefix[:len(prefix) - len(prefix.lstrip())]
        return f"{indent}- [0x{offset:X}, data]\n"
    return f"{prefix}0x{offset:X}{rest}\n"


# The address of a piece of cleared data: `vram: 0x801DEC18` in a dictionary
# subsegment. Such pieces have no bytes in the image, so they all start at
# the offset where the initialised data ends and are told apart by address.
VRAM = re.compile(r"(\bvram:\s*)(0x[0-9A-Fa-f]+)")
BSS_SIZE = re.compile(r"^(\s*bss_size:\s*)(0x[0-9A-Fa-f]+)(.*)$")


def vram_text(rest, usa_start, start, addr):
    """rest (a subsegment line after its start) with its `vram:` mapped.
    usa_start, start: the addresses of the piece's start offset in USA and
    here. A piece whose address is that offset's (the first cleared piece,
    which begins where the data ends) stays so; any other goes through addr,
    which returns the address here or None."""
    m = VRAM.search(rest)
    if not m:
        return rest, None
    a = int(m.group(2), 16)
    b = start if a == usa_start else addr(a)
    if b is None:
        return rest, a
    return rest[:m.start(2)] + f"0x{b:08X}" + rest[m.end(2):], None


def bss_size_here(usa_size, usa_image_end, image_end, addr):
    """A top-level segment's `bss_size` for this release: the cleared data
    runs from the end of the image to the address the end of USA's maps to."""
    end = addr(usa_image_end + usa_size)
    return None if end is None or end < image_end else end - image_end


def subsegment_unit(rest):
    """The unit a subsegment line names (`, .rodata, unit]` or `name: unit`), or None."""
    m = re.search(r"name:\s*([\w.]+)", rest) or re.match(r"\s*,\s*[.\w]+\s*,\s*([\w.]+)\s*\]", rest)
    return m.group(1) if m else None


def subsegment_overrides(region, prog):
    """{USA offset: release offset} for program prog (region_config)."""
    return {off: b for (p, off), b in region_config(region)["subsegment"].items() if p == prog}


# A data label of the split and the address on the line after it: the first
# eight-digit number of its comment (`/* 800BE574 */ .space 0x04`,
# `/* 9F930 800B7930 */ .short 0x0`, a word with its value after them).
DLABEL = re.compile(r"^dlabel (D_[0-9A-F]{8})\b[^\n]*\n\s*/\*([^*]*)\*/", re.M)
DLABEL_BARE = re.compile(r"^dlabel (D_[0-9A-F]{8})\b", re.M)


def need_split(rel, prog):
    """Exit unless release rel has a split of prog: what it labels is not
    known without one, and a guess would make the output depend on the
    checkout."""
    if not os.path.isdir(os.path.join(REPO, "asm", rel, prog)):
        sys.exit(f"no split of {rel}'s {prog} (asm/{rel}/{prog}): run make split REGION={rel} first")


def split_labels(rel, prog):
    """({the D_<address> names the release's last split made up}, {name:
    address} of its symbol file).

    A made-up name labels its own address. The symbol file can give the
    same name another address (this tool writes a `names-from` release's
    name there), and the split then has the name twice: the symbol file's at
    that address, its own at the address in the name. Only the label at its
    own address (or an undefined_syms_auto entry, which gives the address)
    counts, so the result does not depend on what an earlier run wrote.
    Exits when the release has no split (need_split)."""
    need_split(rel, prog)
    known = {}
    path = os.path.join(REPO, "config", rel, SYMFILE[prog])
    if os.path.exists(path):
        for line in open(path):
            m = SYMLINE.match(line)
            if m:
                known[m.group(1)] = int(m.group(2), 16)
    labels = set()
    for path in glob.glob(os.path.join(REPO, "asm", rel, prog, "**", "*.s"), recursive=True):
        text = open(path).read()
        placed = set()
        for m in DLABEL.finditer(text):
            placed.add(m.group(1))
            at = next((t for t in m.group(2).split() if len(t) == 8), None)
            if at is not None and int(at, 16) == int(m.group(1)[2:], 16):
                labels.add(m.group(1))
        # A label with no address after it: by its name alone.
        labels.update(n for n in DLABEL_BARE.findall(text) if n not in placed and n not in known)
    # Cleared data is outside the split: splat lists what the code reaches.
    auto = os.path.join(REPO, "config", rel, f"undefined_syms_auto.{prog}.txt")
    if os.path.exists(auto):
        for name, value in re.findall(r"^(D_[0-9A-F]{8})\s*=\s*(0x[0-9A-Fa-f]+)", open(auto).read(), re.M):
            if int(value, 16) == int(name[2:], 16):
                labels.add(name)
    addrs = set(known.values())
    return {n for n in labels if int(n[2:], 16) not in addrs}, known


def base_names(base, region, prog, problems, taken, named):
    """[(name, address here)] for the data labels the split of release base
    makes up (D_<its address>, not in its symbol file), mapped to this
    release through the two builds' code. taken: the addresses here that
    have a name already; named: the names given already."""
    labels, known = split_labels(base, prog)
    # Addresses here that the split labels: the only ones a name can collide at.
    own, own_known = split_labels(region, prog)
    labelled = {int(n[2:], 16) for n in own} | set(own_known.values())
    fwd = Mapping(region, prog, base=base)
    image_end = fwd.other.load + 4 * len(fwd.other.words)
    rev = None
    out = {}                # address here -> name
    names = set(named)

    def add(name, b):
        if b in taken or b in out or name in names:
            return False
        out[b] = name
        names.add(name)
        return True

    todo = []
    for name in sorted(labels):
        a = int(name[2:], 16)
        if fwd.in_code(a):
            continue        # a label inside a function: the split names its own
        b, how = fwd.addr(a)
        if b is None:
            problems.append(f"{SYMFILE[prog]}: {base}'s {name} unmapped")
        elif b == a:
            pass            # at the same address the split names it so
        elif b in taken:
            pass            # named in this release's own symbols
        elif b >= image_end and a in labelled:
            # Cleared data: splat names every address the code reaches
            # D_<address>, whatever the symbol file says, so this name
            # would be defined twice. Give the variable a name of its own
            # in both releases.
            problems.append(f"{SYMFILE[prog]}: {base}'s {name} (here 0x{b:08X}) "
                            f"collides with this release's own {name}")
        elif add(name, b):
            todo.append(a)
    # A name moved off its address leaves that address here to the split's
    # own D_ name, the same name: name what lies there as base's split does,
    # and so on along the chain.
    while todo:
        f = todo.pop()
        if f in taken or f in out or f not in labelled:
            continue
        if rev is None:
            rev = Mapping(base, prog, base=region)
        if rev.in_code(f) or f >= image_end:
            continue
        g, how = rev.addr(f)
        if g is not None and g != f and add(f"D_{g:08X}", f):
            todo.append(g)
    return [(n, b) for b, n in sorted(out.items())]


def write_yaml(mp, out_dir, problems):
    prog, region = mp.prog, mp.region
    src = os.path.join(REPO, "config", REF, f"{prog}.yaml")
    load = mp.usa.load
    other_end = mp.other.load + 4 * len(mp.other.words)
    lines = []
    prev = None                   # (usa address, release address) of the last start
    fixed = subsegment_overrides(region, prog)
    raws = region_config(region)["raw"]
    vrams = {a: b for (p, a), b in region_config(region)["vram"].items() if p == prog}
    usa_end = load + 4 * len(mp.usa.words)

    def cleared(a):
        return vrams[a] if a in vrams else mp.addr(a)[0]

    for line in open(src):
        m = SUBSEG.match(line)
        size = BSS_SIZE.match(line)
        if size:
            n = bss_size_here(int(size.group(2), 16), usa_end, other_end, cleared)
            if n is None:
                problems.append(f"{prog}.yaml: bss_size unmapped (the end of the cleared data)")
            else:
                line = f"{size.group(1)}0x{n:X}{size.group(3)}\n"
            lines.append(line)
            continue
        if m:
            off = int(m.group(2), 16)
            a = load + off
            if off == 4 * len(mp.usa.words):
                b = other_end
            elif off == 0:
                b = mp.other.load
            elif (off, subsegment_unit(m.group(3))) in fixed:
                b = mp.other.load + fixed[(off, subsegment_unit(m.group(3)))]
            elif off in fixed:
                b = mp.other.load + fixed[off]
            else:
                b, how = mp.addr(a)
                if b is None and prev is not None:
                    # Unmapped (text of its own in this release): it starts
                    # where the subsegment before it ends, that one taken to
                    # be USA's size.
                    b = prev[1] + (a - prev[0])
                    problems.append(f"{prog}.yaml: subsegment 0x{off:X} placed "
                                    f"0x{a - prev[0]:X} after the one before (check it)")
                if b is None:
                    problems.append(f"{prog}.yaml: subsegment 0x{off:X} unmapped")
                    b = a
            prev = (a, b)
            rest, bad = vram_text(m.group(3), a, b, cleared)
            if bad is not None:
                problems.append(f"{prog}.yaml: cleared piece at 0x{bad:08X} unmapped "
                                f"(regionmap.txt: vram {prog} 0x{bad:08X} <address here>)")
            line = subsegment_text(m.group(1), b - mp.other.load, rest,
                                   raw=(prog, off) in raws and "vram:" not in rest)
        else:
            line = line.replace(f"config/{REF}/", f"config/{region}/") \
                       .replace(f"asm/{REF}/", f"asm/{region}/") \
                       .replace(f"build/{REF}", f"build/{region}") \
                       .replace(f"disc/{REF}/", f"disc/{region}/")
            if line.startswith("name:"):
                # The split's name, which carries the release: `name: <game>_<tag>_<program>`.
                line = line.replace(f"_{REF}_", f"_{region}_")
            if line.strip().startswith("asm_path:"):
                # Every function's assembly, not only the stubs': a function
                # this release changes is included by INCLUDE_REGION_ASM,
                # which splat does not look for.
                line += ("  disassemble_all: true\n"
                         "  matchings_path: nonmatchings\n")
            if line.startswith("sha1:"):
                line = f"sha1: {regions.sha1(bytes(mp.other_image()))}\n"
            elif line.strip().startswith("gp_value:"):
                line = re.sub(r"0x[0-9A-Fa-f]+", f"0x{mp.other.gp:08X}", line)
        lines.append(line)
    text = "".join(lines)
    # Comments carry USA addresses; say so once at the top.
    head = (f"# Generated by tools/regionmap.py {region} --write from config/{REF}/{prog}.yaml:\n"
            f"# the same units, their starts mapped to this release. The comments below\n"
            f"# are {REF.upper()}'s and give {REF.upper()} addresses.\n")
    open(os.path.join(out_dir, f"{prog}.yaml"), "w").write(head + text)


def other_image(self):
    import struct
    return struct.pack(f"<{len(self.words)}I", *self.words)


regions.Build.other_image = lambda self: other_image(self)
Mapping.other_image = lambda self: other_image(self.other)


# --- symbols ------------------------------------------------------------------

def usa_symbol_lines(prog):
    """{name: attribute text after the `;`} from config/usa's symbol file."""
    out = {}
    for line in open(os.path.join(REPO, "config", REF, SYMFILE[prog])):
        m = SYMLINE.match(line)
        if m:
            out[m.group(1)] = m.group(3).rstrip()
    return out


_WORDS = None


def c_words():
    """Every identifier in the C sources and headers."""
    global _WORDS
    if _WORDS is None:
        _WORDS = set()
        for pat in ("src/**/*.c", "include/**/*.h"):
            for path in glob.glob(os.path.join(REPO, pat), recursive=True):
                _WORDS.update(re.findall(r"\b[A-Za-z_]\w*\b", open(path, errors="replace").read()))
    return _WORDS


_ASM_WORDS = {}


def asm_words(region, prog):
    """Every name the functions the C still includes as assembly use, in the
    release's last split (any stub of src/, whatever its #if: a few names
    too many at worst)."""
    key = (region, prog)
    if key not in _ASM_WORDS:
        # A release built partly from another's split (an INCLUDE_REGION_ASM
        # of asm/<names-from>/...) uses that split's names too.
        regions = [region] + [r for r in [region_config(region)["names-from"]] if r]
        # Every INCLUDE_ASM stub counts; an INCLUDE_REGION_ASM one only for
        # the release whose split it names, or the result would depend on
        # which old split files a checkout happens to hold.
        stubs = set()
        for path in glob.glob(os.path.join(REPO, "src", "**", "*.c"), recursive=True):
            text = open(path, errors="replace").read()
            stubs.update(re.findall(r"^\s*INCLUDE_ASM\(\s*\"[^\"]*\"\s*,\s*(\w+)\s*\)", text, re.M))
            for folder, name in re.findall(
                    r"^\s*INCLUDE_REGION_ASM\(\s*\"([^\"]*)\"\s*,\s*(\w+)\s*\)", text, re.M):
                parts = folder.split("/")
                if len(parts) > 1 and parts[1] in regions:
                    stubs.add(name)
        words = set()
        for r in regions:
            for path in glob.glob(os.path.join(REPO, "asm", r, prog, "nonmatchings", "**", "*.s"),
                                  recursive=True):
                if os.path.basename(path)[:-2] in stubs:
                    words.update(re.findall(r"\b[A-Za-z_]\w*\b", open(path, errors="replace").read()))
        _ASM_WORDS[key] = words
    return _ASM_WORDS[key]


C_DATA = re.compile(r"^\s*-\s*(?:\[\s*0x[0-9A-Fa-f]+\s*,\s*|\{\s*start:\s*0x[0-9A-Fa-f]+\s*,\s*type:\s*)"
                    r"(\.data|\.sdata|\.rodata)\b")

# A C file's cleared piece: `{start: .., type: .sbss, vram: .., name: unit}`.
C_CLEARED = re.compile(r"^\s*-\s*\{\s*start:\s*0x[0-9A-Fa-f]+\s*,\s*type:\s*\.s?bss\b")

# The same with read-only data: every piece a C file defines.
C_PIECE = re.compile(r"^\s*-\s*(?:\[\s*0x[0-9A-Fa-f]+\s*,\s*|\{\s*start:\s*0x[0-9A-Fa-f]+\s*,\s*type:\s*)"
                     r"(\.data|\.sdata|\.rodata)\b")


def c_data_ranges(prog, region, load, here=False):
    """[(lo, hi, read_only)] USA addresses of the data pieces a C file
    defines (`[off, .data, unit]`, `{start: off, type: .sdata, ...}`,
    `.rodata`, and the cleared `.sbss`/`.bss` by their `vram:`, flagged as
    read-only: cleared_ranges), leaving out those this release keeps raw (regionmap.txt
    `raw`). With here, the release's own addresses, from its own yaml
    (write_yaml's)."""
    offs = []
    cleared = []
    raws = set() if here else region_config(region)["raw"]
    for line in open(os.path.join(REPO, "config", region if here else REF, f"{prog}.yaml")):
        m = SUBSEG.match(line)
        if m:
            off = int(m.group(2), 16)
            v = VRAM.search(line)
            if v:
                cleared.append((int(v.group(2), 16), bool(C_CLEARED.match(line))))
                # The cleared pieces start where the initialised data ends:
                # that offset ends the last data piece.
                offs.append((off, False, False))
                continue
            c = C_DATA.match(line)
            offs.append((off, bool(c) and (prog, off) not in raws, bool(c) and c.group(1) == ".rodata"))
    out = []
    for (off, c, ro), (nxt, _, _) in zip(offs, offs[1:]):
        if c:
            out.append((load + off, load + nxt, ro))
    return out + cleared_ranges(cleared)


def cleared_ranges(cleared):
    """[(lo, hi, True)] for the cleared pieces (`vram:`) a C file defines,
    from [(vram, is_c)] in the yaml's order: each runs to the next piece's
    address (a last one has no end there and is left out). Flagged as
    read-only data is: a name inside one needs a label only where an
    assembly function uses it (an element of a static the C reaches as an
    element)."""
    return [(a, b, True) for (a, c), (b, _) in zip(cleared, cleared[1:]) if c]


def own_labels(own, yaml_lines, load, words):
    """[(address, name)] for the data names of a release's own-symbols
    section that no C source uses and that lie in a `.data`, `.sdata` or
    `.rodata` piece a C file defines there (yaml_lines: the release's own yaml). Such
    a name is an address inside an object of the C (an element of a caption
    table only this release has, a literal) that only a function still
    assembly here reaches; the split no longer writes its label, so the linker is given
    it, as for USA's inner names."""
    offs = []
    for line in yaml_lines:
        m = SUBSEG.match(line)
        if m:
            offs.append((int(m.group(2), 16), bool(C_PIECE.match(line))))
    ranges = [(load + off, load + nxt) for (off, c), (nxt, _) in zip(offs, offs[1:]) if c]
    out = []
    for line in own.splitlines():
        m = SYMLINE.match(line)
        if not m or "type:func" in line or m.group(1) in words:
            continue
        b = int(m.group(2), 16)
        if any(lo <= b < hi for lo, hi in ranges):
            out.append((b, m.group(1)))
    return out


def absolute_funcs(prog, named):
    """[(address, name)] of the names USA's split leaves undefined
    (undefined_funcs_auto: `func_8001CD40 = 0x8001CD40;`, the target of a
    `jal` in data inside the code, such as a library's "Ps" stamp), unless
    the release names them itself. The same bytes here jump to the same
    address, which can fall in read-only data a C file owns: the split then
    puts its label in assembly that is not linked. The value is the address
    either way, so the linker is given it."""
    path = os.path.join(REPO, "config", REF,
                        SYMFILE[prog].replace("symbol_addrs", "undefined_funcs_auto"))
    out = []
    if os.path.exists(path):
        for line in open(path):
            m = re.match(r"^\s*(func_([0-9A-Fa-f]{8}))\s*=\s*0x([0-9A-Fa-f]+)\s*;", line)
            if m and m.group(1) not in named and int(m.group(2), 16) == int(m.group(3), 16):
                out.append((int(m.group(3), 16), m.group(1)))
    return out


def write_symbols(mp, out_dir, problems):
    prog = mp.prog
    attrs = usa_symbol_lines(prog)
    seen = {}
    rows = []
    labels = []
    unmapped = []
    syms = elf_symbols(prog)
    # Names in the symbol file that the ELF lacks (unreferenced) still carry.
    have = {n for _, n, _, _ in syms}
    # A name inside an object the C defines (sky_high_bg_colors, twelve
    # bytes into sky_high_colors) is not in USA's link once nothing there
    # refers to it, and this release's split assembles that piece without
    # linking it: a function still assembly here that refers to it needs the
    # linker to supply it, as a label inside a function.
    c_data = c_data_ranges(prog, mp.region, mp.usa.load)
    statics = elf_statics(prog)
    for line in open(os.path.join(REPO, "config", REF, SYMFILE[prog])):
        m = SYMLINE.match(line)
        if m and m.group(1) not in have:
            syms.append((int(m.group(2), 16), m.group(1), "", 0))
    space_end = mp.usa.end
    other_image_end = mp.other.load + 4 * len(mp.other.words)
    for a, name, typ, size in sorted(syms):
        if not (mp.usa.load <= a < space_end):
            continue
        if re.match(r"^(jtbl|jumptable|L)_?[0-9A-Fa-f]{8}$", name) or LINKER_NAME.match(name):
            continue
        b, how = mp.addr(a)
        if b is None:
            unmapped.append((a, name))
            continue
        if name in seen:
            continue
        seen[name] = b
        if mp.in_code(a) and name not in attrs and not (typ == "FUNC" and size > 0):
            # A label inside a function (USA's undefined_syms_auto gives it
            # as an absolute address). In the symbol file splat would start
            # a function there; the linker gets it instead, if the C uses
            # it. The split's own assembly names it after its address in
            # this release, and that name can be another USA label's.
            if name in c_words():
                labels.append((b, name))
            continue
        attr = attrs.get(name, "")
        if b >= other_image_end and "segment:" not in attr and "absolute" not in attr:
            # Cleared data, outside the split: splat needs the segment named.
            attr = (attr + " " if attr else " // ") + f"segment:{prog}"
        rows.append((b, name, attr, a))
        # In read-only data only the names an assembly function here uses:
        # a string the C writes as a literal has no other user. A static the
        # C defines is placed by the link and needs no label.
        if name not in have and name not in statics and \
                any(lo <= a < hi and (not ro or name in asm_words(mp.region, prog))
                    for lo, hi, ro in c_data):
            labels.append((b, name))
        elif asm_static(name, statics, asm_words(mp.region, prog)):
            labels.append((b, name))
    # Data of this release that USA lacks or leaves unnamed: the names the
    # split of the release named by `names-from` gives it, so that C shared
    # by the two links against either (config/<region>/regionmap.txt).
    base = region_config(mp.region)["names-from"]
    if base:
        taken = {r[0] for r in rows}
        named = {r[1] for r in rows}
        # and those below the own-symbols marker
        path = os.path.join(out_dir, SYMFILE[prog])
        if os.path.exists(path) and OWN_MARKER in open(path).read():
            for line in open(path).read().split(OWN_MARKER, 1)[1].splitlines():
                m = SYMLINE.match(line)
                if m:
                    taken.add(int(m.group(2), 16))
                    named.add(m.group(1))
        for name, b in base_names(base, mp.region, prog, problems, taken, named):
            seg = f" segment:{prog}" if b >= other_image_end else ""
            rows.append((b, name, f" //{seg} {base}'s name", b))
    # One name per address, as splat wants: a name from the symbol file over
    # an address name (USA's undefined_syms_auto keeps a D_ name beside the
    # real one for some variables; nothing uses those).
    best = {}
    for row in rows:
        b, name = row[0], row[1]
        rank = (name not in attrs, bool(ADDRESS_NAME.match(name)), name)
        if b not in best or rank < best[b][0]:
            best[b] = (rank, row)
    dropped = len(rows) - len(best)
    kept = {id(r) for _, r in best.values()}
    for row in rows:
        # A name the C uses that lost its address to another name (USA's
        # rsin_tbl_minus_c00, an address before a table, lands on another
        # variable here): the linker gets it, as a label inside a function.
        if id(row) not in kept and row[1] in c_words() and not mp.in_code(row[3]):
            labels.append((row[0], row[1]))
    rows = sorted(r for _, r in best.values())
    path = os.path.join(out_dir, SYMFILE[prog])
    own = ""
    if os.path.exists(path):
        text = open(path).read()
        if OWN_MARKER in text:
            own = text.split(OWN_MARKER, 1)[1].lstrip("\n")
    # A name the own section gives another address (a USA function that
    # this release rewrote, whose USA twin here is another function) wins.
    own_names = {m.group(1) for m in map(SYMLINE.match, own.splitlines()) if m}
    rows = [r for r in rows if r[1] not in own_names]
    # A name of this release's own (or one `names-from` gives) inside data
    # a C file defines here, which the C does not name (an element of a
    # caption table an assembly function reaches): the split assembles that
    # piece without linking it, so the linker gets the name.
    c_here = c_data_ranges(prog, mp.region, mp.other.load, here=True)
    theirs = [(int(m.group(2), 16), m.group(1)) for m in map(SYMLINE.match, own.splitlines()) if m]
    theirs += [(r[0], r[1]) for r in rows if r[2].endswith("'s name")]
    for b, name in theirs:
        if name not in c_words() and name in asm_words(mp.region, prog) \
                and any(lo <= b < hi for lo, hi, _ in c_here):
            labels.append((b, name))
    labels += absolute_funcs(prog, {r[1] for r in rows} | own_names | {n for _, n in labels})
    yaml_path = os.path.join(out_dir, f"{prog}.yaml")
    if own and os.path.exists(yaml_path):
        labels += own_labels(own, open(yaml_path), mp.other.load, c_words())
    with open(os.path.join(out_dir, SYMFILE[prog]), "w") as f:
        f.write(f"// Symbols of the {mp.region} release's {prog}, under the {REF.upper()} build's names:\n"
                f"// generated by tools/regionmap.py {mp.region} --write from config/{REF}/{SYMFILE[prog]}\n"
                f"// and build/{REF}/{prog}.elf. A name's address (func_/D_ included) is {REF.upper()}'s;\n"
                f"// the value is this release's. Regenerate rather than edit, and add a symbol\n"
                f"// of this release's own below the marker.\n\n")
        for b, name, attr, a in rows:
            f.write(f"{name} = 0x{b:08X};{attr}\n")
        f.write("\n" + OWN_MARKER + "\n" + own)
    lab = SYMFILE[prog].replace("symbol_addrs", "code_labels")
    with open(os.path.join(out_dir, lab), "w") as f:
        f.write(f"/* {REF.upper()} names of labels inside functions, at their address in the {mp.region}\n"
                f" * release: generated by tools/regionmap.py; the Makefile links them with\n"
                f" * undefined_syms_auto. */\n")
        for b, name in sorted(labels):
            f.write(f"{name} = 0x{b:08X};\n")
    for a, name in unmapped:
        problems.append(f"{SYMFILE[prog]}: {name} ({REF} 0x{a:08X}) unmapped")
    return len(rows), len(unmapped)


def write_gp(mp, out_dir):
    with open(os.path.join(out_dir, "gp.ld"), "w") as f:
        f.write(f"/* Small-data anchor: crt0 loads $gp with this value (config/{REF}/gp.ld). */\n"
                f"_gp = 0x{mp.other.gp:08X};\n")


# --- commands -------------------------------------------------------------------

def differing_pieces(mp, names):
    out = []
    for kind, ui, oj, d in mp.rows:
        if kind in ("changed", "gp") or (kind == "only"):
            un = names[ui] if ui is not None else "-"
            ua = mp.usa.pieces[ui] if ui is not None else None
            ob = mp.other.pieces[oj] if oj is not None else None
            out.append((kind, un, ua, ob, d))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("region")
    ap.add_argument("-p", "--prog", choices=regions.PROGRAMS)
    ap.add_argument("--pieces", action="store_true")
    ap.add_argument("--lookup")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    progs = [args.prog] if args.prog else regions.PROGRAMS
    out_dir = os.path.join(REPO, "config", args.region)
    problems = []
    base = region_config(args.region)["names-from"]
    if args.write and base:
        # Checked before anything is written.
        for prog in progs:
            need_split(base, prog)
            need_split(args.region, prog)
    for prog in progs:
        mp = Mapping(args.region, prog)
        if args.lookup:
            syms = elf_symbols(prog)
            for a, name, *_ in syms:
                if name == args.lookup or f"0x{a:08X}".lower() == args.lookup.lower():
                    b, how = mp.addr(a)
                    print(f"{prog} {name} usa 0x{a:08X} -> "
                          + (f"0x{b:08X} ({how})" if b is not None else "unmapped"))
            continue
        funcs = regions.usa_functions(prog)
        names = regions.piece_names(mp.usa, funcs)
        if args.pieces:
            for kind, un, ua, ob, d in differing_pieces(mp, names):
                us = f"0x{ua[0]:08X} {ua[1]:>5}" if ua else "-" + " " * 16
                os_ = f"0x{ob[0]:08X} {ob[1]:>5}" if ob else "-"
                print(f"{prog:<6} {kind:<8} {us}  {os_:<16} {d:>4}  {un}")
            continue
        if args.write:
            os.makedirs(out_dir, exist_ok=True)
            write_yaml(mp, out_dir, problems)
            n, bad = write_symbols(mp, out_dir, problems)
            if twins.P.program(prog).boot:
                write_gp(mp, out_dir)
            print(f"{prog}: {n} symbols written, {bad} unmapped")
            continue
        syms = elf_symbols(prog)
        hows = collections.Counter()
        for a, name, *_ in syms:
            if mp.usa.load <= a < mp.usa.end:
                hows[mp.addr(a)[1]] += 1
        print(f"{prog}: {len(mp.pairs)} data addresses paired; symbols by how mapped: "
              + ", ".join(f"{k}={v}" for k, v in hows.most_common()))
    for p in problems:
        print("  " + p)


if __name__ == "__main__":
    main()
