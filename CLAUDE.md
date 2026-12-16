# Working rules for this repo

Owner: David Ebsworth. Part of the ChessHabitCoach project; its record lives in mitokit/coach-product-docs
(ledger, index, modules.json). Decisions are made only by David there.

- Never lie. Tag claims: SEEN (read in a source, with a link), HANDS-ON (run here), COMPUTED, GENERATED (your
  own design or reading), UNVERIFIED. Say plainly what has not been tested, above all anything not tried on a
  real board or compiled for a real iPhone.
- Every claim that the vision works must come with the command that shows it (`python3 -m pytest -q tests`
  or a named video) and its result.
- No real player's games, faces or usernames in the repo (coach project decisions D44, D64). Test footage of
  real games stays out of git unless David says the players agreed.
- DECIDED 16 Dec (D84): safeguarding research is required before any filming at clubs or junior events; until
  it is done, test footage is of adults or of boards only (no faces).
- Stop and ask David before spending money, creating accounts, publishing an app, or sending anything to anyone.
- Every product feature is a module with an on/off switch in coach-product-docs/modules.json (rule 30); new
  ones start off; only David switches them on.
- Code style: plain Python 3, OpenCV and python-chess; comments explain why, in plain English.
