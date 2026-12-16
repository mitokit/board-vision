# Squeeze Clock (web)

A phone or tablet chess clock whose time added per move shrinks after move 15 and again after move 30, plus
a tournament runner for 2 to 18 players (names and skill tiers entered once; duel, round robin with a final,
or Swiss with a final; byes as commentator; skill-weighted or straight points; Armageddon decider).
Every match is two games at once: White on one board, Black on the other.

Live (private to David): https://claude.ai/artifact/6BsTLazXkY8vjTh1qvEx8R. Built 16 Dec 2026 for a family
Christmas game and the planned game-show night.

Tested (HANDS-ON, headless Chromium at 390 px wide): `python3 clock/test_squeeze_clock.py` runs tournaments of
2, 3, 4, 6, 7, 12 and 18 players to a champion with random results, checks names on every screen, no repeat
pairings, byes, setup validation, a clock round trip and resume after reload. Not tested: a real phone, touch
latency, sound, screen wake lock, a whole evening's battery.

Illegal moves (David's rule, 16 Dec): the Illegal move button asks who made it, stops that board's clocks and
sounds an alarm; the move is taken back and a legal one played, then the board resumes. A second illegal move
by the same player in the same game loses that game, and the result fills in. Tested: `clock/test_illegal_moves.py`.
For the camera version, a camera flag stops the clocks and sounds the alarm, but a strike counts only once David
confirms it on the Mac (his choice, 16 Dec), because the camera cannot tell an illegal move from a misread.

The tournament and each move's thinking time are kept in the browser's own storage on that device only.
No player data leaves the device.
