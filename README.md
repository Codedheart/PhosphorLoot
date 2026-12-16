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
