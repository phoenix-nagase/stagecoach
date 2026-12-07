# The frame: size, slot order and spills

A frame size that differs is the first thing to fix in any function, and on a
large function the only thing worth fixing before registers
([large-functions.md](large-functions.md)). The frame holds, from the bottom:
the outgoing argument area, locals in declaration order, spill slots, and the
saved registers. Dumps: `.greg` (`cc1 -dg`: reload's "Spilling reg N" lines and
every pseudo's hard register; a pseudo in "regs to allocate" with no
conflicts and no disposition is a slot), `.combine` (`cc1 -dc`) for `(use (reg
N))` insns.

## <a id="use-reg"></a>Frame 8 bytes larger with no stack access: a `(use (reg N))`

**Seen.** The build's frame is 8 bytes larger than retail's, or smaller, and no
instruction uses the difference.

**Why.** A counted `for` loop whose exit test is duplicated at entry leaves a
`(use (reg N))` of a never-set pseudo before the loop, and reload gives that
pseudo a frame slot; `if (n > 0) do ... while` does not. combine can leave one
too: when it deletes the insn that held a REG_DEAD note, `distribute_notes`
searches backwards and on reaching a label inserts `(use (reg N))` there. The
`.combine` dump shows them.

**Change it.** Match the loop form. A frame 8 bytes *short* with every block
right points at a loop written as do-while that was a `for`: retail's 80 in
`brief_map_draw` came from the `for` form (the guard-plus-`do` rewrite matched
the code with 72). A zero-fill loop counting with a separate variable (`for (n
= 0; n < width; n++)`) instead of `for (i = 0; ...)` removed an extra slot in
`font_printf`. `n = 16; for (; i < n; i++)` reproduced an extra slot
(`loadscr_load`). Look for the loop form before padding the frame.

The combine kind comes from a three-insn combination whose first insn stays:
`r = sym; a = i + r; load (a)` with `r` used again. In `keycfg_draw_label` the x
and y halves of `D_800B97E8[idx]` were read as `sym + idx * 4` and `sym + 2 +
idx * 4`; cse wrote the second base as `r + 2`, so `r` had two uses and the
first address left a `(use)` (frame 0x38 for 0x30). Reading y through the
symbol at +2 under its own name (`D_800B97EA + idx * 4`) gives each base one
use and no slot. A struct array (`DVECTOR[]`, `[idx].x` and `.y`) was once
thought to make one `la` base where retail has two `lui at` loads; it does
match (Bellissima's `keycfg_btn_screen` is a `DVECTOR[22]`). The slot that
stayed
was the pointer table's (`menu_tile_prims[disp_buf]`), whose symbol register is
used again in the loop.

*Earlier belief:* "a `for` or `while` loop in a function with stack arrays adds
8 unused bytes; a `do`-`while` does not." That is this mechanism; it does not
depend on stack arrays.

In `sndtest_draw` (dat00/62720, parked) the build had three such slots
(two from `short` compares at labels in a min/max loop, one from a `for (i =
0; i < cnt; i++)` tile loop): `i = 0; if (cnt > 0) do { ... i++; } while (i
< cnt);` removed the third and gave retail's 0x60. Combine's slots are
allocated after the spilled user variables (by pseudo number), so they also
move a spilled local's offset.

**Examples.** `brief_map_draw` (dat00/70DCC), `font_printf` (dat00/47220), `keycfg_draw_label` (dat00/keycfg), `sndtest_draw` (dat00/62720, parked).

## <a id="dead-pseudo"></a>Dead pseudos that still get slots

**Why.** A signed halving `x / 2` leaves a dead pseudo (the sign-bit shift)
that global-alloc gives a stack slot even though combine removes it; a dead
sign-extension of a `short` compare costs one too.

**Change it.** `x >> 1` (when `x` is known positive) gave retail's 64-byte frame
in `death_blast_column`. Where retail's frame was 8 bytes larger with no visible
use, `char buf[8]` sized to the real buffer absorbed a dead sign-extension
(`dmgcost_frame`). Dropping a `t = G` local also removed 16 extra frame bytes
(`keycfg_draw_pad3`).

**Examples.** `death_blast_column` (dat00/38640), `dmgcost_frame` (dat00/70DCC), `keycfg_draw_pad3` (dat00/keycfg).

## <a id="unused-locals"></a>Unused locals and padding

**Seen.** A frame bigger than anything the function touches.

**Why.** This compiler still allocates an unused local array (and a struct
or `volatile` local). An unused plain scalar takes neither a slot nor a
register: 49 such locals tagged `FAKE(pad)` were deleted with the build still
byte-identical, among them the two leaf functions in save_card.c whose 8-byte frame
comes out by itself.

**Change it.** Declare the local that makes the frame, tagged `FAKE(pad)`
([../tags.md](../tags.md)): 16 bytes in
`disp_present`; `int
pad[2]` after the last array (`ai_fly_to_obj`); `int pad[4]` with
`gamecfg_update`'s options struct; one oversize `int d[26]` with constant-vector
copies; a stack local wider than the code uses (one record only ever had two
fields written but needed four). Locals starting at 24 in a 176 frame whose
saves start at 160 means an 8-byte local declared first and a smaller buffer
(`int unused[2]; char buf[0x68]`), not a larger buffer. An extra stack local
adds a slot at the low end of the frame; it does not reproduce a spill slot,
which sits at the high end. A local retail keeps in the frame with no address
taken: declare it `int d[2]` (a one-element array still lives in a register).

Do not pad an empty 8-byte frame (`addiu sp,sp,-8` with nothing stored): it
came out by itself once the rest matched, and `int pad[2]` made it 16. A leaf
function's frame adjustment in mid-function (`addiu sp,-8` before a loop, `+8`
at its exit) is an 8-byte frame whose `addiu` the scheduler moved down; an
unused `int pad[2]` gives 16, not 8 (`sup_order_layout`).

