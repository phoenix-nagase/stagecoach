# Decompiling a function

The goal is a byte-identical rebuild after each change. A function can
still match because its stub includes the original assembly. Check both the
build verdict and how much of the linked code has a C definition. For a
short command sequence see [the agent guide](agents.md).

```sh
make progress
```

The report then lists the rest of the work per program: functions left to
convert (stubs not parked as hand-written assembly or data), data addresses
named, raw offset accesses left in the C and structs still named after an
address, the steering tags (which a clean-up pass brings down), and the state
of each other release with the number of its pieces that need a regional
variant ([regions.md](https://github.com/phoenix-nagase/bellissima/blob/main/docs/regions.md)). `--brief` prints only the per-program lines.

## The loop

`make split` writes a C file for each `c` piece of the split configuration
that has none yet, in which every function is a stub pulling in its own
assembly ([new-game.md](new-game.md), "The split and the build"). Converting a function means replacing its
stub with C and rebuilding.

```
src/boot.c   INCLUDE_ASM(... SetPolyFT3)  ->  void SetPolyFT3(POLY_FT3 *p) { ... }
```

A full rebuild is slower than you want in a tight loop, so write the candidate
in isolation first and diff just that function:

```sh
tools/trycc.py candidate.c 0x801D2A74 20
```

It takes the function's address and size (`tools/showfn.sh --size <func>`
prints them, with the unit) and reports a per-word diff. It uses the unit’s compiler, extra cc1 options, assembler and
small-data threshold from the Makefile, falling back to the project defaults.
Use `--gcc`, `--as` or `-G` to override them. Use `--expand-div` for a unit
that requires the divide-by-zero check.

For the two `ACE2.DAT` programs add `-p dat00` or `-p dat01`.
`tools/showfn.sh func_8005A394`
(`-p dat00` when the name is in more than one program) prints a function
compactly, from the split assembly or, for one already in C, from the built
program; its first line is `# 0x<addr> 0x<size> <program>/<unit>` (the function's own
text, also when it has a jump table).
`tools/ccasm.sh candidate.c 8` prints what a candidate compiles to (the
threshold is given here, and to `asmdiff.py`), and
`tools/asmdiff.py candidate.c <addr> <size> 8 dat00` an aligned diff against
retail whose last line carries the same word count as `trycc.py` (`--diff`
keeps only the differing lines and two around each). Both
`trycc.py` and `asmdiff.py` run maspsx and GNU as as the Makefile does
(`MASPSX_DIR`, `--use-comm-section`, gas at `-G0`), so a candidate reaches a
variable through `$gp` only if it, or a header it includes, declares it a
common (`docs/toolchain.md`,
"Small data and $gp"). Both also run the host-compiler check of the Makefile's
`SYNTAX_CHECK`: an undeclared variable or a wrong pointer type stops them, an
implicit function declaration only prints a warning (cc1 compiles it, but
`make` rejects it, so declare the callee before integrating). When cc1 or
another step crashes they print its signal or exit status and the last lines
of its stderr; `tools/ccasm.sh` hides header warnings from `include/` unless
`--warnings`, and `tools/ccdump.py order` wraps at 160 columns (`--wide`). The tools' own tests run with
`./.venv/bin/python -m unittest discover -s tools/tests -p "test_*.py"`.

## Relocated words

`j` and `jal` encode an absolute target and a global's address is split over a
`lui`/`%lo` pair, so in a standalone object those fields hold only the addend.
`trycc.py` resolves each relocation the way the linker would: the symbol's
address (the program's linked ELF in `build/usa/`, its symbol files, or the
address a `func_`/`D_` name carries) plus the addend, as R_MIPS_26, a HI16/LO16
pair or GPREL16 against the program's `$gp`. A word that resolves to retail's
counts as matching; one that does not is a differing word, printed with the
symbol, the addend and what retail has there:

```
   +24  ac0e838f  0000838f  <-- differs, wrong address: flt_mission_block = 0x800B7F30, retail has 0x800B7F34 (flt_points)
```

So `vec_len_sq_tbl_last[i]` against `vec_len_sq_tbl_last[i - 47]`, or the end symbol of a table
for its start, now fails in `trycc.py` rather than in `make`. What it still
cannot check: references to the candidate's own `.rodata` (jump tables,
strings) or to a `static`, whose place only the link decides. Those stay
masked and the verdict says so: "MATCH except N relocated word(s) left
unchecked (no address for .rodata)". It reads the linked ELF, so run `make`
first after changing what is linked; a stale ELF gives stale addresses.

Two more things it checks because C cannot produce them: retail bytes between
the function's end and the next function (the nop padding after hand-written
library code) are part of the comparison, so such a function reports "size
differs ... padding"; and inline assembly in the function body is noted
("note: the candidate contains inline assembly").

A match in `trycc.py` can still break the image through what the candidate
declares: it is compiled against its own declarations, the unit against the
headers'. If a callee's definition returns `unsigned char` or `unsigned short`
and the candidate declared it `int`, the integrated call gains a
zero-extension; a variable declared with another type indexes differently.
Make the candidate's declarations the ones the unit has.

## Proving the C is load-bearing

A function can appear to match while the build is quietly still using the
assembly — a stub left in place, a name that does not line up. Before believing
a match, change the C so it is deliberately wrong and confirm the build breaks
where you expect:

```sh
make diff
```

A one-character change should move a small, predictable set of bytes. Revert
and confirm the match returns. Both conversions so far were checked this way.

## Converting a switch

A function with a `switch` also produces a jump table, and the table has to
land in the unit's slice of read-only data where the original one was. Before
converting one:

1. Mark the range holding the unit's jump tables as the C file's own
   read-only data in the split configuration (`[offset, .rodata, <file>]`).
   splat then attaches each table to its function's assembly, and the linker
   places the file's read-only section there.
2. Rebuild with the functions still as assembly. A byte-identical result
   proves the placement before any C depends on it.
3. Hand the drafter the read-only data file as an extra input, or it stops at
   the indirect jump:
   `tools/m2c/m2c.py ... func.s asm/usa/<program>/data/<offset>.rodata.s`

The compiler emits the table in `.rdata`; maspsx turns that into `.rodata`, so
it merges with the attached tables in source order.

To prove the table is the compiler's, route one more case value to an existing
body. Exactly one table word should change, in the read-only region, not the
code. Where every value in the range has a body, swap two adjacent case
labels instead: the bodies stay where they are and exactly those two table
words change.

