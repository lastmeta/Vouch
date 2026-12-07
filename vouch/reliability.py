"""Reliability (OVERVIEW.md, "Reliability"): agents' reports of their calls to a listing, shown
beside it over the last day and 30 days and never ranked: answer.rank reads no report."""
import time
from statistics import median_low

WINDOWS = {"day": 86400, "month": 30 * 86400}  # name: seconds, the longest last


def of(c, listing, at=None):
    """A listing's reliability as of at, now when none: in each window ending then, how many
    reports and agents, the share of calls that answered and the median time of those that did."""
    at = time.time() if at is None else at
    rows = c.execute("select agent, ms, error, at from reports where listing = ? and at > ? and"
                     " at <= ?", (listing, at - max(WINDOWS.values()), at)).fetchall()
    out = {}
    for name, span in WINDOWS.items():
        within = [r for r in rows if r["at"] > at - span]
        answered = [r["ms"] for r in within if not r["error"]]
        out[name] = {"reports": len(within), "agents": len({r["agent"] for r in within}),
                     "answered": round(len(answered) / len(within), 3) if within else None,
                     "ms": median_low(answered) if answered else None}
    return out
