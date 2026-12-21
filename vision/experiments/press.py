"""Does reading the board when the clock is pressed beat reading it when the picture goes still?

The clock press says exactly when a move is finished and whose it was. This draws test videos of hard cases,
presses each board's clock a set time after the hand has left the board, and checks every move against the
truth, for both ways of reading.

Run from vision/:  python3 -m experiments.press
Assumptions (GENERATED): players press 0.3 s after letting go of the piece ("normal") or on the very frame
the hand clears the board ("rushed"); presses on all boards land together because the test games move
together. Real presses are messier: someone presses before letting go, or forgets to press.
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from multiprocessing import Pool

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boardvision.games import SAMPLE_GAMES  # noqa: E402
from boardvision.run import track_video  # noqa: E402
from boardvision.synth import BORD, SIDE, SQUARE_M, Lean, Placement, render_games  # noqa: E402
from boardvision.tracker import TrackerConfig  # noqa: E402
from experiments.capacity import BOARD_M, H, W, layout  # noqa: E402

CASES = [
    # name, boards, lens height (m), hand frozen mid-move (frames), light drift, inlaid squares
    ("3 boards touching, 1.5 m", 3, 1.5, 0, 0.0, False),
    ("3 boards touching, 1.8 m, inlaid squares", 3, 1.8, 0, 0.0, True),
    ("1 board, hand frozen 1 s mid-move", 1, 1.4, 10, 0.0, False),
    ("3 boards touching, 1.8 m, room light drifts 30%", 3, 1.8, 0, 0.3, False),
]
DELAYS = {"normal": 3, "rushed": 0}   # frames after the hand leaves, at 10 frames a second


def score(res, truth):
    per = []
    for b, want in zip(res["boards"], truth["games"]):
        good = 0
        for got, w in zip(b["moves"], want):
            if got != w:
                break
            good += 1
        flags = sum("FLAG" in n for n in b["notes"])
        per.append(f"{good}/{len(want)}" + (f" ({flags} flags)" if flags else ""))
    right = sum(b["moves"] == w for b, w in zip(res["boards"], truth["games"]))
    return right, per


def run_case(case):
    name, n, height, hold, drift, pattern = case
    gap = 0.0   # boards touching in a row, as at the Welly table (16 Dec tests); 40 cm gaps need the wide lens and fail on lean
    lay = layout(n, height, gap)
    rng = np.random.default_rng(int(height * 100) + n)
    places, leans = [], []
    half = BOARD_M / 2 * lay["ppm"]
    for x in lay["xs"]:
        cx, cy = W / 2 + x * lay["ppm"], H / 2
        a = math.radians(rng.uniform(-2, 2))
        pts = [(-half, -half), (half, -half), (half, half), (-half, half)]
        places.append(Placement(np.float32([(cx + px * math.cos(a) - py * math.sin(a), cy + px * math.sin(a) + py * math.cos(a))
                                            for px, py in pts])))
        leans.append(Lean(x, 0.0, height))
    games = [SAMPLE_GAMES[i % len(SAMPLE_GAMES)] for i in range(n)]
    path = os.path.join(tempfile.mkdtemp(prefix="press-"), "v.mp4")
    truth = render_games(path, games, size=(W, H), places=places, leans=leans, hold=hold, light_drift=drift,
                         hand_scale=SQUARE_M * lay["ppm"] / 53.0, seed=7 + n, pattern=pattern)
    inner = [[list(pl.to_frame(pt)) for pt in ((BORD, BORD), (SIDE - BORD, BORD), (SIDE - BORD, SIDE - BORD), (BORD, SIDE - BORD))]
             for pl in places]
    out = {"case": name}
    right, per = score(track_video(path, corners=inner, cfg=TrackerConfig(mode="change")), truth)
    out["when still"] = {"games_right": f"{right}/{n}", "per_board": per}
    for label, delay in DELAYS.items():
        presses = {}
        for ply, f in enumerate(truth["done_at"]):
            for b, g in enumerate(truth["games"]):
                if ply < len(g):
                    presses.setdefault(f + delay, []).append((b, ply % 2 == 0))   # even ply: White just moved
        right, per = score(track_video(path, corners=inner, cfg=TrackerConfig(mode="change"), presses=presses), truth)
        out[f"on press ({label})"] = {"games_right": f"{right}/{n}", "per_board": per}
    os.remove(path)
    return out


def main():
    with Pool(2) as pool:
        rows = pool.map(run_case, CASES)
    path = os.path.join(os.path.dirname(__file__), "results", "press-21dec.json")
    json.dump(rows, open(path, "w"), indent=1)
    for r in rows:
        print(r["case"])
        for k, v in r.items():
            if k != "case":
                print(f"   {k:20s} {v['games_right']}   " + "  ".join(v["per_board"]))


if __name__ == "__main__":
    main()
