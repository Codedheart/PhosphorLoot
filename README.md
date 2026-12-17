# Phosphor Loot (beta)

A small always-on-top CRT-style overlay for **MapleStory Classic** that counts
**your own kills** and **what you pick up**, by reading the game's on-screen
messages. It's a sibling of Phosphor XP and Phosphor Count.

```
PHOSPHOR LOOT BETA            00:30:01
DEEP PASSAGE: ANOTHER SANCTUARY
KILLS 49                         98/HR
  Horny Mushroom          x9      18/h
  ? 84 EXP                x40     80/h   <- click to name it
  party kills 5  +170 exp
DROPS                    per 100 kills
  Giant Tree's Root       x104   212.2
  Red Potion              x2       4.1
```

## How it works

* It grabs one small rectangle of the screen, the message column in the
  bottom-right, about 20 times a second. That's the same kind of screen
  capture OBS or the Snipping Tool does. It never opens, reads, or injects
  into the game process, and it never sends keys or clicks.
* **White** "You received EXP" = your kill. **Yellow** = a party member's
  kill (your share). "Bonus EXP for PARTY" lines are counted separately.
* Messages scroll fast, so every read is compared with the last one. New
  lines only appear at the bottom, so two identical kills in a row still
  count twice, and a line sitting on screen for 5 seconds counts once.
* Mesos: "You have gained mesos (+569)".
* Pickups: "Giant Tree's Ro... x104 earned. (Etc)" - the number is the amount picked up. Long names are cut off
  by the game. Once you pick up the full name once, or type it in, cut-off
  names are matched to it, preferring items seen on the same map.

## Using the overlay

- **Double-click** the overlay (or press **Ctrl+Shift+F5**) to switch to a two-line view with just
  kills and mesos per hour. Double-click again to expand.
- The monster and drop lists show a few rows at a time. **Scroll the mouse wheel** over a list to
  see the rest, or click the thin bar on its right edge to page through it.
- **Right-click a monster or drop → Hide** to take it off the list on every map. It still counts in
  your totals and history. **Right-click → Hidden rows** brings rows back.
- The clock only runs while EXP is coming in. After 10 s without any, it shows **IDLE** and stops,
  so AFK time doesn't drag your rates down (**Right-click → Stop the clock when no EXP** to change it).

## Updates

When the downloaded app starts, it checks GitHub before it begins reading the game. If there's a
newer release it installs it right away and reopens, so the update never lands in the middle of a
session. While running it only looks once an hour and shows **UPDATE vX READY** at the bottom;
that update goes in next time you start it. **Right-click → Check for updates** looks right away.

## Training history

Every stretch you spend fighting on a map (a minute or more) is saved when you change maps, start a
new session or close the app. **Right-click → Training history…** lists every map with your time
there and kills, EXP and mesos per hour, most recently played first; click a map to see each run and
its drops per 100 kills.

If [Phosphor XP](https://github.com/Codedheart/PhosphorXP) is running at the same time, it notes your
level and % once a minute, and the history adds **% of a level per hour** for each run. The two apps
don't need each other; they just share files in `%APPDATA%\Phosphor`.

## Naming monsters

The kill message only shows EXP, not the monster. The first time a new EXP
value shows up, it's listed as `? 84 EXP`. Click it and type the monster's name.
Names are remembered per map.

## The map name

The app reads the map name off the minimap, wherever you've dragged it, and
switches automatically when you change maps. The first time a map uses a letter
it hasn't seen, the footer says **NEW MAP NAME - CLICK TO TEACH**: type the
two lines exactly as the minimap shows them, once. With the minimap closed the
app keeps the last map; you can also turn this off in the menu and type the
map name yourself.

In a party everyone's EXP is scaled by the same factor, so when your
numbers change because someone joins or leaves, the app looks for one factor
that turns at least two known monsters' values into the new ones and switches
to it. (One monster alone isn't enough, since a different monster would look
the same.)

## Teaching the reader

The reader knows every letter it has seen so far. When it meets a letter it
doesn't know (usually a letter from a new item name), the footer says **N LINES TO TEACH**. Click it, type exactly what each
line says, and press Enter. The new letters are saved and used from then on.

**What it sees...** in the right-click menu shows the live capture and what
was read. **Record messages for 60 s** saves those frames to the data folder so
a tricky situation can be replayed and fixed later.

## Data

Everything lives in `%APPDATA%\PhosphorLoot`:

| file | what |
| --- | --- |
| `config.json` | settings |
| `monsters.json` | your monster names (per map) |
| `items.json` | full item names you've seen |
| `glyphs.json` | letters you taught the reader |
| `map_glyphs.json` | minimap letters you taught it |
| `loot_log.csv` | every kill, share and pickup with a timestamp |
| `recordings\` | frames from *Record messages* |

Training history lives in `%APPDATA%\Phosphor\loot_sessions.jsonl` (with Phosphor XP's
`xp_samples.jsonl` next to it), so both apps can read it.

## Running

* **From a release:** download `PhosphorLoot-windows.zip`, extract, run `PhosphorLoot\PhosphorLoot.exe`.
* **From source:** double-click `run.bat` (Python 3.10+).
* **Build the zip yourself:** `build.bat`.
* **Tests:** `py -m pytest tests`

Hotkeys: `Ctrl+Shift+F10` pause, `Ctrl+Shift+F11` click-through.

## Assumptions (beta)

* Game at 4K (or any 16:9 size). The UI is laid out at 1920x1080 and scaled,
  so other sizes should work, but only 4K has been tested.
* Monster names aren't known per map yet (no monster data is bundled), so you
  name each monster once.
* The message column is fixed in Classic. If it ever moves, `msg_right`,
  `msg_bottom` and `msg_width` in `config.json` describe where it is (in
  1920x1080 pixels).
* No monster or item database is bundled. Everything is learned from your
  own screen.
