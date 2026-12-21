"""Run the prototype on a still photo or a video, for one or several boards."""
from __future__ import annotations

import json
import os

import cv2
import numpy as np

from .detect import BoardQuad, find_boards, order_corners
from .squares import grid_text, snapshot_labels
from .tracker import SIZE, BoardTracker, TrackerConfig


def boards_from(frame: np.ndarray, corners: list | None, max_boards: int) -> list[BoardQuad]:
    if corners:
        return [BoardQuad(order_corners(np.float32(c)), 0.0) for c in corners]
    return find_boards(frame, max_boards=max_boards)


def snapshot(image_path: str, corners: list | None = None, max_boards: int = 4, annotate: str | None = None) -> dict:
    frame = cv2.imread(image_path)
    if frame is None:
        raise FileNotFoundError(image_path)
    quads = boards_from(frame, corners, max_boards)
    out = {"boards": []}
    for i, q in enumerate(quads, 1):
        lab = snapshot_labels(q.warp(frame, SIZE))
        out["boards"].append({"board": i, "corners": q.corners.round(1).tolist(), "score": round(q.score, 1),
                              "squares": grid_text(lab)})
    if annotate:
        cv2.imwrite(annotate, draw(frame, quads))
    return out


def draw(frame: np.ndarray, quads: list[BoardQuad], texts: list[str] | None = None) -> np.ndarray:
    img = frame.copy()
    for i, q in enumerate(quads):
        pts = q.corners.astype(int).reshape(-1, 1, 2)
        cv2.polylines(img, [pts], True, (0, 220, 0), 3, cv2.LINE_AA)
        x, y = q.corners[0].astype(int)
        label = f"Board {i + 1}" + (f": {texts[i]}" if texts and texts[i] else "")
        cv2.putText(img, label, (x, max(y - 10, 20)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(img, label, (x, max(y - 10, 20)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2, cv2.LINE_AA)
    return img


def track_video(video_path: str, corners: list | None = None, max_boards: int = 4,
                annotate: str | None = None, cfg: TrackerConfig | None = None, verbose: bool = False,
                presses: dict | None = None) -> dict:
    """presses: {frame number: [(board index, white_pressed), ...]} from the clock. When given, boards are
    read only when their clock is pressed (the clock says when a move is finished), not when the picture goes still."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise FileNotFoundError(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    ok, frame = cap.read()
    if not ok:
        raise ValueError("empty video")
    quads = boards_from(frame, corners, max_boards)
    if not quads:
        raise ValueError("no board found in the first frame; pass --corners")
    trackers = []
    for q in quads:
        t = BoardTracker(cfg=cfg or TrackerConfig())
        t.start(q.warp(frame, SIZE), 0.0, ring=q.warp_with_margin(frame, SIZE))
        trackers.append(t)
    writer = None
    if annotate:
        h, w = frame.shape[:2]
        writer = cv2.VideoWriter(annotate, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    n = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        n += 1
        t = n / fps
        last = []
        for i, (q, tr) in enumerate(zip(quads, trackers)):
            if presses is None:
                ev = tr.update(q.warp(frame, SIZE), t, ring=q.warp_with_margin(frame, SIZE))
            else:
                ev = None
                for b, white in presses.get(n, []):
                    if b == i:
                        ev = tr.press(q.warp(frame, SIZE), t, white)
            if ev and verbose:
                print(f"board {i + 1}  {t:6.1f}s  {ev.ply:3d}. {ev.san}  (cost {ev.cost:.2f})")
            last.append(tr.moves[-1].san if tr.moves else "")
        if writer:
            writer.write(draw(frame, quads, last))
    cap.release()
    if writer:
        writer.release()
    return {"fps": fps, "frames": n + 1, "boards": [
        {"board": i + 1, "moves": [m.san for m in tr.moves], "pgn": tr.pgn(board_no=i + 1),
         "clock": tr.clock(), "notes": tr.notes, "fen": tr.board.fen()}
        for i, tr in enumerate(trackers)]}


def main(argv: list[str] | None = None) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="boardvision", description="Find chessboards and follow games from a camera")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot", help="read a still photo")
    s.add_argument("image")
    v = sub.add_parser("video", help="follow a game (or several) in a video that starts from the opening position")
    v.add_argument("video")
    rc = sub.add_parser("receive", help="save the iPhone's stream (BoardCam app) into a session folder")
    rc.add_argument("out")
    rc.add_argument("--port", type=int, default=5577)
    dp = sub.add_parser("depth", help="which squares hold a piece, from one saved frame's LiDAR depth")
    dp.add_argument("session")
    dp.add_argument("frame", type=int)
    dp.add_argument("--corners", required=True, help="the board's four corners in the saved JPEG, [[x,y],[x,y],[x,y],[x,y]]")
    sy = sub.add_parser("synth", help="make a test video of known games")
    sy.add_argument("out")
    sy.add_argument("--boards", type=int, default=2)
    for p in (s, v):
        p.add_argument("--corners", help='JSON list of boards, each four [x,y] corners of the 8x8 area, e.g. [[[x,y],[x,y],[x,y],[x,y]]]')
        p.add_argument("--max-boards", type=int, default=4)
        p.add_argument("--annotate", help="write a picture or video with the boards outlined")
    a = ap.parse_args(argv)
    if a.cmd == "synth":
        from .synth import render_games
        from .games import SAMPLE_GAMES
        truth = render_games(a.out, SAMPLE_GAMES[: a.boards])
        print(json.dumps(truth, indent=1))
        return
    if a.cmd == "receive":
        from .receiver import serve
        serve(a.out, a.port)
        return
    if a.cmd == "depth":
        import numpy as np
        from .depth import intrinsics_for_depth, square_heights
        stem = os.path.join(a.session, f"{a.frame:05d}")
        header = next(json.loads(l) for l in open(os.path.join(a.session, "frames.jsonl")) if json.loads(l)["frame"] == a.frame)
        depth = np.load(stem + "-depth.npy")
        conf = np.load(stem + "-confidence.npy") if os.path.exists(stem + "-confidence.npy") else None
        dsize = (depth.shape[1], depth.shape[0])
        intr = intrinsics_for_depth(header["intrinsics"], header["image"], dsize)
        c = np.float64(json.loads(a.corners)) * [dsize[0] / header["image"][0], dsize[1] / header["image"][1]]
        res = square_heights(depth, intr, c, conf)
        for r in range(8):
            print(" ".join(f"{h * 100:4.1f}" if o else "  . " for h, o in zip(res["heights"][r], res["occupied"][r])))
        print(f"(heights in cm; '.' = empty; fewest depth points on a square: {int(res['counts'].min())})")
        return
    corners = json.loads(a.corners) if a.corners else None
    if a.cmd == "snapshot":
        print(json.dumps(snapshot(a.image, corners, a.max_boards, a.annotate), indent=1))
    else:
        res = track_video(a.video, corners, a.max_boards, a.annotate, verbose=True)
        for b in res["boards"]:
            print(f"\n--- Board {b['board']} ---\n{b['pgn']}\nclock: {json.dumps(b['clock'])}")
            for note in b["notes"]:
                print("  note:", note)
