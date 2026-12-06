# local-alloc: values that live in one block

local-alloc runs before global-alloc and gives registers to pseudos that live
in a single basic block (`in block N` in the `.lreg` dump). Everything it
places is taken before global-alloc ranks anything, and the longer-lived
global pseudos then avoid those registers. Use it when two short-lived values
are in each other's `v0`/`v1`/`a0` inside one block, and remember that a
block-local pseudo that crosses calls gets a saved register from local-alloc
too.

Dump: `cc1 -O2 -G8 -dl x.i` (`.lreg`), or `tools/ccdump.py cand.c -G 8 keep
DIR`.

## <a id="order"></a>The order: `floor_log2(refs) * refs / span`

**Seen.** Two block-local values in each other's registers.

**Why.** Within each block local-alloc takes quantities in descending
`floor_log2(refs) * refs / span`, where span is counted in insns of the block
in the order sched1 left them; ties go to the value born first; each takes the
lowest free register. In `brief_menu_init` the 0x28 constant had 11 refs over 49
(0.67), the 0x50 constant 8 over 39 (0.62), a read-back 3 over 11 (0.27), and
they came out exactly in that order. A constant that cse shares lives from
its first use in the source.

**Change it.** To swap two locals, change which is born later or dies
sooner: usually the expansion order of two operands, the statement order, or
whether loop.c or the source computes them. Writing `p->s1C = 0x50` before the
`w28` store instead of after lengthened the constant's life and moved it
below the read-back, as in retail. When two priorities are close, count the
insns in the span before changing the source: in `rank_draw_ac_model` `&u` had 5
refs over about 33 insns against `&m`'s 3 over 10, just below; the prototype's
second argument of `cam_look_at` added an `a1 = x` copy inside `&u`'s span,
and called with one argument (as the cast already used beside it in the unit
does) the span lost an insn and the order came out as retail's.

Constants that cse shares between two runs of stores (`-800, 1800, -100,
100` stored to one record pair and again to another) are each 3 refs, so
only the spans order them, and the span ends at the second run's store: in
`acsel_init` writing the second run in record order (`x, y, z` of record
0, then of record 1, each x as its own expression) put an insn between the
1800 and -100 stores in sched1's order and swapped `a3`/`t0` to retail's,
though sched1 leaves the final code in the same order either way.

