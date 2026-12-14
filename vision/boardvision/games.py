"""Short real-looking games used for testing. Chosen to include captures, both
castling sides' rook moves, en passant and a promotion."""

SAMPLE_GAMES = [
    # captures, queen sortie, kingside castling for both sides
    "e4 d5 exd5 Qxd5 Nc3 Qa5 d4 Nf6 Nf3 Bf5 Bc4 e6 O-O c6 Re1 Be7 Bd2 O-O".split(),
    # en passant (exd6), recapture, queenside castling
    "e4 Nf6 e5 d5 exd6 cxd6 d4 g6 Nc3 Bg7 Be3 O-O Qd2 Nc6 O-O-O d5".split(),
    # a promotion to a queen at the end
    "a4 h5 a5 h4 a6 h3 axb7 hxg2 bxa8=Q gxh1=Q".split(),
]
