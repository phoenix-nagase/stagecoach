# Unit-boundary analysis scripts

One-off scripts written while splitting dat00 into translation units
(docs/dat00.md). They are kept as a starting point for finding the remaining
boundaries and for the next game, not maintained as tools. `units.py` and
`romap.py` need only `make` to have run; the older ones assume intermediate
files and paths of the layout they were written for.

- `units.py` — the solver to use now: every same-unit and different-unit
  constraint from the linked ELF and the image, the places left for each
  boundary, and with `--plan` the stretches of jump tables a C file can own
  and the boundary after each. `--bss` adds `.bss` statics, `--data` the
  assumption that initialised data is local to its users' unit.
- `romap.py` — the read-only data in address order: tables, strings and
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

Kept and maintained, for naming the SDK (`docs/workflow.md`, "Naming a
function"):

- `biosnames.py` — names the BIOS call stubs from their vector and function
  number, as a `tools/rename.py --table` file.
- `psyqsig.py` — matches the PsyQ library signatures (kept outside the
  repository, `$PSYQ_SIGS`) against a program and writes a rename table;
  `--versions` counts matches per SDK release.
