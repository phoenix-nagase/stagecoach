# CSE, combine and the address forms they leave

cse runs twice: once before loop.c and once after it ("cse2", "cse after
loop"). Between them they decide which addresses and values are kept in a
register and which are recomputed, which symbol an address is derived from,
and which of two equal registers a value is read from. combine then merges
insns. The dumps are `.cse`, `.cse2` and `.combine` (`tools/ccdump.py cand.c
-G 8 keep DIR`).

Recurring theme: when retail recomputes an address the build keeps in a saved
register (or the reverse), the fix is usually to change *what cse can see*:
which symbol names the address, whether a label ends the path, whether a
register still holds the value.

## <a id="extended-block"></a>cse works per extended block and starts afresh at a label

**Seen.** An address kept in a register and others derived from it
(`la v0,&m[4]; addiu a0,v0,-8`), or `la sym+25` and `addiu -25` in the other
arm, where retail has full `lui/addiu` pairs; or the reverse.

**Why.** Which constant address cse keeps in a register (and derives the
others from) is the first one it meets in an extended block. cse follows a
path through skip-blocks (`m = a; if (m < b) m = b;`) but a join label ends
it. The same decides whether scalar globals are reloaded after a branch:
`s4 = A; if (f) s4 = B;` keeps every global loaded before it, while `if (f)
s4 = A; else s4 = B;` (one `bnez` with `A` in its slot after jump2, so the
asm looks like the first form) makes cse reload them after the join
(`hud_draw_main`, draft: `D_800B8728`, `hud_data`, `D_800B8720`,
`hud_flags` re-read around the sprite stores as retail).

**Change it.** Put a label between the uses. Write the body in each arm (a
macro), so the arms are merged only later by cross-jumping and cse starts
afresh in the second arm. Retail's `la v0,&m[4]; addiu a0,v0,-8` for the
`SetColorMatrix` argument, with `m[0]`, `m[3]`, `m[6]` stores absolute, was
the colour column stored in both arms of an `if` and the zero entries as one
chained assignment after the join (`m[4] = m[5] = m[1] = m[2] = 0`). In the
flt_main GTE face loops an address computed before `gte_ldsxy3` was reused at the
late prim stores through a skip-block max; `if (Z0 > Z1) m = Z0; else m =
Z1;` with each `Z` the memory read written out (`*(short *)(w + i0 * 2 +
0x278)`) is not converted by jump before cse (the arms are loads with
address insns), so the join label ends the path and the later `w + i*4` are
recomputed, as in retail. Likewise `if (c) f(A, ...); else f(B, ...);`
instead of `t = c ? A : B; f(t, ...)` ends the path and gives fresh `lui`s
for scratch accesses after it. A volatile asm with operands does not flush
cse in this compiler.

A global reloaded after an `||` chain's first group (`if ((G < 15 && !(G &
1)) || (s == 0 && !(G & 3) ...)) f();` reloading `G` for the `&3`) is the
chain written as `if / else if / else if`, each arm calling `f` with the same
arguments: both exits of the first test jump to the next label, so cse cannot
follow into it, and cross-jumping merges the three calls into one
(`plr_land`, dat00/19078, since matched).

Reorg then gives `bnez; move m,z0 (slot); move m,z1` for that max; the skip form ties `m` to a load register instead.

**Examples.** `flt_init_light` (dat00/flt_main), `pad_set_act` (dat00/46CA4), `mdl_draw_ft3` (dat00/flt_main),
`mdl_draw_ft4` (dat00/flt_main), `mdl_draw_gt3` (dat00/flt_main), `mdl_draw_gt4` (dat00/flt_main), `mdl_draw_lit_gt3` (dat00/flt_main, all
recomputing `w + i*4` before later stores; frame 24 to 32 against retail's 8
until then), `flt_draw` (dat00/flt_main).

## <a id="cse2-loop-notes"></a>cse2 ignores loop notes

**Seen.** A value shared across a call or a `do { } while (0)` that retail
recomputes; a preheader `move` of a bound or base.

**Why.** A `do { } while (0)` stops the first cse but not cse2, which runs
after loop.c and shares `(b<<2) + base` across a call again. A real join label
does stop it. After a phony loop's label cse bases later stores on the
symbol's register; a phony loop between two loads of one array makes cse base
the second load on the address register (`lw t0,8(a3)`). cse2 also rewrites
loads that loop.c hoisted into copies of values already in registers:
retail's `move a3,v0` (the bound) and `move a2,v1` (the base) in a preheader
were the global re-read inside the loop (`i < viewer_model_count`,
`viewer_buf + p[i + 2]`).

**Change it.** Use a real join: `if (v < c) { v = c; v >>= 4; } else v >>= 4;`
keeps the label, and reorg turns it back into retail's `beqz L; srl (delay);
move; srl`. After a phony loop reach the next record through its own symbol.

**Examples.** `mmdl_draw_dark_ft3` (dat00/70DCC), `shop_open` (dat00/menu_select), `brief_path_frame` (dat00/70DCC),
`viewer_load` (dat00/62720).

## <a id="related-values"></a>Related values and the second cse pass

**Seen.** Retail reaching neighbouring words as offsets from one register
(`-4(a1)`, `0x2C(a1)`, `la s0,D_800BC5CC` then `-36(s0)`, `16(s0)`).

**Why.** Retail reaching sym+offset as reg+offset means the source named one
aggregate or pointer, and cse derived the others from it. But a non-register
address whose base is a known constant is always folded back to
symbol+offset by the cse after loop.

**Change it.** Name one aggregate: one struct variable for INTR.OBJ's
environment (below), one struct for CDREAD.OBJ's variables
(`cb_read`), `(&flag)[0]` for `_exeque`'s pending flag, the separate symbol of
a packet's tail for `_clr`'s terminator; `MoveImage` stores three words of a
five-word packet and passes its start, and `gpu_move_packet_args[0..2]` with
`gpu_move_packet_args - 2` as the argument (splat labels the first stored word)
reproduces retail's one base register. Write every access as an offset from
one symbol (`(int *)((char *)&D_800BC5A0 + 0x2C)`); separate symbols gave
three `la`s and a different size. Conversely `((int *)acsel_path_eye)[i - 6]` for
an element of `acsel_path_start` stops cse reusing an `AF180+20` register.

A record whose first symbol is in its middle (`la a1,D_800B8782`, `sb
-2(a1)`, absolute addresses for the other bytes, `addiu a1,a1,-2` for the
record's address as a value) is one struct variable at the record's start:
the first access is `sym+2`, which goes into a register, and cse reaches
`sym+0` from it both times. Separate scalars, or a pointer expression
`(Rec *)(D_800B8782 - 1)`, put a different address in the register. When no
symbol exists at the start, an unsized asm-label declaration names it
without a split: `extern UvQuad D_800B8780[] __asm__("D_800B8781-1");` (a
sized one writes an `.extern` line the assembler rejects)
(`fx_spawn_shadow`).

A base register that is a member's address (`la a1,sym+4`, then `-4(a1)`
for the member at `sym+0`, `0x2C(a1)` for a later one, and the indexed
element at `0(a0)`) is an array member of a real struct variable, indexed by
a variable: `intrEnv.handlers[index]`. For a variable, the member's offset is
added to the symbol before the index (one constant, `sym+4`, forced into a
pseudo), and cse's related-value search then rewrites the addresses of the
other members on the same path as offsets from that pseudo. The same members
reached through a cast of another symbol (`(*(IntrEnv *)intr_env).handlers[index]`,
or separate variables per field) put `sym+0` in the pseudo first and add the
member offset last (`la a1,sym` and `4(a0)`): no form of the accesses
repairs that, the declaration has to be the struct. Declaring the one struct
(`IntrEnv intrEnv`, with its jump buffer and stack) made `setIntr`,
`trapIntr`, `startIntr`, `stopIntr` and `restartIntr` match as plain member
accesses, where separate symbols had needed an empty asm with an operand to
hide the base, `(&handlers[0])[i]` and volatile pointer locals. A library
function that resists with "related-value" addresses: first ask whether the
data it touches is one object in the original.

**Examples.** `MoveImage`, `trapIntr`, `_exeque`, `_clr`, `cb_read`, `setIntr`.

## <a id="same-symbol-twice"></a>A symbol used twice in a block gets its address in a saved register

**Seen.** A `la` into an `s` register (and often a bigger frame) where retail
has a `lui $at` at each access.

**Why.** `memory_address` forces a constant address (a global array, an
unsized extern) into a pseudo at expansion; cse shares it within the
extended block, across calls. An extern that cc1 sees as 8 bytes or less is
not address-CSE'd (a `lui` at each use); an unsized or larger one used twice
in a block is. An indexed access forces the symbol into a pseudo too.

**Change it.** Name the same address through a neighbouring symbol for one
of the accesses, which is the same bytes but another constant for cse:
`cam_obj[6]` for `D_800BC148`; load `D_800BC134[0]`, store
`cam_obj[1]` or `D_800BC138[-1]`; `cam_obj[5] = r[1];` for
`D_800BC144`; `hud_alert_counts[11]` for `D_800BD134`; `((u32 **)D_800BC0F0)[1] =
...` for a store to `D_800BC0F4[0]` before a call. A separate asm-label
declaration for the one access also works
([data.md](data.md#asm-label)). Declaring an object with a size of 8 bytes or
less (`char X[8]`) keeps each use at its own `lui`. A struct copy repeated in
a skip block (`CAM[0].pos = *(V16 *)cam_view_eye; if (CAM[0].n == 0)
CAM[0].tgt = *(V16 *)cam_view_eye;`) shares one `la`; naming the second through
the next vector, `((V16 *)cam_view_at)[-1]`, gave retail's second `lui/addiu`
(`msel_cam_to_point`). Constant-address stores
(`*(short *)0x1F800092 = x`) each put the address in a pseudo, so two in one
extended block share a saved register; retail's `lui $at` per store came from
a block-scoped base, `short *s = (short *)0x1F800000; s[0x49] = x;`, and a
base kept in a saved register for the offset-0 store only is one block-scoped
`short *sv = (short *)0x1F800090;` per store group, used as `sv[0]`,
`sv[1]`, `sv[2]`. Conversely a base used several times (`cam_obj + 4`,
`+ 25`, `+ 43`) is kept in `s0` by cse, and *making* it a pointer variable let
cse fold `p[4]` back to `lui at`.

**Examples.** `plr_m21_accomplished` (dat00/19078), `sys_init_data_block` (dat00/497F0), `menu_draw_confirm` (dat00/menu_select),
`msel_grid_init` (dat00/70DCC).

## <a id="constant-address-pseudo"></a>Constant addresses go through a pseudo first

**Seen.** `sw v0,0(a0)` with the address in a register where retail has
`lui at; sw v0,K(at)`, or `lui`/`ori` pairs taking a slot that retail gives
to other code.

**Why.** cse folds a constant address back into the access only while it is
in the same basic block as the store. A pointer variable to a constant
address folds back the same way (`int *o = (int *)0x1F800080; o[1] = ...`
gives `lui at; sw K+4(at)`). A scratchpad base held in a local is a constant
to cse in the first block and only a register after the first loop label.

*Struct copies.* A block copy to a global whose declaration cc1 sees as
small data (an `int`, 8 bytes or less with `-G 8`) gets the symbol folded into
the copy: the address goes into one of the copy's scratch registers and the
four words split 3 + 1 (`lw; nop; sw` for the last). Retail's `la a2,sym`
with four temporaries, and `move t0,a2` in the preheader of a loop that copies
to it again, is the same copy with the symbol not small for cc1 (loop.c hoists
the second copy's address, cse2 makes it a copy of the first). `D_800BEBB8`
(four `int` globals in the headers) needed a 16-byte declaration
(`plr_land`, matched with an asm-label alias).

**Change it.** A `*(int *)K = f(rand() / 16 ...)` store crosses the `bgez`
branches of the signed division and stays register-based; retail's `lui at`
form for the next two stores needed the value in a temporary first (`t =
...; *(int *)K = t;`), and one temporary reused for both moved the call
arguments. For scratchpad code, a local base `u32 *s = (u32 *)0x1F800000;`
indexed as `s[0x22C / 4]` reproduces retail's mix of `lui $at` addresses in
the first block and offsets from one base register later; macros of constant
addresses (`*(u32 *)0x1F80022C`) instead load each address into its own
register and grow a frame. `char *w = 0x1F800000` gives loop.c a shared base
register in the loop and absolute `lui` loads outside it, and lets cse share
the high part for the last accesses (`lui v1,0x1F80` with `0x8C`, `0x80`,
`0x84` offsets), where constant addresses kept `0x1F800088` and `0x1F80008C`
whole in registers and their `ori`s took the slot sched2 gives the frame
setup. `Scratch3F24 *w = (Scratch3F24 *)0x1F800000`: `lui at` stores in the
first block, `0x3D8(s5)` after the first loop label, with loop.c hoisting
`&w->sv`, `w->m3E0`. A base retail keeps as `lui fp,0x1F80` is a local
`u8 *sc = (u8 *)0x1F800000` (the save and restore copies around it still use
literal addresses).

Scratchpad save, call, restore with absolute addresses: writing every scratchpad word as `*(int *)0x1F800004` (no pointer variables) is enough for `mmdl_render_ft`, `mmdl_render_f` and `mmdl_render_dark` (the `mmdl_render_gt` shape with a callee in the middle): cse makes the `lui/ori` constants of the nine highest-priority words saved-register pseudos and spills the rest, as retail does; the two words with a zero low half (`0x1F800000`, `0x1F80001C`) stay inline. What made the spill reload temporary `a2` instead of `a1` was the callee taking the argument: `mmdl_draw_ft(arg)` with no setup in between keeps `a0` live from entry (a function whose callee takes `(a, b, c)` passes all three through). An unused parameter gives the wrong temporary, and pointer variables the wrong saved order. `gte_stsxy3c(&s[0x100 / 4])` made a later `s[0x100 / 4]` read reuse the address register (`lw v0,0(a0)`); `(void *)0x1F800100` did not.

**Examples.** `plr_m21_accomplished` (dat00/19078), `flt_update` (dat00/plr_flight), `map_mark_line_x` (dat00/flt_main),
`map_mark_line` (dat00/flt_main), `obj_draw_all` (dat00/flt_main), `title_init_slots` (dat00/title_main).

## <a id="copy-swap"></a>cse swaps a parameter copy with the next copy

**Seen.** The stepping pointer in `a0` and the parameter elsewhere, where
retail has pointer in `a1`, parameter in `a0`.

**Why.** `p = data` right after the parameter's own copy, with `p` living
longer, comes out of cse after loop as `p = a0; data = p` (`p` becomes the
class's first register and the store through `data` is rewritten); the
stepping pointer then holds the `a0` preference. cse only swaps with the
immediately preceding insn, so any insn between the two prevents it. Without
the swap, global-alloc keeps the first-allocated pointer off `a0` because a
conflicting pseudo prefers it (`regs_someone_prefers`).

**Change it.** Put an insn between that survives to cse2: `int n = 0;`
declared before `p`, with `n` given its real value later (the first value has
uses as far as cse can tell; flow deletes it afterwards). A dead `int sum = 0`
gap does not work: cse1 deletes it.

**Examples.** `save_sys_set_sum` (dat00/62720), `save_slot_set_sum` (dat00/62720).

## <a id="class-head"></a>The class head is the longest-lived register

**Seen.** A test or use reading a different register of two equal values
than retail (and then combine folding it, e.g. into `blez`).

**Why.** cse's class head is the longest-lived register, and the test
register follows it. Inside `if (a == m)` cse replaces `m` by `a`.

**Change it.** Shorten the life of the value that should not be the head. With
one `i` for two loops cse made the longer-lived `i` the head of constant 0 and
replaced `found` by `i` in the guard; a separate first-loop counter set before
the guard (`k = 0; if (found < n) for (; k < n; k++)`) leaves `found` as the
head.

The rule as cse applies it to a copy `new = old` (`make_regs_eqv`): `new`
becomes the head only if it lives beyond the current extended block and its
last use in the function (highest insn uid, i.e. source position) comes after
the old head's. In a list walk `pv = nx; nx = nx->next;` retail read
`lw v1,4(v1)` (through `nx`) and the build `lw v1,4(a0)` (through `pv`),
because `pv` was last used in a later `case 2` and `nx` in `case 1`. Giving
`nx` a later use (it is the node cursor of the output loop further down, where
the draft had reused another node pointer) kept `nx` the head; that also took
three weighted refs off `pv`, which put the loop counter ahead of it in
global-alloc and fixed the `a0`/`a1` swap a parked row had described as an
allocation-order problem (1049 words to 7). When a walk reads through the
wrong one of two equal pointers, look for which variable is used last in the
function before looking at priorities. The same rule decides a switch value
against a constant's register after `case N:` (cse merges the two classes on
the taken branch): with a variable `k = 1` used again in later cases the
build compared with `k`'s register where retail kept the switch value;
literal constants in every case (no `k`) gave retail's registers, cse carrying
each constant register across the small `if`s by itself.

**Examples.** `tgt_rank_candidate` (dat00/ai_air), `pause_draw_toggle` (dat00/flt_main),
`hud_update_targets` (dat00/2A064).

## <a id="base-and-cursor"></a>A base pointer and a cursor copied from it

**Seen.** `base = &arr[j]; cur = base->a; other = base->b;` where retail
computes the address into the cursor's register, copies the cursor to the
base's register and derives `other` from the cursor; later `cur = base->c`
is an add in place on the cursor's register. The build computes into the
base's register, or (written as `cur = &arr[j].a[0]; other = cur + K;
base = cur`) has the copy and the derived address in the other order.

**Why.** This is [the class head rule](#class-head) with
[the swap](#copy-swap) on top. At `cur = base` cse makes `cur` the head when
`cur`'s last mention in the insn chain comes after `base`'s; the copy directly
follows the insn that computed `base`, so cse swaps the two (the address goes
to `cur`, `base` becomes the copy) and every later `base + K` in the block is
rewritten as `cur + K` for as long as `cur` still holds that value. Both cse
passes decide this again from the insns they see: a later mention that the
first pass folds away does not hold for the second, and with `base` the
later-used one the second pass swaps the pair back. A set counts as a mention.
sched1 then keeps the three insns in that order (equal priorities).

**Change it.** Write the natural order (base, then the cursors from its
members) and see which of the two is mentioned last. When retail has the
cursor as the head and the base is plainly used to the end of the function,
something after the base's last use mentioned the cursor; a second pointer
for the last section (`tf = ti`) does it only when the allocator happens to
give both the same register. In `boot_init_prims` nothing natural was found
and a dead `sp = 0;` after the last store stands in for it; with it the
natural form matches both the single-sprite release and the looped ones,
where the earlier C needed casts, a spare pointer and a saved call result.

**Examples.** `boot_init_prims` (main/boot).

## <a id="keep-value"></a>Keeping a value, or forcing a reload

**Seen.** The build reloads what retail reuses, or reuses what retail
reloads.

**Change it.**
- A word stored through a pointer and read back at once (retail has the
  store, then a load of the same word): look at the order of the stores
  first, not for a `volatile`. cse forgets every remembered memory value
  whose address is a pseudo when the next store goes through a pseudo
  address, even to another offset of the same base. `*(int *)p = TAG;
  *(int *)&p->r0 = CODE; addPrim(ot, p);` reloads the tag word for the
  bit-field store; with the two stores in the other order the constant is
  still known and the load folds away. The scheduler puts the two stores in
  the same order either way, so the assembly does not show which came first
  (five font sprite routines of dat00 `497F0`).
- When retail reuses a load that your C reloads, a dead local that reads the
  same expression early (`S58 *b = base + *(short *)(p + 0x8C);`) can make
  cse keep it.
- To keep two loads of the same word apart, write one through the array name
  (`D_800BC5EC[0]`) and the other through a pointer (`*c`); cse does not
  merge the two forms.
- `D_800BC790[k]` inside `if (k == 0)` cses to the register already holding
  `D_800BC790[0]`, which retail did; writing `D_800BC790[0]` there loads it
  again.
- `x = 1` after `if (x == 1)`: cse reuses the register the branch compared
  with only when the constant store is in the guarded block.
- A value loaded, stored through a `char *` and loaded again takes two
  pointer locals, one before the store and one after; reusing one variable
  moves the register (`rec_sorties_panel_init`, `msel_panel_init`).
- All accesses through macros `B(o)`/`W(o)` = `*(T *)((char *)save_slot_rec +
  o)` make the compiler reload the global pointer each time as retail does;
  a second read of a global that cse merges with the first goes through a
  local assigned after the store (`k = debrief_bonus_ac[0];`) (`debrief_commit_campaign`).
- A pointer variable keeps the global across a cast store: retail's one
  `menu_boxes` load for `sh 0(v1)` and `sb 7(v1)`, then a reload, was `p =
  menu_boxes; *(short *)p = 6; p[7] = 1;`. Through the global a cast store
  makes cse reload it (three loads); as struct fields the halfword store has
  no dependence and sinks below the reload. `q[5] = 0 ... q[15] = q[5]`
  through an `unsigned short *` kept retail's real read-backs
  (`rec_log_panel_init`).
- A word store through a cast pointer may alias the global pointer it was
  computed from, so cse reloads the global after it; as a struct field
  (`hud_data->ent[0].w`) one load serves the next byte store
  (`hud_init_packets`).
- One load serving two values (`q = *D_800BC0F4; n = *q; p = q + 1;`) against
  two loads (`n = *D_800BC0F8[0]; p = D_800BC0F8[0] + 1;`, because the word
  load may alias the global) (`sys_init_data_block`).
- A one-load-per-group block-local copy of a global pointer for member
  stores, with reloads before and after: `{ DispSlot *q = SL; q->env[1].isbg =
  0; ... }`.

- A loaded global pointer carried into a loop: `bp = debrief_log; t = bp[i] >> 17 & 1; if (t == 1) do { w = bp[i]; ...` gives retail's body starting with `addu a2,s1,v1` on the pointer loaded by the test; separate pointer locals for two clear loops and the counter set before the pointer (`j = 15; p = ...; for (; j >= 0; ...)`) gave the loops' registers (`debrief_tally_log`).
- A loop writing through `save_slot_rec` takes a local `d = BP + (c * 12 + 0xB4); d[i] = ..;` so the base stays out of the loop (`debrief_commit_campaign`).
- A global pointer re-read after each struct copy: the callee's argument taken from the field just stored (`D->f54 = K; f(..., D->f54)`) gives retail's two separate `lui/ori` of `K`.

## <a id="recompute-address"></a>Recomputing an address at each call

One pointer variable walked along a run of records (`sp++; SetSprt(sp); ...;
CatPrim(sp - 1, sp);`) gives retail's mix: the current record in a saved
register while it has two or more value uses, the previous one recomputed as
`base + K` for the link call (the variable no longer holds it), and field
stores folded to `K(base)`. A value kept in a register for both calls is a
second variable (`hud_init_radar`). Likewise `y = a; ..; y = a + 0x9D; ..; y =
a; ..; y = a + 0x9D;` recomputes `a + 0x9D` into the same register twice.

**Seen.** Retail's `addiu a0,sp,N` or `addiu a0,s1,68` at every call where
the build keeps the address in a saved register.

**Why.** cse shares an address pseudo across calls while some register still
holds it; frame addresses `(plus fp C)` of locals are shared too. Loop notes
do not stop this sharing.

**Change it.** Overwrite the register that holds it: `q = p + 0x44;
SetLineF3(q); q = p + 0x5C;` leaves no register holding `p + 0x44`, so
`CatPrim(p + 0x44, q)` recomputes it (writing `p + 0x44` twice lets cse share
one pseudo). Move the locals whose addresses are passed into `static inline`
helpers with their own locals: their frame addresses are then computed at
each use. Taking the address of a local several times (`&L.m`, `&L.vA0`,
`&L.pos`) makes cse keep the addresses; a cast form `(char *)&L + N` does not
change that. The opposite case, one address computed once before a branch for
two calls: `pv = (int *)&v;` after a `do { } while (0);` (its own local)
gave `addiu a0,sp,16` in the `beqz` slot; without the `do` cse shares the
address with a struct copy and each arm gets `move a0,a2`.

Addresses as `global + constant` at each call: `demo_init_gfx` matched once `SetDefDispEnv` took `D_800BC250 + 0x18` and `D_800BC250` (as the converted `menu_init_gfx` writes them) and the loop pointer started from `D_800BC250` in the `for` header; a stepped `p -= 0x18` moved the counter init and the decrement. A block-local offset (`int o = E14 * 0x28 + 0x38`) used for two prims stops cse folding `(g + 0xCC) + o` into `g + (E14 * 0x28 + 0x104)`.

**Examples.** `hud_init_map` (dat00/hud_draw), `ai_fire_mounted_gun` (dat00/tgt, parked), `death_spiral` (dat00/38640).

## <a id="combine-zext"></a>combine drops a zero-extend when the other operand is narrow

**Seen.** A missing `andi 0xff` before a compare.

**Why.** `(ne (zero_extend:SI flag:QI) c)` becomes `(ne (subreg:SI flag) c)`
when every set of `c` is known to fit eight bits (byte loads, small
constants: `reg_nonzero_bits`).

**Change it.** One wide set of `c` anywhere in the function keeps the `andi`;
a literal constant keeps it too but is a block local.

The same knowledge drops the `andi` of a byte range test: `(u8)(k - 0x47) <
3` is `addiu; andi 0xff; sltiu` only while some set of `k` is wide. combine's
comparison code does `A - C1 <u C2` in the wide mode when every set of `A`
fits the narrow one. A `u8` variable filled from an `int` table (`k =
T[i]`: `lw` plus a truncation that combine later turns into `lbu` at `T + i *
4`) is a wide set; the same read hand-written as `((u8 *)T)[i * 4]` is a
narrow one and loses the `andi`. An `lbu` from `sym + n * 4` is the sign of an
`int` array read into a byte (`debrief_replay`).

**Examples.** `debrief_check_unlocks` (dat00/70DCC): matched with the plain form,
`unsigned char found` tested as `if (found == 1)` with a literal 1, and the
index the `if` uses read into a local before it (`idx = save_slot_rec[21]; if
(found == 1) G = T[idx];`); the counts read as `debrief_kills[i]` at each use. The
draft's copies (`x = found; c = 1; if (x == c)`, a count local `n`) were what
made the constant block-local in the wrong register.

## <a id="shift-in-place"></a>A sign shift folded through a `(short)` cast

**Seen.** `sra 9; sll 16; sra 16` (or `sll 16; sra 16` after any shift) where
retail has one merged pair (`sll 7; sra 16`), and the sign of a following
division taken from the half-shifted value instead of the result
(`sra a0,t5,31` in retail).

**Why.** `t = (short)x` is `tmp = x << 16; t = tmp >> 16` with a fresh `tmp`.
cse's fold of `(t >> 31)`, the sign term of `t / K`, looks `t` up as an
`ashiftrt` and rewrites it as `tmp >> 31`: `tmp` then has two uses and combine
cannot merge the shifts into the one before them.

**Change it.** Do the two shifts in the variable itself: `t = x << 16; t >>=
16;`. The second set of `t` invalidates the `ashiftrt` entry that names the
old `t`, so the sign shift stays on `t` and combine merges the shifts.

**Examples.** `hud_draw_main` (dat00/hud_draw, draft): `t5 = pv / 512 << 16;
t5 >>= 16;` before `t5 / 34`.
Where retail shifts in a temporary and only the last shift lands in the
variable (`sll v0,v0,7; sra t5,v0,16`), the two shifts are in another
variable and the result is copied: `w = pv / 512 << 16; w >>= 16; t5 = w;`.
combine folds the division's `sra 9` with the two shifts only when both
shifts set the same register (it will not combine across a second set of the
division's destination, nor into a different single-set variable).

## <a id="combine-arg"></a>combine folds a copy into a call argument or a use

**Seen.** A value retail computes early and keeps in an argument register
until a later call; a quotient copied into two registers in retail and once
in the build; a dead pseudo's slot.

**Why.** combine merges a single-use copy into the argument move or into the
first use.

**Change it.** `do { } while (0);` after the assignment stops the merge
(`q = p - 8` kept in `a0` until a later call; same size, registers still
differ). To keep two copies of a quotient (retail's `sra v0; move v1,v0; move
a0,v0`), give the quotient two uses: `q = ...; r = q; x = q;` with an
`unsigned char r` (an `int r` joins `x`'s cse class). A multiplier set into a
variable that combine folds into `a0` (`d = 0x480; d = x * d;`) needs to be a
block-local `int m = 0x480;` with `x * m`. When combine deletes the insn that
held a REG_DEAD note, it can leave a `(use (reg N))` that costs a frame slot
([frame.md](frame.md#use-reg)).

**Examples.** `acsel_init` (dat00/70DCC, parked), `cdvol_set` (dat00/cd_loader), `flt_init` (dat00/flt_main).
