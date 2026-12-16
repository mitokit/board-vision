# Pub tournament set-up: how many boards per phone, clock buttons, central feed, projector

Asked by David, Wed 16 Dec 2026: how many boards one phone camera can safely analyse and record at once, with
every move documented; move timing from two large clock buttons per game (one per player) linked to the
phone; each phone feeding 2 or possibly 3 games into a central feed; each game rotated on a projector for
commentary in the pub; first try at the Welly.

Tags: HANDS-ON (run here), COMPUTED, GENERATED (my design or reading), UNVERIFIED. Nothing here has been tried
on a real board, a real phone or in a real room.

## 1. How many boards per phone (test videos, 16 Dec)

Command: `cd vision && python3 -m experiments.capacity` (about 13 minutes on two cloud cores). Results:
`vision/experiments/results/capacity-16dec.json`.

What the test does (GENERATED): boards in a row under the phone, players either side; 0.495 m boards with
55 mm squares, 0.40 m between boards; a 1920x1080 picture; main lens 69 degrees across, ultra-wide 108 degrees
only when the row does not fit (both typical figures, UNVERIFIED per phone). Pieces are drawn leaning the way an
overhead camera sees them: the top of a piece far from the point under the lens appears shifted outwards (king
95 mm tall). "Lean" below is how far the top of a king at the board's furthest corner appears to move, in
squares (COMPUTED).

| Lens height above table | Boards | Lens | Pixels per square | Worst lean (squares) | Games tracked perfectly |
|---|---|---|---|---|---|
| 1.0 m | 1 | main | 77 | 0.60 | 1 of 1 |
| 1.0 m | 2 | ultra-wide | 38 | 1.27 | 0 of 2 |
| 1.4 m | 1 | main | 55 | 0.43 | 1 of 1 |
| 1.4 m | 2 | main | 55 | 0.91 | 1 of 2 |
| 1.4 m | 3 | ultra-wide | 27 | 1.44 | 1 of 3 |
| 1.8 m | 2 | main | 43 | 0.71 | 1 of 2 |
| 1.8 m | 3 | ultra-wide | 21 | 1.12 | 1 of 3 |
| 2.2 m | 2 | main | 35 | 0.58 | **2 of 2** |
| 2.2 m | 3 | main | 35 | 0.92 | 2 of 3 |
| 2.2 m | 4 | ultra-wide | 17 | 1.26 | 2 of 4 |

(HANDS-ON; four boards at 1.0 m do not fit; the full grid is in the JSON.)

What it shows:
- **The limit is the viewing angle, not pixels or processing.** Every board with a worst lean of 0.6 squares
  or less was tracked perfectly; at about 0.7 to 0.9 results were mixed; above about 1.1 the outer boards
  failed. A middle board does well even when the outer ones fail.
- **Pixels are not the limit:** 35 pixels per square at 1080p was enough; 4K doubles it.
- **Processing is not the limit:** 5 to 18 ms per board per frame in Python on this cloud machine (HANDS-ON).
  At 10 frames a second, three boards use well under half of one core. A phone is a different processor
  (UNVERIFIED), and heat and battery over a three-hour session are untested.

Lens height needed to keep the worst lean at or under 0.6 squares (COMPUTED from the same geometry):

| Boards per phone | 0.40 m between boards | 0.15 m between boards (clock boxes on the outer sides) |
|---|---|---|
| 1 | 1.0 m | 1.0 m |
| 2 | 2.1 m | 1.8 m |
| 3 | 3.4 m | 2.7 m |

A table is about 0.75 m high, so a lens 1.8 m above the table is about 2.55 m above the floor. A typical pub
ceiling is around 2.4 to 2.7 m (GENERATED estimate: measure the Welly).

**Answer today (GENERATED reading of the above):**
- **2 boards per phone is the planning number,** with the boards pushed close together and the phone as high
  as the ceiling allows.