A flags word masked in place (`f &= 0x3F; a = T[f]`) keeps the mask in the
flags' global pseudo; written as its own local (`int k = f & 0x3F; a =
T[k]; ... T[k][14]`) the mask joins the index quantity (`k`, `k << 2`,
`&T[k]`), whose refs then put it above a 0x81000 constant tied to its
`subu; sra` (about 1.13 against 1.12): the address took `a3` and the constant
`t0` as in retail, and the flags' global pseudo followed into `a3`
(`flt_update`, map_objs loop, 46 to 35 words).

A load that retail has above a store and the build below it can be this
ranking and not scheduling: sched2 lifts any load whose register is free, so
the question is which register the value got. In `flt_update`'s record loop
retail has `lw a1,64(t1)` and `lw a0,44(t1)` above `sra; sw t[6]`; the build
loaded `t[0x10]` into `v0`, still busy with the `t[6]` value. `d = t[0xB] -
t[0xA]` written after the `t[6]` store (not at the top of the block, and not
as `old = t[0xA]` there) put the `t[0xA]` load between the `t[0xB]` and `t[2]`
loads in sched1's order; the `t[2]` value stored to `t[0xA]` then has the
shorter span inside the `t[0x10]` temporary's life, takes `v0` first, and
`t[0x10]` gets the dead record pointer's `a1` (29 to 2 words).

The span is sched1's, not the final order: sched2 can lift a store or a sum
far above where local-alloc saw it. In `gamecfg_draw_volume` each quad's colour
was written after its corners (`setXYWH(...); p->r0 = 0; if (sel) p->g0 = A;
else p->g0 = B; p->b0 = 0;`); with `r0` written first (where the final code
has it, sched2 lifts it) the selector load (2 refs over 5) ranked just below
the `x + w` sum (3 over 7), which was taken first and got `v1`. In source
order the load comes out first and takes `v1`, the sum gets `a0`, and with
`a0` free from the middle of the previous `addPrim` sched2 floats the sum
into it as retail has. A sum sitting inside the
previous prim's link is this, not a variable set twice.

Short locals set to constants and reused for a quad's corners (`c = 0x8E;
q->y0 = c; q->y1 = c; a = 0x70; b = 0xD1; c = 0x150; q->x0 = a; ...`), with a
`do { } while (0)` around one copy, were `setXYWH(q, 0x70, 0x8E, 0x61, 0xC2)`:
the macro's repeated `_x0`, `_y0`, `_x0 + _w` and `_y0 + _h` are the shared
values; a width and height common to every copy is the sign
(`brief_map_draw`).

The reference count is the one flow took before combine, and a quantity
includes the values tied to it. With the SDK `addPrim` (bit-fields) the
0xFFFFFF mask has 7 refs where the final code shows 5: each `setaddr(p,
getaddr(ot))` masks twice and combine deletes one use without lowering the
count. With the in-place `and a2,t1,a2` tied in, the quantity has 9 refs over
62 (0.44) and is placed before the OT reload pointer (3 over 9, 0.33); the
hand-written `& 0xFFFFFF` form has 5 + 2 and loses. Retail loading the mask
ahead of the colour bytes needed it in a variable set there and used once,
`m = 0xFFFFFF; ...; setaddr(p, getaddr(ot) & m); setaddr(ot, p);`: cse makes
every later mask that variable, so it keeps the bit-field references
(`rec_sorties_draw_bar`).

**Examples.** `brief_menu_init` (dat00/70DCC), `rank_draw_ac_model` (dat00/70DCC), `font_put_char` (dat00/497F0, the load of
`d` written after a cast-pointer store stayed below it and so had the shorter
life).

*Earlier belief:* the order is `refs / (death - birth)`. The `floor_log2`
factor was measured later and matters as soon as refs differ.

In `font_print_ascii` (dat00/497F0) two block-local loads tied (2 refs, equal
spans) and the first-born took the dying base's `v1` where retail gives it to
the second. The fix was a third load: reading the clut base (`0x1F80001C`)
*after* the node statement instead of with the other scratchpad reads gave it
a higher luid than the node load, so sched1 placed it between the two loads;
the first load's span grew to 3, the second (span 2) was allocated first and
took `v1`. sched2 put the final order back, so retail's insn order does not
show where the statement stood.

**Reading retail.** Registers handed out as `v0 v1 a0 a1`, then `a3 t1 t0`
with `a2` free until a late short value takes it, are not a puzzle of
priorities to solve first: a short, high-priority value (a load stored a few
insns later) took `a2` early in the order and every longer value that
overlaps it in sched1's order went past it. sched2 afterwards lifts a `subu`
or `addu` into a load delay, so the overlap is not visible in the final
order. It means the short value's statement comes before the long values'
last uses in the source: write the stores in plain field order first
(`brief_info_init`: `w[0] = a + b; w[1] = k; w[2] = d - f;` and the two count
stores last, 32 words to 7).

## <a id="which-pseudos"></a>Which pseudos local-alloc takes

**Seen.** A value that should be in `v0`/`s0` allocated after everything else,
or one that should wait taking a register first.

**Why.** local-alloc takes only a pseudo that lives in one block and dies
once there. `Register N ... dies in 3 places` in `.lreg` marks a global
pseudo, allocated after every local and kept off the registers the locals
took. It does not ask for one *set*: `t = (int)ptr; t = *(int *)(t + off);` is
one quantity with 4 refs, so it outranks a 3-ref constant and reuses its own
register for the load (`lw v1,gp; lw v1,444(v1)`). A block-local pointer that
crosses calls is still placed by local-alloc, and gets the first callee-saved
register before global-alloc ranks anything. So does any
block-local value that crosses calls: an inline helper's argument computed at
the call (`Helper(a, v, &G[idx]->pos)`) is one, where `idx = (int)G[idx]; idx
+= 0x24;` on the multi-block index kept it global and let the higher-ranked
actor pointer take `s0` (`ai_fire_mounted_gun`).

**Change it.** A pointer reassigned several times (`q = p + 0x390`, then
`q = p + 0x44`, ...) dies several times and is global; a separate block-local
pointer for the first group (`u = p + 0x390`) dies once, local-alloc gives
it `s0`, `p` then conflicts with `s0` and takes `s1`, and the later pointers
get `s0`, as in retail. In `ai_vertical_launch_step` one variable was both a zero index
(case 0) and a buffer pointer (case 1): one global pseudo ranked below the
actor pointer, so the actor got `s0`; as two variables the buffer pointer
(`int *b` inside the `if`) is block-local and gets `s0`, the actor takes
`s1`, and the zero index (disjoint life) gets `s0`. A value retail keeps in
`s1` while a neighbour sits in `s0` (the angle in `s0`, `rcos(a) << 8` in
`s1`): copy the multi-block variable into a fresh one before the branch that
makes it global (`w = ang; if (w < 0x400) w += 0x1000;`), so the original
becomes local and is allocated first. A variable reused for three constants
(`v = 0x118; ...; v = 8; ...; v = 7`) is global: reusing a variable to share a
register only works when its earlier uses are not deaths.

Two values set once and used a few times in one stretch of straight-line code
(crossing calls), which retail still allocates *after* the function's globals
(`s5`/`s4` behind `a`, `c`, `p`, `s` in `s0`-`s3`): they are not block-local,
so a block boundary lies between their sets and their uses that the final
code no longer shows. Flow deletes a dead store but leaves the branch around
it, and jump only removes that branch after reload, so `if (sn < 0) t = 0;`
(`t` reassigned before its next use) between the sets and the uses leaves no
instruction and makes both values global (`hud_draw_map`: 262 to 114 words in
one compile; the real statement there is unknown, the stand-in is commented).
Reusing a variable to make such a value "die twice" moves cse's class head
instead ([cse.md#class-head](cse.md#class-head)) when the reused variable is
the copy of another.

A record pointer reassigned per record (`p = &s[1]; ... p = &s[3]; ...`) is
such a global even when cse rewrites every `p->field` to the base register:
only the stores of `p` itself keep it, it is allocated after every local and
takes the last free register (`a3` in `flt_init_slots`, where three separate
`&s[n]` temporaries each took `v1` first and pushed the constants and loaded
values up a register). A draft with one address temporary per record in `v1`
where retail has them all in a late register is this.

**Examples.** `hud_init_map` (dat00/hud_draw), `ai_vertical_launch_step` (dat00/38640), `plr_orbit_view` (dat00/plr_flight),
`viewer_draw_model` (dat00/62720, still assembly), `msel_choice_boxes_init` (dat00/70DCC, parked).

## <a id="one-per-role"></a>One variable per role keeps values block-local

**Seen.** A temporary or pointer in an `a`/`v` register that retail gives to a
neighbour; a whole state machine allocated differently.

**Why.** One variable reused across blocks is a global pseudo, allocated after
every local. A fresh single-set variable per use is a local and takes
`v0`/`v1` in priority order.

**Change it.**
- `p = EN(i)` written three times in a loop body is one variable that dies in
  several places; three single-set pointers (`p1 = EN(i); ... p2 = EN(i);
  ...`) are locals. A chained `p->s20 = p->s4 = EN(0)->s18;` gives one short
  temporary per value where a reused `t` was one global.
- Each loaded value in its own single-set variable (two `char *` for the two
  reads of `save_sys_rec`, `v` beside `w`); a separate pointer for a second read
  of `game_state` instead of reusing `q`.
- A block-local pointer per arm: `dbg_info_camera` loads its entry pointer in
  both arms of an `if` and reads `p[6]` after the join; `int *q = ..; s1 =
  q[6];` inside each arm (cross-jumping merges the duplicate load) gives
  retail's `v0`. One block-local primitive pointer per arm (GT4 and F4 arms)
  gave each arm its own register.
- Temporaries declared inside each `case` (`{ int t = ...; }`) instead of at
  function level changed the allocation of a whole state machine to retail's
  (`mnv_loop_step`), fixed a register swap (`mnv_op7_step`), and a
  block-local `int *pv;` declared inside `case 0: {` moved a pointer. Doing it
  for one case can reshuffle the whole function, so test each case alone.
- Repeated sections (three colour channels, four triangles, "approach a
  target" blocks) matched with their temporaries declared inside each
  section's block. In "approach" blocks the clamped step is a separate
  variable from the 0x21 one.
- Two similar blocks sharing locals: give the second block its own copies of
  some of them. Splitting only `w` and `h` moved `x1` to retail's register
  and fixed the s-register order (`disp_slot_set_envs`); a script that tries every
  subset of the shared names finds this quickly.
- A nested block reusing the enclosing block's temporaries makes them live
  across the inner block's pointer and pushes that pointer up a register;
  give the nested block its own `u0, u1, k` (`sup_choice_frame`, draft).
- A flag (`{ int f = 0; ... if (f) }`) or a read-modify-write in place
  (`g -= 0xC; if (g < 0) g = 0;`) as block-local temporaries instead of a
  shared function-level `v` moved them into retail's `v1`/`v0`.
- A word read back in two blocks: a block-local copy each instead of one
  function-level `t` (`hud_frame`).
- A pointer written twice (`r = debrief_log_end` again after the byte stores) took
  `t0` from `z` until it was split into two pointers (`debrief_log_kill`). A value
  stored through a later global gets its own fresh local (`z`) when the other
  locals sit in the wrong register (`filetab_read`).
- Where a variable is declared decides this: a pointer or count declared at
  function level and used in both arms of an `if`, or in several switch
  cases, lives across all of them and gets a register from global-alloc;
  declared inside each block it is allocated locally. Either can be retail's
  shape; try both (`boot_screen2_step`, `sys_load_tim_at`).

The opposite direction, sharing to make something global, is in
[reuse-to-globalise](#reuse-to-globalise) and
[global-alloc.md](global-alloc.md#reuse).

**Examples.** `sup_choice_layout` (dat00/70DCC), `msel_tabs_init` (dat00/6991C), `font_kanji_glyph16` (dat00/4BCA0, here the
reverse: one `p` for eight pixel blocks, 32 refs, outranked `src`, where a
`p` per block did not), `save_apply_settings` (dat00/5AF00), `title_init_state` (dat00/title_main), `dbg_info_camera` (dat00/debug_menu),
`mdl_draw_lit_quads` (dat00/flt_main), `map_draw_rows_high` (dat00/flt_main).

## <a id="reuse-to-globalise"></a>Reuse a variable to make a temporary global

**Seen.** A block temporary takes `v0` that retail gives to another value of
the block.

**Why.** local-alloc hands `v0` to the block's highest-priority quantity. A
temporary that must come second can be made global (so allocated after the
locals) by giving it uses in other blocks.

**Change it.** Use the function's result variable as the temporary
(`map_ground_height`); reuse a block temporary later for a call result (`t =
*(int *)(c + 0x20)`, later `t = sys_heap_alloc(...)`, `hud_init_state`); assign
a quotient to a local that is also assigned in the other arm of the `if`, so
it lives in more than one block (fixes `subu a1,a1,v0` where retail has
`subu v0,a1,v0` after a division by a constant: local-alloc ties the quotient
to its first operand). The converse: a base pointer that was also the loop
pointer (`p += 0xE4B; for (..; p--)`) lived across blocks and got `a2`; a
separate loop pointer `r = p + 0xE4B` leaves `p` local to the first block and
it gets `v0` (`save_init`).

A prim pointer assigned once per primitive (`t = (u32 *)(p + 0x78);
addPrim(ot, t); t = (u32 *)(p + 0x88); addPrim(ot, t); ...`) dies once per
link, so it is global where `addPrim(ot, (u32 *)(p + K))` makes a block
temporary each time. The signs in a block of several links: the tag address
computed after the tag store and in `v1` with `*ot` in `v0` (`sw v1,K(p);
addiu v1,p,K; lw v0,0(ot); and v1,v1,m; and v0,v0,M; or v0,v0,v1`), and the
last link's `and` landing in the dying mask's register (`and a0,v1,a0`): the
address cannot be tied to the result, the mask can, which also gives the mask
two more refs and puts it before the OT pointer (`hud_draw_range_bar`, 164 words to
0 with that one variable).

**Examples.** `map_ground_height` (dat00/flt_main), `hud_init_state` (dat00/1CEC8), `save_init` (dat00/62720), `hud_draw_range_bar` (dat00/hud_draw).

## <a id="ties"></a>Ties: dying constants and user variables

**Seen.** An operation computed in place in retail (`li s0,0x8000; div
s0,s1; mflo s0`, `andi v1,v1,0x40` on the loaded halfword) and into a fresh
register in the build, or the reverse.

**Why.** local-alloc ties a dying operand's register to the result only when
the result is a local quantity: a dying constant is tied only to a local
(call-crossing locals get saved registers from local-alloc). It does not tie
through a user variable. It also rewrites a use of a copied register
(`optimize_reg_copy`): `k = c; if ((unsigned)(c - 0x5E) < 2) k = 0x5D;` came
out with the test on `k`, because after sched1 the copy sits before the test
and the later use of `c` is replaced by `k` (the `.lreg` insn shows the
operand changed; the `.sched` one does not). And `update_equiv_regs` replaces
a pseudo set once to a constant and used once by the constant.

**Change it.** `(rand() / (0x8000 / span)) % span` written twice in one
block (cse shares the quotient) makes the quotient local and takes the
constant's register; `scale = 0x8000 / span` reused later in other blocks is
global and the constant takes `v1`. With `*src` read in each expression (cse
shares the load) and only `t` kept as a variable, the in-place ties came back
where `v = *src;` and `int t` gave separate registers: a register that should
be overwritten in place by its own transformation is usually a temporary in
the source. Store the test back into the parameter to avoid
`optimize_reg_copy`: `c = (unsigned)(c - 0x5E) < 2; if (c)` (the use is then
a set of `c`), and set the counter before `c = k;` after the join. Give a
constant pseudo two uses (`out` passed to two calls) to keep it in a register.

**Examples.** `font_kanji_glyph16` (dat00/4BCA0), `debrief_target_slot` (dat00/70DCC), `debrief_draw_count` (dat00/70DCC).

## <a id="store-runs"></a>Constants in a run of stores

**Seen.** Two constants (or two stored parameters) in each other's `v0`/`v1`
in a run of stores.

**Why.** Which gets `v1` follows the order the stores are written in, through
the overlap of their lives; sched2 then regroups the stores, so the output
order does not show the source order.

**Change it.** Interleave the stores in the source: the `0x70` and `0x60`
stores per entry, or with `x + 14` and `y + 0x16` temporaries the stores
`x1, y2, x3, y3`.

**Examples.** `hud_init_prims` (dat00/hud_draw), `menu_draw_button` (dat00/menu_widgets).

## <a id="preference"></a>Register preferences from copies

**Seen.** A value in the register an argument arrived in, where retail has it
elsewhere.

**Why.** Preferences merge across every insn whose destination is a pseudo
and which kills another pseudo (`expand_preferences`, the REG_DEAD merge), so
`d = vol - t` gives `d` the register `vol` arrived in (`a1`) as its
preference. An inline function's parameter copy carries such preferences:
an inline `clip(v)` kept a local copy of `v` whose preference reached `b`.

**Change it.** A macro with one temporary instead of the inline function
removed that preference.
The same merge puts a variable in an argument register: `t = D * D >> 3;
t = (t & 0x7F) + ((t & 0xFFF80) << 1); f(0x18, t + 0x2100);` gave retail's
`sra a1,t4,3` (t in `a1`, the argument), where the whole expression as the
argument left `t` in `v1` (`acsel_draw`).

**Examples.** `snd_play_at` (dat00/flt_main, parked: the `d = vol - t` preference is what is
left).

## <a id="short-draft"></a>One instruction short: two values coalesced

**Seen.** A draft one instruction short of retail.

**Why.** The compiler coalesced two values the original kept apart.
`0x801D1624` keeps a working copy of its argument in a second register and
masks that copy, where the obvious C masks the argument directly.

**Change it.** Neither an if/else assigning from both arms nor an early return
reproduced it. A narrow working copy assigned again in the branch did:
`unsigned char t = c; if (tab[t] & 2) t = c - 0x20; return t;`. The copy needs
its own narrow type to stay apart from the argument. The other common cause
is a missing `volatile` ([data.md](data.md#volatile)).

**Examples.** `toupper` and its `tolower` twin (main).
