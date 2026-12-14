"""board-vision: find chessboards in camera images and follow the games played on them."""
from .detect import BoardQuad, find_boards
from .tracker import BoardTracker, TrackerConfig

__all__ = ["BoardQuad", "find_boards", "BoardTracker", "TrackerConfig"]
