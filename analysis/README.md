# Unit-boundary analysis scripts

Run the executable scripts from the game root with the game’s virtual
environment active. Use `tools/analysis/<script>.py --help` to inspect
arguments. Check which scripts assume Ace Combat 2 before using their
results for another game.

One-off scripts written while splitting Ace Combat 2's dat00 into
translation units (Bellissima's docs/dat00.md). They are kept as a starting
point for finding the remaining boundaries and for the next game, not
maintained as tools. **Written for Ace Combat 2; adapt**: `units.py`,
`between.py`, `gpmode.py`, `entries.py` and the one-off scripts (`solve.py`,
`chunks.py`, `refs.py`, `refs2.py`, `rotrans.py`, `gp*.py`) have that game's
addresses, unit names, file names and paths in their code. `units.py` and
`romap.py` need only `make` to have run; the older ones assume intermediate
files and paths of the layout they were written for.

The rest read the game from `stagecoach.toml` like the tools: `romap.py`,
`inlines.py`, `regions.py` (but its `dat` command), `biosnames.py` and
`psyqsig.py`.

- `units.py` — the solver to use now: every same-unit and different-unit
  constraint from the linked ELF and the image, the places left for each
  boundary, and with `--plan` the stretches of jump tables a C file can own
  and the boundary after each. `--bss` adds `.bss` statics, `--data` the
  assumption that initialised data is local to its users' unit.
- `between.py` — for each file marked *between* in `config/usa/dat00.yaml`:
  the positions its boundaries can take and what rules each out (`.bss`
  included; `--data` for initialised data), and the calls between it and its
  neighbours. `gpmode.py` lists the small variables reached both with `$gp`
  and with a plain `lui` load or store, by unit (`--all` for every one).
- `inlines.py` — the functions nothing calls and the later functions that
  hold the body of each: an `inline` function keeps a standing copy and is
  expanded only in its own translation unit, so such a pair is one object
  (`--all` for every function's body; a row is a lead until the build
  agrees). `between.py` prints the rows that cross a between file's edge.
  Tests: `tools/tests/test_inlines.py`.
- `romap.py` — a program's read-only data in address order: tables, strings and
  constants with the functions that use each.
- `solve.py`, `chunks.py` — combine the per-unit constraints (statics in
  `.sbss` in link order, one copy of each literal per unit, jump tables last
  in a unit's read-only data under -G) into the possible boundary positions.
- `refs.py`, `refs2.py`, `rotrans.py` — which functions reference which
  read-only data.
- `gpops.py`, `gpruns.py`, `gpruns2.py`, `gpaddu.py` — where `$gp`-relative
  accesses occur and of what kind, to find the -G units.
- `entries.py` — not about units: the data entries of `ACE2.DAT` as packs
  (parts, TIM packs and where their images go in VRAM) and a count of
  `jr $ra` words, the evidence for `docs/disc.md`, "The data entries".

- `regions.py` — the other releases against the reference build
  (Bellissima's `docs/regions.md`): file hashes, program headers and crt0
  values, relocation-masked function shapes aligned per program (`funcs`,
  `table`), and (`dat`, Ace Combat 2 only) the `ACE2.DAT` entries that
  differ. Needs `make` (for the reference release's ELFs) and each release
  extracted with `tools/extract.py --region <tag>`. `tools/regionmap.py` and
  `tools/datac.py` use its `Build` and `compare`. Tests:
  `tools/tests/test_regions.py`.

Kept and maintained, for naming the SDK (`docs/workflow.md`, "Naming a
function"):

- `biosnames.py` — names the BIOS call stubs from their vector and function
  number, as a `tools/rename.py --table` file.
- `psyqsig.py` — matches the PsyQ library signatures (kept outside the
  repository, `$PSYQ_SIGS`) against a program and writes a rename table;
  `--versions` counts matches per SDK release.
