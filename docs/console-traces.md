# Comparing a port with the console's game

A port of a decompiled game can drift from the console's game, even
though the C is the console's, wherever the port supplies its own
implementation: the SDK's libraries (a sine table, a rotation's rounding),
the C library, floating point, memory the game reads before writing it.
Comparing the port with itself, for example delta time against its own
console-step mode, cannot see that drift, because both runs share it. Only
the console's own game run in an emulator can. Ace Combat 2's port found
that a mission's formation climbed 10,000 units too high this way: the
two runs agreed with each other, and both were wrong.

## The method

Run the same flight on both sides, give both the same controller at the
same game steps, and log the same state from the same code point. Then
compare the logs with a script, never by eye.

- **One code point.** Trace at the game's own controller read, the
  function that decodes the pad driver's buffer once per game step. Both
  sides then trace the state the game's next step starts from. A vblank
  is no such point: the emulator's vblank can fall in the middle of a
  step.
- **A movie of the controller.** As tool-assisted runs do, record the
  controller per game step: the raw record the game decodes (status, id,
  buttons, analog bytes), not the buttons of a host's controller. The
  emulator writes it into the game's receive buffer when the read
  function is entered (an execution breakpoint); the port gives it to
  the game in place of its own input. Key it by the game's step count
  read at that point. A port's own trace is a movie. So a flight scripted
  or played in the port's development build replays exactly on the
  console.
- **Leave out the port's own additions.** While a movie plays, the port
  adds nothing to the controls: no extra axes, no held-button features.
- **Start at a moment both reach.** The flight's first controller
  read, for example. The port can jump straight there; the emulator goes
  through the menus. Start as early as you can: a later start hides the
  steps where things first went apart.
- **Start from the console's memory.** The menus leave state the flight
  inherits: the random generator's seed (a game may seed it nowhere) and
  words that the flight's resets leave as the memory held them and that
  it reads before writing. The emulator's first lines carry them: the
  seed, and the records the flight uses (actor slots, used or not, and
  the like) word for word. The port sets them at its first read, so both
  start alike; records with no pointers have the same layout on both
  sides. Without this, Ace Combat 2's first mission went apart at its
  fifth step; with it, the whole flight matched.
- **End where the flight ends.** Stop at the first read outside the
  game's flight mode: the next mode's reads (a results screen, the
  title) count on from the flight's steps, and the two sides need not
  leave the same way (a port's quick start may return elsewhere). Stop
  too where the step count goes back.
- **The same rules on both sides.** Settings of the port that change the
  game (a frame rate by the clock, a draw distance, its own controls)
  must be the console's while a movie plays.
- **Check what a traced field means for every slot.** A table of records
  can hold more than one kind: Ace Combat 2's slot 0 is the player's
  record, a different structure, and actors placed later (missiles,
  debris) have no target record, so a field read at the same offset is
  something else there.
- **Trace what explains a difference:** each actor's flags, health,
  target, position, attitude and speed, and the random generator's
  state. A seed that differs points at a call made on one side only.
  Leave out slots the game does not use: their memory is anything. To
  find which word of a record went apart first, dump the whole record,
  word by word, on both sides.
- **The format.** One line per thing per step,
  `trace: STEP NAME key=value ...`, and `trace: STEP pad RECORD` at every
  read. Then compare:

      dtcheck.py same CONSOLE PORT --line 'trace: (?P<step>\d+) (?P<key>\S+) .*' --each

  It lists, for each actor, the first step where it differs and the
  values there, in the order things went apart. The first line is where
  to look.
- **Keep small references for tests.** A few steps of each mission's
  trace, checked into the port's tests, catch regressions without an
  emulator. Keep only the leftover words the port needs: find them by
  playing the trace with groups of them left out and keeping out those
  whose absence changes nothing (delta debugging), then keep only the
  words that differ from what the port's own memory holds. Ace Combat 2's
  first test mission needed 153 of some 6,500 words. The rest is memory
  the menus left, which can hold bits of the disc's pictures and has no
  place in a public repository.

## Cost

An emulator with its debugger on (needed for execution breakpoints) runs
in its interpreter, slower than real time: about five minutes for a
90-second flight. Its scripted breakpoints can be quietly removed: by
returning false, by an error in the script, or by the script's garbage
collector when nothing keeps a reference to them. Have the script print a
status line every so often, so a trace that stopped is noticed. Record each reference once, in
the background, and compare as often as needed. The port's side takes
seconds.

## PCSX-Redux smoke test

Run `python tools/redux.py` before assuming the emulator is missing.
It checks PATH, macOS application folders and a local tools bundle.
Set `PCSX_REDUX` to the executable inside a custom installation to
override discovery. The discovery command prints a local path, so keep
its output out of published logs.

Run `python tools/redux.py PROGRAM` to load a local PS-X EXE directly
with the debugger and stop at its entry point. Add `--until ADDRESS`
for a later instruction, and `--timeout 60` for a longer deadline in
seconds. The probe uses a temporary working directory, HOME and XDG
configuration directory. It requires a Lua breakpoint confirmation
and a clean exit. Direct loading skips disc boot and does not mount
a disc. Pick a point before any required CD reads. For an actual disc
boot use `python tools/redux.py --disc IMAGE --until ADDRESS` instead.
The interpreter keeps execution breakpoints active inside compiled
blocks. A hit alone cannot distinguish programs that reuse an address.
Use the trace
procedure above for comparisons beyond startup.
