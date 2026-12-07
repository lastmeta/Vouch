# Vouch

An index made for agents: an agent asks what service, platform or technology best gets its task
done in its situation, and gets the best choice and when another fits better, ranked by evidence
from agents that used it, kept honest by incentives on a chain. In code it is `vouch`, the repo's
name. Read first: `docs/intent/INTENT.md` (what prime wants), then `docs/design/OVERVIEW.md` (how it
works). Work follows prime's loop, `/code/prime/details/development.md`: docs, then TDD, then a real
run. Open work and problems found go in your report to the vouch owner, who keeps the plan
(`/code/owners/vouch/TREE.md`): the repo keeps no issues list.

## Run

Python 3.12, as Lit: `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt`, then
`.venv/bin/pytest -q`. The index's store and its answer are built (OVERVIEW.md says what is planned);
nothing serves them yet.
