"""Both-button rules (David, 30 Dec): hold 1.5 s pauses, a quick press of both (< 1 s) resumes, hold 4 s resets.
The first of the two buttons must never count as a move."""
import os, sys
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import chess_clock as cc


def setup():
    games = [cc.Game(minutes=5, increment=0) for _ in range(2)]
    paused = []
    b = cc.Buttons(games, lambda t: paused.append(t))
    return games, b


def press(b, ident, t, up=0.1):
    b.event("down", ident, t, 2); b.event("up", ident, t + up, 2)


def both(b, i, t, hold, first="W", gap=0.05, step=0.1):
    other = "B" if first == "W" else "W"
    b.event("down", (i, first), t, 2)
    b.event("down", (i, other), t + gap, 2)
    k = t + gap
    while k < t + gap + hold:
        k += step
        b.tick(k, 2)
    b.event("up", (i, first), t + gap + hold, 2); b.event("up", (i, other), t + gap + hold + 0.02, 2)


def started():
    games, b = setup()
    press(b, (0, "B"), 0.0)          # Black starts White's clock
    press(b, (0, "W"), 5.0)          # White moves: Black to move
    return games, b


def test_hold_both_pauses_and_shows_whose_move():
    games, b = started()
    both(b, 0, 10.0, 1.6, first="B")  # Black's button goes down first: it must not count as Black's move
    g = games[0]
    assert g.state == "paused" and g.active == "B" and g.moves == {"W": 1, "B": 0}


def test_quick_press_of_both_resumes():
    games, b = started()
    both(b, 0, 10.0, 1.6)
    both(b, 0, 20.0, 0.5)
    g = games[0]
    assert g.state == "running" and g.active == "B" and g.moves == {"W": 1, "B": 0}


def test_quick_press_while_running_changes_nothing():
    games, b = started()
    before = games[0].capture()[:2], dict(games[0].moves)
    both(b, 0, 10.0, 0.3, first="B")
    assert (games[0].capture()[:2], dict(games[0].moves)) == before


def test_hold_four_seconds_resets():
    games, b = started()
    r0 = games[0].resets
    both(b, 0, 10.0, 4.2)
    assert games[0].state == "idle" and games[0].moves == {"W": 0, "B": 0} and games[0].resets == r0 + 1


def test_releasing_a_pause_hold_late_does_not_resume():
    games, b = started()
    both(b, 0, 10.0, 2.5)
    assert games[0].state == "paused"


def test_other_board_untouched_and_single_presses_still_work():
    games, b = started()
    both(b, 0, 10.0, 1.6)
    press(b, (1, "B"), 12.0)
    assert games[1].state == "running" and games[0].state == "paused"
    press(b, (0, "B"), 13.0)          # a single press on a paused board does nothing
    assert games[0].moves == {"W": 1, "B": 0}


def test_screen_order_is_saved_and_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "CONFIG_FILE", str(tmp_path / "clock_config.json"))
    games = [cc.Game(5, 3, name="Dark Star", color="#c62828")]
    assert cc.parse_look({"name": "Dark Star", "color": "#C62828", "black_top": True})["black_top"] is True
    games[0].black_top = True
    cc.save_config(games, 1)
    count, boards = cc.load_config()
    assert boards[0]["black_top"] is True and boards[1]["black_top"] is False
    assert cc.snapshot(games, 1, 0.0)["boards"][0]["black_top"] is True
