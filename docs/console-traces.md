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
- **Start at a moment both reach.** The first read at which a flight's
  phase says the player flies, for example. The port can jump straight
  there; the emulator goes through the menus.
- **Trace what explains a difference:** each actor's flags, health,
  target, position, attitude and speed, and the random generator's
  state. A seed that differs points at a call made on one side only.
- **The format.** One line per thing per step,
  `trace: STEP NAME key=value ...`, and `trace: STEP pad RECORD` at every
  read. Then compare:

      dtcheck.py same CONSOLE PORT --line 'trace: (?P<step>\d+) (?P<key>\S+) .*' --each

  It lists, for each actor, the first step where it differs and the
  values there, in the order things went apart. The first line is where
  to look.
- **Keep small references for tests.** A few steps of each mission's
  trace, checked into the port's tests, catch regressions without an
  emulator.

## Cost

An emulator with its debugger on (needed for execution breakpoints) runs
in its interpreter, slower than real time. Record each reference once, in
the background, and compare as often as needed. The port's side takes
seconds.