**Examples.** `disp_present` (main/boot), `ai_fly_to_obj` (dat00/38640), `sup_order_layout` (dat00/70DCC).

## <a id="slot-order"></a>Which local goes where

**Why.** Locals get stack slots in declaration order, the first declared
lowest. An address-taken scalar local gets its slot when its address is
first taken, an array local at its declaration; an array declared at the top is
allocated below the address-taken scalars, in an inner block after them. An
address-taken scalar (a `va_list` stepped by the SDK's `va_arg`) gets an
8-byte-aligned slot.

**Change it.** Order the declarations (`fog_clut_fade`: the colour array at
0x10, then the `RECT`, then the pixel buffer). To put an array above scalars,
make the scalars an array too. An unused `volatile` local declared first moves
the others up by its size (`StCdInterrupt`'s status shorts at 0x22, 0x24). A
local array initialised with addresses is built in a stack temporary, and a
later block-local takes the temporary's slot.

**Examples.** `fog_clut_fade` (dat00/4BCA0), `menu_link_parts_by_ids` (dat00/62720), `StCdInterrupt` (dat01/libcd).

## <a id="spills"></a>Spill slots follow pseudo order

**Seen.** `lw/sw` traffic on stack slots in another order or another register;
`lui t5,0xFF00` at each use.

**Why.** reload gives the pseudos that got no register their stack slots in
pseudo order, lowest first, and pseudo numbers follow declaration order. A
hoisted constant that gets no hard register is given a stack slot too, and
reload traffic through one temporary is spilling: in `acsel_draw_gauges` retail's
`lw/addiu/sw t5` on `0x30(sp)`/`0x38(sp)` and the `lui t5,0xFF00` at each use are
two offsets and two hoisted constants that got no register. Written as plain
`int` locals, they spill the same way.

**Change it.** Declare the spilled locals in retail's slot order: in
`flt_init_player` declaring `i, f14, f18, flags` first put them at 16, 24, 32, 40
as in retail. A loop indexing a local array (`p[i]` over a stack array) keeps
the array's address in a pseudo that may be spilled; declaring `int *p = t`
makes it a register instead (retail's choice shows as a stack reload of the
address). Indexing the array directly instead of through a copied pointer
changes which values are spilled (`boot_init_prims`).

*Earlier belief:* declaration order did not move the spill slots of
`flt_init_player`; that draft had other pseudos in between.

**Unresolved.** In `flt_init_player` retail also keeps values across a call in
the argument registers of an earlier call and puts four spilled pseudos in the
opposite slot order ([unsolved.md](unsolved.md#global-alloc)).

**Examples.** `flt_init_player` (dat00/flt_main, still assembly), `acsel_draw_gauges` (dat00/70DCC, still assembly), `boot_init_prims` (main/boot).

## <a id="spill-regs"></a>Reload's spill registers

**Why.** Reload takes call-clobbered registers that are never live first, so
the entry-block constant stores to spilled locals use the first `t` registers
left free elsewhere. Pseudos evicted from the spill registers take stack space
that can end up unused.

**Change it.** Retail's `t6`/`t7` against a draft's `t4`/`t5` meant retail's
loops kept two more values in `t` registers (a hoisted `&D_800BC790` and a
second giv); the entry code cannot be fixed on its own. A frame 16 bytes larger
with the same slots used is not a spill-register effect (corrected): see
[unused slots](#use-slots) below.

**Examples.** `hud_update_targets` (dat00/2A064).

## <a id="use-slots"></a>Unused 8-byte slots above the spill slots

**Seen.** Every spill slot at the same offset as retail, but the frame 8 or 16
bytes larger, the extra bytes above the last spill slot and never referenced.

**Why.** When combine folds a computed value into its use (an address sum
into a `lw`) and cannot place that value's REG_DEAD note before reaching a
CODE_LABEL, it emits `(use (reg N))` after the label (`distribute_notes`).
Pseudo N is then never set, belongs to no class ("ST_REGS or none" in
`ccdump conflicts N`), and reload gives it a stack slot that no insn uses.
Each such pseudo is 8 bytes of frame. `ccdump insns lreg` lists them as
`(use (reg:SI N))` with uids above the last insn's.

**Change it.** Count the USE pseudos and find the one retail does not have:
in `hud_update_targets` one comes from CSE sharing a `la D_800BC790` between
`D_800BC790[best]` and a following `D_800BC790[0]` in the same extended
block (retail loads `[0]` with its own `lui/lw`); replacing that `[0]` (probe
only) shrank the frame by 8. What removes both slots (frame as retail): reading `[0]` through a second
declaration of the same symbol (`extern int *OBJS[] __asm__("D_800BC790");`,
`OBJS[0] + 9`): the two `symbol_ref`s are different rtx, so CSE does not
rename the register. That is an alias, not the source form. A table whose
element type is a struct pointer with a member argument (`T[0]->pos`, no
cast in between) was tested and is the plain form again (frame +16). What
matched without an alias is the other side: the indexed read written as an
integer sum with a shift, `*(int **)((int)D_800BC790 + (best << 2))`. An
`ARRAY_REF` (or `(char *)T + best * 4`) expands to `(plus (mult idx 4) sym)`,
which is not a legitimate address, so the symbol is forced into a register
(`la`) that the later `[0]` read is renamed to; with the shift already in a
register the sum `(plus reg sym)` is legitimate as it stands, no symbol
register exists, and `[0]` keeps its own `lui/lw` with no USE. A byte offset
in a variable (`o = best * 4; *(int **)((char *)T + o)`) does the same; a
table pointer stepped in two statements (`e = T; e += best; t = *e`) gives
the code but leaves a USE of `e`. Tagged FAKE(expr) in `hud_update_targets`.
How the register arises: an rvalue `D_800BC790[0]` (call argument
`D_800BC790[0] + 9`, modifier 0) goes through `change_address`, which calls
`memory_address` and forces the constant address into a register (`(set R
sym)`, `(mem R)` in the `.rtl` dump); CSE then renames `R` to the symbol
register of an earlier `D_800BC790[x]` in the same extended block. A `[0]`
read as the base of another access (`D_800BC790[0][5]`, expanded under
EXPAND_SUM) stays `(mem (symbol_ref))`, which CSE never rewrites
(`find_best_addr` skips constant addresses). Reading `[0]` before `[x]` in
the same block (`f(D[0] + 9, q = D[x] + 9, &a)`) removes that block's USE but
leaves one shared `la` where retail has two `lui`. Ruled out: `&D[0][9]`,
`->pos` of a struct cast, `(char *)` and `(int)` casts, `*D + 9` (the front
end folds all of them to the same sum).

Slots are handed out in pseudo-number order after the declared stack locals,
so their offsets say where each pseudo was created: a variable declared in an
inner block is numbered after the temporaries of all code before that block,
and a pseudo made by a later pass (the duplicated exit test of a `for` loop)
after everything. Before steering the number of USE slots, question the size
of any local array above them: `sndtest_draw` sat at 2 words (a spill slot
at sp+0x20 for retail's sp+0x28) with `char buf[16]` sized to fit the frame,
a do-while with a hand-written guard to avoid the `for` loop's USE, and the
spilled variable declared at the top. Retail was `char buf[8]`, a plain `for`
and the variable declared in its loop body: four slots `[use, use, b, use]`
at 0x18..0x30. An unused frame gap can be several USE slots and a smaller
array rather than one array.

**Examples.** `hud_update_targets` (dat00/2A064), `sndtest_draw`
(dat00/62720).

## <a id="caller-saves"></a>Caller-save slots around a call

**Seen.** `sw t0,64(sp); sw t8,68(sp)` before a `jal` and the matching `lw`s
after it, inside a loop; the build saves one more `t` register there (or a
second group elsewhere) and its frame is 8 bytes larger.

**Why.** `-O2` turns on `-fcaller-saves`. A pseudo that crosses calls and has
more than four times as many refs as calls crossed (`CALLER_SAVE_PROFITABLE`)
may take a call-clobbered register, and reload saves it around each call in a
frame slot. Refs are weighted by loop depth, so a value set in an outer loop
and read in an inner one with a call qualifies easily. A value read before it
is set (a variable carried from the previous pass of an outer loop) is live
through every loop of the body and crosses calls it never meets in the source.

**Change it.** Count the build's caller-save slots against retail's and find
the extra pseudo (`conflicts N` says "crosses 1 call"; `rank` gives its
register). Retail keeping that value in an `s` register means it was not
profitable there: fewer refs (a different variable or a recomputed value), or
no carried life. In `brief_terrain_draw` (dat00/70DCC, parked) the extra spills
came from one `prim` pointer reused for two primitive lists (quads, then the
colour triangles): a variable per list gave retail's size and spill count;
the residue there is global-alloc order (`m` and `z` in each other's
`fp`/`t8`).

**Examples.** `brief_terrain_draw` (dat00/70DCC, parked).

