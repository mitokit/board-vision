"""Six photos per press: most agree -> recorded; a hand in some photos is outvoted; unclear -> the referee."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2, chess, numpy as np
from boardvision import synth, photovote
from boardvision.tracker import BoardTracker, TrackerConfig, SIZE


def top(board):
    img = synth.draw_top(board)
    B, S = synth.BORD, synth.SIDE
    return cv2.resize(img[B:S - B, B:S - B], (SIZE, SIZE))


def hand(img, k=0):
    out = img.copy()
    cv2.circle(out, (200 + 30 * k, 300), 170, (40, 60, 90), -1)    # a big dark blob: an arm and its shadow
    return out


def tracker():
    tr = BoardTracker(cfg=TrackerConfig(mode="change"))
    tr.start(top(chess.Board()), 0.0)
    return tr


def test_all_six_agree_is_recorded():
    tr = tracker(); b = chess.Board(); b.push_san("e4")
    d = photovote.decide(tr, [top(b)] * 6, True)
    assert d.get("accept") == ["e2e4"] and d["agree"] == 6


def test_a_hand_in_two_photos_is_outvoted():
    tr = tracker(); b = chess.Board(); b.push_san("Nf3")
    t = top(b)
    d = photovote.decide(tr, [hand(t), hand(t, 1), t, t, t, t], True)
    assert d.get("accept") == ["g1f3"] and d["agree"] == 4


def test_hand_in_every_photo_goes_to_the_referee_with_the_clocks_running():
    tr = tracker(); b = chess.Board(); b.push_san("d4")
    d = photovote.decide(tr, [hand(top(b), k) for k in range(6)], True)
    assert "refer" in d and "hand" in d["refer"]


def test_nothing_moved_is_asked_not_guessed():
    tr = tracker()
    d = photovote.decide(tr, [top(chess.Board())] * 6, True)
    assert "refer" in d and "nothing" in d["refer"]


def test_candidates_are_named_in_notation():
    tr = tracker(); b = chess.Board(); b.push_san("e4")
    t = top(b)
    d = photovote.decide(tr, [t, hand(t), hand(t, 1), hand(t, 2), hand(t, 3), hand(t, 4)], True)
    assert "refer" in d and d["candidates"] and d["candidates"][0]["san"] == "e4"


def test_a_quick_reply_in_the_later_photos_still_counts_for_the_move():
    tr = tracker(); b = chess.Board(); b.push_san("e4")
    after = b.copy(); after.push_san("e5")
    d = photovote.decide(tr, [top(b), top(b), top(after), top(after), top(after), top(after)], True)
    assert d.get("accept") == ["e2e4"] and d["frame"] in (0, 1)   # recorded against a photo before the reply


def test_moved_twice_before_the_press_is_not_split_into_two_moves():
    tr = tracker()
    for san, w in (("e4", True), ("e5", False)):
        bb = chess.Board(); [bb.push_san(x) for x in ["e4", "e5"][: ["e4", "e5"].index(san) + 1]]
        tr.accept([tr.board.parse_san(san)], top(bb), 0.0)
    b = chess.Board(); [b.push_san(x) for x in ["e4", "e5"]]
    b.push(chess.Move.null()); b.push_san("Nc6"); b.push_san("Nf3")   # Black moved again, then White moved
    d = photovote.decide(tr, [top(b)] * 6, True)
    assert "refer" in d and "twice" in d["refer"]
