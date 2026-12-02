# Toolchain

Matching retail output means reproducing the whole original chain, not just a
compiler. Each stage below is pinned, and each flag is there because a byte
somewhere depends on it.

```
cpp  →  cc1  →  maspsx  →  as  →  ld
```

`make toolchain` builds the compiler from source and checks out the assembler
shim. The compiler sources are patched to build under a modern host compiler
and configured for the `mips-sony-psx` target.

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

old-gcc has a native macOS build script for 2.7.2 and 2.8.1 only;
`tools/patches/gcc-2.6.3-psx-macos.sh` is the one for 2.6.3, which
`tools/get_toolchain.sh` copies into place.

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

## Flags

| Flag | Stage | Why |
|---|---|---|
| `-O2` | `cc1` | matches observed scheduling and cross-jumping |
| `-G{0,8}` | `cc1`, maspsx, `as` | small-data threshold, set per file |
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

Only one translation unit in the module uses `$gp`-relative addressing, so the
threshold is set per file: `-G8` for that unit, `-G0` everywhere else. Three
things had to line up.

**It must reach the assembler, not just the compiler.** `cc1` does not emit
`$gp`-relative addressing itself. It emits `sw $reg,symbol` together with a
`.extern symbol, 4` declaring the size, and leaves the decision to the
assembler. At `-G0` the assembler expands that to `lui` plus `sw`, making the
function 28 bytes where retail has 20.

**It must not reach the split data sections.** A non-zero threshold applied to
the generated data assembly makes the assembler reorganise it, moving about
63 KB of the image. Hence per-file flags rather than a global setting.

**The linker needs the anchor.** `_gp` is defined in
`config/<region>/gp.ld`, along with the addresses of the variables reached
through it. Without it the assembler cannot turn a reference into an offset.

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
back after its marker and hoists the `.extern` declarations to the top, ahead of
every use. It refuses rather than guesses if markers and bodies do not pair up
by count and name. Run only for units built with a non-zero threshold.

With the reordering replaced by a plain copy, 8,511 bytes of the image go wrong;
with it, the unit builds byte-identical as one file with a converted function
above 27 stubs.

## A patch to the assembler shim

maspsx decides an access is `$gp`-relative only if the symbol is small data
*defined in the same file*: it learns sizes from `.comm` and `.sdata`, and its
handler for `.extern sym, size` discards the size. Every global in this project
is `extern`, defined in the split data. So it never knew these accesses were
single instructions, and never inserted the `nop` the R3000 needs between a
load and the next instruction using its result — while the assembler, which
does honour `.extern` sizes, made them single `$gp`-relative instructions.

At `-G0` this is invisible: a symbol load expands to `lui` and `lw`, and the next
symbol access's own `lui` falls into the delay slot. It surfaced at `-G8` as a
function one instruction short of retail with every other instruction in place.

`tools/patches/maspsx-extern-sdata.patch` records the size of a small `.extern`
and treats it as `$gp`-relative for load-delay purposes only.

The same patch also spells out `la` of a small-data symbol as `lui` and
`addiu`. ASPSX 2.34 never takes an address through `$gp`, but GNU as given a
non-zero `-G` turns `la` of a small symbol into one `$gp`-relative `addiu`;
The boot module's `cdld_sync_cb` was the first function to show it.
`tools/get_toolchain.sh` pins maspsx to the commit the patch was written for and
applies it. It changes nothing in units built at `-G0`.
It applies the patch only to a fresh checkout: after the patch changes,
delete `tools/maspsx` and run `make toolchain` again.

**`$gp` only at offset zero of an external.** Retail reaches a small common
or extern through `$gp` only as a bare symbol. A field or element at a constant
offset, `sym+N`, gets `lui` and `%lo`: a RECT at `0x800B8390` has `x` through
`$gp` and `y`, `w`, `h` through `lui`, and `&D_800B8390` is passed on. The
counts over dat00's six game units (8,708 `$gp` accesses; 330 direct `lui`
loads and stores into `.sdata`/`.sbss`/small common, plus 183 indexed and 271
address-takings, which are `lui` under any rule):

- 63 direct `lui` accesses (18 addresses, all small commons) sit 1 to 7
  bytes after a symbol that is reached through `$gp`, has its address taken, or
  is indexed, in the same function for 16 of the 18. None of those 18 is ever
  reached through `$gp`.
- None of the 7,375 `$gp` accesses to small commons lands inside an object
  whose start the same function takes the address of or indexes.
- The rest are `D_800B71A8` (259, the initialised variable below), two in
  crt0, and six in `func_8006A290`: bare accesses (four of `0x800B8104`, one a
  store through `$at`, two of `0x800B8580`) through `lui`. Both variables are
  used by no other function except `func_8006B6B0`, in the same unit, which
  stores both through `$gp`.

