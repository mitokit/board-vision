"""The referee view and the big-clock view draw, with and without a clock (23 Dec).
Run: python3 -m pytest -q tests/test_views.py"""
import numpy as np

from boardvision import live
from boardvision.detect import BoardQuad, order_corners

CLOCK = {"count": 2, "boards": [
    {"label": "Red", "state": "running", "active": "B", "white": "3:41", "black": "4:02"},
    {"label": "Blue", "state": "flagged", "active": "W", "loser": "W", "white": "0:00", "black": "1:47"}]}


def boards():
    out = []
    for i in range(2):
        quad = BoardQuad(order_corners(np.float32([[100 + 600 * i, 100], [600 + 600 * i, 100], [600 + 600 * i, 600], [100 + 600 * i, 600]])), 0.0)
        out.append(live.Board(i, quad))
    return out


def test_views_draw():
    frame = np.full((1080, 1920, 3), 90, np.uint8)
    for clock in (None, CLOCK):
        a = live.render(frame, boards(), 0, "status", "Board 2: flag", clock)
        b = live.clock_view(boards(), clock, "")
        assert a.shape[1] > 1280 and a.ndim == 3
        assert b.shape == (1080, 1920, 3)
    from boardvision.clockface import draw_clocks, seconds
    assert seconds("0:19") == 19 and seconds("9.8") == 9.8
    four = {"count": 4, "boards": [dict(CLOCK["boards"][0], name=f"Table {i}", color="#e8731a") for i in range(4)]}
    assert draw_clocks(four, banner="Board 2: check the move").shape == (1080, 1920, 3)
    assert live.side_colour(CLOCK["boards"][0], "B") == (90, 210, 90)    # Black's clock running: green
    assert live.side_colour(CLOCK["boards"][1], "W") == (60, 60, 235)    # White out of time: red


def test_names_and_colours_from_the_mac_win():
    bs = boards()
    bs[0].label, bs[0].fixed_name, bs[0].colour = "Dark Star", True, live.colour_hex("red")
    bs[1].label, bs[1].fixed_name, bs[1].colour = "Non Filtrato", True, live.colour_hex("blue")
    seen = {}
    import boardvision.clockface as cf
    real = cf.draw_clocks
    cf.draw_clocks = lambda clock, extras, banner, size: seen.update(clock=clock) or real(clock, extras, banner, size)
    try:
        live.clock_view(bs, CLOCK, "")
    finally:
        cf.draw_clocks = real
    names = [(b["name"], b["color"]) for b in seen["clock"]["boards"]]
    assert names == [("Dark Star", "#c62828"), ("Non Filtrato", "#1565c0")]
    assert CLOCK["boards"][0].get("name") is None          # the clock's own data is left alone
    assert live.colour_hex("Blue") == "#1565c0" and live.colour_hex("#123abc") == "#123abc" and live.colour_hex("tartan") is None