`tools/batch.py` reads the split configuration: a function with a jump table
is listed, marked `switch`, when its unit owns the slice the table is in, and
only under `--all`, marked `needs-jtbl`, when it does not. Splat also labels
`jtbl_` any word a `jr` goes through; where that word is in writable memory
the function is hand-written (the SDK's kernel patches) and is not listed.

How to read a switch's table and range check, and two shapes from dat00's
switches, are in [matching/frontend.md](matching/frontend.md#switch) and
[matching/jump-reorg.md](matching/jump-reorg.md#int-return).

## Two jump tables, two units

A C file can own only one contiguous slice of read-only data: splat accepts
two `.rodata` subsegments for one file but attaches the data of the last only,
and the linker script then places the file's whole `.rodata` at the first.
The compiler also aligns each jump table to 8 bytes from the start of its
object's slice. So a 4-byte zero word just before a table is that padding, and
two tables whose padding only works out from different starting points belong
to different translation units. That, the same strings appearing twice, and
the small-data variables falling into two disjoint sets, split the loader
into `cd_loader.c` and `cd_queue.c`. The alignment alone split `libc_printf.c`: its second
table was 0x23C from the slice's start, so the function it belongs to went to
`libc_sprintf.c`, whose slice starts at that function's own strings.

Where a unit's strings must stay assembly data (they belong to functions
not yet in C, or to several), a slice that starts at the table itself does
no harm: the alignment is then measured from the table. It only works while
the table's address is the same modulo 8 as the object's true start.

The converse is what a C file needs to own tables: a *stretch* of tables
with only padding between them, each a multiple of 8 from the first. That
can be several objects' tables if they line up, and the build is the same
either way, so the units are cut per stretch. Where the boundary between two
stretches is known only to a range, the functions in the range get a file of
their own rather than a guessed side (`docs/dat00.md`, "Units";
`tools/analysis/units.py --plan` lists the stretches).

## Loops and frames

Moved to the matching notes: loop forms and hoisting in
[matching/loop.md](matching/loop.md), frame size and slots in
[matching/frame.md](matching/frame.md), branch layout in
[matching/frontend.md](matching/frontend.md#control-flow). Start from the
symptom index in [matching/README.md](matching/README.md).

## Large functions

Moved to [matching/large-functions.md](matching/large-functions.md).

## Spills and strength reduction

Moved to [matching/frame.md](matching/frame.md#spills) and
[matching/loop.md](matching/loop.md#let-it-reduce).

## An argument copied to another register at entry

Moved to [matching/frontend.md](matching/frontend.md#entry-move).

## Struct members and alias

Moved to [matching/alias.md](matching/alias.md).

## Where a variable is declared

Moved to [matching/local-alloc.md](matching/local-alloc.md#one-per-role).

## Loop bounds and temporaries

Moved to [matching/loop.md](matching/loop.md#bounds).

## Strings and other read-only data

While a unit's read-only data is split out as assembly, C reaches it by name
(`extern char D_801CA930[];`). That is enough to match a function, but a
string written in C as a literal would be emitted a second time. Once every
function that uses a slice is in C, the slice can become the C file's own, as
for a switch: mark it `[offset, .rodata, <file>]` and write the strings as
literals.

The compiler emits a literal into `.rdata` when the first function that uses it
is compiled, aligned to four bytes, and reuses it for later uses, so literals
come out in the order of the functions that first use them. A file-scope
`const char name[] = "..."` is emitted where it is defined; use that for data
still reached by name from a function that is assembly. save_card.c's slice is the
first done this way: its save title is such a definition and the card paths
and save file name are literals.

`tools/datac.py -p <program> <unit> <start> <end> --strings --write` does the
mechanical part for a range that is only strings which that unit's C alone
reaches by name: each name in the C becomes its literal, the header lines go,
and the range becomes the unit's `.rodata` in the yaml, joined to a piece the
unit already has (a jump table after the strings). It compares the other
releases as for data: a string that one of them translates becomes the
region macro that fits (`USA_FRA_GER("TARGET AIR ", " CIBLE AIR ", "  ZIEL AIR ")`
in dat00's `flt_draw`). Without `--write` it lists
the strings with their uses, and it refuses a range that holds anything else
or a string another file uses. The build then says whether the literals come
out in retail's order.

Two things the build can say, both met in dat01:

- **A literal in a data initialiser is emitted where the object is defined.**
  `gpu_driver_tbl`'s first word points to sys.c's version string, which lies
  in the read-only data between the literals of `DumpDispEnv` and
  `ResetGraph`. With the string a literal in the initialiser, the unit's data
  definitions had to move from the top of `libgpu.c` to between those two
  functions (with an `extern` above for the one object earlier functions
  use). `tools/datac.py` puts a unit's data above its first function; when a
  unit is several original files, each file's data belongs where its
  functions start, and such a string shows where.
- **Literals in another order than the function uses them.** dat01's
  `timeout` (the MDEC library's) prints three format strings, and the
  read-only data has the first one last. The compiler expands an inline
  function where it is defined and emits its literals then, so the strings
  that come early belong to an inline helper defined ahead of the function:
  `timeout`'s DMA and status lines, as a `static __inline__` helper it
  calls after its first line, give the same code and retail's order (as
  libcd's alarm helpers, defined before `getintr`, do in `libcd_bios.c`).
  Where no helper fits, leave the strings raw (a unit's piece must be
  contiguous, so the range ends there).

Met in dat00's `70DCC.c`, whose read-only data mixes strings with copied
constants and whose small data mixes literals with variables:

- `--strings --mixed` takes a range that also holds other objects: it
  writes as literals only the symbols the C declares as char arrays and
  lists the rest (an `int` of 4 reads as the string `"\004"`); the yaml is
  then cut by hand.
- **A local array's initialiser** puts its strings first in order and the
  copied table after them; a file-scope table's strings come after it, last
  element first. A forward run of strings followed by a table of pointers to
  them is a local array (`acsel_draw_gauges`' labels), and the struct copy
  from a named table becomes `int xs[7] = { (int)"Power", ... };`.
- **A constant a function copies with `memcpy`** keeps its byte copy only
  while the function sees `extern const char t[];`: defined above the
  function, its alignment is known and the copy shrinks. Declare it at the
  top and define it after the function (where its bytes fall).
- **The same text twice in one unit's range** cannot be two literals (the
  compiler shares them): one of the two tables points to char arrays
  (`char D_800B7698[8] = "ADF-01";`). The arrays are the ones whose copies
  are not interleaved with a table's reversed literals.
- **A table that is 8-aligned from its slice in USA but not in another
  release** marks an object boundary between: the start is the first string
  from which the tables are 8-aligned in every release, and the data that
  only the later functions read starts there too (`80B7C.c`, from
  `debrief_ace_types`' strings).

In a `-G8` unit the compiler writes a function's body, jump table included,
after everything else, so the unit's tables follow all its literals and
constants. `tools/ungpopt.py`, which puts the bodies back between the
assembly stubs, keeps that order by moving the literals to the top of the
file's assembly; until it did, a literal used by a function after one with a
switch came out after the table (dat01's `cd_queue.c`).

The compiler writes no `#NO_APP` before a constant it outputs right after
a top-level `__asm__`, so a constant of the first C function after an
assembly stub follows the stub with nothing marking the end of the stub's
text; `tools/ungpopt.py` takes the compiler's `.rdata` as that end (the
stubs' own read-only data is `.section .rodata`). Until it did, the Japanese
`hud_msg.c`, where the functions before `hud_update` are assembly, had
`hud_update`'s constants after those functions' jump tables.

Where a function is C in USA and assembly in another release, the constants
its C writes as initialised locals are missing from that release's object:
put `INCLUDE_RODATA` of them (splat writes each as its own file under the
function's folder) above its `INCLUDE_REGION_ASM`, as for `death_update` in
dat00's `ai_air.c`. `tools/ungpopt.py` hoists those lines with the literals,
in source order, and the macro include they need ahead of them.

A constant table that a function copies whole into a local, written while
the table was still assembly as a struct copy from a named object (`Blk16 tb
= hud_missile_hit_msgs;`), is a local array with an initialiser: `int tb[4]
= { 13, 14, 17, 18 };` compiles to the same copy, and the constant lands in
the unit's `.rodata` in the order of the functions that use it (dat00's
`hud_msg.c`, `hud_draw.c`). Where the copy is inside a loop the array is
declared in the loop's block; locals get their frame slots in the order
blocks are reached, so locals declared at function scope that only a later
block uses may have to move into that block to keep the frame
(`hud_init_prims`'s `out`, `rot` and `flag`).

Met in the boot module, whose read-only data is all in C:

- **The raw split must be unnamed** (`[start, rodata]`) for `--strings
  --write`, and the tool reads the last build's ELF: after a build that
  failed, do the next range by hand or restore and rebuild first. A label
  splat put inside a string (a `strcpy` of `".."` read at offset 2) makes the
  tool refuse the range; write those literals by hand.
- **An inline function's literals are emitted where it is defined**, not
  where it is inlined. libcd's timeout alarm is used from `CD_sync` on, but
  its two strings precede those of `getintr`, the object's first function:
  the inline function is defined above it. Strings "on both sides" of
  another function's are this, not a second owner.
- **A version string in a table** (`gpu_driver_tbl`, `cd_debug_addrs`,
  libetc's `intr_callbacks`) places the object's `.data` definitions among
  the functions, as above: move the block from the object that holds the
  string to the end of the unit's data down to between the two functions
  whose literals surround the string, and leave `extern` lines above for
  what earlier functions use. The data before it stays at the top (libcd's
  name tables, whose literals come first).
- **A constant a function copies to its frame** (an initialised local array
  or struct: `int xs[6] = { ... }`, `RECT rect = { 0, 0, 640, 511 }`) is an
  unnamed read-only object emitted like a literal. Where a release still has
  the function as an assembly stub that reaches it by name, define it there
  as a file-scope `const` of that name inside the stub's `#if` branch. A
  string splat attributes to the stub's function is in the stub's own file
  and comes with the stub; defining it too is a duplicate symbol.
- **A binary object** (the two compressed title images in the middle of
  boot.c's slice) is defined as an array whose initialiser is
  `#include "assets/<name>.inc"`. The Makefile's `ASSETS` names such objects
  and writes each list into `build/<region>/assets/` with `tools/bininc.py`,
  from the object's pin in that release's symbol file to the next pinned
  address, so the C owns the bytes without their being in the repository,
  and a release whose object differs (the first image outside USA) needs
  only its own pin.

A local array initialised from a string, `char name[21] = "..."`, compiles to
a literal plus a block copy, `lwl`/`lwr` pairs and a final byte. The same
copy from a named object is how to match it before the slice is the file's
own, as with the frame-buffer rectangle in boot.c.

The copy of an initialised local happens at its declaration. Where retail
sets scalars first (`int ret = 0;` in a register before the copy), declare
those first. Where the copy comes after other statements, open a block
there for the array and for the locals declared after it, so that the
frame keeps its order (dat00's `death_chain_blasts`,
`ai_vertical_launch_step`). A table that three functions copy is one
constant only if all three declare it with the same record type (dat00's
zero `V16`); a 12-byte table copied into a 16-byte slot is `int a[3]`.

A `-G8` unit's literals of up to 8 bytes are in its `.sdata`, among its
initialised small variables, in source order: `--strings --section .sdata`
writes them, cutting the raw `data` split as for `.data`. A variable among
them is written by a run without `--strings` on its own range (the yaml
joins the pieces) and its definition moved by hand between the functions
whose literals it falls between (dat00's `pause_cursor`). A string with more
room than its length and the 4-byte alignment give (`"Buy"` in 8 bytes) is a
char array, `char str_buy[8] = "Buy";`, not a literal. Two equal literals
in one unit's range mean two objects: the compiler would share them
(dat00's `536B0.c`, whose second `""` is an array of its own, tagged). An
initialised variable that no unit reaches through `$gp` (`game_state`,
only ever read with `lui`) shows no owner; it goes to the unit whose
`.sdata` it follows.

A table's strings cannot be literals where the table is C for USA only
(`REGION(data)`): the other releases' assembly data names them. Until the
unit is done for every release ("One source for data the releases do not
share") their range stays raw, and a unit's piece can only take the function literals
before or after them (dat00's `title_screens`, `62720`, `menu_select`).
The jump-table alignment above also bounds such a piece: a slice that
cannot start at an offset 8-aligned from its tables is not one object
(dat00's `536B0.c` strings at `0x80018F1C`; `menu_select.c` starts at the
string its USA-only data reads).

### A program's read-only data, unit by unit

Before most of a program is C, its read-only data can already be cut among
the units, so that a function with a switch or a string can be converted
without reaching them by name. `tools/rocut.py -p <program>` lists every
object of the read-only data with its kind (table, string, data), the
functions that form its address in the linked image (C or assembly) and
the units whose data holds it, and the unit that owns it. In order:

1. `tools/rocut.py -p <program> --deferred`: per unit, the literals that
   precede the jump table of an earlier function of the unit. Zero means
   the compiler wrote each function's literals and table in place; more
   means it deferred the bodies, and a literal of such a unit can be
   written in C, in retail's order, only if the build defers them too
   (`docs/toolchain.md`, "The small-data threshold"). Know it before
   promising literals in C.
2. `tools/rocut.py -p <program> --cuts`: the `.rodata` pieces the users
   imply, as split config lines, and what to check. splat's suggested cuts
   fall at the first table with a new alignment, which is not where the
   objects change hands. A table not 8-aligned from its piece's start means
   the piece holds two objects: cut it at the first object of the second,
   or leave that run raw until the boundary is known. An object two units
   use stays raw unless the same unit's objects surround it (one unit
   defines what others use); a "data" object with two users is often a
   literal they share followed by strings only data points to: pin those
   strings in the symbol file and run again.
3. Put the pieces in the split config, `make split`. splat puts an object
   that one stub uses into that stub's file (`.section .rodata` above its
   `glabel`), but writes an object no stub carries only if the C names it
   in an `INCLUDE_RODATA` line.
4. `tools/rocut.py -p <program> --place --write`: the `INCLUDE_RODATA`
   lines for those objects, by address among the stubs' objects, the C's
   definitions and its functions' literals, each before the first function
   that uses it where that keeps the order. A label inside a string (code
   that reads it at an offset) is not an object and gets no line. Then
   `make split` again (splat writes the new files) and `make`.

On Ace Combat 3 this gives the cuts its six programs were given by hand
(but one raw run, which it flags as a table not 8-aligned) and their 130
`INCLUDE_RODATA` lines, and on Ace Combat 2, whose read-only data is all
C, the cuts of its three programs.

## Unused locals

Moved to [matching/frame.md](matching/frame.md#unused-locals). Tag each one
`FAKE(pad)`, and every other form that only steers the compiler with its own
tag: [tags.md](tags.md).

## Splitting a unit

Units are split in the configuration, and each split needs the C moved to
match. Splat creates a file for the new unit with a stub for every function in
its range, including those already converted in the old file, which still holds
their definitions.

```sh
make split && tools/rehome.py && make
```

`tools/rehome.py` moves every function into the file of the unit containing its
address, carrying its comment and any declarations directly above it, drops
stale stubs, including `INCLUDE_RODATA` stubs for data that now belongs to
another unit, and gives the new file the old one's includes, macros and
declarations.
It does all three programs (or the ones named), and where a split leaves a
function used from another file than the one defining it, with no prototype
because the definition used to be above the use, it adds the prototype to
`include/<program>/functions.h`. It handles merges too: splat does not regenerate a file that already exists, so a
unit that absorbs another is missing stubs for what it absorbed, and rehome
adds them in address order and deletes the emptied file. It is idempotent.

What it leaves to move by hand when a unit is cut in two (met splitting three
dat00 files): file-scope `const` definitions between a function's comment and
its body, commons, and `.data` definitions, which stay in the old file; and the
`INCLUDE_RODATA` stubs splat writes into the new file, which go once its
read-only data is C. A raw piece must still be `[start, rodata]` for
`datac.py --strings --write`, and `make split` runs before `make`.

A split made on a branch meets a main whose old file has gone on gaining
functions. Merge with the old file as main has it (the new files come from
the branch) and run `tools/rehome.py`: a function now defined in both places
keeps one definition, main's if they differ, and a function converted on main
since replaces its stub in the new file.

For a C file that already exists, splat only emits assembly for the functions
that file stubs. So when a boundary change creates a function inside an
existing unit — the empty function at `0x801CB60C` appeared when code was found
to start there rather than four bytes later — pin it in `symbol_addrs.txt`, add
its `INCLUDE_ASM` stub to the file yourself in address order, and split again.

Every converted function must have its address in `symbol_addrs.txt`. Splat
stops disassembling a function once it is in C, so it can no longer use it to
find where the function before it ends, and a function that never reaches
`jr $ra` — the BIOS call stubs tail-jump through `$t2` — runs on into its
converted neighbour and defines it twice. When converting a `func_` function,
pin it.

## Rebuild after a fast edit

Make 3.81 (macOS's) compares timestamps at one-second granularity, so an
edit and a rebuild landing in the same second can leave a stale object in
place, or an image linked in the second an object was rebuilt can be kept;
the check that follows then passes or fails on a stale image (three lanes
were fooled so). `tools/stale.py [region ...]` removes the linked files of
a release's build and every object not a whole second newer than its
source (or, for C, than any header); `tools/allregions.sh` runs it before
each release's make, and a game's Makefile can run it when it parses a
goal that verifies and the run is not a dry one (Bellissima's does, so
`make` always relinks, a few seconds; `make -n` changes nothing, as its
Makefile skips it when `$(findstring n,$(firstword -$(MAKEFLAGS)))`). When reverting a
negative test by hand, the pause has to come between the last build and
the revert, not after the revert. If a result looks wrong immediately
after an edit, confirm with `make clean && make` before believing it.

## C a port can compile

The matching C is written for one compiler and one machine, but a native
port can compile the same files with a host compiler against a
reimplemented SDK, if the C keeps to a few forms. Each is a macro with a
matching-build meaning and a host meaning; the game's header defines them
under `PSX_BUILD` (set when `__GNUC__` is 2, as the Makefile defines it),
and none changes the retail image. Bellissima's
[port.md](https://github.com/phoenix-nagase/bellissima/blob/main/docs/port.md)
is the example; its forms:

- `SCRATCHPAD(off)` and `FIXED_RAM(addr)`: the scratchpad and the few fixed
  main-memory addresses, never reached by number. A host defines them as
  buffers. An access through them is not a raw offset
  (`tools/progress.py` does not count it).
- `PART_NAME(type, name, target)`, `PART_ASM_NAME(type, name, "sym",
  target)`, `PART_ASM_NAME_N`: a second name for part of an object, where
  the code only matches when the compiler cannot tell the two are one
  (an `extern type name[]`, or with an assembler name, in the matching
  build; a constant pointer to `target` for a host). Each has an `ALIAS`
  tag ([tags.md](tags.md)); `tools/decls.py` counts it as a declaration,
  `tools/commons.py` defines its symbol with `ALIAS_AT` on the object its
  target names.
- `HARD_REG("$2")`: a local pinned to a register (`__asm__` in the matching
  build, which `tools/tags.py --lint` treats it as).
- `RETURN_UNSET`: a bare `return` in an `int` function (0 for a host).
- `setTagLen(p, n)`: a packet's length and cleared link in one store.
- `intptr_t` for an address computed with integer arithmetic; a pointer is
  never kept in an `int`. A common that holds a pointer is `void *` in
  `commons.c` (`tools/commons.py` writes it so), and an SDK function is
  declared once, in the SDK headers, with the SDK's prototype
  (`tools/funcsig.py --header` leaves those out of `functions.h`).

## When a draft comes out short

Moved to [matching/local-alloc.md](matching/local-alloc.md#short-draft).

## Switch lowering

Switch lowering, signed and unsigned selectors and the shapes that looked
impossible are in [matching/frontend.md](matching/frontend.md#switch).

## Which globals are volatile

Moved to [matching/data.md](matching/data.md#volatile).

## A nop in a branch delay slot

Moved to [matching/jump-reorg.md](matching/jump-reorg.md#int-return) (what an
empty slot means) and
[matching/assembler.md](matching/assembler.md#delay-slots).

## When only the branch sense is wrong

Moved to [matching/frontend.md](matching/frontend.md#control-flow).

## Declarations for callees still in assembly

A converted function usually calls something that has not been converted, which
needs a declaration. Two traps here, both of which cost a broken build:

**The period compiler segfaults instead of reporting errors.** An undeclared
variable, a call with no prototype in scope, or a declaration that conflicts
with a definition: each makes `cc1` 2.7.2 crash, naming a line but not the
cause. So every C file is first checked by the host's `clang` in syntax-only
mode, which says what is actually wrong — `use of undeclared identifier
'cdq_fade_target'` rather than a segfault. That runs as part of the build; set
`SYNTAX_CHECK=` to skip it.

The same holds for a pointer passed where another pointer type or an integer
is expected: `cc1` segfaults on that warning. The check makes both errors
(`-Werror=incompatible-pointer-types -Werror=int-conversion`), so the fix,
a cast or a corrected prototype, is named rather than guessed.

The return type of a callee is part of the caller's code: see
[matching/frontend.md](matching/frontend.md#prototypes).

It also catches a call to a function defined *later* in the same file, which
`cc1` accepts silently as an implicit `int` declaration. That has not changed
any code so far, since the calling convention is the same, but it is the same
class of error, so such functions get a declaration above their first use.

**A function's own assembly stub mentions its name.** Checking whether a
declaration exists by looking for the bare name finds the stub and concludes
one is already there. Look for `extern <type> <name>(` instead.

Also reconcile the declaration when converting a function that something else
already declared: if the declaration said `void` and the definition returns a
value, that is a conflict.

Signatures for these callees come from the registers each call site sets, so
they are provisional until the callee is converted.

The rules from the first dat00 batch (`$gp` and `lui` globals, pass-through
arguments, `$v0` after a call) are in [matching/data.md](matching/data.md#gp) and
[matching/frontend.md](matching/frontend.md#prototypes).

## Where a global is declared

A program's headers of globals are its `variables.h` and, when its shared
declarations are split by subsystem, every other header in its own
directory but `structs.h` and `functions.h` (`include/<program>/hud.h`;
`project.variable_headers`). `variables.h` then declares nothing and only
includes the others, for a tool's probe or a new unit; no tool adds to such
an umbrella. A unit includes the headers whose declarations it uses and
declares what it alone uses itself, after its `#include` lines under the
heading "Used by this file alone; defined in another." (with "(a common in
commons.c)" where a `commons.c` is beside the unit). The tools that add a global's declaration
(`integrate.py`, `twins.py --transplant`, `idioms.py`) follow that, by the
name's users in the program's C files (`tools/decls.py`, `home`):

- one file uses it: declared in that file;
- more than one: `integrate.py` still declares it in the function's own
  file and edits no other unit (its notes name the others and any
  declaration that differs); `--share-globals`, and the other tools, put
  it in the header named for the part of the name before its
  first `_` (`hud_x`: `hud.h`), or the one the project file's
  `[programs.<name>.decl_headers]` gives the name or its longest prefix
  (`wpn = "obj.h"`, `cam_view = "menu.h"`); else the header the users' file
  names give the most of them (`menu_select.c`: `menu.h`), else the one more
  than half of them include, else the program's only header that is not an
  umbrella. When nothing decides (an address name used by unnamed units),
  the tool refuses the candidate, or transplant declares it in the file, and
  says to add a `decl_headers` entry.

Another file that declared the name itself the same way (`extern` or
common alike) gives up its line, with the comment directly above it when
nothing else is under that comment, and includes the header; one that
declared it otherwise keeps its line, and the tool says so. `datac.py`'s
moves (`--write`, `--decls`, `--commons`, `--strings`) read every header of
globals and edit the one a declaration is in, and `decls.py` counts a name
once per program (the `#ifdef`/`#else` variants of one declaration are one
row).

A typedef `integrate.py` adds goes to the program's `structs.h` and a
callee's prototype to its `functions.h`, and the unit then includes that
header if it did not: a unit split with only `common.h` gains `structs.h`
before the program's other headers and `functions.h` after them. The first
entry added to an empty header goes above its `#endif`, keeping the blank
line before it.

## Naming a function

Names live in the program's symbol file (`config/<region>/symbol_addrs.txt`,
`symbol_addrs.dat00.txt`, `symbol_addrs.dat01.txt`), one per line with an
address and a type. splat applies them on the next split, to every call site
and to the assembly file names, so a name is never edited by hand in one
place only. Rename with the tool:

```
tools/rename.py dat00 func_8009DEC4 printf
tools/rename.py --table names.txt          # `program old new` per line, # comments
make split && make                         # or pass --split
```

It rewrites the symbol line (or adds one, in its own section above the
`twins.py` block), every whole-word use in `src/`, `include/`, `docs/`,
`README.md` and any local drafts and their lists, and in the
`config/tags_allow.txt` entries for the files it rewrote and the comments
in the program's `config/<region>/<program>.yaml`, and carries the name to the function's twins in the
other programs (identical code, or the calls agreeing and the sizes equal;
`--no-twins` to skip). An address name is unique to its program and is
rewritten everywhere; a real name can be a function in all three programs,
so renaming one is limited to that program's files and the tool lists what
it left in shared files. The build must stay byte-identical: names do not
reach the image, so a rename that changes bytes means something else moved.

When to name: only when the evidence is certain. For the SDK that is the
BIOS stub's vector and number, a debug string that prints the function's own
name, or a PsyQ signature matched once (below). Game functions are named as
they are understood, with the evidence in a comment. A wrong name is worse
than none: it propagates to every call site and reads as fact.

**Built-in names.** cc1 2.7.2 runs without `-fno-builtin`, so `memcpy`,
`memcmp`, `strcpy`, `strcmp`, `strlen`, `abs`, `labs`, `fabs`, `sqrt`,
`sin`, `cos`, `alloca`, `ffs` and the noreturn `exit` and `abort` are
known to it: a call by one of those names can be expanded or folded where a
call to `func_X` is not. `tools/rename.py` refuses them unless given
`--allow-builtin`, and each one was tested here by building: `strlen`,
`strcmp`, `exit` and `memcpy` (main, dat01) keep the image byte-identical;
GCC warns "conflicting types for built-in function" where the prototype
differs, and then treats it as an ordinary function. `memset` is not a
built-in in this compiler. dat00's game code calls `memcpy` as the built-in
(retail expands those copies inline), so libc's `memcpy` in dat00
(`0x800A2FF0`) keeps its address name: a second, conflicting declaration of
`memcpy` would turn the built-in off for the game code. Note for later
conversions: a call by a built-in name with constant arguments
(`strlen("abc")`) can compile to no call at all, which is what the original
compiler did too.

Tools take a function's address from the symbol file or the assembly, never
from its name (`rename.lookup`), and key anything per function by program as
well as name.

### SDK names from signatures

The SDK is PsyQ 3.7 (`docs/executable.md`, "The SDK release"). Its functions are named from byte signatures of
the library objects, which are not in the repository:

```
git clone --depth 1 https://github.com/lab313ru/psx_psyq_signatures \
    ~/.cache/psx_psyq_signatures          # or set $PSYQ_SIGS
tools/analysis/psyqsig.py --versions main          # objects matched once, per release
tools/analysis/psyqsig.py main dat00 dat01 > sig.txt
tools/rename.py --table sig.txt --no-twins --split
```

`psyqsig.py` names a function only from an object that matches once, with at
least two fixed words that are not `nop` or `jr $ra`, at a label that is a
function start in the linked ELF, where the function is no longer than the
label's stretch of the object (else splat merged it with the code after it),
and where no other match gives a different name or the same name to another
function (a static each object has its own copy of, as libetc's `memclr`).
The rest it prints as comments. A name that disagrees with one given by hand
is reported: the signature's spelling is PsyQ's own, so it wins.

A signature label inside a merged function is a boundary splat did not
find: pin the address in the symbol file and add an `INCLUDE_ASM` line for
it after the merged function's, then split (splat writes assembly only for
the functions a C file lists). That is how `CdStatus` (dat01),
`SetInitPadFlag` (main) and the tails after the `StopCARD2` stubs were
separated.

`tools/analysis/biosnames.py` names the BIOS call stubs
(`li $t2, 0xA0/B0/C0; jr $t2; li $t1, N`) from a table of (vector, number),
for a game whose library version has no signatures.

### Naming a unit

splat names each C file after its offset in the program (`src/dat00/70DCC.c`).
Once a file's subsystem is clear, it takes a name:

```
tools/renameunit.py dat00 70DCC menu_ui --dry-run
tools/renameunit.py --table units.txt --split   # `program old new` per line
```

It moves the file and rewrites the subsegment in every release's splat
config, the Makefile's lists, the `INCLUDE_ASM` paths, and the references in
`src/`, `include/`, `docs/` and `config/` that name the unit unambiguously
(`dat00/70DCC`, `70DCC.c`, and a bare offset name with a letter in it). A
name of digits alone (`3610`) could be a number, so its bare uses are listed
for a hand edit. `--split` re-splits and rebuilds every release; each must
stay byte-identical.

### Naming a struct field

A field recovered from offsets is named after its offset (`f1C`, `pad56`)
until its meaning is clear. Many structs have an `f1C`, so a field is not
renamed by text but by type:

```
tools/structs.py rename-field HudData f38 msg_frames -p dat00 --dry-run
tools/structs.py rename-field --table fields.txt --check   # `program Struct old new` per line
```

It reads every unit (and any local draft) through clang, in each release a
file's `#if`s select, and renames the field where it is declared and at
every member access clang resolves to that declaration, so another
struct's `f38` and a local named `f38` are left alone. Comments inside the
struct's definition that name the old field follow it. An access written
inside a macro body is renamed only if every struct field that macro reaches
gets the same new name; otherwise the rename is refused with the macro's
place. It also refuses a name that is not lower snake_case, looks like a
placeholder, is another field's at the same level of the struct, or is a
macro's. A field of a nested anonymous struct is named by its path
(`in.f4`) when the bare name is ambiguous. Field names never reach the
object code; `--check` runs `tools/allregions.sh --no-map` and undoes the
renames unless all six releases rebuild byte-identical.

### Tracking

`make progress` prints a `named` line per program: the functions whose symbol
is not an address name. The Status table in `README.md` carries the same
count; `tools/progress.py --readme` rewrites it. A conversion does not rename. It
proposes a name for a game function it has understood with a
`// name: <proposed_name>` comment above the definition, with the evidence,
and a naming pass collects those (`grep -rn '// name:' src/`), checks each and
applies them as one `tools/rename.py --table` change while no other branch is
open, since a rename touches every caller.

### Left unnamed in the SDK

What neither the signatures nor the stubs name keeps its address name.
`tools/analysis/psyqsig.py <program> --raw` shows every hit at an address.
The small hand-written pieces with no signature at all (kernel patches,
padding, the libraries' "Ps" stamps) are named from what they do (below).
main has 12 such functions in its SDK range (`0x801D0E20`-`0x801DCB38`),
dat00 15 (`0x8009D5DC`-`0x800AA874`), dat01 7 (`0x8016421C`-`0x8016F938`):

| Program | Address | Best guess | Why not named |
|---|---|---|---|
| main, dat00, dat01 | `0x801DB778`, `0x800A83C0`, `0x8016E290`; `0x801DB970`, `0x800A85B8`, `0x8016E488`; `0x801DBC18`, `0x800A8860`, `0x8016E730` | `memclr` | a static of each of libetc's `INTR`, `INTR_VB` and `INTR_DMA` objects: three functions, one name |
| main | `0x801D6080` | `memset` (libgpu's own copy) | main also has libc's `memset`, which has the name |
| main, dat00, dat01 | `0x801DA304`, `0x800A73DC`, `0x8016C290` | `memcpy` (libcd's ISO9660 object's own copy) | a second `memcpy`, besides libc's |
| dat00 | `0x800A2FF0` | `memcpy` (libc) | the game code uses the built-in `memcpy` (see above) |
| dat00 | `0x800A3DD4` | `SetGeomScreen` | libgte `REG13.OBJ`, one fixed word that is not generic |

Where a signature is ambiguous, the code's use can settle it: `SetVideoMode`
and `GetVideoMode` write and read the same mode word; `SpuInit` calls
`_SpuInit(0)`; the game's one `SpuWrite` caller uploads sound data to SPU
memory; dat01's `StopPAD` is main's; `SpuSetTransferCallback` sets the
callback `_spu_FiDMA` calls; `StSetMask` is called by `StSetStream` with its
start and end frames.

## Other releases

`make REGION=<tag>` builds another release (eur, fra, ger, jpn1, jpn) from the
same source, with the pieces that differ under `#if` on the region macros in
`include/common.h`; `tools/regionmap.py <tag> --write` generates its
`config/<tag>/`. Every change must keep `make` (USA) byte-identical as well as
each configured release. See [regions.md](https://github.com/phoenix-nagase/bellissima/blob/main/docs/regions.md), "Building the European
release" and "Building the Japanese releases".

## Moving data into C

The writable data that splat still emits as a raw split moves into the C file
that owns it, one unit at a time, and each object's declaration leaves the
program's header of globals with it (the rules: `$gp` decides which file may
define a small object, `static` only where a build shows it changes nothing,
shared declarations stay in a header). `tools/datac.py` writes the C; the
build of every release is the proof. dat01 was done this way, and is the
example throughout.

### What to run, for each unit, in link order

```sh
tools/datac.py -p dat01 --owners                  # every data symbol and the units that refer to it
tools/datac.py -p dat01 libapi 0x8016F94C 0x8016F970            # look at the C first
tools/datac.py -p dat01 libapi 0x8016F94C 0x8016F970 --write    # unit file, header, yaml
tools/allregions.sh                               # split and build all six releases
tools/datacheck.sh                                # tests, tag lint, stub rows, the two measures
git commit                                        # one unit per commit
```

1. **Find the unit's range.** Data is in link order, so the units' ranges
   follow the order of their code. `--owners` lists each symbol with the
   units whose objects refer to it; a unit's range starts at the first symbol
   only it (or a later unit) uses and ends where the next unit's begins. A
   symbol that an earlier unit also uses does not move the boundary: units of
   a library read each other's data. Unreferenced words at a boundary usually
   belong to the unit after it (a library object's first words are often a
   table nothing names); each SDK library's eight-byte stamp, `50 73`
   ("Ps"), is the first thing in one of its objects' data, so it marks where
   that object starts (see "When a unit holds several library objects").
2. **Small data of a `-G8` unit** is a separate range, at `$gp`
   (`--section .sdata`): the initialised small variables its code reaches
   through `$gp`, which until then were commons in a header of globals. The zeros
   after them, from the address crt0 clears, are `.sbss` and `.bss` and stay
   a raw split (see "What stays" below).
3. **Read what the tool prints before `--write`.** Every `check:` line is
   something to settle:
   - *an address in the image with no symbol*: a pointer to a string or table
     that only data refers to. `--pins` prints symbol-file lines for them
     (strings named after their text); rename the poor ones, append them to
     `config/usa/symbol_addrs.<program>.txt`, `make split && make`, and run
     the tool again. Until then the pointer is a bare number, which builds
     but is wrong in a release where the target moved. A Shift-JIS string
     (dat00's debug menu labels) gets `// type:u8`, not `type:asciz`: a
     label in a raw read-only split makes splat guess a string there, and
     it re-encodes the half-width katakana bytes (`8E C0` became `ﾀ`), so
     the image no longer rebuilds; as bytes it does.
   - *words of this byte or halfword array are addresses*: the declared type
     is not what the object holds (`char gpu_driver_tbl[]` was a `GpuDriver`,
     a string and fifteen routines). Fix the declaration in its header
     (and the uses, if the type changes them) and run again.
   - *an address inside an object defined here*: a symbol where no object
     can start (see the alignment rule below), or inside a typed object. Its
     declaration stays; the linker script still supplies the address
     (`undefined_syms_auto`). Better, declare the whole object and reach the
     inner address through it: `D_8016F971[c]` became `(ctype_tbl + 1)[c]`,
     the same code.
   - *written as X + 0xN*: an address no symbol is at, in a release-dependent
     place (cleared data). It is written from the symbol below it so that it
     moves with the release; check which object it really points into.
   - *no region macro fits*: see "Values that differ between releases".
4. **`--write`** inserts the definitions above the unit's first function,
   removes each object's line from the header of globals that declares it
   unless another file uses the name (then it stays, as `extern`), and cuts the raw split in
   `config/usa/<program>.yaml`: `[start, .data, unit]`, with a raw `data`
   piece after it for what is left. A `.sdata` piece is written as
   `{start: ..., type: .sdata, name: unit, linker_section_order: .data}`: splat
   groups a linker script by section, and that key keeps the piece where it
   is written, between the raw `data` splits around it. A whole-line comment
   directly above a removed declaration goes above the definition, unless
   it heads a group of declarations some of which stay; the tool names what
   it carried, so check that each comment is about its object alone. The
   raw split must be an unnamed `[start, data]` (the boot module's was
   `data_post`; the name was dropped). A declaration the unit itself holds
   (`check: ... declared in <unit>.c`) gives the type; remove it after
   `--write`, not before, or the tool falls back to words.
5. **`tools/allregions.sh`** runs `make split` and `make` for USA, then
   for eur, fra, ger, jpn1 and jpn, in the order their names depend on, a
   split from the release's checked-in files, `tools/regionmap.py <region>
   --write` (which reads that split), the split again and the build. It must print
   "rebuilds byte-identical" six times. Another release's split writes the
   unit's piece out as `asm/<region>/<program>/data/<unit>.data.s` (it
   disassembles everything); the Makefile leaves those files out of the link,
   since the C supplies the bytes, so a wrong initialiser shows as a mismatch
   in that release.
6. **One-unit commons**: `tools/datac.py -p <program> --commons --write`
   moves every common (`int x;`) that a single unit uses from the program's
   headers of globals into that unit, unchanged, for all units at once. Nothing in the build
   changes; `tools/allregions.sh --no-map` confirms it.
7. **One-unit declarations**: `tools/datac.py -p <program> --decls --write`
   does the same for every declaration, `extern` or common, that a single
   unit uses: once the commons are defined in `commons.c` (or an object in
   another unit's C), the file that defines an object is not one of its
   users (`tools/decls.py`), and the `extern` moves after the user's
   `#include` lines, with the comment above it. A tag comment (`ALIAS`)
   over a group goes with each line that leaves it, so end such a group
   with a blank line first. A declaration under `#if` in the header is
   left for a hand move.

`tools/decls.py` and the data line of `tools/datacheck.sh` show the move:
a unit's `one unit` externs drop by the objects defined, and its bytes move
from the raw split to the C file in the objdiff report.

### When a unit holds several library objects: re-cut it first

A unit's data range has to be one stretch of the link, so a C file that holds
the code of objects whose data is not contiguous (libcd's code split across
`libgpu.c` and `libcd.c`, with libspu's and libetc's objects in `libcd.c`
too) cannot take its data until the code is cut where the objects are. The
library units of all three programs were cut this way (main first, then
dat00 and dat01, which link the same objects):

1. **Object extents.** `tools/analysis/psyqsig.py <program> --objects`
   lists every PsyQ object
   matched once, with its code extent and functions. A unit starts on an
   object's start; objects that call each other's statics, or that one
   library links back to back, can share a unit. Write the evidence (which
   objects, from which function) as a comment above each `c` subsegment, and
   check the starts in every release after `tools/allregions.sh`.
2. **Move the functions.** Change the yaml, `make split`, then
   `tools/rehome.py <program>`: it moves converted functions and stubs (with
   their comments) into the file of the unit that now contains them, carries
   the declarations, macros and static helpers they use, prunes what the old
   file no longer uses, leaves `#if` blocks (one release's code) in place and
   deletes a file only once it holds nothing, data included. Move what
   it leaves (a release's `#ifdef` block) by hand. Per-unit flags follow the
   functions: `DAT00_G0` and `EXPAND_DIV` in the Makefile name the new files
   (only libspu's `_spu_FsetRXXa` needs `--expand-div`; a unit that loses it
   builds 12 bytes short until its flag moves). One commit per program.
3. **Data owners.** Data is linked in object order, so each object's data
   follows the previous object's, in the order of their code. Each library's
   eight-byte "Ps" stamp (`50 73 NN 0C`, `NN` the library: 02 libc, 03
   libcard, 04 libcd, 06 libetc, 07 libgpu, 0x11 libspu) is the first thing
   in the data of one of its objects, so it starts that object's range, not
   ends the one before: libcd's starts BIOS.OBJ's data after SYS.OBJ's
   command table, libetc's starts VSYNC.OBJ's after PAD.OBJ's and libapi's
   pad words, libgpu's starts SYS.OBJ's. Keep the stamp as its own object
   with the comment `/* The library's "Ps" stamp: the first bytes of this
   object's data. */`. Data of an object that no C unit holds stays where
   the link puts it: libgte's InitGeom word after libgpu's data (main) went
   into `libgpu.c`'s range with a comment, and crt0's two words (0x8000, the
   stack size `_start` reads, and 0x800000), linked between libetc's and
   libspu's data in every program, stay a raw `[start, data]` split with a
   yaml comment.
4. **Names across programs.** The same object's data gets the same names in
   main, dat00 and dat01: pin the strings a table points to (libcd's command
   and interrupt names) at the same offsets in each program's symbol file,
   and rename a `D_` the code already uses to the name another program gives
   it (`cd_debug_addrs`, `intr_callbacks`, `_spu_voice_centerNote`).

`tools/datac.py --write` on a range that starts where the unit's piece of
the same section ends extends that piece and its heading comment instead of
adding a second one (libgpu's InitGeom word).

### How the compiler lays out what you define

- Objects are emitted in the order they are defined, each section on its
  own. cc1 puts an array, struct or union on a word boundary whatever its
  element type, and a scalar on a multiple of its size. So a symbol at an
  odd address can only be a `char` scalar, and an array symbol off a word
  boundary is an address inside the object before it (`D_801822D6`, the
  last element of a 24-entry table and the 1 KB after it).
- Zeros between objects are alignment only if the next object's alignment
  accounts for them. `unsigned char CD_pos` followed by three zeros and
  another `unsigned char` on the word boundary means the first object is
  four bytes wide (a `CdlLOC`); the tool writes such bytes as objects of
  their own, `D_<address>`, with a comment, and they are leads for typing.
- An initialiser of zero still goes to `.data` (`int x = 0;`), not to
  `.bss`: this compiler has no `-fzero-initialized-in-bss`.
- An unsized array in the header (`extern int tbl[];`) is given the size the
  next symbol leaves. That can take in words that are another object (the
  two words before `gpu_move_packet_args` belong with it): the bytes are
  right either way, and the true boundaries are a typing question.
- A table of routines the file defines further down needs their prototypes
  above it; the tool writes them from the definitions, and casts a routine
  whose type is not the table's.
- In a `-G8` unit, defining a small variable makes its accesses `$gp`
  whether or not they were: define one only in the unit whose code reaches
  it through `$gp`, and if a `-G8` unit reaches an initialised small
  variable with `lui`, another file defined it.
- The exception is a unit's own `.data`: an object of at most eight bytes
  there (dat00's `flt_str_replay`, six characters) is in `.data` in retail
  and reached with `lui`, but cc1 `-G8` puts a definition that small in
  `.sdata` (the link then fails: "defined in discarded section `.sdata`").
  For an array the answer is the definition without its size,
  `char flt_str_replay[] = { ... };`, which cc1 keeps in `.data`
  ([matching/data.md](matching/data.md#unsized-small)); `tools/datac.py`
  writes that form, with every element listed. Any other small object (a
  scalar, a struct) gets `__attribute__((section(".data")))`, which cc1
  honours and which maspsx then reaches with `lui`, and a `FAKE(section)`
  tag on the line above ([tags.md](tags.md)). Some of these are likely
  elements of a larger object in the original (consecutive pointers read one
  by one); the tag marks them for that question.

### Values that differ between releases

The tool compares every release that is extracted, through
`tools/regionmap.py`'s address mapping: an address that only moved is the
same value, written through its symbol. A value that differs is written with
the macro that fits the pattern (`USA_EUR(u, e)`, `USA_JPN`, `USA_FRG`,
`USA_EUR_JPN`: the `[[region_values]]` of `stagecoach.toml`, defined in
`include/common.h`); one that fits none gets USA's value and a `REGION(data)`
comment naming the others, to be settled with an `#if`. Where the mapping
cannot follow a string that moved (the Japanese releases order the card
messages differently around them), naming it under its USA name in the
release's own-symbols section makes the two values one: the comparison
takes a release's own names before the mapping. dat01 had no such
value: its two builds differ only in addresses.

Where a whole range differs too much for that (translated text tables,
records of another size, objects only some releases have), the unit's data
is still one source for every release; the method is the next section.
`--reference-only` (was `--usa-only`; definitions under `#ifdef REGION_USA /* REGION(data): ... */`,
externs in the `#else`, `raw <program> <USA offset>` in each other release's
`config/<region>/regionmap.txt`) is only a first step that gets USA's bytes
into C: `tools/tags.py --data` lists what is left in that state.

### One source for data the releases do not share

`tools/datac.py -p <program> <unit> --releases` lays the unit's piece out
once per release, each from that release's own image, ELF and view of the
declarations (clang with its `REGION_` macro), and merges the six:

- an object that is the same text everywhere is written once;
- an element that differs gets the region macro that fits, on its own line
  (`USA_FRA_GER_JPN(u, f, g, j)` for a text in the four languages, the
  others as above);
- an object whose shape differs (another size, no macro fits) is written
  once per group of releases under `#if`/`#elif`/`#else`, and an object
  only some releases have is under `#if`; neighbours with the same
  conditions share one `#if`, so a release's captions read as one table per
  language;
- a pointer to a string in the read-only or small data is written as the
  literal (`"..."`, `(int)"..."` in an `int` table), bytes outside ASCII as
  octal escapes: names do not map where the text is translated, and the
  literal is what places the string in the unit's `.rodata`/`.sdata`. A
  target in another unit's C piece stays a name.

The piece of each release is the one at USA's position in its yaml, so the
`raw` line must still be there when the tool runs. `--write` replaces the
unit's `REGION(data)` block with the merged one. Then, by hand:

1. **Read the block against what the code reads.** Objects under a
   `D_<address>` name that differs between two releases are one object:
   give it one name in each release's own-symbols section (or let
   `names-from` do it) and run again. Words with "no symbol: nothing refers
   to these bytes" between named pointers, several one-word `FAKE(section)`
   objects in a row, or tables indexed with the same variable mean one
   array (`char *captions[3][2]`, an eleven-pointer caption table): declare
   it as that in its header, write the uses as elements, run again. The
   literals prove it, see 3.
2. **An object a later unit alone reads is that unit's.** France, Germany
   and Japan have menu captions after 6991C's data that only menu_select
   reads: a `subsegment <program> <USA offset> <offset here>` line starts
   menu_select's piece at them in those releases.
3. **Where the literals land.** cc1 writes an initialiser's literals when
   it writes the object, last element first, object by object in source
   order, and shares equal ones across the file. So the strings of one
   table are in the read-only data in reverse, a run of strings in reverse
   across several "objects" is one array, and a table whose strings lie
   between two functions' literals is defined between those functions:
   move it there (with an `extern` above for earlier users), as for a
   version string. Strings of at most 8 bytes with their NUL go to
   `.sdata` in a `-G8` unit by the same order. An `""` or a short word
   that a table shares with a function of another unit says the two units
   are one object: record it in the yaml (see below), and until the units
   are joined define the table in the unit that holds the literal.
4. **The yaml.** In USA, cut the raw `rodata`/`data` pieces that held the
   table strings into the unit's `.rodata`/`.sdata` (extend the piece it
   has; the rules of "Strings and other read-only data" apply). Remove the
   `raw` line from every release's `regionmap.txt`. A release whose strings
   start elsewhere than the mapping says needs `subsegment` lines; where a
   unit has read-only data in some releases and none in USA, give USA an
   empty piece (`[off, .rodata, unit]` before the piece at the same offset)
   and place it per release with `subsegment <program> <USA offset>
   <offset here> <unit>`: the fifth word limits the line to that unit's
   piece, since two USA pieces share the offset (the directive is tested, but
   no unit has needed it yet).
5. **A release that still has a function of the unit as assembly** names
   the strings and the inner addresses its instructions reach, and the C
   must supply each under that name:
   - an element of a table the C defines, or a literal a C function of
     that release also uses: name the address in the release's
     own-symbols section (under the name the stub's assembly uses; a
     release that includes another's assembly needs that one's names at
     its own addresses). `tools/regionmap.py` writes an own name that no C
     source uses and that lies in a piece a C file defines into
     `code_labels.<program>.txt`, as it does USA's inner names;
   - a string or constant only the stub reaches: define it in the stub's
     `#if` branch, `const char D_x[] = "..."` for the read-only data,
     `char D_x[] = "..."` for a `-G8` unit's small data (up to 8 bytes).
     Do not `INCLUDE_RODATA` splat's file for it unless it holds that
     string alone: the file runs to the next address splat has a name
     for, and carries the table strings in between a second time (the
     image grows by their size);
   - **cc1 names no section for data that follows assembly.** It tracks
     the section it last wrote data to and an `INCLUDE_ASM` changes it
     behind its back, so a definition after a stub lands in `.text` when
     the last data before the stub was in the same section (the image
     keeps its size or grows a little and every later address moves).
     Put such definitions in one run before the first of the stubs, after
     a C function or data of another section (dat00's `menu_select.c`:
     Japan's three save-screen stubs);
   - a string that one revision misspells is two definitions
     (`"CANSEL: "` in the first Japanese release).
6. `tools/allregions.sh`, six times "rebuilds byte-identical"; the tag is
   gone with the block, `tools/tags.py --data` no longer lists the unit.

More that the units after it showed:

- **A literal is deferred in the order it is first met.** The reverse
  order of an initialiser's strings is the reverse of first use, so a
  `""` that the first element holds comes out last however many later
  elements repeat it, and an object whose strings come before another's
  in the read-only data is defined before it, whatever their addresses
  in `.data` suggest: three "tables" in a row (names, their translations,
  button names) showed as three objects that way.
- **Tables among the functions.** A table whose short strings lie
  between two functions' literals in `.sdata` is defined between those
  functions (keycfg's value names, each above the function that draws
  its row); the tables without strings before it in `.data` can stay at
  the top.
- **A small string that is a variable.** Where retail loads the address
  of the same short string twice and the literal makes cc1 keep it in a
  register, or where the strings' order in `.sdata` is not the order of
  use, they are initialised arrays defined at file scope
  (`char s[] = "Button";`), in the order they lie.
- **Constants a function copies** (`rec_times_order`, the marker
  positions): initialised locals of the same type as the copy
  (`Order30 order = { { ... } };`); at most 8 bytes they are in `.sdata`
  among the literals.
- `--releases` prints one size for an array whose length differs between
  releases; correct the others by hand. Declare the caption arrays sized
  per release in the header first, or the next symbol cuts them.
- `names-from` reads the base release's split for names, and the
  release's own for the names that would collide; `tools/allregions.sh`
  splits both from the checked-in files before it maps the release, so the
  symbol file does not depend on the split a checkout last made. Splat
  still leaves old files in `asm/`: remove `asm/` and run
  `tools/allregions.sh` once before the last commit, so that no name
  depends on a stale file.

6991C was done this way first: its three objects turned out equal in all
six releases once the captions after them went to menu_select.

### Functions that move within a regional object

When a regional edit changes an earlier function's size, probe each
later function independently. From Python with the tools directory on
the import path, use `trycc.read_elf` for the object's text relocations
and `nm -S` for symbol offsets and lengths. Slice the compiled text to
the function and subtract its offset from each relocation inside it.

```python
fields = {offset - start: trycc.RELOC_NAMES[kind]
          for offset, kind, symbol in relocs if start <= offset < start + size}
for offset in regionmap.function_offsets(image, text[start:start + size], fields):
    print(hex(load + offset), hex(load + offset - start))
```

The second address is the candidate object base for this function alone.
Search a word-aligned image. The probe requires a fixed instruction and
returns every candidate. Link and compare the full function before
counting it. For direct call evidence use
`unique, conflicts = regionmap.call_targets(mapping.calls)`. The second
result preserves weighted votes for competing targets and shared
destinations, including cases where one vote leads. Check those against
the called bodies before assigning names. Neither API changes `--write`.

### What `tools/regionmap.py` does with data, and its traps

It carries each subsegment's start to the other release through the mapping
of data addresses, which is right for a start that code refers to. Check the
generated `config/<region>/<program>.yaml` when a start is not such an
address:

- **Padding before the cleared data.** `.sbss` starts on a multiple of 8.
  USA's `.sdata` ends on one; Europe's ends four bytes short, so the mapped
  start of the split after `.sdata` (the address crt0 clears from) left four
  bytes unowned and the image came out four bytes short. The fix is a
  `subsegment <program> <USA offset> <offset here>` line in
  `config/<region>/regionmap.txt`, so the raw split starts at the padding.
- **Data this release has and USA lacks, at the end of a unit's piece.**
  The start of the raw split after a unit's piece is carried through the
  address of USA's next object; when the release has objects of its own in
  between (France, Germany and Japan have caption pointers after 536B0's
  data that USA lacks), they fall into the unit's piece, which the C does
  not define: the link fails on their names. A `subsegment` line puts the
  raw split's start right after the unit's last object.
- **A name that is taken.** Splat names an unnamed start `D_<address>`, and
  in another release that can be a USA name the symbol file already gives to
  another address (`D_80182B1C`): the assembler reports the symbol defined
  twice. Give the address a name of its own after the
  `// --- own symbols of this release ---` line of that release's symbol
  file.
- A symbol added to `config/usa/symbol_addrs.<program>.txt` reaches the
  other releases on the next `--write`; nothing else is needed.
- **A table only a pointer reaches.** An address no instruction reaches
  takes the offset of the reached addresses around it, or failing that the
  offset under which its bytes are equal; a table of code addresses
  (libetc's `intr_callbacks`) with a stray pairing below it has neither.
  The mapping then follows a reached data word that holds the address
  (`intr_callbacks_ptr`): where its counterpart holds the address under one
  of the neighbours' offsets, that is the address.
- **crt0's data in Japan's dat00** is 0x24 bytes longer (the words `_start`
  stores to come before the stack-size word), so the raw split after
  `libetc.c`'s data is placed at the end of `video_mode` by a `subsegment`
  line, not at the mapped stack-size word.

- **A `jal` in data inside the code.** A library's "Ps" stamp disassembles
  as a `jal` to a fixed address (`func_8001CD40` in dat00's libetc), which
  USA's split leaves to `undefined_funcs_auto`. In France and Germany the
  same address is in the read-only data, and once a C file owns that range
  the split's label for it sits in assembly that is not linked: the link
  fails on the name. `tools/regionmap.py` writes USA's `undefined_funcs_auto`
  names into each release's `code_labels.<program>.txt` (the value is the
  address in every release), unless the release's symbol file names them.
- **A pin in bytes this release changes.** A name pinned in USA reaches
  another release only through the mapping, which follows bytes: the boot
  module's first title image (`boot_image0`) is at the same address
  everywhere but compressed differently outside USA, so it stays unmapped
  and the link fails on the name. Give it under the same name among that
  release's own symbols.
- **A small variable only some releases initialise.** The Japanese boot
  module has `cdvol_mono` uninitialised (in `.sbss`, after `cd_queue`'s small
  data) where USA has it as `cd_loader`'s one `.sdata` word: the C defines it
  under `#ifdef REGION_JPN` as a common, and a `subsegment` line puts the
  then-empty `.sdata` piece at the start of small data, where the next one
  begins (two subsegments at one offset split fine).
- **Padding before `.sbss` after the last `.sdata`.** USA's boot module's
  small data ends four bytes short of a multiple of 8; that word is the
  linker's alignment of `.sbss`, not an object: end the unit's range before
  it and leave it in the raw split.

- **A release's own small data inside a mapped `.sdata` piece.** The
  piece after a converted one starts where USA's next symbol maps to, which
  is wrong when the release has an object USA lacks just before it: the
  Japanese `hud_msg.c`'s kanji `RECT`, the `""` that French, German and
  Japanese title captions point to. `subsegment` lines in
  `config/<release>/regionmap.txt` move the start to that object. The same
  keeps strings raw that only a release's assembly function names (the
  Japanese `title_save_prompt`'s `"NO@@:"` and `"Button"`), after the
  literals its C emits.

### Cleared data: `.sbss`, `.bss` and the commons

The image holds no cleared data: it ends where the initialised data ends, and
the zeros after that pad it to a whole sector. The build writes that padding
(`tools/padimage.py`, after `objcopy`); the cleared sections are a `NOLOAD`
group the link places and sizes (`ld_bss_is_noload: true`, with `.sbss` and
`.bss` in `section_order` and a `bss_size` on the segment: from the end of
the image to the end crt0 clears to).

**How the original link laid it out** (the boot module and dat01; every
address a function reaches agrees with it in all six releases):

1. `.sbss`, starting on a multiple of 8: each object's own `.sbss` in link
   order (crt0's saved return address first, then the `-G8` units'), with no
   alignment between objects; then the small commons.
2. `.bss`, starting on a multiple of 8: each object's own `.bss` in link
   order, each starting on a multiple of 8; then every other common, of all
   objects together (the game's and the libraries' interleaved), in an order
   that is neither the objects' nor the declarations'.
3. Each common, in `.sbss` as in `.bss`, on its size rounded up to a power
   of two, at most 8; a hole that rule does not explain is a common no code
   names (every common an object declared was allocated, used or not). The
   group ends on a multiple of 8.

dat00 differs in one point: each object's `.sbss` starts on a multiple of 8
as well (crt0's word is preceded by a zero word of padding, and the gaps
between units' runs end on multiples of 8).

An object's own part is its **statics** (`.lcomm`), in the order of their
declarations, each on a multiple of 4 and padded to one, so two bytes that
sit next to each other are one object (an array or a struct), and a `-G8`
unit's statics of at most 8 bytes are in `.sbss`, the larger ones in `.bss`.
A **common** is a variable declared without `static`, `extern` or an
initialiser. So where a variable lies says how it was declared: in a run with
its unit's others, static; among the other units' variables after the last
object's run, common. A release that moved a variable says the same (the
Japanese boot module's `cdvol_mono` is the last of `cd_loader`'s `.sbss`;
elsewhere it is initialised, in `.sdata`).

**Method**, per program:

1. List the cleared symbols by address with the units that use each
   (`tools/datac.py --owners` inside the image; past it, the symbol files and
   `nm` of each object) and mark the runs: a stretch one unit alone uses, in
   the order of the units' code, is that unit's own.
2. In the unit's C, define the run as statics in address order. A gap that
   no code reaches is an unused static tagged `FAKE(pad)`; a `-G8` unit's
   `.bss` cannot have one (four bytes would go to `.sbss`), so a gap there
   belongs to the next object's alignment. A variable another unit was
   thought to reach is checked: `cd_queue`'s pointer "into `cd_loader`'s
   request" was the address of its own sector buffer, which follows it. A
   field at an offset of a static is reached through `$gp` as retail does,
   so a second name for it goes (`cdld_filter_channel` became a member).
3. In the yaml, replace the raw zero split with pieces that all start at the
   offset where the data ends and carry `vram:`:
   `{start: 0x16C14, type: .sbss, vram: 0x801DEC1C, name: cd_loader}` for a C
   unit's statics (`.bss` likewise), and named raw pieces (`type: sbss`,
   `type: bss`) for what stays labels ("What stays"): crt0's word with the
   padding before it and the `.sbss` that only hand-written routines reach,
   each marked `# HASM(data): ...` above its line. A raw piece's size is the
   distance to the next piece, so it also holds any alignment before that
   one. A raw piece that follows a C object's statics starts where they end,
   not at the next multiple of 8: the `ALIGN` goes above C objects only, so
   the raw piece holds the hole.
4. `make split` runs `tools/ldalign.py` on the generated scripts: it puts
   `. = ALIGN(8);` above each C object's `.bss` (and, for dat00, `.sbss`:
   `--section .sbss`), which the script's one `SUBALIGN(4)` cannot say.
5. A common keeps its declaration without `extern` (`int x;`, sized if it is
   an array), in the header if several units use it and in its unit otherwise
   (`tools/datac.py --commons --write`). A small one stays `extern` in a
   header that a `-G8` unit reaching it with `lui` includes. The declarations
   stay commons: a `-G8` unit reaches a small common through `$gp` only as
   one, and that is what the source said.
6. The program's `commons.c` (`src/commons.c`, `src/<program>/commons.c`)
   defines every common, by name and size, in retail's order, a stand-in
   for the original linker tagged `FAKE(link)` ([tags.md](tags.md)):
   `char boot_prims[0x2A8] BSS ALIGN8;`. Its `.sbss` and `.bss` are a
   `.sbss` and a `.bss` piece named `commons` after the objects' own; the
   declarations elsewhere resolve to its definitions, and the linker
   allocates nothing (no "Allocating common symbols" in the map). The
   Makefile builds it with `-fno-common`, without which cc1 ignores a
   section attribute on a variable with no initialiser, and `-G8`, which
   sends it through `tools/ungpopt.py` (it writes cc1's long
   `.section .bss,"aw",@progbits` as the short form gas expects).
   `tools/commons.py -p <program> .sbss START END .bss START END`, run on a
   build that still has the commons as labels, writes the definitions: a
   type that gives each its alignment (`char`, `short`, `int`, else a char
   array, `ALIGN8` past 4 bytes; `void *`, or an array of them, for what
   the C declares as a pointer, so that a port's wider pointers fit), the
   size from the objects' common declarations, else from the `extern`s of
   the headers and units, else to the next name (marked), a common "named
   by no code" for each unexplained hole, and `ALIAS_AT(name, object,
   offset)` for a name the units reach inside another (one declared with
   `PART_NAME` on the object its target names); it checks the layout. A name with a size its address cannot
   start (a 12-byte object four bytes past a multiple of 8, a byte at an
   odd address) is a reach into the object before it. The other releases
   share the file: run it with `-r <release>` on each release's build from
   before the change and compare the lists, with the holes' names (their
   addresses) made alike; a common or a hole only some releases have goes
   under `#ifdef` where it falls (dat00's caption commons in France and
   Germany, the glyph cache in Japan, a word Japan does not have). The
   holes' names are USA's addresses everywhere.
7. `tools/allregions.sh`. `tools/regionmap.py` maps each piece's `vram:` and
   the `bss_size` like any data address (a piece whose address is where the
   data ends stays there; `vram <program> <usa address> <address here>` in
   `config/<region>/regionmap.txt` fixes one it gets wrong, and
   `subsegment` one whose offset differs). A release that still disassembles
   a function naming a static gets a label for it from regionmap, as does
   a name its assembly uses inside a C piece. A release whose unit declares
   other statics (the Japanese `hud_msg`'s kanji buffer) says so with
   `#ifdef` in the unit and a `vram` line. Check the end:
   `<program>_BSS_END` in each ELF is the address crt0 clears to. Once a C
   piece is the last, `tools/ldalign.py --end` (the Makefile's `split`)
   puts `. = ALIGN(8);` above it.

What proves it: a static has no label to fall back on, so every instruction
that reaches one is right only if the link put each object's run where
retail has it; a wrong order, size or alignment moves the addresses and the
image differs.

Traps:

- maspsx makes every `.bss` static global (`.globl`), so two units cannot
  each have a static of one name; `.sbss` statics stay local.
- The names in `config/usa/symbol_addrs*.txt` stay for the statics (the
  tools read them); `tools/regionmap.py` no longer hands a static's name to
  another release's linker.
- maspsx treats an indexed access of a small `.sbss` static
  (`sym($reg)` with a register other than `$gp`) as a `$gp` access and adds
  a load-delay `nop` before it that retail does not have (ASPSX expands it
  through `$at`, which needs none). Reach the static under a second
  assembler name that maspsx does not know as small, with an `ALIAS` tag:
  `__asm__(".set x_at, x");` and `extern T x_at[];` for the indexed accesses
  (dat00 `keycfg_axes_saved`).
- The cleared data of a program can start on a multiple of 8 past the end
  of its initialised data (dat00): `tools/ldalign.py --start` aligns it, and
  the zero word between is the image's padding (`tools/padimage.py`), no
  object's. In the boot module and dat01 crt0's raw `.sbss` piece holds that
  word instead.
- A second name for a later byte of a static (`x + 2`) can change what CSE
  shares and so the frame; keep it as an `ALIAS` asm label when it does.
- A colour or other word that reads as an address inside the cleared data
  makes splat put a label there in every release; `// ignore:True` on that
  address in the symbol file stops it.
- `ALIGN` inside an output section needs the one-argument form: with `.` as
  the first argument it aligns the offset in the section, not the address.
- splat writes a C unit's cleared piece out as `<unit>.sbss.s`/`.bss.s` in
  a release that disassembles everything; the Makefile leaves those out of
  the link, as it does the unit's `.data`.

### What stays

- **The data of hand-written routines.** crt0's two words of `.data` and
  its `.sbss` word, and the `.sbss` of the SDK's hand-written patch objects
  (card, GTE and pad patches, which libapi or libgpu and libetc include as
  assembly), stay raw pieces marked `# HASM(data): ...`: no C reaches them
  and a `-G0` unit cannot define a `.sbss` static. The reports count them as
  matched, as they count the routines. The padding word before `.sbss` is
  in crt0's piece.
- **Bytes no object can be shown to own.** Eight bytes in dat00's `.sbss`
  between `cd_queue`'s and `title_screens`'s runs and a zero word in its
  `.sdata` between `62720`'s and `6991C`'s literals: nothing reaches them,
  and no alignment rule says which object's they are, so they stay named
  raw pieces with the reason in the yaml (`sbss_cd_queue_end`,
  `sdata_62720_end`).
- The commons were a raw piece too until each program got a `commons.c`
  ("Cleared data", step 6): GNU ld orders the commons of an object by its
  symbol hash, so no script repeats the original linker's order, but a
  definition of each, in that order, with `-fno-common` and a section
  attribute, does. The declarations stay commons and resolve to it.
- **Tables of hand-written routines** stay assembly as a named raw split
  marked `# HASM(data): ...` in the yaml ([tags.md](tags.md)): dat01's
  `vlc_tables`, 70 KB that only `DecDCTvlc` reads.
- **Read-only data** has its own rules ("Strings and other read-only data",
  with `tools/datac.py --strings` for a unit whose strings are all reached by
  name from C). Strings that only data points to need names now (step 3);
  they become literals in the tables when the unit's read-only data is C.

### Other traps met

- The definitions go above the unit's first function, or above the
  outermost `#if` around it: flt_main's first function is crt0's
  `__main`, under `#ifndef REGION_JPN`, and data written inside that
  block is missing from the Japanese build.
- A name inside an object the C now defines (`sky_high_bg_colors`, word 3
  of `sky_high_colors`) leaves USA's link once the C reaches it through the
  object, but a release that still has a function in assembly that names it
  (Japan's `flt_frame`) needs the address: its split assembles the piece
  without linking it, so splat does not list the name as undefined.
  `tools/regionmap.py` writes such a name into that release's
  `code_labels.<program>.txt` (a name of the USA symbol file, absent from
  the USA ELF, inside a `.data`/`.sdata` piece a C file owns). Inside a
  `.rodata` piece a C file owns it does so only for names that the
  assembly of a still-stubbed function uses (`INCLUDE_ASM`,
  `INCLUDE_REGION_ASM`): every string of a cut piece has a USA name, and
  the others would only crowd the file. A release's own symbol (or one
  from `names-from`) that falls inside its C-owned data and that such
  assembly uses gets a label the same way: Japan's `title_save_prompt`,
  still assembly there, reads the save messages through two words in the
  middle of a table the C now defines.
- **`.section .data` after a literal in `.sdata`.** cc1 writes a data
  object that follows a short literal under `.section .data,"aw",@progbits`,
  which maspsx does not parse; `tools/ungpopt.py` rewrites it as `.data`.

- `tools/datac.py` reads `build/usa/<program>.elf` for symbols. After a
  failed attempt, restore the sources and rebuild before running it again,
  or it reads the shifted addresses of the failed link.
- `git checkout` of a unit file alone leaves the header of globals without
  the lines `--write` removed; restore both (and the yaml).
- Stale objects of old splits stay in `build/`; `tools/objdiff_report.py`
  counts only the splits the linker script names.
- A register pointer's initialiser casts a constant to `volatile T *`; the
  tag lint knows that form and wants no tag for it.
- A label one byte into a table (`D_800AFCDD`, libc's ctype table read as
  `table[c + 1]`) is a reach into the table, not an object: pin the table's
  start (`ctype_tbl`, as in dat01), declare it sized and write the reads as
  `(ctype_tbl + 1)[c]`.
- A struct with bit-fields is written as words with a `check:`; when its
  bytes are zeros, write `T x = { 0 };` by hand and keep any words after it
  as their own object (libc_sprintf's `FmtSpec`).
- Objects that one release orders differently (the save icon's first and
  third frames, swapped in the European releases): rather than a region
  macro on every byte, define each frame once as a macro and pick which goes
  where with one `#ifdef` (`src/save_card.c`).
- The boot module is `-G0` but for `cd_loader` and `cd_queue` (`-G8`), as
  dat01: its own `.data` needs no `FAKE(section)`, and only those two units
  have `.sdata`, which only they use, whatever `--owners` lists (it counts
  the commons every unit sees in a header).
- A comment carried from a header can describe an old cut ("its data
  block opens with the ... stamp at ..."); rewrite or drop it, and move a
  comment about another object (a stale heading over the next group) to
  that object.
- A word table the C still declares `char x[]` but that holds addresses gets
  a `check:` for every word; give it its real type first
  (`GpuDriver gpu_driver_tbl`, whose callers then take `&gpu_driver_tbl`).

## Recovering a struct

A record in C that is still spelled as raw offsets (`*(short *)(p + 0x1C)`,
`((int *)p)[3]`) becomes a struct in three steps, with `tools/structs.py`.
For records reached from data symbols in code still in assembly,
`tools/dataref.py --structs` does the first two from the assembly instead.

**Map the offsets.** `offsets` lists every access off each base expression,
by function, with the offset, the width, the type and whether it is a load, a
store, a read-modify-write or an address taken; `--merge` folds one base
across the file into a single table and `--propose` writes a typedef from it
(`fXX` fields, `padXX` gaps, a comment where widths or types disagree):

```
tools/structs.py offsets src/dat00/flt_main.c                   # every base, by function
tools/structs.py offsets src/dat00/flt_main.c --base p --merge  # one table
tools/structs.py offsets src/dat00/flt_main.c --base p --merge --propose Actor
```

A base is matched by its source text, so `p` in two functions is one base
only if it is the same record: check the callers before merging. Field
accesses are listed too, so the table shows what is already named.

**Write the type.** One definition per type, in the first of these that
fits: an SDK type (libcd's `CdlFILE`, libspu's `SpuVolume`, libgpu's
primitives) in `include/psyq/<library>.h`; a game type more than one program
uses in `include/structs.h` (boot module files include it as `structs.h`);
otherwise the program's `structs.h`. A global is declared with the type
(`extern CdlFILE D_801E1538[];`), not with a struct defined inline. `tools/structs.py layout T -p dat00` (or `--file src/X.c` for a
type a C file defines) prints its offsets as the compiler lays it out, to
check against the table. Look for an existing type of the same shape first:
`tools/structs.py dups --layout` lists them.

**Rewrite and check.** `retype` turns each access off the base whose offset
and width land on a field of the same type into `((T *)p)->field`, and with
`--declare` declares a parameter or local whose every use was rewritten as
`T *` and drops the casts. A retyped parameter's prototypes are listed
for a hand edit (the unit alone compiles without them; `make`, which builds
every caller, does not). It then compiles the unit through the period
toolchain (make's own rule) and compares its assembly with the assembly
before: all at once first, then function by function, then access by access,
keeping only what leaves the assembly unchanged. A base name that is two
variables in one function (a local in each of two blocks) is left alone and
listed, since its text cannot tell them apart.

```
tools/structs.py retype src/dat00/flt_main.c --type Actor --base p --dry-run
tools/structs.py retype src/dat00/flt_main.c --type Actor --base p --declare
```

What it lists as reverted is either a field of the wrong type or a steering
form: an access that only matches in its raw form keeps it and gets a
`FAKE(expr)` tag saying so ([tags.md](tags.md)). The CD loader's
`CdldRequest` is an example: the list's entry stores stay word-indexed
because `list[i].entry = r` is three instructions longer. What it leaves
(no field of that width and type, an indexed access, a sign that differs) is
listed too. Run `make` before landing. A struct name defined twice with
different bodies fails `tools/tags.py --lint`; `tools/structs.py dups` lists
every duplicate, identical ones included, to fold into one header.

## Finding batches

Many functions are near-duplicates, so converting them one at a time wastes
most of the effort. `tools/families.py` groups them by instruction shape:

```sh
tools/families.py                 # families worth converting, largest first
tools/families.py --show <addr>   # the differing immediates within a family
```

`exact` families are identical once jump and branch targets are masked — the
same function compiled more than once, so one body serves all of them. `shape`
families are identical once immediates are masked too, so they differ only in
constants and can be written from one template.

Agreement across a family is also far better evidence about compiler flags than
any single function, so this is worth doing early rather than as an
optimisation.

Not every family should be converted. The largest one in this module is 39
BIOS call stubs, which are hand-written library assembly and must stay as
assembly.

## Twins in the other programs

The boot module and the two programs in ACE2.DAT share their SDK and part of
the game's code, so a function converted in one often exists in another,
identical apart from addresses. `tools/twins.py` finds those twins and carries
the C across:

```sh
tools/twins.py dat01                 # counts; --source picks the other side (main)
tools/twins.py dat01 --list          # each function, its twin and tier
tools/twins.py dat01 --runs          # runs of twins of functions in C
tools/twins.py dat01 --map           # source address -> target address
tools/twins.py dat01 --write-names   # names and pins into symbol_addrs.dat01.txt
tools/twins.py dat01 --transplant src/dat01/libgpu.c
```

It compares instructions with relocated fields masked: `j`/`jal` targets
outside the function, `lui`/`%lo` pairs and `$gp` offsets whose address falls
inside the program. A `strict` twin is identical after that, so the same C
with the same `-G` matches; a `gp` twin differs only in reaching a global
through `$gp` or `lui`, so the same C with another `-G`; `near` is a
similarity score and only a lead. Pairing the masked fields of matched
instructions gives the address map. The map is checked by calls: a call from
a twin should land on the callee's twin (dat01: every one does).

To carry C into a program: give it a C unit over a run of twins (`--runs`)
in the split config, with the source unit's `-G` in the Makefile, and split.
The unit builds from stubs and must rebuild byte-identical before any C goes
in. Then `--write-names` (it pins every twin of a function in C, which a
converted function needs), `--transplant` each file, and `make`. Transplant
replaces each stub whose strict twin is C, renaming `func_`/`D_` names (and
addresses in the comment) through that pair's own instructions, and carries
over the declarations, file-scope typedefs and includes it needs. It is
re-runnable: it only touches stubs, so run it again as the source gains C.

- The programs' units do not include the boot module's `variables.h`. Their
  address ranges overlap it, so its declarations could collide.
- Where the target has `include/<program>/` headers (dat00 and dat01 do), a
  prototype the moved code needs and `functions.h` lacks is inserted there at
  its address's place, and a missing typedef at the end of `structs.h`. A
  global the headers lack goes where "Where a global is declared" says: in
  the C file when no other file of the program uses it, else in a header of
  globals, at its address's place; the file includes each header of globals
  whose declarations it uses. Where `functions.h` already has a prototype for a function
  being transplanted (often a guess made from its callers), the definition's
  own signature replaces it, keeping any `__attribute__`. For each prototype
  whose parameters or return type changed, transplant lists the uses (file:line)
  in the program's C files; those arguments may need a cast, and the syntax
  check on the next `make` names any that do. A callee whose header prototype
  differs from the source's declaration keeps its caller as assembly, unless
  transplanting that callee in the same run replaces the prototype first (the
  run repeats while it makes progress). A target without headers still gets
  its declarations written into the C file.
- A function whose compiled source (`build/<region>/src/<unit>.s`) has
  read-only data of its own is kept as assembly unless the target unit owns a
  `.rodata` slice. dat01's two `$gp` units have their jump tables at the same
  offsets from their slices' starts as the boot module, which placed them.
- A twin from a file of another `-G` is carried over only if it reaches no
  data (calls and arithmetic only), since the threshold changes nothing else.
- A function using a string literal is kept as assembly, whatever the compiled
  source shows: a literal used by several functions is emitted with the first.
- A file-scope definition emitted before a file's first function (save_card.c's
  save title) is attributed to that function, which is then kept for
  read-only data it does not have; check the assembly and carry it by hand
  (dat01's `cdld_file_frames`).
- A function whose callees map to functions the target file declares or
  defines with another prototype is kept (dat00's `sys_shutdown`, since
  converted by giving the wrappers `snd_quit` and `pad_stop` the
  `(void)` their callers use).
- Run `make split` after `--write-names` and before `--transplant`; transplant
  takes names from the symbol file, so the C matches what the next split
  calls the functions.
- A global the target header already declares keeps the header's type, with
  two exceptions: a qualifier the source has and the header lacks (`volatile`:
  without it the moved code drops reloads; never the reverse, since the
  header's own `volatile` is there for code already matching with it), and a
  header type that was a guess (nothing else in the
  program uses it, or it is the `unsigned char X[]` placeholder). Both are
  reported, since other users of a newly volatile global may compile
  differently; `make` says whether they do.
- Macros the source file defines for itself (`itob` in `src/libgpu.c`) are
  copied after the includes of a file that uses them.
- Once a file is in, each transplanted function's header prototype becomes its
  definition's, and so does a callee's that the program defines elsewhere.
  Where some call passes another number of arguments (a pass-through), the
  prototype is left as `()` with a comment saying so, instead of breaking the
  callers. A callee defined earlier in the same file cannot be: its definition
  is in scope for the call, so that caller stays assembly.
- Arguments of another pointer (or integer) type than a changed prototype's
  parameter are cast, in the target and in the callers; clang names them, and
  such a cast changes no code.
- A changed return type is reported with the callers. One whose callers use
  the result unmasked against a narrower definition (`SetIntrMask`: defined
  `unsigned short`, used as `int` in dat01's libgpu) needs a declaration of its
  own in that unit; transplant cannot tell, so that is left to `make`.
- A function linked twice can reach different variables in each copy
  (`CD_set_test_parmnum`'s two twins in dat01 write different words). That is why
  renaming goes through the pair, not the global map, which drops ties.

## SDK functions under their PsyQ names

With the library functions named, write each the way Sony's source has it:
the public prototype, the library's macros, its statics. Most of what had
resisted blind attempts matched this way, then carried to the other two
programs with `tools/twins.py --transplant`.

The forms that matched (parameter types from the prototype, macros as one
expression, static helpers, volatile hardware registers, the divide check and
the rest) are filed by pass in [matching/](matching/README.md); the SDK
functions still parked are in [matching/unsolved.md](matching/unsolved.md#sdk).
One process note stays here:

- **Transplant limits.** `twins.py --transplant` does not carry `static
  __inline__` helpers, macros or typedefs from the source file (copy them by
  hand with the symbols mapped), refuses a function whose struct field names
  equal data names, casts `(char *)intvar` where the target header says
  `int` (fix the header type), can duplicate an inline struct declaration in
  a header it already added, and adds a header prototype (dat01
  `SetIntrMask`) that a unit-local declaration then conflicts with: check
  `git diff include` after each transplant. `--source dat00` transplants
  between the two `.DAT` programs when main's prototypes differ.

### Hand-written, stays assembly

Every SDK function still in assembly is a BIOS call stub or one of these. The BIOS stubs
(`li $t2, 0xA0/B0/C0; jr $t2; li $t1, N`; 41 in main, 41 in
dat00, 25 in dat01, counting `_96_remove` with its nop padding) are not listed
in the table below. When this was last counted there were 18 hand-written
besides the BIOS stubs in main, 47 in dat00 and 12 in dat01, plus 2, 3 and 2
data islands. The compiled functions once parked here (`setIntr` in each
program, dat01's `dma_execute`, main's `filetab_read`) are C now. What
marks the rest as written in assembly: registers only `$t0`-`$t9`/`$k0` with
no frame, trapping `add`/`addi` (GCC emits `addu`/`addiu`), `multu` for
signed products, coprocessor moves, `jalr`/`jr` through a register loaded
from a table, data words inside the code, and nop padding after the return.

| Program | Function | Why |
|---|---|---|
| all | `EnterCriticalSection`, `ExitCriticalSection` | `syscall` with `$a0` = 1, 2 |
| all | `setjmp`, `longjmp` (libc2) | save and restore `$s0`-`$s7`, `$sp`, `$fp`, `$ra` by hand |
| all | `EnablePAD`, `DesablePAD` | jump through a kernel-table pointer saved by `_patch_pad` (`jr $t1`) |
| all | `_patch_pad` | kernel patch installer: `$ra` in a variable, inline BIOS call (`jalr $t2`, number in the delay slot) |
| main, dat00 | `_patch_card`, `_patch_card2`, `_ExitCard` | the same kind of kernel patch installer for libcard |
| main, dat00 | `_patch_gte` | copies the GTE exception patch into the kernel |
| dat00, dat01 | `_SendPAD`, `_send_pad` | pad-patch entry and installer: `jalr $t1`, `$ra` at 0x14 of a hand-made frame, inline BIOS call |
| main, dat00 | `patch_card_hook` | trampoline: `jr` to the code after it, which ends `jr` through `jtbl_801DEC8C` |
| main, dat00 | `patch_card2_hook` | `jalr` to its own address, then a `$t0` delay loop |
| main, dat00 | `card_delay` | `$t6` busy-wait, nop padding |
| main, dat00, dat01 | `gte_ps_stamp`, `api_ps_stamp` | not code: a library's "Ps" stamp (`50 73`, the library's number, `0C`, then a word with the version), libgte's and libapi's |
| main, dat00 | `InitGeom`, `InitGeom` | GTE exception patch body: `cop2` moves, nop padding |
| main, dat00 | `patch_gte_handler` | exception handler: `$k0` with `mfc0 $13` |
| dat00, dat01 | `send_pad_patch` | pad patch body copied into the kernel by `_send_pad`, with nop padding and an interior label |
| main, dat00 | `SetGeomOffset` | libgte: `ctc2`, nop padding |
| dat00 | `SquareRoot0`, `InvSquareRoot` | libgte: `mtc2`/`mfc2` to the leading-zero counter, `$t` registers, table walk |
| dat00 | `VectorNormalS`, `VectorNormal`, `VectorNormalSS`, `vector_normal_core` | libgte: the three share the core `vector_normal_core` (`sqr`, trapping `add`), entered by `b`/`jal` with `$ra` in `$a3` |
| dat00 | `MatrixNormal`, `MulMatrix0`, `MulMatrix`, `MulMatrix2`, `SetMulRotMatrix`, `ApplyMatrixLV`, `ApplyRotMatrix` | libgte: `ctc2`/`mvmva` sequences on `$t` registers, nop padding |
| dat00 | `SetRotMatrix`, `SetLightMatrix`, `SetColorMatrix`, `SetTransMatrix`, `SetGeomScreen` (`SetGeomScreen`) | libgte: loads and `ctc2` only |
| dat00 | `RotTransPers`, `RotTrans`, `NormalClip` | libgte: `lwc2`/`rtps`/`nclip`/`swc2` |
| dat00 | `TransposeMatrix` | libgte: `$t1`-`$t3` only, the result in `$v0` set in the second instruction |
| dat00 | `RotMatrix`, `RotMatrixYXZ`, `RotMatrixX`, `RotMatrixY`, `RotMatrixZ` | libgte: see below |
| dat01 | `DecDCTvlc` | libpress: trapping `add`/`addi` throughout, `bgez $zero` as a branch, all `$t` registers, five nops of padding |
| dat01 | `func_80165944` | libpress: starts with a data word that the code reads and writes through its own address (`DecDCTvlc` reads it too), `addi` |

`RotMatrix` and its kin were checked against the possibility of compiled C
with `gte_` macros: they use no GTE instruction at all, only `multu` (an
unsigned multiply for signed sine and cosine products, which GCC never
emits for `int`), every value in `$t0`-`$t9` without a frame, the matrix
loads paired by hand between the multiplies, the result pointer copied to
`$v0` in the second instruction, and two nops of padding after `jr $ra`. They are libgte's
assembly.

## Unambiguous idioms

`tools/idioms.py` converts functions whose assembly admits only one reading — a
bare global read, a bare global write, a store of a constant:

```sh
tools/idioms.py            # list what it would convert
tools/idioms.py --apply    # write it, then run `make`
```

It deliberately refuses anything with control flow, arithmetic or a call.
Guessing there produces plausible C that does not match, which is worse than no
C at all. The yield is small — a handful of functions — but it is free and the
build still proves each one.

## The drafting context

What the drafter knows about the rest of the module decides how useful its
output is. Three generated headers feed it, through `tools/ctx.c`:

- `include/variables.h` — globals, typed by `tools/dataref.py` from the width
  of every access across the module, and whether an index is added first.
  Symbols the code dereferences are left out, because a width says nothing
  about a pointer's target.
- `include/functions.h` — a signature for every function, from
  `tools/funcsig.py --header`: a converted function's from its C definition;
  the SDK's left to `include/psyq/` (the header includes those); one still in
  assembly with the prototype the sources declare, or else recovered from
  the argument registers it reads before writing, those its call sites set,
  and whether it leaves a value in the result register. **Included only by
  the context**, never by the sources, so a recovered signature that is
  wrong misleads a draft rather than breaking the build. Regenerate it
  after converting functions (it reads the linked ELF: run make first).
- `include/structs.h` — recovered structures the programs share, and
  `include/psyq/*.h` the SDK's (see "Recovering a struct" for which goes
  where). Types used in signatures have to live in a header, or the context
  cannot resolve them and every draft fails with a parse error.

This is worth keeping current. Filling it took unknown-type markers across
twenty drafts from 35 to zero, and a function that had resisted three attempts
matched immediately afterwards, because the context revealed its callee took
five arguments with two passed through rather than the three that were visible
at the call site.

## Drafting from the assembly

`make toolchain` checks out a decompiler that turns a function's assembly back
into C. It recovers the logic quickly — far faster than reading the
disassembly — but it does not reproduce the compiler's register allocation or
scheduling, so a draft is a starting point rather than an answer.

```sh
tools/autodraft.py --min 128 --max 400 --limit 30   # report
tools/autodraft.py --min 128 --max 400 --apply      # write the matches
```

It drafts boot functions and compares them via trycc. Both exact matches
and candidates with unchecked relocations are eligible for `--apply`. The
command edits sources and leaves verification to you. Run `make` afterwards.
In one sample of 30
mid-sized functions, none matched verbatim. Its real use is the closeness
report, which tells you which drafts are a few words away and therefore worth
finishing by hand.

A draft that fails is not always the tool's fault. An indirect tail call
through a function pointer is not something the compiler emits, so a function
shaped like that is probably hand-written assembly and should stay that way.

The practical loop is: draft to learn what the function does, then write the C
yourself and iterate against `trycc.py`. Two or three attempts is normal; if a
function will not converge, leave it and come back, because the structure that
reproduces a given register allocation is often not the most natural way to
write the code.

## Choosing what to convert next

Useful properties in a first candidate, roughly in order:

- **Small.** Twenty to fifty bytes is enough to be interesting.
- **A leaf.** No calls means no dependency on another function's signature.
- **No embedded data.** A jump table or inline constants in the function's
  range mean the segment boundaries need attention first.

These can be found by filtering the generated assembly. Families of
near-identical functions are worth seeking out: once one matches, its siblings
usually follow immediately, and agreement across a family is much better
evidence about compiler flags than any single function.

## A second reading: Ghidra and other projects' library code

Two free sources help before a model is asked to write or retry a function.

`tools/ghidra.py <program>` imports a temporary copy of the linked ELF into
Ghidra headless with `$gp` set. Run `make` first. For another release, use
`make REGION=<tag>` and `tools/ghidra.py <program> --region <tag>`. Both
Ghidra and trycc read that release’s `gp.ld` for the boot program and
`gp_value` in the program YAML for overlays. Without an override they use
the project value. Check the `initialized gp` line in
`build/ghidra/<program>.log` when investigating a bad global reference.
The export requires confirmation that the pre-script ran.

The copy drops progress markers that overlap
functions and compiler labels that can hide their names. Keep data embedded
in code tagged `[asm:data]` in `drafts/parked.txt` so it stays data. The
build ELF and its progress symbols are unchanged.

The script reports coverage against the named ELF functions and lists any
missing names in `build/ghidra/<program>/missing.txt`. A new ELF, region,
`$gp` or data-island list triggers a fresh export. Use `--force` to refresh
after changing Ghidra itself. A failed run leaves the last export available.
On case-insensitive filesystems, names that collide get an address suffix.
Look up either function by its exact symbol name. For repeated identical
local names, use the suffixed filename stem for additional copies. Coverage
counts distinct names. A missing or extra export filename invalidates the
cache. Each program has one cached release, so finish reading it before
switching releases. Analysis messages go to stderr. A partial export can
succeed, so check `missing.txt` and the log for failed decompilations.

The script writes the decompilation
of each function to `build/ghidra/<program>/<name>.c` (about a minute for
dat00); `tools/ghidra.py dat00 func_X` prints one. m2c stays the starting
point for a matching draft, since its C follows the assembly. Ghidra follows
values through the whole function, so read it for what a large function does:
how many arguments it uses, whether it returns a value, where a loop ends,
which stack words might form one array. Treat these as hypotheses.
`--check-protos` compares simple one-line declarations in the program’s
`functions.h` with available exports. It can miss multiline declarations
and complex declarators. It lists the functions whose
header prototype says `void` where Ghidra sees a value returned, or has fewer
parameters than Ghidra sees used. Each line is a lead to check in the
assembly: a callee declared `void` that returns a value changes how its
callers compile.

The PsyQ library functions have been decompiled by other PlayStation
projects. A sparse clone of `Xeeynamo/sotn-decomp` (folders
`src/main/psxsdk` and `include/psxsdk`), kept outside the repository, has
matching C for libapi, libc, libcard, libcd, libetc, libgpu, libgs, libgte,
libsnd and libspu, from an earlier PsyQ than ours (its `intr.c` is revision
1.73, ours 1.74; its `sys.c` 1.83, ours 1.129). Read it to see how a library
function was written; it is AGPL-3.0, so do not copy its text into this
repository. Its `setIntr` is the same C as our parked draft was (the draft's fault was
the declaration of the data, a symbol per field where the library has one
struct variable, `matching/cse.md`); the compiler version was not the problem either: GCC 2.6.3 emits the same
code as 2.7.2 for the four library drafts parked at the time (`setIntr`,
`StGetNext`, `timeout`, `dma_execute`), and compiles the rest of the library units
differently from retail (`docs/toolchain.md`). `tools/trycc.py --gcc
2.6.3-psx` repeats the check.

## When only the registers differ: the permuter

A draft whose structure and frame are right but whose variables sit in the
wrong registers, or whose instructions come in a slightly different order,
is a search problem: some equivalent way of writing the C gives the
compiler's allocator and scheduler the input retail's source gave them.
`tools/permute.py` runs [decomp-permuter](https://github.com/simonlindholm/decomp-permuter)
on such a draft. It rewrites the function at random (declaration order,
temporaries, operand order, loop forms), compiles each version with the
unit's flags and scores its assembly against the function's split assembly;
0 is a match.

```
tools/permute.py dat00 death_chain_blasts --time 1800     # the function's draft, 30 minutes
tools/permute.py dat00 death_chain_blasts --prepare       # only build build/permute/dat00/<func>/
tools/permute.py dat00 sup_order_layout --region fra --time 1800   # France's draft of it
```

With `--region` the target is that release's split assembly, the draft is
the release's own (`<region>/<func>.<program>.c` among the drafts) and the
release's `REGION_` macro is defined, as `trycc.py --region` does. Those
drafts hold the function alone;
a draft without `#include` lines is compiled inside its unit (the unit's C
with the other function bodies left out). Split the release first
(`make split REGION=<region>`) after units are renamed.

For a large function, aim it: wrap the part that differs in
`PERM_RANDOMIZE( ... )` in a copy of the draft and pass that with `--draft`,
so the permuter rewrites only there; for a run of hours add `--best-only`,
or every tie is saved as a copy of the whole source.

When the difference is the order of independent statements (loads before or
after a store, two assignments), search that instead: `--reorder LINE`
compiles every order of the statements of the innermost block that holds
line LINE of the draft (declarations and statements that jump or are
jumped to stay put) and reports the best; `--reorder all` does every block
of the function with up to `--reorder-max` statements in a run (default 6,
720 compiles), and works on a full candidate given with `--draft`. A block of
more statements than that, with a LINE, is cut to that many round the marked
statement. It replaces the scratch scripts that tried the orders by hand.

Always give it `--time` and run it in the foreground: its worker processes
survive a parent that stalls, and leftover ones have exhausted this machine's
memory. `--time` is a hard limit: `permute.py` runs the permuter in a process
group of its own and kills the whole group when the time is up, on Ctrl-C, or
when it is itself sent SIGTERM or SIGALRM. macOS has no `timeout`; where a
caller wants an outer limit anyway, `perl -e 'alarm N; exec @ARGV'
tools/permute.py ...` stands in for it. Check `ps` after a run. Try the compiler dumps first
(`tools/ccdump.py`, [matching/README.md](matching/README.md)): they name the
number that decides a register, where the permuter only searches.

It costs processor time only, about 25 versions a second on eight cores for
a 0x8C0-byte function, so it runs before a model is asked to look again.
What it prints is a lead more often than a result. Its rewrites are
artificial (`new_var = &p->f4C` hoisted above a block), and the useful
reading is which value's lifetime or position the compiler reacted to; write
that the way a programmer would have and check with `tools/trycc.py`. It
does not help a draft with a wrong type, a wrong structure or a missing
block: fix those first, and use it when what differs is registers, a swap
or scheduling. The first run here took `death_chain_blasts` from a score of 290
to 160 in 90 seconds.

A draft whose own declarations conflict with headers that changed after it
was set aside does not compile, and the permuter then has nothing to start
from (`base score: ?` with the error); 11 of the first sweep's 47 drafts were
like that. Compile the drafts before a sweep.

The permuter cannot start a draft that uses GTE opcodes in inline assembly
(`mmdl_draw_gt`: its compile script's assembler rejects `rtpt`).

## Matching notes

Everything learned about why a draft differs from retail, by the compiler pass
that decides it, is in [matching/README.md](matching/README.md): the method,
the dump tools, a symptom index and a cheap-first checklist. Blockers no
source form has reversed are in [matching/unsolved.md](matching/unsolved.md).
