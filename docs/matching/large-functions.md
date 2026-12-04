# Large functions

Functions of 0x400 bytes and more fail differently from small ones: the logic
of a loop draft is usually nearly right, and what is missing is a way to see
which block is off and why a register was chosen. Three dat00 functions of
0x494 to 0x5E8 bytes that the cheap-model loop had left 200 to 260 words off
(`fog_clut_fade`, `death_roll`, `map_draw_quad_fan`) each matched in 12 to 25
directed compiles, plus a scripted sweep or two.

## <a id="see-blocks"></a>See blocks, not words

`tools/asmdiff.py cand.c <addr> <size> [G] [prog]` prints retail and candidate
disassembly side by side, aligned by difflib with branch targets masked, and
marks only the lines that differ. A block one instruction short no longer
shifts everything after it, so each difference can be read in place. The line
count it prints is the measure to drive down; at 0 with equal sizes only
relocated words remain (and branch targets, which it does not compare:
[jump-reorg.md](jump-reorg.md)). Do not trust a filtered listing that hides
inserted lines: they are the ones `asmdiff` marks with offset 0.

## <a id="order-of-work"></a>Order of work: frame and size first

1. **Frame and stack layout, and the word count.** On a function over 2 KB one
   register or spill-slot difference shifts hundreds of lines, so the asmdiff
   count says little until the frame size and the word count are both
   retail's. A draft whose frame differs is not ready for a register pass.
   Locals get slots in declaration order ([frame.md](frame.md#slot-order)).
2. **Block shapes, top to bottom:** branch sense (`if (d >= c0)` where retail
   falls through to the `>=` arm), loop forms, missing or extra instructions.
3. **Registers last**, once every block has the right instructions; read the
   dumps before permuting declarations ([global-alloc.md](global-alloc.md)).

m2c's draft gives the block order of a large function reliably; types, loop
forms and macros (`addPrim`, struct copies) still come from reading the
assembly. In a first trial of the two-pass cap on four nearly straight-line
functions over 2 KB (one Sonnet pass each), `title_init_slots` matched in about
12 compiles from the loop draft (asmdiff 465 to 0); the other three stayed 340
to 850 lines off.

## <a id="what-settled"></a>What settled the big ones

- A row pointer taken off a base register already holding another array's
  address (`buf + idx*16` as `t5 + 0x108 + idx*32`) came from a 2-D array, `u16
  buf[16][16]`, indexed `buf[idx][j]`; a separate `u16 *o` or `buf[idx*16 + j]`
  did not. Indexing `col[j]` instead of stepping a `Col *` kept one pointer
  where retail has one (`fog_clut_fade`).
- In `death_roll` one variable is the loop index of state 0, a mask in
  state 1 and the wrapped angle after it ([global-alloc.md](global-alloc.md#reuse)).
- A ternary assigned to a variable and stored once is not the same as storing
  in each arm: `if (x < 0) p->f = -1; else p->f = 1;` in both branches let
  cross-jumping leave one store at the join, as retail has.
- Repeated sections (three colour channels, four triangles) matched with
  their temporaries declared inside each section's block.
- `title_init_slots`: a block-local variable per section for a global that
  several sections load (one shared variable took a different register); a
  derived address as its own variable (`e1 = a1 + 0x48`) for retail's
  constant order; loops indexed (`cp[i*16 + 0x18C]`), not stepping a pointer;
  each global store written before the statement whose store retail shows
  after it.
- A unit helper that retail expands inline is defined in the unit as plain
  `inline` ([frontend.md](frontend.md#inline)).
- `hud_draw_main` (2444 words, parked at 34) went from 678 words to 34 with
  no allocation work at all. Three things did it. (1) Plain statements:
  every hand-ordered temporary (`p0 = xa | ya; p2 = p1 | yb;` stored in
  retail's store order) was replaced by the expression written out at each
  store, in field order (`W(p, 8) = xa | (ya << 16);`), and sched and cse
  then produced retail's order and registers; the global-alloc order of the
  two longest-lived variables, 2 points apart for three passes, came out as a
  side effect. (2) Variable reuse: a value in a `t` register where a
  block-local would get `a0..a3`, or computed early where a single-set
  temporary would be raised onto its use, is one of the function's existing
  variables used again (the tape's `y` as a half-size, a digit variable as a
  remainder, one pointer for two primitives, one `x`/`y` pair for two loops).
  Renaming the block-local to each function-level variable in turn is a
  thirteen-compile sweep. (3) Per-site counting: `asmdiff` restricted to one
  address range gives a number for one section while the rest still shifts.
- The remaining rules found on large functions are general and live in their
  pass's file; most are in [alias.md](alias.md), [cse.md](cse.md) and
  [frame.md](frame.md).

## <a id="sweep"></a>Sweep instead of guessing

When the question is which values share a variable, or in what order
variables are declared, write the candidate as a template with role
placeholders and compile every assignment: set partitions of five or six roles
are 50 to 200 compiles, a few minutes with six running at once. One sweep
settled what eight hand edits had not. The same works for: every subset of the
names two similar blocks share (`disp_slot_set_envs`); the 24 declaration orders of a
macro's locals (`plr_steer_3axis`); statement positions of a few global stores
(a permutation search over five statements); store orders, found by simulating
sched's backward list schedule in a twenty-line script (`boot_init_prims`).

## <a id="generate"></a>Generate a mechanical function from its assembly

`unpack_packet` (4480 bytes: a sparse `switch` over the TMD primitive word,
then byte and halfword copies) matched at the first try from C written by a
script that turns each `lbu`/`lhu` and `sb`/`sh` pair into `*(u8 *)(d + o) =
*(u8 *)(s + i)` and each case's `$v0` into its return. The only hand-made part
was `switch ((*(u32 *)d = *(u32 *)s) & 0xFDFFFFFF)`, which keeps the copied word
in a register.

## <a id="wasted"></a>What wasted time

Hand-permuting declarations and variable splits before reading the greg dump,
and trusting a filtered diff listing that hid the inserted lines.
