"""Reading the board when a clock button is pressed (21 Dec). Run: python3 -m pytest -q tests/test_press.py"""
import chess
import numpy as np

from boardvision.synth import BORD, SIDE, draw_top
from boardvision.tracker import BoardTracker, TrackerConfig


def top(board, seed):
    # the 8x8 area only, at 640x640, as the tracker sees a straightened board; a little camera noise
    img = draw_top(board)[BORD:SIDE - BORD, BORD:SIDE - BORD].astype(np.int16)
    noise = np.random.default_rng(seed).integers(-3, 4, img.shape)
    return np.clip(img + noise, 0, 255).astype(np.uint8)


def test_press_reads_moves_and_flags_wrong_side():
    b = chess.Board()
    tr = BoardTracker(cfg=TrackerConfig(mode="change"))
    tr.start(top(b, 0), 0.0)
    b.push_san("e4")
    ev = tr.press(top(b, 1), 2.0, white_pressed=True)
    assert ev is not None and ev.san == "e4"
    b.push_san("c5")
    ev = tr.press(top(b, 2), 4.0, white_pressed=False)
    assert ev is not None and ev.san == "c5"
    # White presses with nothing moved: flagged, nothing recorded
    assert tr.press(top(b, 3), 5.0, white_pressed=True) is None
    assert any("no move could be read" in n for n in tr.notes)
    # Black presses on White's turn: flagged as a wrong-side press
    tr.press(top(b, 4), 6.0, white_pressed=False)
    assert any("Black pressed but it is White's move" in n for n in tr.notes)
    assert [m.san for m in tr.moves] == ["e4", "c5"]
