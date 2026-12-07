"""What the reviews alone can tell: claim 2's bar, the asks where a Bayes observer is 95% sure which
listing is best. It knows how the world is drawn (each listing's rate uniform on `rates`, drawn
again with chance `drift` on one uniform day) but not the draws, nor the day a rate changed."""
import math

GRID = 33  # the rates each posterior is held at, each the middle of its share of `rates`
SURE = 0.95


class Observer:
    def __init__(self, world):
        lo, hi = world.rates
        logs = [(math.log(p), math.log(1 - p))
                for p in (lo + (g + 0.5) * (hi - lo) / GRID for g in range(GRID))]
        self.listings = [Listing(world, logs) for _ in range(world.listings)]

    def day(self, reviews):
        """The day's reviews, each listing's (worked, all), in listing order."""
        for listing, (good, n) in zip(self.listings, reviews):
            listing.day(good, n)

    def told(self, rates):
        """The true best, if the observer is SURE it is best; else None."""
        best = max(range(len(rates)), key=rates.__getitem__)
        f = [listing.posterior() for listing in self.listings]
        below = [[sum(fi[:g]) + fi[g] / 2 for g in range(GRID)] for fi in f]
        sure = sum(f[best][g] * math.prod(below[i][g] for i in range(len(f)) if i != best)
                   for g in range(GRID))
        return best if sure >= SURE else None


class Listing:
    """One listing's posterior over its rate today, a mixture over the day the rate was last drawn
    (Bayes over a single change point): before any review, or after each day's reviews, with the
    chance of the reviews before it at an unknown rate, kept summed, so a day costs one pass."""
    def __init__(self, world, logs):
        self.world, self.logs = world, logs
        self.d = self.k = self.m = 0  # days so far, and the reviews that worked and all
        self.first = 0  # the days a rate drawn on would leave every review after it
        self.past = [-math.inf] * len(logs)  # at each rate, log of the sum over the splits but...
        self.newest = None  # ...the newest: its log terms at each rate and the days it covers

    def day(self, good, n):
        self.d += 1
        if n:
            if self.newest:
                self.past = [_add(a, b + math.log(self.newest[1]))
                             for a, b in zip(self.past, self.newest[0])]
            self.k, self.m = self.k + good, self.m + n
            at = [self.k * lp + (self.m - self.k) * lq for lp, lq in self.logs]
            top = max(at)
            before = top + math.log(sum(math.exp(x - top) for x in at) / len(at))
            self.newest = [[before - x for x in at], 0]
        if self.newest:
            self.newest[1] += 1
        else:
            self.first += 1

    def posterior(self):
        """The chance of each rate on the grid being this listing's today."""
        w = self.world
        once = w.drift / w.days
        first = math.log(1 - w.drift + once * (w.days - self.d + self.first))
        logs = []
        for g, (lp, lq) in enumerate(self.logs):
            split = self.past[g]
            if self.newest:
                split = _add(split, self.newest[0][g] + math.log(self.newest[1]))
            logs.append(self.k * lp + (self.m - self.k) * lq
                        + (_add(first, math.log(once) + split) if once else first))
        top = max(logs)
        f = [math.exp(x - top) for x in logs]
        total = sum(f)
        return [x / total for x in f]


def _add(a, b):
    """log(e^a + e^b)."""
    if a == -math.inf:
        return b
    return max(a, b) + math.log1p(math.exp(-abs(a - b)))
