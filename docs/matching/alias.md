# Memory dependences: what may pass what

GCC 2.7 has no type-based aliasing. What it has is `MEM_IN_STRUCT_P`: a memory
reference is "in a structure" when its address is a struct member, an array
element or any `PLUS` (so `p[k]` and `p->f` are in-struct, `*(int *)(p + 0x10)`
through a cast at offset zero is not). The rule used by both sched1 and cse is
that an in-struct access through a varying address cannot alias a scalar at a
fixed address. That one rule decides most "load scheduled earlier/later than
retail" and "global reloaded/not reloaded after a store" differences. In the
`insns` dump an in-struct MEM prints as `mem/s`.

So the question for every such difference is: which of the two accesses is
in-struct, and which is a scalar at a fixed address?

## <a id="struct-store-lets-load-rise"></a>A store through a struct member lets a scalar global load rise above it

**Seen.** Retail loads a global *above* a store through a pointer (or keeps a
global pointer in a register across stores through it); the build loads it
after, or reloads.

**Why.** The store is in-struct, the global is a scalar at a fixed address: no
dependence, so sched1 may hoist the load and cse may keep the value. A store
through `int *` or a cast at offset zero does conflict.

**Change it.** Access the fields as members: `((Work71A8 *)game_state)->w[i]`,
`typedef struct { int f[19]; } Ctx;`, `Actor *p` with named fields,
`((Actor *)p)->fDC = 0`, `((G8074 *)hud_data)->f0 |= x`, `((Base66A4
*)b)->f214C`, `((Gfx8074 *)flt_mission_info)->f30` (which also fixed the size of
`hud_update`), `((Opt8670 *)save_sys_rec)->f212` (fixed a whole options
screen at once). In `brief_text_frame` retail loads `brief_data` and
`menu_snd_queue` above halfword stores through `win_recs`: the stores needed to
be `Big_8B7B4` fields. `((int *)w)[0x3F4 / 4] = ...` moved a `map_scroll_z`
load before the store, and `((int *)w)[0x3BC / 4] = SquareRoot0(...)` let
the following loads move above the result's store. A global pointer re-read
after each struct copy is the global written out each time with real struct
members (`((PS *)D)->fAC = ((PS *)D)->f88`), one 32-byte struct for two
adjacent `Blk16` members. To let a table load be scheduled before a scalar
store, reach the table through a struct member (`((N12F8 *)brief_data)->n`);
to keep a row value across later stores as retail does, keep it in a local
(`D_800BC5DC[0] = x = *(short *)(r + 0x38);`).

The reverse direction is the same test: a load through a struct member does
not depend on stores to scalar globals, so sched1 orders the two by priority
and luid only, and sched2 may then sink the load under the store. In
`sup_init` retail's `sw a2,D_800B82A0; lh t0,0x58(v0)` looked like "load
written after the store"; with the reads as members
(`((Rec863C_58 *)save_slot_rec)->s58`) and written *before* the `-1` and `1`
stores, sched1 keeps the constant 1 alive across the loads (so it takes `a2`
and the loaded values `t0`/`t1`), and sched2 floats the pointer loads to the
top and the `lh` under the store. With cast reads the dependence pins the
source order and the registers cannot come out. Retail's output order of
scalar stores and loads says little about the statement order; the
registers say which lives overlapped.

**Examples.** `msel_system_frame` (dat00/menu_select, load `save_sys_rec` before the store through
`game_state`), `demo_draw` (dat00/demo_main, scratchpad copies with `scratch_save_buf`,
`plr_actor`, `plr_shadow` as struct pointers), `death_fall_init` (dat00/38640),
`brief_text_frame` (dat00/70DCC), `save_apply_settings` (dat00/5AF00), `hud_frame` (dat00/1CEC8), `hud_update` (dat00/hud_msg),
`gamecfg_update` (dat00/keycfg).

## <a id="plain-store-holds-load"></a>A store through a plain pointer keeps later loads below it

**Seen.** Retail loads globals *after* a store through a pointer (or reloads
a global it just used); the build hoists the load above the store.

**Why.** The draft has the store in-struct where the source had a plain
pointer.

