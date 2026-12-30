"""A player moving twice must be flagged (David, 30 Dec: "it needs to flag an illegal move when black moves twice").

Boards are drawn from positions (synth.draw_top), so these check the reading logic, not a real camera.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2, chess
from boardvision import synth
from boardvision.tracker import BoardTracker, TrackerConfig, SIZE


def top(board):
    img = synth.draw_top(board)
    B, S = synth.BORD, synth.SIDE
    return cv2.resize(img[B:S - B, B:S - B], (SIZE, SIZE))


def started(*sans):
    b = chess.Board()
    tr = BoardTracker(cfg=TrackerConfig(mode="change"))
    tr.start(top(b), 0.0)
    for k, san in enumerate(sans):
        white = b.turn == chess.WHITE
        b.push_san(san)
        ev = tr.press(top(b), float(k + 1), white)
        assert ev and ev.san == san
    return tr, b


def test_black_moves_twice_is_seen_before_any_press():
    tr, b = started("e4", "e5")
    b.push(chess.Move.null()); b.push_san("Nc6")          # Black moves again; the Pi ignores Black's press
    assert tr.watch(top(b), 10.0) is None                 # the board must stay still for a moment first
    note = tr.watch(top(b), 11.2)
    assert note and "out of turn: Black moved again (Nc6)" in note


def test_a_normal_move_before_the_press_is_not_flagged():
    tr, b = started("e4", "e5")
    b.push_san("Nf3")                                     # White has moved and not yet pressed: fine
    tr.watch(top(b), 10.0)
    assert tr.watch(top(b), 11.2) is None


def test_black_moved_twice_then_white_pressed_is_flagged_not_recorded():
    tr, b = started("e4", "e5")
    b.push(chess.Move.null()); b.push_san("Nc6")          # Black's extra move
    b.push_san("Nf3")                                     # then White moves and presses
    ev = tr.press(top(b), 12.0, True)
    assert ev is None
    assert "out of turn: Black moved twice (Nc6" in tr.notes[-1]
    assert [m.san for m in tr.moves] == ["e4", "e5"]      # nothing wrong went into the game record


def test_putting_it_right_is_recognised():
    tr, b = started("e4", "e5")
    after = b.copy(); after.push(chess.Move.null()); after.push_san("Nc6")
    tr.watch(top(after), 10.0); assert tr.watch(top(after), 11.2)
    assert not tr.back_to_reference(top(after))
    assert tr.back_to_reference(top(b))                   # the knight went back to b8


def test_switched_off_it_records_the_pair_as_before():
    b = chess.Board()
    tr = BoardTracker(cfg=TrackerConfig(mode="change", out_of_turn=False))
    tr.start(top(b), 0.0)
    for k, san in enumerate(["e4", "e5"]):
        w = b.turn == chess.WHITE; b.push_san(san); tr.press(top(b), float(k + 1), w)
    b.push(chess.Move.null()); b.push_san("Nc6"); b.push_san("Nf3")
    tr.press(top(b), 12.0, True)
    assert not any("out of turn" in n for n in tr.notes)
