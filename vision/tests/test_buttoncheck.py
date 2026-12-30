"""The button check against a stand-in clock that follows chess_clock.py's press rules.

The stand-in 'person' presses whichever cap the check makes glow; the 'wiring' decides which clock input that
cap really reaches, so each test sets up one wiring fault and checks the right note comes out.
"""
import os
import sys, copy
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from boardvision import buttoncheck as bc


class FakeClock:
    """Two boards with the clock's rules: idle + Black starts; only the side to move counts."""
    def __init__(self, wiring, count=2):
        self.wiring, self.count = wiring, count
        self.boards = [dict(state="idle", active="W", moves_w=0, moves_b=0) for _ in range(2)]
    def state(self):
        return {"count": self.count, "boards": copy.deepcopy(self.boards)}
    def reset(self, i):
        self.boards[i] = dict(state="idle", active="W", moves_w=0, moves_b=0)
    def press_cap(self, cap):
        target = self.wiring.get(cap)
        if target is None:
            return                                    # a broken wire: nothing arrives
        i, side = target
        if i >= self.count:
            return
        g = self.boards[i]
        if g["state"] == "idle":
            if side == "B":
                g.update(state="running", active="W")
            return
        if side != g["active"]:
            return                                    # the clock ignores the wrong side
        g["moves_w" if side == "W" else "moves_b"] += 1
        g["active"] = "B" if side == "W" else "W"


def run(wiring, count=2):
    clock = FakeClock(wiring, count)
    pressed = set()
    def show(prompt, cap, left):
        key = (prompt, cap)
        if key not in pressed:                        # the person presses the glowing cap once per prompt
            pressed.add(key)
            clock.press_cap(cap)
        return None
    chk = bc.Check(clock, wait=0.3, poll=0.01, show=show, sleep=lambda s: None)
    return chk.run(), chk


CORRECT = {(0, "top"): (0, "W"), (0, "bottom"): (0, "B"), (1, "top"): (1, "B"), (1, "bottom"): (1, "W")}


def test_all_correct():
    ok, chk = run(CORRECT)
    assert ok and not chk.notes


def test_caps_round_the_wrong_way_found():
    w = dict(CORRECT); w[(1, "top")], w[(1, "bottom")] = (1, "W"), (1, "B")
    ok, chk = run(w)
    assert ok                                         # it works out the swap and finishes the check
    assert any("Non Filtrato: Black's button is the bottom cap" in n for n in chk.notes)


def test_boards_crossed():
    w = dict(CORRECT); w[(0, "bottom")] = (1, "B")
    ok, chk = run(w)
    assert not ok and any("swapped at the Pi" in n for n in chk.notes)


def test_broken_white_wire():
    w = dict(CORRECT); w[(0, "top")] = None
    ok, chk = run(w)
    assert not ok and any("pin 11" in n for n in chk.notes)


def test_games_in_play_too_low():
    ok, chk = run(CORRECT, count=1)
    assert not ok and "Games in play" in chk.notes[0]