**Change it.** Write that store as `*(int *)((char *)q + 0x14)` rather than
`q[5]`, `*(int *)(p + 0xDC)` rather than a member, or through a plain
`volatile unsigned short *`. `StGetNext` (dat01) stores 4 to a sector
header's first halfword and then loads three ring globals; with the header as
`CD74Obj *` the build loaded one of them before the store, and two parked
attempts made the globals volatile, which the rest of the unit cannot
accept. With `volatile unsigned short *p` and `*p = 4` it matches with no
volatile global. `StCdInterrupt` reaches its header as `volatile u_short *`
(`hdr[0]`, `hdr[2]`, the location as `*(CdlLOC *)(hdr + 14)`), not as a
`StHEADER *`. Retail keeping a `$gp` store after three record stores while a
fourth moves past it came from three plain `*(short *)((char *)rec + 0x10)`
stores and one struct field. `D_800B85A8 = t + 0x20` stays ahead of the tag
only with cast stores (`*(u32 *)((u8 *)prim + k)`). A global read before
stores to a `char *` prim has to come first in the source:
`color = D; ...stores...; *(p + 0x7C) = color | code`. Two stores to words of
one primitive scheduled differently around a global load: write some through
a struct (`((PrimWords *)p)->w[i]`) and some as `*(u32 *)(p + o)`; only the
second kind blocks the load. Try this before marking a global volatile for a
reload after a store.

A global read before an unrelated store needs a block local: retail loads `D_800B8690` above a store through `p`, and sched1 will not move a symbol load over a `(reg+off)` store; `{ int m = D_800B8690; I(0x54) = ...; if (m == 0x10) ... }` gives the order, where a function-wide variable got a long-lived register (`flt_init_player`).

**Examples.** `StGetNext` (dat01/libcd), `StCdInterrupt` (dat01/libcd, dat01), `plr_land` (dat00/19078, case 2:
one arm matched at once), `fx_spawn_debris` (dat00/19078), `sky_init` (dat00/flt_main).

*Earlier belief:* `StGetNext`'s reloads needed volatile globals (the
permuter even reached 0 by dropping one `volatile` and wrapping a store in
`do { } while (0)`). The cause was the pointer's type.

A non-member store is also the way to hold a store *below* a reload of the
global it goes through: in `rec_panels_init` retail reloads `menu_boxes` after a
byte store and only then stores `0x6C` through the old pointer
(`lw v1; li v0,0x6C; sh v0,0x1A(a0)`). As a member store it has no dependence
on the reload, which is single-set and raised onto its first consumer below
it. Written after the reload as `*(short *)((char *)r + 0x1A) = 0x6C` the
store depends on the load, so the raised load waits for it and for its `li`
(`rec_panels_init`, dat00/menu_select; the store needs the old pointer in a variable).

A plain store only clears cse's scalar values when its address is still a
bare register at cse time. `p = a + 0x19; *p = v;` and a pointer stepped by
constants from a fresh variable (`p = a + 0x25; *p = v; p -= 4; *p = v;`) are
folded to `a + const` (a `PLUS`, treated as in-struct) and a scalar global read
before them is not reloaded. A pointer that overwrites itself is not folded:
`a += 0x19; *a = v;` or `c += 0x11; c[0] = v;` makes the next read of a scalar
global a reload, with no `volatile` (`flt_update`, 0x21 block, as a probe).

## <a id="plain-load-held"></a>A load through a plain pointer is held by global scalar stores

**Seen.** Stores to scalar globals (`sw zero,N(gp)`) all above a prim link
where retail has them inside it; the registers of the link differ as a
result (the OT address, the tag and the masks one register off).

**Why.** A load whose address is a plain computed pointer, `*(u32 **)(i * 4 +
G + 0x178)`, has no MEM_IN_STRUCT flag, so it depends on every scalar global
store written before it and every such store written after it depends on it.
The stores then keep their source place around the load. The same load as a
struct member, `((Disp8008 *)G)->ot[i]`, does not conflict with scalar
stores: sched1 is free to place them by priority, they land between the
link's loads, and local-alloc (which follows sched1's order) sees other
spans. Both forms give the same instructions for the load itself (index
first: an address inside a dereference is expanded product first).

**Change it.** Type the record: `addPrim(((Disp8008 *)D_800B8008)->ot[disp_buf]
+ 2, t)`. `save_menu_draw_list` went from 50 differing lines to none with only
this change (three global stores before the last `addPrim`).

## <a id="array-vs-scalar"></a>Array loads wait for struct stores; scalar loads do not

