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
