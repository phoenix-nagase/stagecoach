# Toolchain

Matching retail output means reproducing the whole original chain, not just a
compiler. Each stage below is pinned, and each flag is there because a byte
somewhere depends on it.

```
cpp  →  cc1  →  maspsx  →  as  →  ld
```

`make toolchain` builds the compiler from source and checks out the assembler
shim. The compiler sources are patched to build under a modern host compiler
and configured for the `mips-sony-psx` target. The shim, maspsx, is used
unmodified at a pinned commit; `make toolchain` also resets a checkout that
carries local changes. `MASPSX_DIR` (a make variable, or the environment, which
`tools/trycc.py` and the tools built on it read too) points the build and the
tools at another checkout.

## Compiler

GCC 2.7.2. The built `cc1` identifies itself as

```
GNU C 2.7.2 [AL 1.1, MM 40] Sony Playstation
# -mgas -msoft-float
# (-G value = 0, Cpu = R3000, ISA = 1)
```

Evidence for this era:

- The Psy-Q library stamps linked into the executable are dated December 1996
  (see [`executable.md`](https://github.com/phoenix-nagase/bellissima/blob/main/docs/executable.md)).
- 282 of the 340 epilogue delay slots in the retail image are unfilled. That
  rules out 2.8.x, which fills them. (2.7.2 writes the epilogue as text after
  its delay-slot pass, and moves an instruction into the return's slot only
  in a function with no stack frame: 37 of the 109 frameless returns in
  dat00's game units are filled, and none of the 500 framed ones except five
  that pop the stack there.)
- Twenty-three library functions match on these settings, exercising register
  allocation, constant materialisation, store ordering, branches and
  cross-jumping.

Five loop functions — byte fill, word clear and byte copy — also match, and
they are the most useful evidence so far. Each allocates an 8-byte stack frame
it never stores anything into, and each compiles a `while (n--)` into a counter
preloaded with `n - 1` tested against `-1`, with the pointer increment in the
branch delay slot. A compiler of a different vintage would not produce that
shape, let alone that frame.

Calls and register spilling are covered too. Six thin wrappers match, each
saving `$ra` and calling a single function without the tail call being turned
into a jump. `0x801D42B4` matches with `s0` held across a call, the argument
shuffled into place, the call's return value stored afterwards and an unrelated
store placed in the branch delay slot.

Taken together — frames, loops, calls, spilling, cross-jumping, delay-slot
filling and constant materialisation — the pairing is on solid ground. What
remains untested is mostly scale: nothing converted yet is large enough to
force register pressure or non-trivial scheduling decisions.

Alternative versions build the same way, if the hypothesis needs revisiting:

```sh
tools/get_toolchain.sh 2.6.3-psx
tools/get_toolchain.sh 2.8.1-psx
tools/trycc.py --gcc 2.6.3-psx candidate.c 0x801DB4F0 0x154   # a candidate under another build
```

GCC 2.6.3 has been tried, for the library half in particular. Another
PlayStation project builds Sony's libraries with GCC 2.6 and matches a
`setIntr` whose C is the same as the draft parked here, which suggested Sony
compiled the PsyQ libraries with an older compiler than Namco used. It did
not: with 1,377 functions in C, 2.6.3 compiles 63 of the 67 units differently
from 2.7.2 (about 9% of their assembly lines, library units included), and
2.7.2 is the one that matches retail. For the four library drafts parked at
the time (`setIntr`, `StGetNext`, `timeout`, `dma_execute`) the two compilers
emit the same code, so the version is not what separates those from retail
either. Game and libraries were built with 2.7.2.

A game names its compiler in the project file, `[build] compiler`
(`gcc-2.7.2-psx` when it names none; `gcc-2.8.1-psx` for Ace Combat 3), and
every tool that compiles a candidate runs that build, its cpp given the
defines the game's Makefile passes for it: `-D__GNUC__=2`, plus
`-D__GNUC_MINOR__=8` for 2.8.1. `tools/get_toolchain.sh` with no argument
builds it. `--gcc` on `trycc.py` still tries another build against the same
candidate, with that build's defines.

old-gcc has a native macOS build script for 2.7.2 and 2.8.1 only;
`tools/patches/gcc-2.6.3-psx-macos.sh` is the one for 2.6.3 and
`tools/patches/gcc-2.8.0-psx-macos.sh` the one for 2.8.0 (old-gcc's 2.8.1
script with the version changed), which `tools/get_toolchain.sh` copies into
place. 2.8.0 was built to test Ace Combat 3's SDK and compiles its
INTR.OBJ exactly as 2.8.1 does: not the libraries' compiler.

Three more build scripts in `tools/patches/` cover the other builds a game's
libraries may need, natively on macOS (x86_64 and aarch64), and are written
for any game: `gcc-2.7.x-macos.sh` for plain FSF GCC 2.7.0, 2.7.1, 2.7.2.1,
2.7.2.2 and 2.7.2.3 (`tools/get_toolchain.sh 2.7.2.1`), `gcc-2.9x-psx-macos.sh`
for the PlayStation builds of egcs 1.1.2 (GCC 2.91.66) and GCC 2.95.2
(`get_toolchain.sh 2.91.66-psx`, `2.95.2-psx`), and `binutils-old-macos.sh` for
the assembler of binutils 2.7, 2.8.1 and 2.9.1, built as `mipsel-elf` to
compare a period gas with today's (`get_toolchain.sh binutils-2.9.1` installs
`bin/as` and `bin/objdump` in `tools/toolchain/binutils-2.9.1/`). The two GCC
scripts run in old-gcc's checkout (`tools/src-old-gcc`, where `get_toolchain.sh`
copies them), use its `patches/` and `tests/` and end by running its tests on
the new `cc1`; the output is `build-gcc-<version>/` there, which
`get_toolchain.sh` installs as `tools/toolchain/gcc-<version>`. Each takes a
source tarball as its last argument, and `CONFIG_DIR` may name a directory with
a recent `config.guess` and `config.sub`; given both, nothing is downloaded
(without them the source comes from where old-gcc's Dockerfile fetches it and
the two config files from pinned gcc-mirror commits). `get_toolchain.sh
--dry-run <version>` says which script it would run and builds nothing.
Apple's arm64 ABI passes the variadic arguments of a call on the stack, which
the 2.9x script works around in `expr.h`/`expr.c` (a function called through a
`(rtx, ...)` pointer would read garbage). GCC 2.95's cpp takes no `-undef`:
the tools leave it out for a build of 2.95 or later (`project.cpp_flags`), so
its `cpp` needs no wrapper.