**Seen.** An indexed global (`D_800B8040[i]`, `save_slot_rec[0x6F]`) loaded in
another place relative to stores.

**Why.** An indexed global is `mem/s` too. It depends on stores through a
struct pointer, while scalar globals pass them; and it passes stores to
scalar globals, while a cast read does not. A non-struct access
(`*(u32 *)((char *)ot + 4)`) waits for a scalar store (`menu_tile_count++`) where a
struct field load would float above it. Pointer-indexed stores (`prim[1]`)
are in-struct (the address is a `PLUS`), so a `u32 *` does not help; and
sched1 finds no dependence between a struct-field store with a register
address and a scalar global.

**Change it.** To get retail's "all scalar loads first, the array entry
before the struct stores", read the entry into a local ahead of the stores
(`t = D_800B8040[msel_choice]; ... brief_data = t;`) and keep the stores
through a struct type. To keep scalar stores after a load, read the array
through a cast (`*(int *)((char *)p + k)`). *Earlier belief:* that
`title_reset` needed such a cast read held in a local; it is
`save_slot_rec[0x1BC / 4]` (in-struct, free of every scalar store) read in the
`if` at the end, with the statements in a different order (`D_800B810C =
0x140` first, then `title_cursor = 1`): the scheduler then lifts the load to
the top by itself and the first statement's constant is the first `li`. When
a load sits right after one particular store in retail, try the plain index
before a held local. A store written as
an `int` array element (`save_slot_rec[0x6F] = 1`) lets a scalar global load
pass it. `prim[k]` (an index) is in-struct; `*(int *)((char *)prim + k)` is
not and keeps store and load in source order. In `mmdl_draw_gt4` the
`prim_gt4_next += 0x34` store sank below the prim copies; the sibling's
`do {} while (0)` after the first copy keeps the bump first (placed straight
after the bump it adds a `move` and a `nop`).

Record words as array elements: `((int *)a)[k]` (in-struct) let sched lift the first record load above the store of the primitive-pointer global (`lw a0,-0x1C(t0)` before `sw v0,prim_gt4_next`); `*(int *)(a + 4)` kept it after. `((short *)w)[0x3D8 / 2] = ...` let a `D_800B83B4` load rise above the store.

**Examples.** `brief_init` (dat00/70DCC), `title_reset` (dat00/title_main), `save_slot_new_game` (dat00/62720),
`win_draw_solid` (dat00/6991C), `mmdl_draw_gt4` (dat00/70DCC).

## <a id="fixed-address"></a>Constant addresses: fixed only while the compiler still sees the constant

**Seen.** Scratchpad loads (`*(int *)0x1F800048`) placed differently around
packet stores.

**Why.** A load from a constant address passes stores to struct fields
(`SPRT *p`, `p->w`), not stores through a cast pointer
(`*(short *)(p + 0x10)`); and cast stores carry an anti-dependence on a
fixed-address load before them. But a constant address held in a register
(a `lui/ori` that cse or loop.c shares, e.g. `0x1F800020` hoisted) is not a
fixed address: its load depends on every earlier store through a pointer, so
statement order bounds it.

**Change it.** Make the packet an `SPRT` (or the right primitive type) so its
stores pass the scratchpad loads; or order the statements when the address
is in a register: retail's `lw a1,0(t2)` before the `h` store needed
`p->w = ...` written before `p->h = ...`, and reading `h = *(int
*)0x1F800020` before the `clut` store kept that store below the load.
Struct-member loads may also be scheduled above scalar stores to constant
addresses; there the position in the C of the one store whose value is a
pointer (`*(Ent24 **)0x1F800014 = r->src`) decided the order.

**Examples.** `font_put_kana_alt` (dat00/497F0, matched once the packet was an `SPRT`),
`font_print_ascii` (dat00/497F0, parked at 5 words).

## <a id="retype-member"></a>Retyping an access as a struct member moves loads

**Seen.** Code that matched with raw accesses (`*(short *)0x1F800048`,
`*(int *)(p + 0x1C)`) stops matching once they become members
(`((T *)0x1F800000)->f`, `p->f`): a load is scheduled above a store it used
to follow, or stays below one it used to pass, or the instructions are the
same and only the registers differ.

