"""The 30 Dec clock undoes a press when both buttons go down; the recorder must not take that for a new game."""
import os
import sys, queue
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from boardvision.live import ClockWatcher


def events_for(states):
    q = queue.Queue(); w = ClockWatcher("http://x", q)
    for st in states:
        w._compare(st)
    out = []
    while not q.empty():
        out.append(q.get()[:2])
    return out


def board(w, b, resets=0, state="running", active="W"):
    return [{"moves_w": w, "moves_b": b, "resets": resets, "state": state, "active": active}]


def test_undone_press_is_an_unpress_not_a_reset():
    assert events_for([board(1, 0), board(1, 1, active="W"), board(1, 0, active="B", state="paused")]) == \
        [("press", 0), ("unpress", 0)]


def test_counted_reset_is_a_reset():
    assert events_for([board(3, 3), board(0, 0, resets=1, state="idle")]) == [("reset", 0)]


def test_older_clock_without_counter_still_works():
    old = lambda w, b, st="running": [{"moves_w": w, "moves_b": b, "state": st, "active": "W"}]
    assert events_for([old(2, 2), old(0, 0, "idle")]) == [("reset", 0)]
