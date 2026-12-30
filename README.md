# board-vision

A camera that watches real chessboards: finds the board, follows the game as pieces are moved by hand,
records it as a PGN with the time of every move, and can watch more than one board at once. The aim is
simple tournaments with nothing more than a phone above the boards.

Part of the ChessHabitCoach project (mitokit/coach-product-docs). Prototype stage: it works on made-up test
videos and has **not yet seen a real board**. See [docs/plan.md](docs/plan.md) for what works, what does not,
and what is next.

## Two parts

- `vision/`: the Python prototype (OpenCV and python-chess). Runs on any computer.
- `ios/`: the first iPhone app (Swift, ARKit with LiDAR): camera, level guide, distance to the table,
  snapshots and recordings for `vision/` to read. Written but not yet compiled.

## Try the prototype

```
cd vision
pip install -r requirements.txt
python3 -m boardvision synth test.mp4 --boards 2           # make a test video of two known games
python3 -m boardvision video test.mp4 --annotate out.mp4   # follow both games
python3 -m boardvision snapshot photo.jpg --annotate out.jpg
python3 -m pytest -q tests                                 # 6 checks, about 3 minutes
```

A video must start with the pieces in the opening position and the camera fixed (ideally straight above).
If a board is not found, give its corners by hand: `--corners '[[[x,y],[x,y],[x,y],[x,y]]]'` (the four
corners of the 8x8 squares, clockwise from top-left).

Output per board: the moves, a PGN with `[%emt]` (time taken) on every move, time totals per side, and notes
explaining any moment it was unsure.

## Tournament on the Mac (30 Dec prototype)

The Pi keeps the clocks; the Mac watches the boards, runs the tournament and serves two pages.

```
cd vision
python3 -m boardvision.live --clock http://192.168.8.214:8080 --camera 0 --boards 2 \
    --names "Dark Star,Non Filtrato" --colours "red,blue" --tournament newyear
```

- Projector (Mac HDMI, full screen): http://localhost:8090/ shows live boards, move lists, the table and who plays next.
- Referee (Mac screen): http://localhost:8090/referee enters players, starts the tournament, answers the camera's
  unsure moves (six photos and the likely moves as buttons; the clocks keep running), and records results.
- Format: everyone plays everyone; then semi-finals 1 v 4 and 2 v 3, two games at once with colours swapped;
  then a one-game final (blindfold if ticked). Level matches go to Armageddon (White 4 min, Black 3, draw = Black).
- Everything is saved in `tournaments/<name>/` after every change (tournament.json, a history copy of each version,
  and one PGN per game). "Undo the last change" goes back one version. Kept out of git.
- `web/pieces.json` (the trainer's piece pictures) is kept out of git: their licence is not known. Without it the
  pages draw the pieces as chess symbols.
- Several Pis: `--clock http://pi1:8080,http://pi2:8080` (boards 1–4 on the first, 5–8 on the second).

`pi-clock/` holds the Pi's clock program (deploy with `pi-clock/deploy.sh`).

Tested only on made-up videos and a fake Pi (`python3 -m pytest -q tests`: 62 passed, 30 Dec). Not yet run on the
real boards.