That pair fits ASPSX's own rule (below): `$gp` only for a symbol it has seen
as small data in the same file. `func_8006B6B0` sets both, so its file is the
likely owner, with `int D_800B8104;` (a `.comm`); `func_8006A290` saw only an
`extern`. Either the two functions were in different files, so `51B54` is
more than one unit with a boundary between `0x8006A290` and `0x8006B6B0`, or
the definition came between them in one file and the original toolchain
emitted functions in source order (one pass, no `.comm` yet at
`func_8006A290`). The second reading does not hold for this compiler: with a
non-zero `-G` cc1 defers every function body to the end of its output, so the
`.comm` and `.extern` lines of a file come before all of its code (checked: a
function, then `int x;`, then a second function gives `.comm x,4` above both
bodies). A one-pass assembler would have seen the `.comm` before
`func_8006A290`, so the two functions were in different files, with the
boundary at `0x8006B3CC`, `0x8006B5FC` or `0x8006B6B0`. Nothing says which:
`func_8006B3CC` and `func_8006B5FC` touch neither variable (each reaches
`D_800B8344` and `D_800B84E0` through `$gp` and `D_801F7EA0` through `lui`
as any `-G 8` unit does), so the evidence allows all three, and the latest,
`0x8006B6B0`, is taken. The unit is split there: `51B54.c` ends at `0x8006B6B0`
and `536B0.c` (file offset `0x536B0`) starts with `func_8006B6B0`. The
read-only data (`0x800190D0`-`0x800191C4`, the jump tables of
`func_8006C4E0` and later) is all after the boundary, so `536B0` owns it and
`51B54` owns none; neither has data or `.bss` of its own. `D_800B8104` and
`D_800B8580` are listed in `plain_externs.txt` scoped to `dat00/51B54`
(below), so `func_8006A290` gets `lui` and `func_8006B6B0` `$gp`. If a later
match shows one of the two moved functions needs the other side, move the line
in `config/usa/dat00.yaml` and the functions with it. Modelled here, the
accesses come out as retail's only with the `.extern` lines dropped, not with
`extern int X[];`: an array's address is computed once into a register for a
read-modify-write (`la` then `lw`/`sw`), where retail has `lui` at each access.

**Per-unit entries.** `config/<region>/plain_externs.txt` takes `NAME` (every
unit) or `NAME @<program>/<unit>` (that unit only; program `main`, `dat00` or
`dat01`, unit the source file's stem: `src/dat00/51B54.c` is `@dat00/51B54`,
`src/5AF4.c` is `@main/5AF4`). All of the build (the Makefile rule, through
`tools/ungpopt.py`), `tools/trycc.py`, `tools/asmdiff.py` and
`tools/permute.py` read it through `tools/plainext.py` (`names_for(program,
unit)`). A candidate for a function is compiled as its unit would be: trycc
and asmdiff take `--unit <stem>` and, without it, use the unit that holds the
address (from the split config), so a function in `51B54` sees the two names
dropped and one in `536B0` does not. `tools/rename.py` renames scoped entries
in their program's list.

The alternative, that these are fields of something too big for small data,
does not hold: the small-common area holds only objects of at most 8 bytes
(anything larger goes to `.bss`), and `x` of the RECT is reached through `$gp`.
A RECT is exactly 8 bytes, so at `-G8` `cc1` writes `.extern D_800B8390, 8`
and `sh $0,D_800B8390+2`, and leaves the choice to the assembler. GNU as given
`-G8` makes both `$gp`-relative.

Statics are different. 37 `$gp` accesses in `.sbss` (13 objects) are at an
offset into an array the function indexes or a RECT-like object whose address
it passes (`0x800B7B78`, `0x800B7B80`, `0x800B7B88`: `+2` and `+4` through
`$gp`). Upstream maspsx models the same split: before ASPSX 2.70 it refuses
`$gp` for `sym+N` of a `.comm` symbol and allows it for `.lcomm`. The `.sdata`
accesses (123) and the boot module's and dat01's `-G8` units (138 each, no
`lui` into small data) show neither case.

The patch extends upstream's `.comm` rule to `.extern` symbols: a load or store
of `sym+N` with a small `.extern` size is written out as `lui` and `%lo`
(through `$at` for a store), and bare `sym` is left to the assembler's `$gp`.
Every global here is `extern`, statics included, so a static reached at an
offset now comes out as `lui` where retail used `$gp`. None is converted yet;
until there is a way to mark a symbol as local, declare each such field of a
static as its own scalar.

An indexed access, `sym(reg)`, is `lui`, `addu` and `%lo` in retail whatever
the symbol's size. Upstream maspsx spells that out for loads but passed
indexed stores to GNU as, which for a small symbol adds `$gp` instead
(`addu $at, $v1, $gp; sb ..., %gp_rel(sym)($at)`); the patch expands stores
the same way as loads. So a small array that is both reached bare through
`$gp` and indexed (`D_800B7B70[4]`, set by `func_80077518` and read bare by
`func_80077CC4`) is declared with its size, and one declaration serves both.

The patch is right for nearly every global, but ASPSX itself did not honour
`.extern` sizes: it used `$gp` only for small data defined or common in the
same file. The project declares every global `extern`, so the difference shows
only for a variable defined with an initialiser in one unit and reached from
others, which the original reached with `lui`. Those are listed in
`config/<region>/plain_externs.txt`, and `tools/ungpopt.py` drops their
`.extern` lines (an entry can be limited to one unit, see above). In dat00 only `D_800B71A8` (259 reads) is such a variable;
no initialised small variable is reached through `$gp` from more than one
unit, while 196 small commons are.

## Linking

The linker script is generated by the split configuration. Symbols outside the
segment — kernel entry points, addresses in overlay space — are fed to the
linker as plain assignments collected from the two generated `undefined_*`
files.

The final executable is assembled by wrapping the linked image in a PS-EXE
header, which is reproduced from its fields rather than copied.
