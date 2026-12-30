"""Names from a Squeeze Clock round go into the recorded game (PGN), and the board's own name otherwise."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from boardvision.live import Board
from boardvision.detect import BoardQuad, order_corners


def test_round_names_in_the_game_file():
    b = Board(0, BoardQuad(order_corners(np.float32([[0, 0], [100, 0], [100, 100], [0, 100]])), 0.0))
    b.label = "Dark Star"
    assert '[White "Dark Star White"]' in b.pgn("Test")
    b.players, b.round_event = ("Sam R", "Jo T"), "Round 1 of 3 · Quick · match 1 · board A"
    p = b.pgn("Test")
    assert '[White "Sam R"]' in p and '[Black "Jo T"]' in p and "board A" in p
