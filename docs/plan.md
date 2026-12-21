# board-vision: what it is for, what works, what is next

Started Mon 14 Dec 2026 as a workstream of the ChessHabitCoach project (David's choice: "Part of the coach
project"). The aim in David's words: hold tournaments really simply, with a phone camera that sees the board
from above, follows a live game as pieces are moved by hand, records a full game or a snapshot, and maybe
watches several boards at once.

Tags: SEEN (read in a source), HANDS-ON (run here), COMPUTED, GENERATED (my design or reading), UNVERIFIED.

## Where it stands (14 Dec)

| Part | State | Evidence |
|---|---|---|
| Find one or more boards in a frame | works on test videos | HANDS-ON: `tests/test_synthetic.py` (two boards found, none on an empty table) |
| Follow a game from the starting position, move by move | works on test videos, incl. castling both sides, en passant, promotion, a board turned sideways, light changing 25%, a hand freezing over the board | HANDS-ON: 6 of 6 tests pass (`python3 -m pytest -q tests`, about 3 minutes) |
| Two boards at once | works on test videos | HANDS-ON: same tests |
| Camera as a clock (time per move) | works on test videos; PGN gets `[%emt]` per move | HANDS-ON |
| Still photo (snapshot) | rough: colours only; 1 wrong square in 16 still moments across two test games | COMPUTED, 14 Dec |
| iPhone app (camera, level guide, LiDAR distance, snapshot, record) | written, **never compiled** | — |
| How many boards per phone (pieces leaning at an angle) | 2 boards tracked perfectly only with the lens about 2.1 m above the table; 3 not safe at pub heights with this tracker | HANDS-ON, 16 Dec: `python3 -m experiments.capacity`; see docs/pub-tournament.md |
| Real boards, real pieces, real light | **not tested at all** | — |

The test videos are drawn by the code itself (flat round pieces, a cartoon hand). They prove the logic, not
the eyesight. Real 3D pieces lean into neighbouring squares when seen at an angle, cast shadows, and real
hands are not cartoon-coloured. That is why the next step is real footage.

## How it works (GENERATED design)

1. **Find boards**: four-sided outlines in the frame, each straightened to a square, then the 8x8 grid is
   found inside the border by checking that cells alternate light and dark.
2. **Learn the look**: the game must start from the opening position, so every square's contents are known.
   The tracker stores what empty, white-piece and black-piece squares look like on light and dark squares
   (brightness, colour, edges, dark area). It also works out which way round the board is.
3. **Wait for stillness**: while anything moves over the board, or a square looks like none of the three
   (a hand, a sleeve), it waits.
4. **Choose the move**: it tries every legal move (python-chess) and keeps the one whose result best matches
   the camera. Only a near-perfect fit is accepted. If none fits it tries two moves in a row, and it can take
   back its last move if later pictures fit another move better.
5. **Clock**: the time each move was confirmed gives time per move for each side.

Limits by design:
- it sees colours, not piece types. It knows a knight from a bishop only because it followed the game from the
  start. A snapshot of a position mid-game gives colours only;
- promotions are assumed to be queens;
- the camera must stay put after the start (no re-finding the board if it is knocked yet).

## Where LiDAR helps, and where it does not

- ARKit gives a depth map from LiDAR in metres for each pixel region
  ([Apple: ARDepthData](https://developer.apple.com/documentation/arkit/ardepthdata)), but at low resolution:
  256 x 192, against a camera image of 1920 x 1440 (SNIPPET: Apple developer forum posts,
  [thread 729022](https://developer.apple.com/forums/thread/729022),
  [thread 812600](https://developer.apple.com/forums/thread/812600)). Apple's staff say the resolution cannot
  be changed ([thread 695771](https://developer.apple.com/forums/thread/695771)).
- At about 0.6 m above a board of about 0.45 m, that is roughly 60 to 80 depth pixels across the board, so
  about 8 to 10 per square (COMPUTED from those figures; the exact field of view is UNVERIFIED).
- So (GENERATED reading): LiDAR is good for **finding the table plane and the board's corners**, telling the
  app the phone is level, and probably for **telling a pawn from a king by height** (a few centimetres of
  difference). It is not sharp enough on its own to read squares; the camera image does that.
- Phones with LiDAR: Pro models from iPhone 12 Pro on, and some iPad Pros (SEEN, Apple ARKit page,
  [developer.apple.com/augmented-reality/arkit](https://developer.apple.com/augmented-reality/arkit)). Other
  phones can still use the camera-only path.

## The open product question (David's, not decided)

David is torn between "a chess clock and video in one piece" and another option (his message was cut off).
The tracker already times each move from the video, so the camera alone can act as a move-timer for
recording. Whether it can be the clock players rely on during a game (it must never stop or miss a move) is a
separate, harder question: GENERATED view, a physical clock stays the safe referee until the camera has been
tested on real games.

## First real photo (16 Dec, David's photo of three boards from above; photo kept out of git)

HANDS-ON on one still photo (2576 x 2119, warm indoor light), inlaid Syrian-style board in the opening position:
- **Board finder: found none of the three boards** (patterned inlay border, folding hinges). For the rig, the
  boards are marked once by clicking four corners on the Mac (GENERATED decision; the finder stays for later).
- **Square reading, with the corners marked by hand: 56 of 64 squares right even on the picture it learned from**
  (fit 1.95, against 0.2 to 0.7 on drawn videos). All eight errors are on the mosaic squares: the inlaid star
  patterns look like pieces to a reader that compares every square with one shared "empty" look.
- Snapshot mode (no opening position to learn from): 39 of 64. Not usable on this board.
- What it means (GENERATED): the reader must compare each square with how that same square looked when the board
  was last still (what changed), not with one look for all empty squares. A patterned square that does not
  change is then ignored. This is the next change to the tracker, tested on drawn boards with patterned squares
  and then on real video.
- The plain folding board in the same photo (no pieces) could not be tested.

## First real video (16 Dec, 04:13, David's 44 s clip of two boards; kept out of git)

HANDS-ON, iPhone video, 1080p, hand-held, warm indoor light; folding board with printed coordinates and a plain
wooden board, both played on.
- **Steadying works:** every frame from 3 s to 40 s was lined up with one reference frame by matching table and
  board features (`experiments/real_clip.py`); 1 of 320 frames could not be matched and reused the last fit.
- **Reading did not work on this clip.** With the normal settings neither reader confirmed a single move: the
  boards never looked still. With the stillness checks loosened for this clip only, the new reader confirmed 2
  moves on the folding board and flagged the rest as "no legal move fits" or "two moves fit almost equally";
  the old reader confirmed none. Without the true moves I cannot say whether the 2 were right.
- Why (GENERATED reading of the frames): the phone moved up and down as well as sideways, so tall pieces shift
  against their squares even after steadying (parallax); exposure and white balance kept swinging; under the
  warm light the plain board's light squares are nearly the colour of the table; an arm was over a board for
  much of the clip.
- So the next real test needs a fixed phone (stand, shelf or books), exposure locked (Camera app: press and hold
  on the screen until AE/AF LOCK shows), whiter light if possible, the moves written down, and hands fully
  away after each move. That is also the rig's normal condition.

## Second real video (16 Dec, 04:38, 45 s, one board, fixed phone; kept out of git)

HANDS-ON: camera fixed (median frame-to-frame shift 0.02 px), board seen at an angle and small in the frame
(about 50 px a square), a bright window and wall in shot. Corners marked by hand; on the first frame 60 of 64
squares were read right. The new reader confirmed 1 move (h3) and flagged the rest; the old reader confirmed none.
Cause (GENERATED reading of the frames): the brightness swings between frames as the phone's auto-exposure
reacts to the window and to people passing under it; in the bright frames the light pieces disappear into the
light squares. Next: frame tightly on the boards (no window in shot), lock exposure, camera straight down.

### Change-based reading (built 16 Dec, now the default)

The tracker now compares each square with how that same square looked at the last still moment, scores every
legal move by whether exactly its squares changed, and flags the rest for a referee ("no legal move fits:
illegal move or misread", "two moves fit almost equally", "promotion: confirm the piece"). An edge watch holds
reading while an arm crosses the board's edge on a player's side (the rank 1 and rank 8 edges), so neighbouring
boards' hands do not hold it up. The old reader stays as `TrackerConfig(mode="look")`.

HANDS-ON, drawn videos, three boards touching (`python3 -m experiments.capacity --boards 3 --gap 0.02 ...`):

| Lens above table | Plain boards, old reader | Plain, new reader | Inlaid-style boards, old | Inlaid-style, new |
|---|---|---|---|---|
| 1.5 m | 2 of 3 (third lost only its last move) | 2 of 3 (one lost from move 4) | 3 of 3 | 2 of 3 (one lost from move 4) |
| 1.8 m | 2 of 3 (third lost only its last move) | **3 of 3** | 3 of 3 | **3 of 3** |
| 2.1 m | 3 of 3 | 3 of 3 | 3 of 3 | 3 of 3 |

`python3 -m pytest -q tests`: 6 passed. Reading (GENERATED): the drawn inlay is easier than the real one (the old
reader managed it here but got 56 of 64 on the real photo), so the real test is video of the real board. The
new reader at 1.8 m is the planning height for the rig: about 2.55 m above the floor at a normal table.

## First real test (no app needed)

1. Phone straight above the board, about 50 to 70 cm up (a shelf, a tripod, or the phone on two piles of books
   with the camera over the gap), the whole board in view with a little table round it.
2. Even light, no strong shadow across the board.
3. Camera app, Video, 1080p is plenty. Start recording with all pieces in the opening position and keep still
   for two or three seconds before the first move.
4. Play 10 to 20 moves at a normal pace; take your hand fully off the board after each move.
5. Hands only in view, no faces; play against an adult who agrees (or both sides yourself).
6. Also take two or three still photos mid-game.
7. AirDrop to the Mac and attach the files in the hub chat. Real footage is not committed to git (CLAUDE.md).

## Next steps

1. David: build the iPhone app (ios/README.md), record one real game top-down from the opening position, and
   two or three snapshots; send the files.
2. Run the prototype on them; fix what breaks on real pieces (expect: leaning pieces, shadows, hands).
3. If classical vision is not good enough on real pieces, train a small square classifier on labelled real
   squares (the tracker can label its own footage once a game is followed correctly).
4. Move it on to the phone (Core ML / Vision) to follow games live; then several boards in one view.
5. Tournament layer: pairings, results and PGNs from each board (after the camera part works).


## Clock and camera in one go (21 Dec)

David asked whether move recording and his Pi chess clock (21 Oct chat, `chess_clock.py`, four boards on one
screen, web control on port 8080, counts moves by presses) can be combined. GENERATED design: yes, with the
clock in charge. Each press already means "my move is finished"; the clock sends {board, side, time left,
think time} to the Mac, and the Mac reads that board from the camera at that moment.

New: `BoardTracker.press(top, t, white_pressed)` and `track_video(..., presses=...)`.

HANDS-ON: `python3 -m pytest -q tests/test_press.py` (1 passed: reads e4 and c5 on presses; flags a press
with nothing moved, and a press on the wrong side). `python3 -m experiments.press` (results/press-21dec.json),
synthetic video, games right, read-when-still vs on press (0.3 s after the hand leaves) vs rushed press
(the frame the hand clears the board):

| Case | When still | On press | Rushed press |
|---|---|---|---|
| 3 boards touching, 1.5 m | 2/3 | 2/3 | 2/3 |
| 3 boards touching, 1.8 m, inlaid squares | 3/3 | 3/3 | 3/3 |
| 1 board, hand frozen 1 s mid-move | 1/1 | 1/1 | 1/1 |
| 3 boards touching, 1.8 m, light drifts 30% | 3/3 | 3/3 | 3/3 |

So on drawn video pressing neither helps nor hurts the reading: the drawn hands are already handled. The
1.5 m failure is a tall queen leaning into the next square, which timing cannot fix. (A first run with
40 cm gaps between boards failed on the outer board at 1.8 m for the same reason; boards touching is the
tested layout.) What the press adds is not in these numbers: exact clock times and think times per move,
a check that the right side pressed, an immediate flag (so D85's stop-and-alarm can fire while players are
at the board), and one read per move instead of every frame. UNVERIFIED on real boards and real presses.
Also seen: after one failed read, every later press on that board fails too (26 flags), so the referee
screen must let a person fix a move and carry on.
