"""How many boards can one overhead phone follow? Test videos with the geometry of a real room.

Boards sit in a row under the phone (players either side of the row). For each lens height and board
count it works out where each board lands in a 1920x1080 picture, draws the pieces leaning the way a
camera overhead sees them (tall pieces far from the point below the lens spill into the next square),
then runs the tracker and checks every move against the truth.

Run from vision/:  python3 -m experiments.capacity  [--heights 1.0,1.4 --boards 1,2]
Assumptions (GENERATED, change them here): main lens 69 degrees across (a 26 mm-equivalent lens, the usual
phone main camera; exact figure per phone UNVERIFIED), ultra-wide 108 degrees used only if the row does not
fit; 0.40 m between boards for clocks and elbows; a 0.495 m board with 55 mm squares; king 95 mm tall.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import time
from multiprocessing import Pool

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boardvision.games import SAMPLE_GAMES  # noqa: E402
from boardvision.run import track_video  # noqa: E402
from boardvision.synth import BORD, SIDE, SQ, SQUARE_M, Lean, Placement, render_games  # noqa: E402

W, H = 1920, 1080
BOARD_M = SIDE * SQUARE_M / SQ     # outer edge of the board incl. border, metres
GAP_M = 0.40   # default gap between boards; --gap changes it
LENSES = [("main", 69.0), ("ultra-wide", 108.0)]
KING_M = 0.095


def layout(n: int, height: float, gap: float | None = None) -> dict:
    gap = GAP_M if gap is None else gap
    row = n * BOARD_M + (n - 1) * gap
    need = row * 1.1   # a little table round the outer boards
    for lens, fov in LENSES:
        cover = 2 * height * math.tan(math.radians(fov / 2))
        if cover >= need and BOARD_M * W / cover * 1.1 <= H:
            break
    else:
        return {"fits": False, "row_m": round(row, 2)}
    ppm = W / cover
    xs = [(i - (n - 1) / 2) * (BOARD_M + gap) for i in range(n)]
    far = max(abs(x) for x in xs) + BOARD_M / 2
    r = math.hypot(far, BOARD_M / 2)
    return {"fits": True, "lens": lens, "cover_m": round(cover, 2), "px_per_square_1080p": round(SQUARE_M * ppm, 1),
            "px_per_square_4k": round(2 * SQUARE_M * ppm, 1), "max_angle_deg": round(math.degrees(math.atan(r / height)), 1),
            "king_lean_squares": round(KING_M * r / height / SQUARE_M, 2), "xs": xs, "ppm": ppm}


def run_one(args) -> dict:
    n, height, gap, pattern, mode = args
    lay = layout(n, height, gap)
    out = {"boards": n, "height_m": height, "pattern": pattern, "mode": mode, **{k: v for k, v in lay.items() if k not in ("xs", "ppm")}}
    if not lay["fits"]:
        return out
    rng = np.random.default_rng(int(height * 100) + n)
    places, leans = [], []
    half = BOARD_M / 2 * lay["ppm"]
    for x in lay["xs"]:
        cx, cy = W / 2 + x * lay["ppm"], H / 2
        a = math.radians(rng.uniform(-2, 2))   # boards are never perfectly square to the camera
        pts = [(-half, -half), (half, -half), (half, half), (-half, half)]
        corners = [(cx + px * math.cos(a) - py * math.sin(a), cy + px * math.sin(a) + py * math.cos(a)) for px, py in pts]
        places.append(Placement(np.float32(corners)))
        leans.append(Lean(x, 0.0, height))
    games = [SAMPLE_GAMES[i % len(SAMPLE_GAMES)] for i in range(n)]
    path = os.path.join(tempfile.mkdtemp(prefix="cap-"), "v.mp4")
    truth = render_games(path, games, size=(W, H), places=places, leans=leans,
                         hand_scale=SQUARE_M * lay["ppm"] / 53.0, seed=7 + n, pattern=pattern)
    t0 = time.perf_counter()
    # the tracker wants the corners of the 8x8 squares, not the board's outer edge
    inner = [[list(pl.to_frame(pt)) for pt in ((BORD, BORD), (SIDE - BORD, BORD), (SIDE - BORD, SIDE - BORD), (BORD, SIDE - BORD))]
             for pl in places]
    from boardvision.tracker import TrackerConfig
    res = track_video(path, corners=inner, cfg=TrackerConfig(mode=mode))
    secs = time.perf_counter() - t0
    per = []
    for b, want in zip(res["boards"], truth["games"]):
        good = 0
        for got, w in zip(b["moves"], want):
            if got != w:
                break
            good += 1
        per.append({"moves": len(want), "right_in_a_row": good, "all_right": b["moves"] == want,
                    "first_wrong": None if b["moves"] == want else (b["moves"][good] if good < len(b["moves"]) else "missed")})
    os.remove(path)
    out.update({"games_all_right": sum(p["all_right"] for p in per), "per_board": per,
                "ms_per_board_frame": round(1000 * secs / (res["frames"] * n), 1)})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--heights", default="1.0,1.4,1.8,2.2")
    ap.add_argument("--boards", default="1,2,3,4")
    ap.add_argument("--gap", type=float, default=GAP_M, help="metres between boards")
    ap.add_argument("--pattern", action="store_true", help="inlaid star squares, like the 16 Dec real board")
    ap.add_argument("--mode", default="change", help="tracker mode: change or look")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "results", "capacity.json"))
    a = ap.parse_args()
    jobs = [(n, float(h), a.gap, a.pattern, a.mode) for h in a.heights.split(",") for n in map(int, a.boards.split(","))]
    with Pool(2) as pool:
        rows = pool.map(run_one, jobs)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(rows, open(a.out, "w"), indent=1)
    print("height boards lens  px/sq(1080p) angle  king-lean(sq)  games right  ms/board-frame")
    for r in rows:
        if not r["fits"]:
            print(f"{r['height_m']:4.1f}  {r['boards']}  does not fit ({r['row_m']} m row)")
            continue
        print(f"{r['height_m']:4.1f}  {r['boards']}  {r['lens']:10s} {r['px_per_square_1080p']:5.1f}  {r['max_angle_deg']:5.1f}  "
              f"{r['king_lean_squares']:5.2f}   {r['games_all_right']}/{r['boards']}  {r['ms_per_board_frame']}  "
              + " ".join(f"[{p['right_in_a_row']}/{p['moves']}]" for p in r["per_board"]))


if __name__ == "__main__":
    main()
