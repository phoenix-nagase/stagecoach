# Scheduling: sched1 and sched2

sched1 runs before register allocation, so it decides which values are live
together; sched2 runs after reload and only reorders hard-register code. Most
"same instructions, different order" differences inside one block, and many
register swaps, are decided here. Show the decisions with
`tools/ccdump.py cand.c -G 8 order` (insn order before and after sched1),
`insns sched N` (one insn per line with its dependences) and `sched` (sched1's
own log: the ready list at each step with priorities, "launching X before Y
with N stalls"). sched2's log is `tools/ccdump.py cand.c -G 8 sched2` (`cc1 -dR`, `.sched2`), and `insns sched2 N` lists its insns, next to sched1's `-dS`.

Which memory accesses sched1 may reorder is a separate topic: see
[alias.md](alias.md).

## <a id="model"></a>How sched1 picks the next insn

**Seen.** Instructions of one block in another order than retail.

**Why.** sched1 schedules each block from its last insn upward. A block runs
from a label or branch to the next; a call does not end it. An insn becomes a
candidate once everything that depends on it has been placed. Among the
candidates it takes the highest priority. Priority is the longest dependence
chain from the top of the block: a set with no predecessor (an argument
constant `li a0,K`) has priority 1 and so is placed above everything of
higher priority. A data dependence costs one cycle (a load adds one to what
consumes it); anti and output dependences cost nothing. At equal priority a
memory insn wins over an ALU insn ("insn N has a greater potential hazard"),
also between two raised insns (a raised load is placed below a raised shift
whatever their source order: `flt_update` 0x21 block, where retail's order
needs the load not raised; with no natural twice-set form found, a
hard-register variable `register int v __asm__("$2");` did it: a hard register
is never single-set, so its load has ordinary priority, and local-alloc is not
asked, tagged FAKE(asm); what a natural form has to satisfy is in
[unsolved.md](unsolved.md#stand-ins)), and only then does the original order (luid) decide: the insn that came
*last* in the original order is placed first, i.e. lowest, so equal
priorities reproduce the source order. A load is placed at least one insn
above its consumer when anything else can go between (the load-delay filling
seen everywhere).

**Change it.** Change the original order (statement order, which operand is
written first); make a temporary a reused variable or the reverse (see
[raise](#raise)); add or remove a dependence (same variable, same memory).

**Examples.** `viewer_draw_model` (dat00/62720, still assembly): an argument constant of priority 1 sat above a
priority-6 frame store and so missed the call's delay slot, which also kept
`a0` busy and moved the prim pointer to `a1`.

*Earlier belief:* "priority is 1 for nearly everything". It is the chain
length; most chains in small blocks are just short.

## <a id="raise"></a>A value set once is raised onto its consumer

**Seen.** An expression's temporaries packed directly in front of the insn
that uses them; or the reverse, a value retail computes early that the
build computes late.

**Why.** When an insn becomes placeable because its consumer was just
placed, and it sets a register that is set exactly once in the function
(`REG_N_SETS == 1`: a compiler temporary, or a variable assigned once), its
priority is raised to the block's maximum (printed as `7f000001` in the
`sched` log). It is then placed before anything of ordinary priority, i.e.
right above its consumer. The count is taken after combine: a second set
that combine folds away (a copy into a call argument) brings it back to 1 and
the raise returns. The two halves of a constant that sched splits
(`lui`/`ori`) are never raised and have priority 1, so the `lui` floats to the
top of whatever range it is allowed in. A call that is the only insn setting
`v0` in the function is raised onto its consumer too.

**Change it.** To raise a value, make it single-set: `x = a0 + (k << 4)`
instead of `a0 += k << 4` gave the sum `7f000001`, and its higher luid then
won the tie, issuing it after the prim address chain as retail has it. To
stop the raise, make the variable set twice. `x = y + x` is expanded with the
target operand first (`addu v0,v0,v1` where retail has `addu v0,v1,v0`), so
a forced second set can cost operand order. To stop a call being raised,
make `v0` set twice in the function: another call that returns a value does
it (`save_init` declared `int` in the unit put a constant after the
call).

A copy does not make a value set twice: `w = v; w <<= 2;` and `o = k * 44;
p = o + base;` are forwarded by cse and combine, so the shift is still one
single-set temporary and still raised (`flt_update`; there the early
`sll v1,v0,2` before four `v` stores was chained stores, `a[0x19] = a[0x1D] =
a[0x21] = a[0x25] = v; c[0x11] = .. = v * 4;`, as in `flt_init_objects`). The
result has to land in a variable that is set again and stays live:
`a = j << 5; a &= 0xE0;`
kept the compare value off the branch so a no-consumer `b` shift was placed
last, in the delay slot as retail has it (`title_init_bg_prims`). Likewise an
expression's own temporary for a variable assigned once (`y0 = y1 - d1`)
instead of reusing a parameter (`xy = y1 - d1`) let every temporary of a block
be raised, which kept source order (`hud_draw_range_bar`).

A variable that stops the raise must have one life per variable. `c =
D_800B807C; c |= 0x4E000000; p->rgbc = c;` keeps the load unraised (it rises
above the coordinate stores as in retail) and block-local, in the register
retail has. The same `c` used again for a second prim of the block has two
deaths: local-alloc does not take it, global-alloc gives it the last free
register (`a3` for retail's `v1`). A second variable for the second prim
matched (`hud_init_gauges`).

Before forcing a second set, check the operand order of the sum the chain
feeds. In `sup_order_layout` a record's multiply chain was raised above a load
that retail has first; the draft wrote the address pointer first
(`(char *)G + k * 44`). Written as the unit's macro, index first in integers
(`(E *)(k * 0x2C + G)`), with one pointer variable per group of stores, the
two chains and the load come out in retail's order with every temporary
single-set. A scalar read at the top of a function that is only used much
later (`base = G;` ... `p = base + 0xC2C;`) is single-set and is placed below
the other entry load; as the multi-set pointer itself (`p = G; ... p +=
0xC2C;`) it floats above it.

**Examples.** `win_draw_outlined` (dat00/6991C, identified the cause only), `sys_init_files` (main/boot,
raised call), `pad_set_act` (dat01/pad).

## <a id="multiset"></a>A variable assigned more than once floats up

**Seen.** An increment or reassignment above a neighbouring expression's
chain where retail has it inside or below it, or the reverse.

**Why.** `p++`, or `q = ...` of a variable also assigned elsewhere, is not
raised, so the single-set temporaries of a neighbouring expression are placed
below it and it ends above them. A value set twice is also not movable for
loop.c ([loop.md](loop.md#set-twice)).

**Change it.** Retail's `sll; addu; sll; addiu p,p,1; addu` (the increment
after the multiply chain) needed the chain itself to end in a variable
assigned twice:

```c
i = 1; *p = i; i = a0 * 3; i <<= 1; p++; q = (u8 *)(i + (int)p);
```

With `a0 * 6` as a temporary the increment moved above the chain whatever the
statement order. `i <<= 1` sets `i` in place; `i *= 2` goes through a
temporary that CSE then substitutes, which loses the effect. `c = 0xA0; t[4]
= c; t[5] = c; c = 0xFF; t[6] = c;` and `m = ...; m += K;` before a compare
are other multiply-set forms that stop the raise.

A variable set twice (`vx = a + 8; vx <<= 7;`) is not raised; the other way round, when a multi-set pointer's bump (`c += n`) floats above a once-set value's whole chain and retail has it below, set the value in two steps (`v = G >> 1; v = -v;`: the chain is then placed by priority and luid like the bump, `flt_update` 0x19 block, tagged; a twice-set variable that leaves its block goes to global-alloc, so this only works inside one block); reusing a variable for a result (`vz = vz - t`) puts the result in that register (`brief_path_frame`). A constant mask in a variable puts its `li` first: `int mask = 0xFFFFFF; c = load; c = c & mask;` gave retail's `lui; lw; ori; and` where `c = load & 0xFFFFFF` scheduled the load first.

Steering forms here are a warning sign: `brief_open_draw` sat at 5 words with one variable reused for the
right edge and `dy` and a mask variable, and the `lui` it could not place was a symptom of structure. Written
plainly (`x0 = 160 - w; x1 = 160 + w;` for the quad, and the outline corners as their own single-set
variables `l = x0 - 2; r = x1 + 2; t = y0 - 2; b = y1 + 2;` rather than `x0 -= 2` or `w += 162`), every
register and both masks came out as retail: each corner temporary is tied in place to the variable that
dies into it, and combine folds `x1 + 2` to `w + 162`.

**Examples.** `pad_set_act` (dat01/pad), `menu_wipe_init` (dat00/70DCC), `ai_approach_point` (dat00/38640).

## <a id="anti-dep"></a>Reusing a variable adds a dependence that holds an insn in place

**Seen.** A store that retail keeps above a computation, an instruction left
out of a delay slot, or a copy kept above a load.

**Why.** Reusing the variable that held the stored constant (`i = 1; *p = i;
i = ...`) gives the first insn of the next chain an anti-dependence on the
store, so the store cannot sink under the chain. Without it a store has no
reason to stay early and is placed late, next to the later store it must
precede. The same anti-dependence explains a slot left empty: retail's
`subu v1,v1,v0; sra v0,s2,11; bgez v0; nop` keeps the `subu` out of the slot
because the shift overwrites the `v0` it reads, so the loaded field and the
shifted value were one variable (`x = p->vy; b -= x; x = t >> 11;`). A copy at
a join is the same variable reused (`t = x; x = load`); its anti-dependence
keeps the copy above the load.

**Change it.** Reuse one variable for the stored value and the next value:
`t = 1; *b = t; t = port * 6;` keeps the store above the chain and both
share `v0`.

In `pad_set_act` the pointer `b` was also set outside the arm's block (two sets: not raised, so its `la` stays above `li`), and `b++` written after `t = port * 6` put the increment, not the chain, next to the add.

The dependence must reach the insn that has to stay above: in `keycfg_calib_update`
retail has `sll v0,4; addu a0,a0,v0; li v0,1; sw v0,menu_font` (the tile
pointer, then the flag). A fresh constant's store has priority 1 or 2 and is
placed above the single-set `addu`, which is raised; reusing the index
variable for the constant (`v = menu_tile_count; v <<= 4; t = (TILE *)(table[..] +
v); v = 1; menu_font = v;`) makes `v = 1` anti-dependent on the `addu`. With
`t = table[..] + v` the shift goes to a temporary and the dependence ends at
the `sll`, one insn too early. A variable set twice in one block is not placed
by local-alloc: global-alloc takes it after the block's temporaries, so a
second such variable is needed when retail has the block's other temporary in
the higher register (there the table offset, shared with the function's
later table pointer, got `v1`).

A variable set elsewhere also keeps a sum early without holding anything
down: in `sndtest_draw` `v = c0 + 0xA0; l->x0 = v; l->x1 = v;` (v is the
variable of an earlier block) is not raised onto its stores, is born before
the next multiply chain and so overlaps that chain's `v0` temporaries
(retail's `addiu v1,t3,160`); sched2 then lifts the two stores to it. With
`l->x0 = c0 + 0xA0` the statement order in the body changed nothing.

**Examples.** `mnv_match_player_alt` (dat00/38640), `pad_set_act` (dat00/46CA4), `mnv_yaw_by` (dat00/33634), `keycfg_calib_update` (dat00/keycfg).

## <a id="no-consumer"></a>Sets with no consumer keep their source order

**Seen.** `i = 0`, a loop bound or a constant among the argument setup of a
call, or in an unexpected place in a prologue.

**Why.** Sets with no consumer in the block are never raised. `i = 0`, a
hoisted constant, a giv's initial value: these keep their original order
among themselves and end up above the block's dependent chains. They also
cross calls when their pseudo crosses a call anywhere. So where `i = 0` sits
among the argument setup of the first call tells where the statement is.

A copy with no consumer in its block (`k = i;` before `e = T[k]`) is placed
by sched1 in whatever tick has nothing else ready; local-alloc only rewrites
the later uses of `i` to `k` (retail's `move s6,t0; sll v0,s6,2`) when the
copy still comes first. A load with no dependence written before the chain
(`o = T[0];` ahead of `ex = e[9];`) fills that tick and keeps the copy on top
(`hud_draw_map`).

**Change it.** Put the statement where retail's position implies. Retail's
`a0, a1, i = 0, lim, ...` in the prologue of `obj_draw_all` is `i = 0; lim =
K;` written *after* the five calls, just before the loop: they rise above the
calls but stay behind the first call's arguments, which come earlier in the
original order. Moving the two statements up to "help" them was what kept
that draft 8 words off. Where retail sets the counter before a table base
(`move a2,zero` above `lui`), write it first: `for (i = 0, s = ..., pp = ...;
...)`. Writing `idx = 0` first also shortens another pseudo's life. A loop
bound held in a register (`li a3,0x218; slt v0,a2,a3`) is a variable set once
to the constant (`n = 0x218`); cse does not substitute it, and its `li` keeps
its source position among the other sets with no consumer.

**Examples.** `obj_draw_all` (dat00/flt_main), `flt_link_data` (dat00/flt_main), `save_slot_set_sum` (dat00/62720).

## <a id="calls"></a>Calls: who may cross them

**Seen.** A constant or initialisation above a call where retail has it
below, or the reverse.

**Why.** Before reload a call is a wall only for a pseudo that crosses no
call: its set gets an anti-dependence on the previous call. A pseudo that
crosses a call anywhere floats across calls. Its source position still sets
its luid, and so its order among low-priority ties.

**Change it.** `int wh20 = 0x60020;` as an initializer came before `li a0` in
the prologue; assigned after `sys_heap_alloc(0x780)` sched1 raised it past the
call, below `li a0`, as in retail. `s = p + 0x3B4` written after the second
`SetLineF3` placed it after `move a0,q`, and `for (i = 0; ...)`, unlike
`i = 0` at the top, placed `li a0,1976` first. When retail keeps `i = 0` and
constants hoisted out of a loop *below* the first call although their pseudos
cross calls, no plain-C dependence holds them (see [barrier](#barrier)).

The register class is decided before this: a value moved below every call
still gets a saved register ([global-alloc.md](global-alloc.md#set-before-call)).

**Examples.** `hud_init_gauges` (dat00/2A064), `hud_init_map` (dat00/hud_draw), `hud_init_prims` (dat00/hud_draw), `demo_draw` (dat00/demo_main).

## <a id="call-result"></a>Where a call result's copy out of `v0` lands

**Seen.** `move s0,v0` right after the `jal` where retail has it lower, or
the reverse; a value computed into the call's delay slot.

**Why.** A call result copied out of `v0` stays just above its consumer only
when the variable is assigned once (it is raised). One variable reused for
several results floats each copy up to its call. A single-set result can also
ride into the call's delay slot.

**Change it.** Separate variables per result (`id = f(); ... n = g(id);`) sink
the copy; one reused variable floats it. `q = f(); ... q++` floats `move
a0,v0` up to the `jal`; one single-set pointer per allocation, indexed in the
loop (`q[i] = ...`, loop.c makes the stepping pointer), gave the sunk copy.
Retail's `jal; addu s0,s0,v0` (an entry pointer computed last) needed the
pointer in its own single-set variable, and the earlier value sharing `s0`
written before the calls so that it crosses them and takes a saved register.

Two calls that differ only in an argument (`if (i == 0) b = f(&x); else b = f(&y);`) are cross-jumped into one `jal` after sched1, so the copy `move s3,v0` ends its arm's block and the code after the join is a block of its own: retail's `jal; move s3,v0; lw ...` with the load chain below the copy. One call with a conditional argument (`f(i ? &y : &x)`) puts the copy and the following loads in one block, and the load chain is scheduled above the copy, which then rides into a later delay slot (`filetab_read`).

Which call is tested: when retail saves `$v0` in the delay slot of the second of two consecutive calls (`move s0, v0`), the value tested later is the first call's (`ai_attack_obj`).

**Examples.** `rank_frame` (dat00/70DCC), `flt_link_data` (dat00/flt_main), `ai_surface_update` (dat00/ai_air; matched only once its tail was
written as the inlined helpers it is, [frontend.md](frontend.md#inline)).

## <a id="anchors"></a>Loop notes and join labels are anchors

**Seen.** A load or `li` that retail keeps below a store or a counter
update.

**Why.** The insn after a `NOTE_INSN_LOOP_BEG`/`LOOP_END` is an anchor: it
depends on everything before it and everything after depends on it. A join
label ends the block, with the same effect on what follows. An empty
`do { } while (0);` emits both notes and nothing else. (It also counts every
reference inside it twice for the allocators: [global-alloc.md](global-alloc.md#phony-loop).)

**Change it.** An empty `do { } while (0);` after a store keeps later loads
below it: sched1 had hoisted a global load above a store in `hud_msg_post`,
`acsel_frame` and `mnv_rise_turn`. `v[1] = 0` inside a `do { } while (0)`
made the following `li a0` an anchor just above the call, so both the slot
and the pointer's register came back (`viewer_draw_model`). `do { i++; } while
(0);` kept a pointer reload below the counter and offset increments, giving
retail's `nop` after it (`debrief_tally_log`; a `while` with the test written
once, `++i` in the condition, or a `break` form did not). The insn right
after LOOP_END is also an anchor that sched2 will not move a `li` past, so
set the constant in a variable before the loop when retail has it early
(`shop_open`). An anchor can also hold the wrong insn: in a speed macro
of `mnv_bank_turn` the insn after the loop note held two stores above the
state store, so that store stayed plain.

A loop that is never entered leaves the same notes: in `disp_init` the
store of the last allocation stays above `j = 0; q = p4;` and the hoisted
constants only with an anchor after it, and `for (j = 0; j < 0; j++) { ... }`
(an init loop over a list allocated with no entries) gives it exactly as an
empty `do { } while (0);` does.

**Reading an anchor off retail.** A load followed by the assembler's `nop`
while an independent insn sits just above the load (`lw a1,..; and a0,a0,a2;
lw v0,0x1FFC(a1); nop; and v0,v0,a3`) is an anchor at that load: sched2 would
have put the `and` in the gap had it been free to (the build without the
anchor gives `lw; nop; lw; and; and`), so the `and` and the first load are
before a loop note and the second load is the first insn after it. In
`viewer_draw_model` that fixed the link's order with an empty `do { } while (0);`
between the masked address and the read of the table word, which needs the
masked address as its own statement (`a = (u32)p & 0xFFFFFF;`). A single
`do { } while (0)` around the read-modify-write instead doubles the weights
of what it reads and swapped two registers; an empty one adds none. The
second anchor (the `do` around `v[1] = 0`) is still needed for the `li a0`.

Check an old anchor before keeping it: the empty `do { } while (0);` after
the first packet word in `mmdl_draw_gt3` and `mmdl_draw_gt4` came out with
every release identical. In `viewer_draw_model`, the SDK form
(`p = &viewer_bg[disp_buf]; addPrim(*(u32 **)(disp_buf * 4 + D_800B8008 +
0x178) + 0x7FF, p);`) gives retail's two reads of the table pointer; what
it leaves is the quad and the `disp_buf * 4` in each other's `a0`/`a1` and
the `li a0` moved up into the gap.

**Unresolved.** `mnv_rise_turn` also matches with `-fno-schedule-insns` and
no `do`, but the others need sched1, so what the original source had at
these spots is not known.

**Examples.** `hud_msg_post` (dat00/hud_msg), `acsel_frame` (dat00/70DCC), `mnv_rise_turn` (dat00/mnv_steps),
`debrief_tally_log` (dat00/70DCC), `shop_open` (dat00/menu_select),
`viewer_draw_model` (dat00/62720).

## <a id="barrier"></a>`__asm__("")` as a last-resort barrier

**Seen.** A store that must not rise above constants that follow a call
(`hud_init_prims`: `li fp; lui t0; ori; addiu v1,v0,K; sw v0,...` after the
allocation).

**Why.** Nothing in plain C holds it: the constants' pseudos cross a call, so
sched may move them across it, and an empty loop anchors the wrong insn.

**Change it.** An empty `__asm__("");` after the call statement emits nothing
and is a barrier for both scheduling passes. Treat it as a last resort and
say so in a comment. `__asm__("" :: "r"(k))` keeps a value live but costs a
delay slot ([unsolved.md](unsolved.md)).

What the barrier replaces, from sched1's log (`ccdump.py sched`): the copy
of the call's result into its variable is "birthing" (a pseudo set once), so
when its last user is placed it gets the raised priority, is placed at once,
the call follows it, and the priority-1 leaves (`i = 0`, the constants
hoisted out of the loop) end up above the call. A copy into a variable that
is set twice is not raised, and the leaves then stay below the call. Tried
for `hud_init_prims`: advancing the pointer for the last store (`base +=
0x1FB0; hud_circle = base;`) keeps the constants below the call but puts
them after the pointer's uses (6 words); reusing a variable of another block
for the result makes it a global-alloc pseudo that loses `v0` to the block's
temporaries. Still open: a second set of the result variable inside the
first block that is not dead.

Why the leaves may pass the call at all: sched1 gives a set an anti-dependence
on the last call only when its pseudo crosses no call anywhere in the
function. The loop counter and the constants hoisted out of the loop cross
calls in the loop, so nothing ties them to the allocation call; `hud_init_map`
and `hud_init_gunsight` have them above the call in retail too. The sibling
`hud_init_radar` keeps them below with plain C because its first block also
stores 32-bit constants to globals: the upper half of each is a set of a
pseudo that is set twice (never raised) and crosses no call, so it depends on
the call, waits behind the later leaves (lower luid) and the call waits for
it. `hud_init_prims` has no such store in retail's first block, so what held
the call there is one of: the result's copy not raised (its variable set
twice), or a set of a call-free pseudo that leaves no instruction (a copy
local-alloc ties away), or a barrier insn that leaves none. sched2 then
orders the block from sched1's luids: the constants only need to sit between
the call and the two address temporaries, which must stay single-set (raised)
so that they are placed before the leaves.

Also tried, all with the leaves above the call or worse: the result stored
straight to `hud_prims[0]` and read back for the other two (19 words; the
copy is a single-set temporary all the same); `hud_circle` first; a pointer
loop over the two halves; the result in a pointer or an `int` that later
blocks reuse (the leaves stay below the call, but a multi-block pseudo is
global, local-alloc hands `v0` to the address temporary first and a `move`
appears); `do { base = alloc(); } while (0)` and an empty `do { } while (0)`
after the call or after the first store (5 to 16 words: a loop note makes the
insn after it the barrier, here the `hud_prims[0]` store, which then stays
above the constants; only a barrier in front of an insn that emits nothing
gives retail's order).

**Examples.** `hud_init_prims` (dat00/hud_draw).

## <a id="ties"></a>Ties between raised insns, and between plain ones

**Seen.** Two loads, or a load and a shift, in the other order; a global
store floating above argument setup.

**Why.** At equal raised priority the later one in the original order is
placed nearer the consumer. Memory beats ALU before luid, so a raised global
load and a raised shift cannot be reordered by swapping source order. Among
plain priority-1 insns the luid decides. A multiply-set sum loses every tie
to a store ("greater potential hazard").

**Change it.** When a sum feeds a shift, write both operands as temporaries
in operand order (`int a = (f18 - 0x80) * 4096; int b = p4 + 0x800; (a + b)
<< 11`): both are raised onto the add, and the later is placed nearer. Load
the record pointer between the table address and the table load (`int *q =
...; E *e = ...; int w = *q;`) to put the later load nearer the stores. In
`save_menu_run` a `flag = 1` stored to a global floated above the call's
argument setup because it came first in the insns; a separate single-set
`one = 1` for that case is raised onto its store and lands below them.
Single-set block temporaries keep a store ahead of later loads where a
multiply-set sum loses. Raised loads that are only consumed much later still
tie by luid when they become ready together: in `font_put_char_alt` reading the
scratchpad index (`n = *(int *)0x1F800038`) first, then the table base, then
the prim pointer (the order the sibling `font_put_kana_alt` uses) put the `0x2C`
load between the index load and the multiply's `mflo`, and the shorter
spans it gave also moved `sys_draw_ctx`/`disp_buf` into retail's `v0`/`v1`.

**Examples.** `map_obj_init` (dat00/flt_main), `rank_grid_label` (dat00/70DCC), `save_menu_run` (dat00/menu_select),
`mnv_yaw_by` (dat00/33634), `font_put_char_alt` (dat00/497F0); `menu_box_draw_crosshair` (dat00/menu_widgets, parked: the memory/ALU tie).

## <a id="raised-load"></a>A raised load sticks to its consumer; a reused variable does not

**Seen.** A second load of a global placed below a store in the build and
above it in retail.

**Change it.** `t = map_scroll_x; a = ... t % 4096; t = map_scroll_z; store a;`
keeps the second load above the store, where a separate single-set `b` is
raised onto its use below it. Similarly a pointer `e = base + p->s8C` written
before a struct copy kept the `lh` above the copy's loads; written after, it
waits for the copy's stores.

**Examples.** `map_draw` (dat00/flt_main), `ai_approach_obj` (dat00/38640).

## <a id="load-delay"></a>What fills a load delay

**Seen.** The wrong instruction between a load and its use, which then
changes which value reorg can move into a branch slot, or which values are
born together.

**Why.** sched1 puts the only other ready insn into a load's delay slot;
reorg can take an insn into the previous branch's slot only if it is first
in the fall-through.

**Change it.** Give the load delay another filler. `key = f;` written after
`i = 0;` before the test left `i = 0` first, and reorg moved it into the
`bnez` slot as in retail. In `ai_approach_point` the `sp` load filled the delay
of an `lh 0x8C` and was born apart from `lo`/`hi`; with `i = 0;` written
before the pointer setup the zero filled the slot, the three were born
adjacent (hi 5/98 = 1020, lo and sp 5/100 = 1000, tie to the lower pseudo)
and global-alloc gave retail's order. 20 of 30 statement orders matched, all
with `i = 0` before the end pointer.

**Examples.** `tgt_attack_role` (dat00/tgt), `ai_approach_point` (dat00/38640).

A load is never placed directly above a store ("blocking insn N for 1
cycles" in the log right after a store was placed): sched1 then takes a
filler, the ready insn with the latest luid, stores first ("greater potential
hazard"). So a load that feeds the block's branch ends up two insns above the
last store unless every other store depends on it: in `plr_land` case 2
retail's `sw; lw guard; sw zero; beqz` needs the two constant stores before
the guard load, which only a shared variable gave (`v = 1; G1 = v; v =
0xE000; G2 = v;` then the guard read into `v`).

## <a id="arg-setup"></a>A pointer update that waits for stores holds argument setup down

**Seen.** Argument registers for a call set right after the previous call
in retail, above a run of stores; below them in the build.

**Why.** The stores could not be scheduled before `sp = ti->b` (it overwrites
the base they use), which came before the argument sets in the insns, so the
argument sets were placed first, under the stores.

**Change it.** Put the call in its own statement (`k = GetTPage(...)`) and
write the pointer updates after it: the stores become ready together with the
argument sets and win on "greater potential hazard". The next-sprite pointer
written as `sp2 = sp->b; ti = sp; sp = sp2;` (computed before the copy) keeps
cse from basing it on `ti`, which gives retail's `addiu s1,s1,84`.

**Examples.** `boot_init_prims` (main/boot).

## <a id="source-order"></a>Store and load order that only the source decides

**Seen.** A run of stores, or a load between stores, in another order.

**Why.** All symbol addresses (`$gp` ones included) are independent to sched;
only a load that must follow a possibly aliasing store pins it. Stores
through one base register at different offsets do not depend on each other,
nor do stores to scratchpad addresses held in registers; so sched1 reorders
them freely and their output order does not show the source order. A run of
stores to globals stays in source order. Scalar global stores sink as far as
the reuse of their source register allows.

**Change it.** Search statement positions, not scheduler tricks.
`sys_reset_state` was 3 words off until one `= -1` store moved fifteen
statements down; the permuter found it in 17 seconds, so for a long
initialiser try it before reasoning about scheduling. Retail's early `lw` of
`s2[10]` meant `cam_circle_height = 0x3E8 - (s2[10] >> 11)` came before the stores
through a pointer (a permutation search over five statements found it). In a
repeated copy sequence the two global stores (`D_800B8008`, `scratch_save_buf`) sat
at a different place in each copy; search positions per copy. One variable
for every slot's record pointer (one pseudo, retail `fp`) put each scalar
global store where retail has it; a fresh expression per slot let all of
them sink to the end (`menu_init_slots`). A load written between two stores in
the source stays there: `z = A->vz;` between the two `f148` assignments,
with the `f14C` store before the second, gave retail's single load and
reload (`ai_loiter_at`). An argument load ahead of a store to a fixed
scratchpad word is source order (`g->a; g->b = p->f62; g->c = 0;`), not a
dependence (`fx_spawn_debris`). `w->sv[1] = -x * 2;` written before `w->sv[2]
= 0; w->sv[0] = 0;` let the field load rise above the zero stores. Two stores
in one arm had to swap to get retail's load-then-store order
(`mnv_fire_missile`). The two global stores between the restores of words 12
and 13, and the restore of word 7 in its natural place, gave retail's
interleaving (`title_update`). Three words shifted and stored in order 0, 1, 2
(not 0, 2, 1) gave retail's load/store interleave. `b * 30` written after the
store it follows in retail, and a byte (`v48 = c[0x48]`) read early, were
needed in `hud_init_state`. A loop over a byte table indexed
`b[(&D_800B83E8)[i]]` with `b` a single-set pointer loaded first put the table
load above the index load (`menu_init_mission`).

Statement order decided `demo_init` (one global assigned before two others, not after; an earlier attempt of 120 orders, casts and struct views had left a reload of `D_800BC124[0]` two stores early) and `mat_orthonormalize` (`i = i - 1;` written after the call, not before, puts the decrement where retail schedules it). A field read into a local before an `if (n == 0) n = 1;` puts its load between `mult` and `mflo` (`mnv_match_player_alt`). Block-local temporaries (`{ int a = ang[0]; int b = ang[1]; ... }`) put both stack reads before a pointer store.

A load that retail keeps directly above its use (`lw v1,16(v0); lw v0,160(s0); nop; ori v0,v0,1`, the
address and the flag word sharing `v0`) where the build lifts it over the neighbouring load is a store
written between the two in the source: `p->f134 = tbl[b]; p->fA0 |= 1;`. Bottom-up, the `f134` store is
placed after the `ori`, a store blocks the table load for a cycle, so the flag load goes first, right
above its `ori`; sched2 then sinks the store under the next address chain and leaves the `nop`. With
the flag statement first the table load fills the gap and the two temporaries overlap (`mnv_op7`).

**Examples.** `sys_reset_state` (dat00/497F0), `menu_init_slots` (dat00/62720), `ai_loiter_at` (dat00/38640),
`fx_spawn_debris` (dat00/19078), `title_update` (dat00/title_main), `mnv_op7` (dat00/38640).

## <a id="macro-order"></a>Primitive fields in SDK macro order

**Seen.** A primitive's field stores scheduled oddly, the right instructions
in the wrong order.

**Change it.** Write them in the order the SDK macros store them. `setXY0`
stores x0 before y0 (`keycfg_custom_draw` was 4 words off with y first; the order
there was x0, y0, w, rgb, h, code). `menu_draw_arrow` fills a `POLY_G3` as
`x0, y0, x1, y1, x2, y2` and `r, g, b` per vertex (the `setXY3`/`setRGB0`
order, written as comma expressions); the draft's order by offset with
chained `a = b = x` was wrong. Sprite corners interleaved
(`spr->x0 = t; spr->y0 = y - 0x18; spr->x1 = t + 0x18; ...`), not all x then
all y (`rec_sorties_frame`). A texture window's eight UV bytes written by hand as
u0, v0, u1, v1, u2, u3, v2, v3 let sched1 store u3 next to u1 and lifted the
tag load of the following `addPrim` late, which moved the `mask` operand from
`a2` to `a0` and every register after it; `setUVWH(p, x0, y0, mask, mask)`
(u2, v2 before u3, v3) gave retail's order (`debrief_replay`, 373 to 229 words).

**Examples.** `keycfg_custom_draw` (dat00/keycfg), `menu_draw_arrow` (dat00/70DCC), `rec_sorties_frame` (dat00/menu_select), `debrief_replay` (dat00/70DCC, parked).

## <a id="use-gap"></a>A `(use)` insn in a load-delay gap holds a store above an `li`

**Seen.** sched2 puts `li rX,K` below a store (`sw; li; lw`) where the build
has `li; sw; lw`, although both have the same priority and a store always wins
that tie ("greater potential hazard"). The function has a frame slot nothing
uses ([frame.md](frame.md#use-reg)).

**Why.** In sched2 the `li`'s priority is that of the last insn that used its
register and the store's is at least that, so the `li` can only be placed
below the store if the store is not ready: something that depends on the
store is still unplaced. Combine's `(use (reg N))` insns do that. They are
ordinary insns of priority 1 for sched1, which places one whenever nothing
else is ready, i.e. in the tick it waits for a load (`lw p` two ticks above
its consumer). After reload the pseudo is a frame slot, the insn is `(use
(mem sp+N))`, and it depends on every store before it. A `(use)` that sched1
left between the store and the `li` is placed after the `li` (lower luid) and
before the store, and emits nothing. Whether a `(use)` or the `li` fills
sched1's gap is decided by the `li`: a multiply-set constant has priority 1
and a higher luid than the `(use)`, so it takes the gap; a single-set constant
is raised (`7f000001`), is placed before the pointer copy, and leaves the gap
to the `(use)`.

**Change it.** Make the constant a variable set once. cse then merges it with
an older pseudo holding the same constant unless its mode differs: a `short`
variable for a value only stored to `short` fields kept its own register
(`rank_gauge_draw`: `ya = 400;` before the `if`, the two `ya - 4` stores as
temporaries). A variable that must stay the head of its cse class in a later
path needs a reference before that path starts (a dead `= 0` initialiser did
it there).

A multiply-set `li` cannot be kept out of the gap by priority. Its priority is
that of the last insn that read or set its variable (c hex when the variable
also held the quotient of the block's divide), the pointer copy that consumes
the load has the load's priority plus one (11 hex, the deepest chain of the
block), and nothing else in the tail reaches that. And sched2 needs the
`(use)` between the store and the `li` in sched1's order: a `(use)` after the
`li`, or the `li` above the store, gives `li; sw` again.

The other constant derived from it (`y - 4`, folded by cse to its own `li`)
is then a block-local temporary and takes the lowest register free over its
life. Retail had it in `v1` because the corner stores were in `setXY4`
order: `y2 = y - 4, x3 = h - 4, y3 = y - 4` puts the `h - 4` temporary (two
refs, adjacent, higher local priority) inside the 396's life, so that one
takes `v0` and the 396 gets `v1`. sched2 then lifts the `addiu; sh x3` pair
to the top of the block, which is why hand-ordered stores copied from
retail's final order (x3 first) could not reproduce it. A short-lived pair at
the top of a block of prim stores is a sign of a macro whose order sched2
undid.

**Examples.** `rank_gauge_draw` (dat00/70DCC): `int ya = 400;` before the
`if (h < 4)`, then `setXY4(p, 0, ya, h, ya, 0, ya - 4, h - 4, ya - 4);` and
the colour after it. An `int` is enough: the variable is not merged with the
first prim's 400 because its uses are past the join.

## <a id="sched2"></a>sched2: no raise, ties by luid, stores before `li`

**Seen.** Constants (`li`) and stores interleaved differently after
allocation; prologue saves in another order; rematerialised constants in
other places.

**Why.** The second scheduling pass (after reload) never raises anything: an
`li` of priority 1 floats to the top of its range, and stores that use
different hard registers are regrouped around an `li` that reuses one. Ties
go to the higher luid, which sched1 decided: a single-set constant raised by
sched1 sits directly above its first use, so in sched2 it is the later of
two equal `li`s and stays below. Dead or repeated second sets do not survive
to sched1 (flow and cse remove them). A tie between a store and an `li` goes
to the store ("greater potential hazard"). A hoisted constant that got no
register is reloaded (`li t0,K`) just before each use and placed by the luid
of that position; a later reload of the same register before the next use is
an anti-dependence that holds the earlier store down (the duplicate `li` is
deleted afterwards). The prologue is scheduled bottom-up the same way: a save
`sw s5` becomes ready only once the insn that sets `s5` is scheduled, and
ties of priority 1 go to the higher luid.

**Change it.** Work out the store order by simulating the backward list
schedule (memory before ALU at equal priority, then the higher luid); a
twenty-line script did it for `boot_init_prims`'s two runs of stores. For
prologue saves, order the parameter-copy neighbours: retail's `sw s6; move
s6,a1; sw s5; sll a0,s6,2` needed `int n = a; int i = 0; int *t =
D_800BC790[n];` (with `i = 0` first the save came before `sw s6`; after `t`,
after the `sll`). `rank_gauge_draw`'s last two words look like a store/`li` tie that the `li`
wins in retail; that is the `(use)` rule below, not a tie.

**Examples.** `boot_init_prims` (main/boot), `ai_follow_obj` (dat00/38640), `title_reset` (dat00/title_main, parked, 2 words).