## Assembler

The original assembler is emulated by `maspsx`, configured for version 2.34 to
match the December 1996 libraries, with its output handed to a MIPS-targeting
GNU `as`.

This stage is not optional, but it does not choose what goes in a branch
delay slot. `cc1 -O2` fills delay slots itself (its `reorg` pass) and writes
each filled branch, with the instruction it chose, between `.set noreorder`
/ `.set nomacro` and `.set macro` / `.set reorder`. Every other branch and
jump is left in a `.set reorder` region, and there the original assembler
only appended a `nop`; it never moved an instruction in. maspsx does the
same: it puts each function under `.set noreorder` and writes a `nop` after
every branch or jump the compiler left in a reorder region. GNU `as` on its
own would instead swap the previous instruction into the slot. For an empty
function `cc1` emits a bare `j $31` with nothing after it, and the shim adds
the `nop`; without it that function assembles to 4 bytes instead of 8 and
everything after it shifts.

So a `nop` in a branch delay slot where a draft has an instruction (or the
reverse) is a difference in the C, never in the assembler: five parked
functions that differed only there all matched once the C changed, with
maspsx untouched (`docs/matching/jump-reorg.md`). What
the assembler does decide is the `nop` after a load whose result the next
instruction uses, and the expansion of macros (`li`, `la`, a store to a
symbol); `cc1` marks the first as `#nop`. `tools/ccasm.sh` prints the nop the
assembler will add after an unfilled branch.

The unfilled-delay-slot statistic above is therefore a fact about the
compiler's version, not about the assembler.