**Why.** The retype changes the access's `MEM_IN_STRUCT_P` (the rule at the
top of this page): a pair of accesses is independent only when one is
in-struct through a varying address and the other is a plain access at a
fixed address. So a member load through a pointer passes a store to a plain
object (`*(int *)0x1F800048 = x`, a scalar global) but not a store to
another struct's member; and a plain load from a constant address passes
member stores through pointers, while the same load written as a member of
a struct at that address is in-struct and no longer does. sched1 decides
this per block and per pair, so one function can need the member form in
one group of statements and the plain form in the next. Where several
releases share the C, the same statements can come out differently in each:
check every release after a retype, not only the reference.

A second, separate effect: `((T *)K)->a.b` and `((A *)(K + offsetof(T,
a)))->b` reach the same address with the same instructions, but can be
given different registers. Try both forms when only the registers differ.

**Change it.** Keep the member form where it matches, and where it does
not, name the same member through a typed pointer to its address (a macro
such as `SCRATCHPAD_VAL(T, m)`, `*(type of m *)((char *)K + offsetof(T,
m))`): the address is the member's, the access is plain. Tag it
`FAKE(expr)`, saying the member form moves the load.

**Examples (Bellissima).** `menu_print` and `caption_queue_text`
(dat00/menu_widgets): text-state reads at the scratchpad between stores to
an `SPRT` matched as members in the US build, but the French and German
builds needed the plain form in some of those lines, which then matched
every release. `sky_draw` (dat00/flt_main): the scratchpad work vector as
`SCRATCH_PTR(sv)->vz` (a pointer to the member's own address) matched where
`SCRATCH->sv.vz` gave other registers.

## <a id="bytes"></a>Byte accesses alias everything

**Seen.** A global or pointer reloaded after a byte store; a read-back after a
store that the build folds away.

**Why.** QImode accesses may alias anything: byte loads and stores of a
packet depend on stores to scalar globals (`menu_tile_count++`), which raises the
priority of those stores, and a byte store makes cse forget memory. A
halfword or word store to a struct field, or to an element at a non-zero
offset, does not make the compiler reload a pointer global; a store through a
cast pointer at offset zero, or any byte store, does.

**Change it.** `x = p->s18` right after `p->s18 = 0x14` is folded by cse;
written after `p[1].c10 = 8` it stays a load, and sched1 lifts it next to the
store, above the byte store (same base, exact offsets); that replaced a
`volatile` pointer in a draft. `((Rec *)D_X)[i].f = v` in a loop loads `D_X`
once before it, where `*(short *)(D_X + i * 0x24 + 2) = v` reloads it every
time; `a.b = c.b = 5` on bytes loads once where two statements load twice.
When one function seems to need a global volatile and another in the same
unit seems to need it plain, check first whether the plain one fails on bytes
or only on the qualifier.

**Examples.** `sup_panels_init` (dat00/70DCC).

## <a id="blkmode"></a>Struct copies (BLKmode) order only against their own symbol

**Seen.** Copies of adjacent records moved past each other, or a scalar update
hoisted to the top over a struct copy.

**Why.** A `mem:BLK` store conflicts with any access to the same symbol (its
size is unknown) but not with another symbol. And alias checks use
`reg_known_value`: a register set once to a symbol counts as that symbol, so a
struct copy (`movstrsi`) through such a pointer never orders the scalar global
stores around it.

**Change it.** Write all the copies off one symbol (`((CamMove
*)&D_800BC5A8)[1]` for the record at `D_800BC5CC`). Writing records as a
struct copy (`CamMove`) made the other stores to the same symbol wait for it;
field-by-field stores were scheduled freely.

The same holds for a word store beside a copy source: a store and a copy
that name one symbol share the forced address register (`la v1,sym; sw
v0,0(v1)`, then the copy reads through `v1`). Retail's `lui at; sw
v0,cam_view_at` directly in front of the first copy, with a fresh `la
t3,cam_view_at` for the second copy's source, is the store written through
the first vector's pointer (`p[4] = v` with `p = cam_view_eye`: cse folds it
back to `cam_view_eye+16`, which conflicts with the `mem:BLK` read through `p`
and so stays above it) and the copy source named by its own symbol.

**Examples.** `msel_grid_init` (dat00/70DCC), `msel_map_frame` (dat00/70DCC), `acsel_init` (dat00/70DCC:
`CAM[n].tgt.w[k]` for the word stores after the two copies, `p[4]` for the
second vector's x).

## <a id="stack-args"></a>Stack arguments load at their use only past struct stores

**Seen.** Loads of stack-passed parameters (`lw t4,0x60(sp)`) early in the
build, late in retail.

**Why.** Parameters passed on the stack are copied into pseudos at entry,
with anti-dependences on every store through a cast pointer (those may alias
the argument slots). Stores through a struct do not, so sched1 moves each
load down to its use.

**Change it.** Write the stores as struct members (`MapObj *out`,
`((SVECTOR *)(m + o))->vx`). A load retail keeps early goes through a struct
member too (`((Scratch3F24 *)0x1F800000)->f228`).

**Examples.** `map_obj_init` (dat00/flt_main), `map_subdiv_quad` (dat00/flt_main).

## <a id="save-buffer"></a>Scratchpad save and restore buffers

**Seen.** A save/restore copy of scratchpad words whose loads are all ahead
of the stores in retail, or values kept in registers across the stores.

**Change it.** Store through a struct: `struct { int w[19]; } *` save buffer,
`((ScratchSave *)scratch_save_buf)->w[k] = SPW(k);`, `((Save *)buf)->w[k] =
*(int *)0x1F8000xx`, `((PrimWords *)scratch_save_buf)->w[k] = SPW(k)` copies and
`((VECTOR *)0x1F800080)->vx` reads. These let sched1 move the constant-address
loads above the stores and let cse keep just-stored values in registers.
Through a plain `int *` every scratchpad word is reloaded and the original
order kept. A separate pointer variable for the restore copy keeps both
pointers local.

**Examples.** `brief_trail_draw` (dat00/70DCC), `menu_update_slots` (dat00/62720), `brief_terrain_draw` (dat00/70DCC,
draft), `sky_draw` (dat00/flt_main), `flt_draw` (dat00/flt_main).

## <a id="array-of-one"></a>A global declared as an array of one

**Seen.** A store to a pointer global (the primitive cursor `prim_ft3_next`)
before or after the primitive's own stores.

**Why.** A store through a global declared as an array of one (or a
one-field struct) is in-struct, so later array loads stay after it, and a
scalar global store is freely moved past stores through `p`.

**Change it.** When retail stores the cursor before filling the primitive,
declare it an array of one and use `p = (u32 *)prim_ft3_next[0]++` with
`POLY_FT3 *` (retail's load-copy-add; `volatile` did not keep the store in
place). When retail has all the loads first, make it a scalar store through a
block-local copy: `POLY_FT3 **pp = prim_ft3_next; *pp = v;` (the cast
`*(POLY_FT3 **)prim_ft3_next` did not). When the store comes out too early or
late, the address form alone can fix it: `*(char **)prim_ft3_next = ...`
instead of `prim_ft3_next[0] = (POLY_FT3 *)...`. Read as `prim_ft3_next[0]` the
load is in-struct and blocks a record load moving above the cursor store;
read it as `*(unsigned char **)prim_ft3_next`.

The same flag works on reads: cse forgets an in-struct value at every store
through a pointer, even a member or indexed store that leaves a scalar
global's value alone. A global re-read after member or indexed stores, with
no byte store and no store through a bare pointer between the two reads,
points at a global that is itself an array element or a struct member;
`volatile` on the second read is the stand-in (`flt_update`, 0x21 block, as a
probe: read as `G[0]` the block matches without it).

**Examples.** `flt_frame` (dat00/flt_main), `demo_frame` (dat00/demo_main).

## <a id="known-pointer"></a>A block-local pointer per constant address

**Seen.** Loads not moved past stores through a pointer that is always set
to the same address in a block.

**Change it.** A pointer used in several blocks, each setting it once to a
constant address, is better as a separate block-local per block (`{ int *c =
D_800BC5EC; ... }`): sched then knows its value and can move loads past
stores through it.

**Examples.** `msel_grid_draw` (dat00/70DCC).

## <a id="aggregate-global"></a>A plain `char *` global where retail has an aggregate

**Seen.** Scheduling around a library global that the draft declares as a
pointer to bytes.

**Why.** Declaring as an aggregate what Sony declared as one (libcd's alarm
`{time, count, name}`) changes in-struct marking and so scheduling.

**Examples.** libcd's alarm (`get_alarm`).