- **3 is not safe with the current tracker** at pub heights.
- Two software changes could raise it, and both are next steps: (a) let the clock press tell the tracker when
  a move is finished and which side moved; (b) make the tracker allow for lean (it knows the lens height
  from LiDAR or a one-off measurement, so it can expect each piece's top to sit a known distance outwards).
  Re-run this experiment after each change. Real footage decides in the end.

### Three boards pushed together under one iPhone (16 Dec, David's set-up)

Command: `python3 -m experiments.capacity --boards 3 --heights 1.5,1.8,2.1,2.4 --gap 0.02` (HANDS-ON, drawn
videos, boards 2 cm apart, clock buttons beside the players instead of between boards). Results:
`vision/experiments/results/capacity-3boards-16dec.json`.

| Lens height above table | Pixels per square (1080p) | Worst lean (squares) | Games read perfectly |
|---|---|---|---|
| 1.5 m | 51 | 0.92 | 2 of 3 (third missed only its last move) |
| 1.8 m | 43 | 0.77 | 2 of 3 (third missed only its last move) |
| 2.1 m | 37 | 0.66 | 3 of 3 |
| 2.4 m | 32 | 0.58 | 3 of 3 |

Reading (GENERATED): with the boards touching, three boards under one phone works in the drawn test from about
2.1 m above the table (about 2.85 m above the floor at a normal table height). The press-triggered read and the
lean fix (section 1) are the route to 1.8 m. Not tried on real boards.

## 2. Clock buttons (GENERATED design)

- One clock box per phone, built on David's Pi Zero clock project: a Raspberry Pi Zero 2 W (he owns one)
  with two large push buttons per game (four for two games, six for three), and a time display each game's
  players can see.
- **The clock box is the official clock.** The camera never runs the time.
- Each press sends one message over the local WiFi: `{"game": "W-1", "side": "white", "t": <ms>,
  "white_left": <ms>, "black_left": <ms>}`.
- How the press helps the camera: a press means "my move is done, hand off the board". The tracker reads
  that board once, shortly after the press, knows which side has just moved, and so has far fewer moves to
  choose from. This is also what cuts processing to almost nothing between moves.
- If the camera cannot match a pressed move within a few seconds, it raises a flag (section 3).
- **One Pi per phone, wired for six buttons** (David's question, 16 Dec; GENERATED design): three games
  x two buttons, even though two boards per phone is the safe number today, so the box does not change when
  the tracker gets better.
  - Pins (COMPUTED from the 40-pin header, about 26 usable GPIO): 6 buttons, 6 button lights (one each,
    lit for the player whose clock is running; arcade-button lamps may need a transistor each), 2 for an
    I2C bus carrying every time display (7-segment backpacks with their own addresses, up to 8 on one bus),
    and 1 for an arbiter's pause button. That is 15 pins.
  - Each game's two buttons and lamps plug in on one cable (6 wires: 2 buttons, 2 lamps, ground, power),
    so a box serves boards up to a metre or two away. Software debouncing is needed on long wires.
  - The clock runs on the Pi alone. WiFi only carries the presses out, and if the network drops the box
    keeps time and sends the backlog later. Mains power with a power bank in between, so a pulled plug never
    stops a game.
  - Pi Zero 2 W rather than the original Zero plus dongle: built-in WiFi, one less thing to fall out.

### Illegal moves (David's rules, 16 Dec)

- An illegal move stops that board's clocks and sounds an alarm. The move is taken back, a legal one played,
  and the board resumes.
- A second illegal move by the same player in the same game: that player loses that game ("That game", tap).
- With the camera: a move the camera cannot match to any legal move stops the board and sounds the alarm, but
  the strike counts only when David confirms on the Mac: illegal (strike) or misread (no strike, resume)
  ("You confirm", tap). The camera cannot tell the two apart on its own.

## 3. Central feed and projector (GENERATED design)

- **The laptop.** One laptop on its own travel router (do not rely on pub WiFi). It runs a small server that
  receives clock presses and camera moves, joins them by game, checks every move with python-chess, and
  keeps one PGN per game with `[%clk]` times.
- **The projector.** It shows a web page with each game as a drawn board, plus clocks, last move, move list
  and an engine eval bar (Stockfish on the laptop).
  - It rotates through the games every 20 to 30 seconds and jumps to a game after a capture, a check or low
    time.
  - The commentator can pin a game with a key.
- **Drawn boards, not video, go on the projector.** No faces or camera footage leave the phone, which keeps
  the safety research simple.
  - Video recording on the phone stays off by default (a module switch), and only moves are kept.
  - Rough recording size if switched on: about 6 to 8 GB an hour at 1080p (UNVERIFIED, depends on the phone).
- **Flags.** "Board 3: press seen, move not read" shows on the laptop. An arbiter types or taps the move, and
  the record stays complete. At the first event, players also keep paper scoresheets as a backup.

## 4. Before the Welly (checks, GENERATED list; nothing booked or bought)

- Landlord's permission.
- Ceiling height and how a phone can be fixed above each pair of boards. A phone falling from 2.5 m onto a
  player is a real hazard, so it needs a tether or a mount rated for it.
- Lighting: warm spotlights cause strong shadows.
- Power points, cable runs (trip hazards), the projector and wall, and table layout.
- Whether under-18s may be present. Filming notice and players' agreement. This is the safety research David
  asked for (pending read-back, 16 Dec).
- Spending is David's call: large buttons, displays, stands or mounts, router, and possibly projector hire.

## 5. Order of work (GENERATED)

1. Re-run section 1 with the clock-press read and a lean-aware tracker (here, no hardware).
2. Clock box script for the Pi Zero 2 W, plus a press simulator so the central feed can be built without
   hardware.
3. Central feed and projector page, replaying the test games with clock presses.
4. Home test: phone above two real boards, Camera-app video plus a press log, tracked here.
5. A friendly at the Welly with two boards and one phone, paper scoresheets alongside. Then 4 and 6 boards.