**A unit assembled by gas itself.** Not every object in an image went
through ASPSX. Sony's own libraries from Psy-Q 4.3 on, as linked into Ace
Combat 3, show an assembler that fills delay slots the way gas does at
`-O2`: in a `.set reorder` region the instruction before a jump moves into
its slot unless something forbids it. The sign in the image is the pair of
epilogues: a function that restores only `$ra` ends `lw $ra; addiu $sp;
jr $ra; nop` (the load of `$ra` cannot sit right before the jump, so
nothing moves), and one that restores more ends `...; jr $ra; addiu $sp`;
a store written before a `jal` is found in its slot. Neither compiler
writes that alone: 2.7.2 through maspsx leaves every such slot empty, and
2.8.1 fills the epilogue's slot itself, also where only `$ra` is restored
(`lw $ra; nop; jr $ra; addiu $sp`, 209 times in Ace Combat 3's game code and
never in its SDK). Count the three epilogue forms per library before
choosing a compiler; "filled or not" alone reads as two compilers mixed in
one object.

The compiler of those libraries is a third one. GCC 2.7.2 writes their
epilogues and stands in, matching the functions that do not show the
difference; the real one keeps a symbol's address in a register across
several accesses to its members where 2.7.2 addresses each by symbol (as
2.8.x does with `-mno-split-addresses`, which matches those functions and
not the epilogues), and gives a leaf with a counted loop no frame where
2.7.2 gives it 8 bytes. 2.6.3, 2.8.0 and 2.8.1 were tried; a Cygnus
snapshot between 2.7.2 and 2.8.0 (old-gcc's `gcc-2.7.2-cdk`) is the
candidate not yet tried.

A game's Makefile names such units, as it names a unit's `-G`:

    SDK_OBJS := $(MAIN_SDK:%=$(BUILD)/src/%.c.o)
    $(SDK_OBJS): COMPILER := gcc-2.7.2-psx
    $(SDK_OBJS): ASSEMBLER := gas

`COMPILER` is the build under `tools/toolchain/` that compiles the unit
(another than `[build] compiler`), and `ASSEMBLER := gas` sends cc1's output
through `tools/gasprep.py` (each `move` written as the period's `addu`;
today's gas encodes it as `or`) to gas at `-O2`, without maspsx: gas places
the load-delay nops, expands the macros (`div` with its checks) and fills
the slots. Such a unit is assembled with the Makefile's own `GAS_CFLAGS` (`tools/trycc.py` reads them; without that variable, gas at `-O2` and no `-no-pad-sections`), without `-no-pad-sections`: each of
those objects' code is padded with nops to a multiple of 16 bytes from its
start (LIBCD EVENT.OBJ's 0x144 bytes take 0x150), which is gas rounding
the section, and a unit whose last function is C needs the same padding. `tools/batch.py` reads those lines (`unit_compiler`,
`unit_assembler`), and `tools/trycc.py` compiles a candidate for an address
with its unit's compiler and assembler (`--gcc` and `--as` override). So does
`tools/permute.py` (its `compile.sh` runs the unit's cpp, compiler, assembler
and `CC1FLAGS +=` options, `unit_cc1_flags`) and `tools/asmdiff.py` (which
used the project's compiler and maspsx, and so marked the calls and jumps of a
gas-assembled unit "reloc: wrong address": gas fills delay slots, and its
words sit at other offsets than maspsx's). The other tools built on
trycc's flags (`autodraft.py`, `checkdrafts.py`, `ccasm.sh`, `ccdump.py`)
still use the project's compiler and maspsx: for such a unit, compare with
trycc or the build.

**Later assemblers.** ASPSX 2.80 and later form the address of small data
with `addiu r,$gp,%gp_rel(sym)` where 2.34 and the versions up to 2.79 gave
`lui` and `addiu`; maspsx models it from `--aspsx-version=2.80`. Proven in C
on Ace Combat 3: its game program's `func_8004291C` takes such an address and
matches only at 2.80 or later (2.86 stands in, as maspsx models nothing
between). So an `addiu` from `$gp` in the target dates the assembler before
any function is written.

**Division checks.** ASPSX expanded the compiler's `div` macro with a
divide-by-zero check (`break 7`) and, when signed, an overflow check
(`break 6`); maspsx does with `--expand-div`. Whether a game's build did so
for every unit or only some is read from the image, not assumed: count the
`break` instructions against the `div` and `divu` ones. In Ace Combat 2 the
checks are per unit (the Makefile's `EXPAND_DIV` names them); in Ace Combat 3
every compiled division in the image, game and SDK, carries them, so
`--expand-div` goes in the project file's `maspsx_flags` for every unit, and
the only bare `div`s are in two hand-written GTE routines.

## Flags

| Flag | Stage | Why |
|---|---|---|
| `-O2` | `cc1` | matches observed scheduling and cross-jumping |
| `-G{0,8}` | `cc1`, maspsx | small-data threshold, set per file |
| `-G0` | `as` | maspsx alone decides what is reached through `$gp` |
| `--use-comm-section` | maspsx | a small common stays a common for the linker to resolve |
| `--max-comm-alignment=4` | maspsx | word alignment, as the split data defines the commons |
| `--aspsx-version=2.34` | maspsx | matches the linked library dates |
| `--dont-expand-li` | maspsx | retail expands `li` to `addiu` |
| `-march=r3000 -mabi=32 -EL` | `as` | the console's CPU, little endian |
| `-no-pad-sections` | `as` | padding would shift every later object |

`--dont-expand-li` was found the hard way. A function came out correct in
register allocation, instruction order and delay-slot contents, differing in a
single byte: retail had `0x24` where the build produced `0x34`. Those are the
`addiu` and `ori` expansions of the same `li` pseudo-instruction. The original
build left `li` for the assembler; the shim's own expansion chooses `ori`.

## The small-data threshold

Only some translation units use `$gp`-relative addressing (the boot module's
`cd_loader` and `cd_queue`, their twins in dat01 and dat00's game units), so the
threshold is set per file: `-G8` for those, `-G0` everywhere else. Three
things had to line up.

**It reaches the compiler and maspsx, not GNU as.** `cc1` does not emit
`$gp`-relative addressing itself. It emits `sw $reg,symbol` and, for a small
variable, either `.comm symbol, 4` (declared `int symbol;`) or
`.extern symbol, 4` (declared `extern`), and leaves the choice to the
assembler. maspsx makes that choice the way ASPSX did (next section) and
writes each `$gp` access out as `%gp_rel(symbol)($gp)`; GNU as runs at `-G0`
for every object and expands the rest to `lui` and `sw`. Given a non-zero
`-G`, GNU as would itself reach every small `.extern` through `$gp`, which
ASPSX never did, and applied to the split data sections it reorganises them,
moving about 63 KB of the image.

**The linker needs the anchor.** `_gp` is defined in
`config/<region>/gp.ld` (and in each program's linker script), and the
variables reached through it are defined by the split data or by
`undefined_syms_auto`. Without it the assembler's `%gp_rel` cannot be
resolved to an offset.

**The compiler defers function bodies, and the build undoes it.** With a
non-zero threshold and optimisation on, `override_options` in GCC 2.7.2's
`config/mips/mips.c` forces the global-pointer optimisation on — after option
parsing, so `-mno-gpopt` has no effect — and `mips_asm_file_start` then sends
every function's text to a temporary file that `mips_asm_file_end` appends to
the end of the output. Data and every top-level `__asm__` block go to the output
in source order. The point was to get `.extern` size declarations ahead of the
code for the system assembler; the compiler's own comment says it is unneeded
with GNU `as`.

The original build therefore deferred function bodies too, harmlessly, since its
units were all C. Here it moves every converted function after the assembly
stubs it should sit between. The compiler still leaves a marker where each
function belonged — the `.align 2` it writes before switching streams, then
`.globl name` if the function is global — so `tools/ungpopt.py` puts each body
back after its marker. It refuses rather than guesses if markers and bodies do
not pair up by count and name. Run only for units built with a non-zero
threshold.
GCC 2.8.1 writes the bodies in place under a non-zero `-G`, so a game built
with it leaves `ungpopt.py` out of its C rule.
As old-gcc builds it, 2.8.1 writes a function's literals just before the
function and its jump table inside it, at `-G0` and at `-G8`. A retail
`-G8` object of Ace Combat 3 can have all its literals before all its
tables (`tools/rocut.py --deferred` counts the literals that precede an
earlier function's table): the bodies were deferred there. `-mmips-as`
makes 2.8.1 defer them, but its output then drops `.set noreorder` and
leaves the delay slots to the assembler, so it is no switch for this.

**Measure it per release and per program.** One unit's threshold can differ
between releases: Ace Combat 3's boot program reaches its small data through
`$gp` in Japan's Rev 1 game unit (`-G8`) where USA's was measured `-G0`. And
a program that shares the game's `$gp` value need not use it: Ace Combat 3's
overlays carry the game program's `$gp` and small data of their own, yet no
instruction of the four reads `$gp`, and they are `-G0`. Look for `$gp`
instructions in a program's code before choosing its `-G`, and set the
Makefile's per-unit lines from that; `tools/trycc.py` then compiles at the
`-G` of the unit holding the address (`tools/batch.py` reads those lines).

With the reordering replaced by a plain copy, 8,511 bytes of the image go wrong;
with it, the unit builds byte-identical as one file with a converted function
above 27 stubs.

## Small data and $gp

ASPSX used `$gp` only for small data defined or common in the same file. It
learnt sizes from `.comm`, `.lcomm` and `.sdata` and ignored the size on
`.extern sym, size`, so a variable defined elsewhere was reached with `lui`
whatever its size. maspsx models exactly that, and the build uses it
unmodified at the commit `tools/get_toolchain.sh` pins. The C therefore
declares each small variable the way the original source must have:

- reached through `$gp` from a `-G8` unit: a common, `int x;` (no `extern`,
  no initialiser), in a header of the program's globals, so every unit sees
  the same common, as a header of the period would have had it;
- reached with `lui`: `extern int x;`. That covers `game_state`, the one
  initialised small variable that other units read (259 reads, all `lui`), and
  words of `.bss` objects that a unit reads as scalars;
- reached through `$gp` in one unit and with `lui` in another: `extern` in the
  header and a common in the unit that uses `$gp` (`D_800B8104` and
  `D_800B8580`, common in `536B0.c`; see below).

845 declarations went from `extern` to common when this replaced an assembler
patch (771 in `include/dat00/variables.h`, 36 in dat01's, 34 in the boot
module's, 4 in units), and the build stayed byte-identical. Three settings make
it link:

- maspsx gets `--use-comm-section`, so a small common goes back out as
  `.comm sym,size,align`. Without it maspsx gives each common storage of its
  own, a local label and `.space` in the object's `.sbss`: every unit reaches a
  private copy, and the link fails with ``.sbss' referenced in section `.text'
  of build/usa/src/dat00/536B0.c.o: defined in discarded section `.sbss'`` (the
  generated script discards the `.sbss` of a C object that has no `.sbss`
  piece in the yaml).
- Every common has a definition at retail's address: a label in the split data
  or an assignment in `config/<region>/undefined_syms_auto*.txt`. GNU ld
  resolves a common to a regular or script-defined symbol of the same name and
  allocates nothing (no map has an "Allocating common symbols" section). A
  common with no definition would be allocated in COMMON, moving the image,
  and the verify would show it.
- `--max-comm-alignment=4`: maspsx aligns a `.comm` to its size rounded up to a
  power of two, and ld warns that the split data's word-aligned definition of
  an 8-byte common is less aligned (17 warnings, all from `flt_main.c`). Nothing is
  allocated, so the cap changes no byte.

The rest of what ASPSX 2.34 did, as maspsx and GNU as at `-G0` produce it:

- a bare load or store of a small common: `$gp`, with the load-delay `nop`
  ASPSX put after it;
- `sym+N` of a common: `lui` and `%lo` (maspsx refuses `$gp` at an offset of a
  `.comm` before 2.70; evidence below);
- `la` of any symbol: `lui` and `addiu` (2.34 never took an address through
  `$gp`; `cdld_sync_cb` was the first function to show it);
- an indexed load or store, `sym(reg)`: `lui`, `addu` and `%lo`, whatever the
  symbol's size.

**One gap in maspsx.** When the instruction before an indexed access loads the
index register, as in `lbu $2,%gp_rel(msel_choice)($gp)` then
`lbu $4,D_800B83E8($2)`, maspsx counts the indexed access as a `$gp` one if
the symbol is small data of the file (what GNU as at `-G8` would make of it,
`addu $at,$2,$gp`), and puts a `nop` between. Its own expansion starts with
`lui $at`, which does not read the index, and retail has no `nop`. Three
places in dat00 have the pattern, all indexing `D_800B83E8`:
`msel_init` (`6991C.c`, where it is `extern`), `msel_mission_init`
(`menu_select.c`) and `msel_map_frame` (`70DCC.c`). The last two units hold it as a
common, so there the indexed view is declared under the label
`D_800B83E8+0` (an `ALIAS`), which maspsx does not take for the common and
which assembles to the same `lui`/`%lo` pair.

**Statics.** A `.sbss` static was `.lcomm` in its file, and before 2.70 ASPSX
reached one through `$gp` at an offset too. A unit that owns its `.sbss`
(`docs/workflow.md`, "Cleared data") defines its statics as `static`, maspsx
puts them in the object's `.sbss` in the order of their declarations, and a
field at an offset comes out through `$gp` as in retail (`cdld_filter.channel`
in the boot module and dat01). Where a unit does not own its `.sbss` yet,
every static is still a common defined by the split data, its field at an
offset comes out as `lui`, and such a field is declared as its own scalar
common under its own name (`docs/matching/data.md`, "A `$gp` symbol at an
offset needs its own name"; `hud_gauge_prims_1`, `sndtest_peak_r`).

### `$gp` only at offset zero of an external

Retail reaches a small common or extern through `$gp` only as a bare symbol. A
field or element at a constant offset, `sym+N`, gets `lui` and `%lo`: a RECT at
`0x800B8390` has `x` through `$gp` and `y`, `w`, `h` through `lui`, and
`&title_wipe_rect` is passed on. The counts over dat00's six game units (8,708 `$gp`
accesses; 330 direct `lui` loads and stores into `.sdata`/`.sbss`/small
common, plus 183 indexed and 271 address-takings, which are `lui` under any
rule):

- 63 direct `lui` accesses (18 addresses, all small commons) sit 1 to 7
  bytes after a symbol that is reached through `$gp`, has its address taken, or
  is indexed, in the same function for 16 of the 18. None of those 18 is ever
  reached through `$gp`.
- None of the 7,375 `$gp` accesses to small commons lands inside an object
  whose start the same function takes the address of or indexes.
- The rest are `game_state` (259, the initialised variable above), two in
  crt0, and six in `demo_draw`: bare accesses (four of `0x800B8104`, one a
  store through `$at`, two of `0x800B8580`) through `lui`. Both variables are
  used by no other function except `demo_init`, in the same unit, which
  stores both through `$gp`.

So a pair of words where the first is reached through `$gp` and the second with
`lui` is one two-word common: `D_800B8040`, `hud_prims`, `hud_gauge_prims` and
`sndtest_peak_l` are declared as two-element arrays.

That pair fits ASPSX's rule: `$gp` only for a symbol it has seen as small data
in the same file. `demo_init` sets both, so its file is the likely owner,
with `int D_800B8104;` (a `.comm`); `demo_draw` saw only an `extern`.
Either the two functions were in different files, so `demo_main` is more than one
unit with a boundary between `0x8006A290` and `0x8006B6B0`, or the definition
came between them in one file and the original toolchain emitted functions in
source order (one pass, no `.comm` yet at `demo_draw`). The second reading
does not hold for this compiler: with a non-zero `-G` cc1 defers every function
body to the end of its output, so the `.comm` and `.extern` lines of a file
come before all of its code (checked: a function, then `int x;`, then a second
function gives `.comm x,4` above both bodies). A one-pass assembler would have
seen the `.comm` before `demo_draw`, so the two functions were in
different files, with the boundary at `0x8006B3CC`, `0x8006B5FC` or
`0x8006B6B0`. Nothing says which: `demo_texts_update` and `demo_texts_draw` touch
neither variable (each reaches `demo_text_count` and `D_800B84E0` through `$gp` and
`demo_texts` through `lui` as any `-G 8` unit does), so the evidence allows
all three, and the latest, `0x8006B6B0`, is taken. The unit is split there:
`demo_main.c` ends at `0x8006B6B0` and `536B0.c` (file offset `0x536B0`) starts
with `demo_init`. The read-only data (`0x800190D0`-`0x800191C4`, the jump
tables of `demo_init_objects` and later) is all after the boundary, so `536B0` owns
it and `demo_main` owns none; neither has data or `.bss` of its own. The two
variables are `extern` in `dat00/demo.h` and common in `536B0.c`. If a
later match shows one of the two moved functions needs the other side, move
the line in `config/usa/dat00.yaml` and the functions with it.

The alternative, that these are fields of something too big for small data,
does not hold: the small-common area holds only objects of at most 8 bytes
(anything larger goes to `.bss`), and `x` of the RECT is reached through `$gp`.
A RECT is exactly 8 bytes, so at `-G8` `cc1` writes `.comm title_wipe_rect, 8` and
`sh $0,title_wipe_rect+2`, and maspsx gives the offset `lui`.

Statics are different. 37 `$gp` accesses in `.sbss` (13 objects) are at an
offset into an array the function indexes or a RECT-like object whose address
it passes (`0x800B7B78`, `0x800B7B80`, `0x800B7B88`: `+2` and `+4` through
`$gp`). maspsx models the same split: before ASPSX 2.70 it refuses `$gp` for
`sym+N` of a `.comm` symbol and allows it for `.lcomm`. The `.sdata` accesses
(123) and the boot module's and dat01's `-G8` units (138 each, no `lui` into
small data) show neither case.

### Before: a patch to maspsx

Until the commons, every global was declared `extern` and `tools/maspsx`
carried a patch (`maspsx-extern-sdata.patch`) that learnt sizes from
`.extern` lines, with gas at `-G8` making the `$gp` accesses; a list of
`extern`s whose size line was dropped (`plain_externs.txt`, some entries scoped
to one unit) gave `lui` where ASPSX had it. It matched the same bytes, but it
modelled an assembler that honoured `.extern` sizes, which ASPSX did not, and
it needed the exception list for what the declarations now say directly.

## Linking

The linker script is generated by the split configuration. Symbols outside the
segment — kernel entry points, addresses in overlay space — are fed to the
linker as plain assignments collected from the two generated `undefined_*`
files.

Cleared data (`.sbss`, `.bss`) is a `NOLOAD` output section after the image.
A C object's statics are placed there by the script, in the order of the
yaml's pieces; `tools/ldalign.py` adds the alignment of each object's `.bss`
to 8 that the original link had (`make split` runs it). `objcopy` therefore
stops at the last initialised byte, and `tools/padimage.py` pads the image
with zeros to a whole sector, as the original has it.

The final executable is assembled by wrapping the linked image in a PS-EXE
header, which is reproduced from its fields rather than copied.

### Division in SDK objects assembled by gas

GNU as 2.8.1 executes a register divide before checking the divisor.
Later versions put it in the branch delay slot. Where the former order
is visible in the target, set `GASPREPFLAGS := --binutils-2.8-div` and
invoke `tools/gasprep.py $(GASPREPFLAGS)` in the gas rule. Standalone
trycc and asmdiff probes resolve GAS_CFLAGS, GASPREPFLAGS and GAS_TEXT_ALIGN through
a Make dry run for the selected program, object and region. This preserves
per-object delay slot optimization and section padding. The permuter records
the expanded options in compile.sh when preparing its directory. Prepare a
fresh directory after changing the object rules. The default leaves
the assembler's choice intact.

This expands three-register div, divu, rem and remu from GCC with numeric
registers 2 through 31. Keep the normal reorder setting so gas handles
load delays and HI/LO hazards. Inline assembly delimited by GCC's APP
markers keeps its own division instructions.
