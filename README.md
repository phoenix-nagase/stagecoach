# Stagecoach

A toolkit and a rule book for matching decompilation of PlayStation games
built with GCC 2.7.2 at `-O2` and Sony's ASPSX assembler: writing C that the
period compiler turns into the exact bytes of a retail executable.

It was written while decompiling *Ace Combat 2*
([Bellissima](https://github.com/phoenix-nagase/bellissima)), and it is used
there as a git submodule at `tools/`. The compiler knowledge in
[`docs/matching/`](docs/matching/README.md) applies to any game built with the
same compiler. The tools are general in what they do but still carry Ace
Combat 2's layout in places (three programs named `main`, `dat00` and `dat01`,
their load addresses, the `ACE2.DAT` archive): taking them to another game
means changing those tables, not the method.

## Tools

Each tool prints its usage with `--help`, and the docstring at the top of
each file explains it in full.

**Toolchain and build**

| Tool | What it does |
|---|---|
| `get_toolchain.sh` | builds GCC 2.7.2 for the PlayStation from source (pinned old-gcc release) and checks out maspsx (unmodified) and decomp-permuter, all inside this directory |
| `extract.py` | extracts the boot executable and the two programs in `ACE2.DAT` from a disc image (`make setup`) |
| `psxdisc.py` | reads files from a raw PlayStation disc image (MODE2/2352 or MODE1/2048) |
| `ace2dat.py` | reads `ACE2.DAT`, Ace Combat 2's bulk archive |
| `psxexe.py` | parses and rebuilds the 2048-byte PS-X EXE header |
| `mkexe.py` | wraps a linked flat binary in a PS-X EXE header |
| `ungpopt.py` | puts function bodies back in place after the compiler defers them under a non-zero `-G` |
| `verify.py` | compares the rebuilt images with the retail ones (`make`, `make diff`) |
| `progress.py` | counts the functions in C, by number and by bytes, and the named ones, then what is left: functions to convert, data to name, raw offsets and address-named structs, steering tags, other releases (`make progress`) |
| `objdiff_report.py` | writes progress as an objdiff report for trackers (decmp.dev, ByteMatch), counted as splat and objdiff projects do: a unit per C file, a function matched once it is C or marked `HASM` (assembly that was never C), data matched once a C file owns it |

**Comparing a candidate with retail**

| Tool | What it does |
|---|---|
| `trycc.py` | compiles one C file with a unit's flags and diffs one function against the retail image, word by word |
| `asmdiff.py` | retail and candidate assembly side by side, aligned |
| `showfn.sh`, `showfn.py` | a function's assembly, one instruction per line with its address, and its size and unit |
| `ccasm.sh` | the period compiler's assembly for a candidate |

**Compiler dumps**

| Tool | What it does |
|---|---|
| `ccdump.py` | compiles a candidate with cc1's RTL dumps and prints the parts that explain a difference: allocation order, conflicts, scheduling priorities |
| `permute.py` | runs decomp-permuter on a draft that is close, with the unit's flags, for any release (`--region`) |
| `volsearch.py` | finds which globals a function must treat as `volatile` to match |

**Drafting and integrating**

| Tool | What it does |
|---|---|
| `autodraft.py` | drafts functions from their assembly with m2c and keeps the ones that already match |
| `idioms.py` | converts functions whose assembly matches an unambiguous C idiom |
| `families.py` | groups functions by instruction shape, to find families worth converting together |
| `siblings.py` | ranks the functions already in C that look most like one still in assembly |
| `twins.py` | finds a function's twin in another program, and carries names and C across |
| `funcsig.py` | recovers signatures from how each function uses the calling convention |
| `dataref.py` | profiles how each data symbol is accessed, and proposes structs for strided records |
| `decls.py` | counts the declarations in each `variables.h` by how many files use them: one (can move to that file with its data), several (stays in a header), or none |
| `structs.py` | maps the record offsets in C already written, rewrites them to struct fields keeping only what compiles the same, and finds structs defined twice |
| `ghidra.py` | Ghidra's decompilation of a program, as a second reading next to m2c; `ghidra/` holds its scripts |
| `integrate.py` | puts matched candidates into their units, headers and symbol files, building after each group and undoing a group that breaks the image |
| `rehome.py` | moves each function into the C file of the unit that contains it |
| `rename.py` | renames a symbol everywhere, and in its twins in the other programs |
| `renameunit.py` | renames a unit (a C file splat named after its offset) in the source, every release's splat config, the Makefile and the docs |
| `batch.py` | lists the next functions to convert |
| `tags.py` | lists the comment tags that mark compiler-steering forms, and lints for untagged ones |

**Analysis**

| Tool | What it does |
|---|---|
| `analysis/psyqsig.py` | names SDK functions from the PsyQ library signatures |
| `analysis/biosnames.py` | names BIOS call stubs from their vector and function number |
| `analysis/units.py`, `analysis/romap.py` | find translation-unit boundaries and the read-only data each unit owns |
| `analysis/` (others) | one-off scripts kept as a starting point; see [`analysis/README.md`](analysis/README.md) |

`ctx.c` holds the declarations a draft is given, and `_venv.py` re-runs a
tool under the game repository's virtual environment.

## Using it in a game repository

Add it as a submodule at `tools/` and run everything from the game
repository's root:

```sh
git submodule add https://github.com/phoenix-nagase/stagecoach.git tools
bash tools/get_toolchain.sh          # or `make toolchain`
```

The tools find the game repository as the parent of their own directory and
expect its layout:

- `.venv/`: a Python virtual environment with the game's `requirements.txt`
  (splat, spimdisasm, rabbitizer); tools re-run themselves under it.
- `Makefile`: the build, which the tools call with `make` and whose
  per-unit settings (the `SDATA_G` overrides, `EXPAND_DIV`, `SYNTAX_CHECK`)
  they read.
- `config/<region>/`: the splat configurations, the symbol files
  (`symbol_addrs.txt`, `symbol_addrs.<program>.txt`) and `gp.ld`;
  `config/tags_allow.txt` for the tag lint.
- `src/`, `src/<program>/`: one C file per unit, with `INCLUDE_ASM` stubs for
  the functions still in assembly; `include/`, `include/<program>/`: the
  headers, including each program's `functions.h`, `variables.h` and
  `structs.h`.
- `asm/<region>/` from `make split`, `build/<region>/` from `make`, and
  `disc/<region>/` from `make setup`: generated locally, never committed.
- `docs/executable.md`, `docs/dat00.md`, `docs/dat01.md`: each program's own
  document, which `rename.py` also updates.

Inside this directory, `get_toolchain.sh` creates `toolchain/`,
`src-old-gcc/`, `maspsx/` and `decomp-permuter/`. `autodraft.py` also needs
[m2c](https://github.com/matt-kempster/m2c) cloned at `m2c/`, and `ghidra.py`
a Ghidra installation. Building the compiler needs `clang` on macOS and
Docker on Linux (old-gcc's build); the build itself needs GNU binutils for
`mipsel-linux-gnu`.

## Documentation

- [`docs/workflow.md`](docs/workflow.md): converting a function from stub to
  matched C, verifying it, naming it, and choosing the next one.
- [`docs/toolchain.md`](docs/toolchain.md): the compiler and assembler
  versions, every flag, and the evidence for each.
- [`docs/matching/README.md`](docs/matching/README.md): the rule book. Why a
  candidate differs from retail, filed by the compiler pass that decides it,
  with a symptom index and a cheap-first checklist:

  | File | Covers |
  |---|---|
  | [`sched.md`](docs/matching/sched.md) | the two scheduling passes: priorities, raises, ties |
  | [`alias.md`](docs/matching/alias.md) | which memory accesses may pass which |
  | [`cse.md`](docs/matching/cse.md) | cse, cse2 and combine: addresses kept or recomputed, copies |
  | [`loop.md`](docs/matching/loop.md) | loop optimisation: hoisting, induction variables, goto loops |
  | [`local-alloc.md`](docs/matching/local-alloc.md) | block-local register allocation |
  | [`global-alloc.md`](docs/matching/global-alloc.md) | cross-block register allocation |
  | [`jump-reorg.md`](docs/matching/jump-reorg.md) | jump optimisation, cross-jumping, delay slots |
  | [`frontend.md`](docs/matching/frontend.md) | expression forms, types, prototypes, switches, inlines |
  | [`frame.md`](docs/matching/frame.md) | frame size, slot order, spills |
  | [`data.md`](docs/matching/data.md) | declarations, `$gp`, `volatile`, read-only data |
  | [`assembler.md`](docs/matching/assembler.md) | maspsx, the divide check, GTE macros, hand-written code |
  | [`large-functions.md`](docs/matching/large-functions.md) | a method for functions over 1 KB |
  | [`unsolved.md`](docs/matching/unsolved.md) | differences no source form has reproduced yet |

- [`docs/tags.md`](docs/tags.md): the comment tags (`FAKE(..)`, `ALIAS`,
  `PROTO`) that mark forms which only steer the compiler, and the lint.
- [`docs/lessons.md`](docs/lessons.md): what the Ace Combat 2 work had to
  discover, for the next game to start from.

The examples in these documents name Ace Combat 2's functions; the rules are
about the compiler.

## Tests

```sh
python3 -m unittest discover -s tests -p "test_*.py"
```

From a game repository, `-s tools/tests`. The tests need no game data; the
ones that need `clang` or the built compiler skip when it is missing.

## Licence

MIT, see [`LICENSE`](LICENSE). One file follows another project's terms instead:
`patches/gcc-2.6.3-psx-macos.sh` is adapted from
[old-gcc](https://github.com/decompals/old-gcc)'s build script. The tools that
`get_toolchain.sh` downloads (maspsx, decomp-permuter, the compiler) and m2c
are not part of this repository and keep their own licences.
