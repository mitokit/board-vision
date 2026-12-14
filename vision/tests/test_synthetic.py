"""End-to-end checks on made-up videos where the right answer is known.

Run from the vision/ folder:  python3 -m pytest -q tests
These prove the logic (finding boards, reading squares, choosing moves, timing).
They do not prove it works on real pieces under real light: that needs real footage.
"""
import os
import sys
import tempfile

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from boardvision.detect import find_boards  # noqa: E402
from boardvision.games import SAMPLE_GAMES  # noqa: E402
from boardvision.run import snapshot, track_video  # noqa: E402
from boardvision.synth import Placement, render_games, table  # noqa: E402

TMP = tempfile.mkdtemp(prefix="bv-")


def _video(name, games, **kw):
    path = os.path.join(TMP, name)
    truth = render_games(path, games, **kw)
    return path, truth


def test_two_boards_at_once():
    path, truth = _video("two.mp4", SAMPLE_GAMES[:2])
    res = track_video(path)
    assert len(res["boards"]) == 2
    for b, want in zip(res["boards"], truth["games"]):
        assert b["moves"] == want, b["notes"]


def test_promotion_board_turned_sideways_light_changing():
    # white sits on the right-hand side of the picture; strong perspective; light gets 25 percent brighter
    corners = np.float32([[380, 90], [940, 150], [1010, 660], [300, 600]])
    place = Placement(np.roll(corners, 1, axis=0))
    path, truth = _video("promo.mp4", [SAMPLE_GAMES[2]], places=[place], light_drift=0.25)
    res = track_video(path)
    assert res["boards"][0]["moves"] == truth["games"][0], res["boards"][0]["notes"]


def test_hand_pauses_over_the_board():
    path, truth = _video("pause.mp4", [SAMPLE_GAMES[0]], hold=10)
    res = track_video(path)
    assert res["boards"][0]["moves"] == truth["games"][0], res["boards"][0]["notes"]


def test_clock_times_add_up():
    path, truth = _video("clock.mp4", [SAMPLE_GAMES[0][:6]])
    b = track_video(path)["boards"][0]
    total = b["clock"]["white"]["total"] + b["clock"]["black"]["total"]
    cap = cv2.VideoCapture(path)
    length = cap.get(cv2.CAP_PROP_FRAME_COUNT) / cap.get(cv2.CAP_PROP_FPS)
    assert 0 < total <= length
    assert len(b["clock"]["white"]["per_move"]) == 3 and len(b["clock"]["black"]["per_move"]) == 3
    assert "[%emt 0:00:" in b["pgn"]


def test_snapshot_reads_the_starting_position():
    """A single photo, no calibration: allow at most one wrong square per board (it is the rough mode)."""
    path, _ = _video("snap.mp4", SAMPLE_GAMES[:2])
    ok, frame = cv2.VideoCapture(path).read()
    img = os.path.join(TMP, "snap.png")
    cv2.imwrite(img, frame)
    out = snapshot(img)
    assert len(out["boards"]) == 2
    start = "BBBBBBBB\nBBBBBBBB\n........\n........\n........\n........\nWWWWWWWW\nWWWWWWWW"
    for b in out["boards"]:
        wrong = sum(a != c for a, c in zip(b["squares"], start))
        assert wrong <= 1, b["squares"]


def test_no_board_on_an_empty_table():
    assert find_boards(table(1280, 720)) == []
