# Stagecoach

Tools and a reference for matching decompilation of PlayStation games built
with GCC 2.7.2 and Sony's ASPSX assembler.

Stagecoach is developed alongside the
[Ace Combat 2 decompilation](https://github.com/phoenix-nagase/bellissima),
where it is the `tools/` submodule. The method and the compiler reference
apply to any game built with the same toolchain; some tables (program names,
load addresses, the `ACE2.DAT` archive) are still specific to Ace Combat 2.

The tools and documentation were written with Anthropic's Claude models
under human direction.

## Setup

Add it as a submodule at `tools/` and run everything from the game
repository's root:

```sh
git submodule add https://github.com/phoenix-nagase/stagecoach.git tools
bash tools/get_toolchain.sh   # GCC 2.7.2 from source, maspsx, decomp-permuter
```

Building the compiler needs `clang` on macOS or Docker on Linux; the build
needs GNU binutils for `mipsel-linux-gnu`. The game repository provides a
`.venv/` with splat, spimdisasm and rabbitizer, a splat-based `Makefile`,
`config/<region>/` (splat configuration, symbol files, `gp.ld`), and
`src/` and `include/` per program. `asm/`, `build/` and `disc/` are
generated locally.

## Tools

Every tool prints its usage with `--help`; the docstring at the top of each
file describes it in full.

| Area | Tools |
|---|---|
| Build | `get_toolchain.sh` (compiler and assemblers), `extract.py` (programs from a disc image), `psxdisc.py`, `ace2dat.py`, `mkexe.py`, `psxexe.py`, `verify.py` (compare with retail), `ungpopt.py`, `bininc.py` (a binary object's bytes as a generated initialiser list) |
| Comparing | `trycc.py` (compile one function and diff it against retail), `asmdiff.py`, `showfn.py`, `ccasm.sh` |
| Compiler internals | `ccdump.py` (cc1's RTL dumps, read for a difference), `permute.py` (decomp-permuter with the unit's flags), `volsearch.py` |
| Drafting | `autodraft.py` (m2c drafts that already match), `idioms.py`, `families.py`, `siblings.py`, `twins.py` (shared functions across programs), `funcsig.py`, `ghidra.py` |
| Integrating | `integrate.py` (place matches, building after each), `rehome.py`, `batch.py` (what to convert next) |
| Names and types | `rename.py`, `renameunit.py`, `structs.py` (raw offsets to struct fields, field renames by type), `dataref.py`, `decls.py` (where each declaration belongs) |
| Data | `datac.py` (a unit's data as C definitions with initialisers, from the image), `datacheck.sh` (the checks after each unit) |
| Releases | `regionmap.py` (another release's configuration from the reference one), `allregions.sh` (split and build every release) |
| Progress | `progress.py` (`make progress`), `objdiff_report.py` (objdiff report format, for progress trackers), `tags.py` (compiler-steering forms and their lint), `stubs.py` (assembly stubs against the parked list), `checkdrafts.py` (drafts that no longer compile) |
| Language models | `llmloop.py` (a model converts functions, with compiler feedback each round), `llmname.py` (names and struct fields from a model, by batch), `llmcost.py` (prices, keys and an optional spending ledger) |
| Publishing | `audit.py` (a repository's tracked files hold no disassembly, game data, keys or private names; run before every push and in CI) |
| Analysis | `analysis/`: PsyQ signatures, BIOS call names, unit boundaries |

## Documentation

- [`docs/workflow.md`](docs/workflow.md): converting a function from
  assembly to matching C, verifying and naming it.
- [`docs/matching/`](docs/matching/README.md): how GCC 2.7.2 decides the code
  it emits, filed by compiler pass, with a symptom index.
- [`docs/toolchain.md`](docs/toolchain.md): compiler and assembler versions
  and flags, with the evidence for each.
- [`docs/tags.md`](docs/tags.md): the comment tags that mark forms which only
  steer the compiler.
- [`docs/lessons.md`](docs/lessons.md): what a new PlayStation decompilation
  can start from.

## Tests

```sh
python3 -m unittest discover -s tests -p "test_*.py"
```

From a game repository, use `-s tools/tests`. No game data is needed; tests
that need `clang` or the built compiler skip without it, and the check of the
game's parked list skips where there is no `drafts/parked.txt`.

## Licence

MIT ([`LICENSE`](LICENSE)), except `patches/gcc-2.6.3-psx-macos.sh`, which is
adapted from [old-gcc](https://github.com/decompals/old-gcc)'s build script
and follows its terms. maspsx, decomp-permuter, the compiler and m2c are
fetched separately and keep their own licences.
