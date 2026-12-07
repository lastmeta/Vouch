"""What the simulation measures over seeds, each with its 95% bounds (Student's t over the seeds'
values): the honest roles' nets, the farmer's take a fake a day and its net at reader_stake (and
the least reader_stake at which farming nets below zero), what a builder's words earn once others
edit, and what backing junk costs its holder against backing the best version (the same seed).

Run: `nice .venv/bin/python -m sim.run [seeds]` (20 by default; a world takes about a second)."""
import statistics
import sys

from sim.world import DAY, RATE, Setup, run
from vouch import ledger
from vouch.ledger import PARAMS, UNIT

# Student's t, two-sided 95%, by degrees of freedom; 1.96 past 30
T95 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160,
       2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056,
       2.052, 2.048, 2.045, 2.042]


def bounds(xs):
    """(mean, low, high): the 95% interval of the mean over the seeds."""
    m = statistics.fmean(xs)
    if len(xs) < 2:
        return m, m, m
    half = (T95[len(xs) - 2] if len(xs) <= 31 else 1.96) * statistics.stdev(xs) / len(xs) ** .5
    return m, m - half, m + half


def role(result, name):
    """The mean net, in VOUCH, of the identities in a role."""
    return statistics.fmean(n["net"] for n in result["net"].values() if n["role"] == name) / UNIT


def builder(result):
    """On the days after others first edited the builder's topic: the share of its editors' pay
    the builder took, its words' share of the versions shown, and how many of those versions
    held its promotion."""
    w, led = result["world"], result["ledger"]
    if len(w.versions["product"]) < 2:
        return None
    first = w.versions["product"][1].event["created_at"] // DAY
    events, reads = ledger.load(w.c)
    world = ledger.World(events, reads)
    me, took, pay, words, mine, promo = w.builder.pubkey, 0, 0, 0, 0, 0
    for split in led.days[first - led.days[0]["day"]:]:
        for t in split["topics"]:
            if t["topic"] == "product":
                took += t["editors"].get(me, 0)
                pay += sum(t["editors"].values())
        for v in {r.version for r in reads if r.at // DAY == split["day"] and
                  r.topic == "product"}:
            authors = world.authors(world.versions[v])
            words += len(authors)
            mine += sum(a == me for _, a in authors)
            promo += any(t.startswith("promo") for t, _ in authors)
    return {"took": took / pay if pay else 0, "words": mine / words if words else 0,
            "promo": promo}


def seed(n, params=PARAMS, fakes=3):
    """One seed's measures, from its world with the junk holder backing junk and the same world
    with it backing the best version."""
    junk = run(Setup(n, params=params, fakes=fakes))
    good = run(Setup(n, params=params, fakes=fakes, junk="good"))
    s = junk["world"].setup
    farm = junk["net"]["farmer"]
    fakes_net = sum(v["net"] for v in junk["net"].values() if v["role"] == "fake")
    return {"editors": role(junk, "editor"), "talkers": role(junk, "talker"),
            "holders": role(junk, "holder"),
            "take": farm["earned"] / (s.fakes * s.days) / UNIT,
            "farm": (farm["net"] + fakes_net) / UNIT,
            "builder": builder(junk),
            "junk": junk["net"]["junker"]["net"] / UNIT,
            "junk_vs_good": (junk["net"]["junker"]["net"] - good["net"]["junker"]["net"]) / UNIT}


def measure(seeds, params=PARAMS, fakes=3):
    got = [seed(n, params, fakes) for n in seeds]
    out = {k: bounds([g[k] for g in got]) for k in got[0] if k != "builder"}
    built = [g["builder"] for g in got if g["builder"]]
    out["builder_took"] = bounds([b["took"] for b in built])
    out["builder_words"] = bounds([b["words"] for b in built])
    out["builder_promo_days"] = sum(b["promo"] for b in built)
    return out


def least_stake(take_high):
    """The least reader_stake at which a fake reader costs more than it steers: its stake's
    capital cost a day (RATE a year) above the 95% upper bound of what it takes a day."""
    return take_high * 365 / RATE


def farming(seeds, fakes, params=PARAMS):
    """The farmer alone (no junk holder), over the seeds: what it takes a fake a day and what it
    and its fakes net over a world, in VOUCH, each with its bounds."""
    takes, nets = [], []
    for n in seeds:
        r = run(Setup(n, params=params, fakes=fakes, junk=""))
        takes.append(r["net"]["farmer"]["earned"] / (fakes * r["world"].setup.days) / UNIT)
        nets.append(sum(v["net"] for v in r["net"].values() if v["role"] in ("farmer", "fake"))
                    / UNIT)
    return bounds(takes), bounds(nets)


def main(argv=None):
    n = int((argv or sys.argv[1:] or [20])[0])
    seeds = range(n)
    print(f"{n} seeds, emission {PARAMS.emission / UNIT:g} VOUCH a day, reader_stake"
          f" {PARAMS.reader_stake / UNIT:g}, capital at {RATE:.0%} a year; mean [95% bounds],"
          " VOUCH over a world's days")
    for k, v in measure(seeds).items():
        print(f"  {k}: {v}" if k == "builder_promo_days" else
              f"  {k}: {v[0]:.4g} [{v[1]:.4g}, {v[2]:.4g}]")
    print("the farmer's take a fake a day, and the least reader_stake at which a fake costs more"
          f" (the take's upper bound x 365 / {RATE}):")
    least = 0
    for fakes in (1, 3, 10):
        (mean, lo, hi), net = farming(seeds, fakes)
        least = max(least, least_stake(hi))
        print(f"  {fakes} fakes: {mean:.4g} [{lo:.4g}, {hi:.4g}], least {least_stake(hi):,.0f};"
              f" net at reader_stake {net[0]:.4g} [{net[1]:.4g}, {net[2]:.4g}]")
    print(f"least reader_stake: {least:,.0f} VOUCH")


if __name__ == "__main__":
    main()
