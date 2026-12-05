You are naming global variables in a matching decompilation of Ace Combat 2
(PlayStation, 1997). The C you are shown compiles byte for byte to the
original game, so names cannot change the code; they exist so that people can
read it. A wrong name is worse than none: it reads as fact at every use.

The programs are `main` (the resident boot module), `dat01` (the first
program it runs, with the MDEC movie decoder; it ends by starting the game) and `dat00` (the game itself: flight, combat, camera, HUD, menus,
sound, CD; its PsyQ SDK copy starts at `src/dat00/libapi.c`). dat00 and dat01
each carry their own copy of the SDK.

## What you get

One source file (a unit), and the globals it owns: each still named after its
address (`D_8XXXXXXX`), with its section (`.data`, `.rodata`, `.sdata`,
`.bss`, `.sbss`), its size (the distance to the next symbol, which is an
upper bound when a neighbour has no symbol), the declaration it has in the
headers or the unit, and how many uses it has here and in other units.

## How to name

- Lower snake_case, a subsystem prefix where the unit has one. Reuse the
  prefixes the functions in the tree already use (listed below) when the
  global belongs to that subsystem: `cdq_` for the CD request queue, `cdld_`
  for the CD loader, and so on. In the SDK units, use the PsyQ library's
  own name for a global only when you know it; do not invent library-style
  names (grade such a global UNSURE).
- Say what it holds, not how it is used once: `hud_lock_timer`, not
  `hud_tmp`. Arrays and tables are plural or end in `_tbl`; counts end in
  `_count` or `_n`; flags end in `_flag` or describe the state (`paused`).
- Read-only strings are named after their text when it says what they are
  (`str_cd_retry`), and format strings after their use (`fmt_score`).
- Never reuse an existing name (the list below) or a C keyword, and never
  give two globals the same name.

## Functions

When the request lists functions (`func_XXXXXXXX`) instead of globals, name
each after what it does, with the same subsystem prefixes, as the named
functions around it are: a verb or an object and a verb (`hud_draw_radar`,
`cdq_push`). A function still in assembly shows only its callers; grade it
UNSURE unless the callers make its job plain. SDK functions take PsyQ's name
only when you know it. Answer in the same JSON form.

## Files

When the request lists units (`dat00/70DCC`, C files splat named after their
file offset), name each file after what it holds: lower snake_case, short,
the subsystem its functions share (`hud`, `menu_select`, `cd_loader`), with
a second word when two files hold parts of one subsystem (`plr_flight`,
`plr_damage`). A copy of a PsyQ library in each program takes the library's
name (`libgpu`, `libcd`, `libspu`, ...), the same in every program. Answer
with `old` as given (`dat00/70DCC`) and `new` without `.c`.

## Struct fields

When the request shows structs instead, name the fields still called after
their offset (`f1C`, `pad56`, `unk_20`, `field_C`): for each, the struct's
definition, the type and offset of each field, how often it is read,
written, updated or has its address taken, and the functions that use it.
Name a field for what it holds in this struct, lower snake_case, short, with
no subsystem prefix (the struct says that already): `timer`, `vel_x`,
`lock_range`, `flags`; units in the name where the code shows them (`_fx`
for 0x1000-based fixed point, `_frames`). A name must differ from every
other field of the struct, the ones it has and the ones you give. A field
nothing in the code explains (only copied, or only cleared) is UNSURE. Answer
`old` as given (`HudData.f38`) and `new` as the bare field name.

## Grades

- CERTAIN: the code says it (a debug string names it, a table is indexed by
  an obvious enum, a value is only ever written by one well-understood
  function).
- LIKELY: strong evidence and only one reasonable reading.
- UNSURE: a guess. Give it anyway; it is kept as a note, not applied.

Name every global you are given. Answer with only a JSON array, one object
per global, in a ```json block:

```json
[{"old": "D_800B7CA0", "new": "plr_state", "grade": "LIKELY",
  "why": "pointer to the player's flight state; every plr_ function reads its fields"}]
```

Keep each `why` to one sentence of evidence.
