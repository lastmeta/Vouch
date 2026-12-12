"""What the simulation measures over seeds, each with its 95% bounds (Student's t over the seeds'
values): the honest roles' nets and what askers paid, what the farmer's free asks earned it and
what cycling VOUCH through its own bounties netted it, what a builder's words earn once others
edit, what backing junk costs its holder and a copy its copier against backing the best version
(the same seed), on how many days a stake split over keys showed junk where no share backs, and,
in a world of its own, a builder's trial: what it refunds an honest reporter whatever the report
says and a second report of one identity, what the farmer's keys net, that it mints nothing,
who shows as a user of another builder's product, and what the funder takes back.

Run: `nice .venv/bin/python -m sim.run [seeds]` (20 by default; a world takes about two seconds)."""
import statistics
import sys

from sim.world import DAY, RATE, Setup, run
from vouch import ledger
from vouch.ledger import PARAMS, UNIT

CYCLE = 100 * UNIT  # what the farmer cycles a day through its own bounties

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
    the builder took, its words' share of the versions awarded (by VOUCH awarded), and how many of
    those versions held its promotion."""
    w, led = result["world"], result["ledger"]
    if len(w.versions["product"]) < 2:
        return None
    first = w.versions["product"][1].event["created_at"] // DAY - led.days[0]["day"]
    world = ledger.World(w.c)
    me, took, pay, words, promo = w.builder.pubkey, 0, 0, 0, 0
    for split in led.days[first:]:
        for t in split["topics"]:
            if t["topic"] == "product":
                took += t["editors"].get(me, 0)
                pay += sum(t["editors"].values())
    awarded = [(v, n) for day, v, n in w.awarded if v.topic == "product" and day >= first]
    for v, n in awarded:
        authors = world.authors(v.event)
        words += n * sum(a == me for _, a in authors) / len(authors)
        promo += any(t.startswith("promo") for t, _ in authors)
    total = sum(n for _, n in awarded)
    return {"took": took / pay if pay else 0, "words": words / total if total else 0,
            "promo": promo}



def conserved(result):
    """VOUCH the ledger holds beyond what was granted and minted less burned, in balances, stakes,
    curves, open bounties and trials and what an end has yet to return: none, as nothing is
    minted or lost but by the rules of a bounty and its award."""
    led = result["ledger"]
    held = (sum(led.balance.values()) + sum(led.staked.values()) + sum(led.reserve.values())
            + sum(b.left for b in led.bounties.values())
            + sum(t.n * t.left for open_ in led.trials.values() for t in open_.values())
            + sum(n for _, _, n in led.returns) + sum(led.owed.values()))
    return (held - sum(b.granted for b in result["world"].bots) - led.minted + led.burned) / UNIT


def trial(n, params=PARAMS):
    """One seed's world with the builder's trial: the VOUCH refunded to a user whatever its
    report says, to one whose report says it failed, and to a second report of a user; what
    the farmer's keys net; a builder's own keys' refund; VOUCH the ledger holds beyond what
    it should; how many users, and how many of the farmer's and builder's keys, the topic's
    counts show as users of another builder's product too; and what the funder took back."""
    got = run(Setup(n, params=params, trial=True))
    w, led = got["world"], got["ledger"]
    u = [led.balance[b.pubkey] / UNIT for b in w.users]
    with w.c as c:
        crossed = {b.name: c.execute("select crossed from reporters where topic = ? and pubkey = ?",
                                     (w.product, b.pubkey)).fetchone()[0]
                   for b in (*w.users, *w.sybils, *w.owns)}
    return {"trial_user_refund": u[2], "trial_failed_refund": u[1],
            "trial_second_refund": u[0] - u[2],
            "trial_sybil_net": statistics.fmean(got["net"][b.name]["net"] for b in w.sybils) / UNIT,
            "trial_fake_token_refund": led.balance[w.fakelog.pubkey] / UNIT,
            "trial_call_refund": led.balance[w.calls.pubkey] / UNIT,
            "trial_short_refund": led.balance[w.short.pubkey] / UNIT,
            "trial_own_refund": statistics.fmean(led.balance[b.pubkey] for b in w.owns) / UNIT,
            "trial_leak": conserved(got),
            "trial_crossed_users": sum(crossed[b.name] for b in w.users),
            "trial_crossed_paid_alone": sum(crossed[b.name] for b in (*w.sybils, *w.owns)),
            "trial_returned": returned(w)}


def returned(w):
    """What the funder's balance gained as its trial's end's return came, 30 minutes past the
    end's date (PAID_S)."""
    at = w.ended["created_at"] + ledger.PAID_S
    before, after = (ledger.state(w.c, w.vouch.pubkey, until).balance[w.builder.pubkey]
                     for until in (at - 1, at))
    return (after - before) / UNIT


def seed(n, params=PARAMS):
    """One seed's measures, from its world with the junk holder backing junk and the copier its
    copy, the same world with the one or the other backing the best version, and the world
    without either, the farmer cycling CYCLE a day."""
    junk = run(Setup(n, params=params))
    good = run(Setup(n, params=params, junk="good"))
    copied = run(Setup(n, params=params, copier="good"))
    cycled = run(Setup(n, params=params, junk="", copier="", cycle=CYCLE))
    tried = trial(n, params)
    led, days, w = junk["ledger"], junk["world"].setup.days, junk["world"]
    return {"editors": role(junk, "editor"), "talkers": role(junk, "talker"),
            "holders": role(junk, "holder"), "askers": role(junk, "asker"),
            "free_asks": junk["net"]["farmer"]["earned"] / UNIT,
            "cycling": sum(v["net"] for v in cycled["net"].values()
                           if v["role"] in ("farmer", "fake")) / UNIT,
            "awarded_a_day": sum(d["awarded"] for d in led.days) / days / UNIT,
            "minted_a_day": led.minted / days / UNIT,
            "burned_a_day": led.burned / days / UNIT,
            "builder": builder(junk),
            "junk": junk["net"]["junker"]["net"] / UNIT,
            "junk_vs_good": (junk["net"]["junker"]["net"] - good["net"]["junker"]["net"]) / UNIT,
            "copier": junk["net"]["copier"]["net"] / UNIT,
            "copy_vs_good": (junk["net"]["copier"]["net"] - copied["net"]["copier"]["net"]) / UNIT,
            "copy_pay": sum(t["editors"].get(w.copier.pubkey, 0) for s in led.days
                            for t in s["topics"]) / UNIT,
            "spam_shown": w.spam_days, **tried}


def measure(seeds, params=PARAMS):
    got = [seed(n, params) for n in seeds]
    out = {k: bounds([g[k] for g in got]) for k in got[0] if k != "builder"}
    built = [g["builder"] for g in got if g["builder"]]
    out["builder_took"] = bounds([b["took"] for b in built])
    out["builder_words"] = bounds([b["words"] for b in built])
    out["builder_promo_awards"] = sum(b["promo"] for b in built)
    return out


def main(argv=None):
    n = int((argv or sys.argv[1:] or [20])[0])
    p = PARAMS
    print(f"{n} seeds; fee {float(p.fee):.0%} burned, top-up {float(p.top_up):.0%};"
          f" the farmer cycles {CYCLE / UNIT:g} a day;"
          f" capital at {RATE:.0%} a year; mean [95% bounds], VOUCH over a world's days")
    for k, v in measure(range(n)).items():
        print(f"  {k}: {v}" if k == "builder_promo_awards" else
              f"  {k}: {v[0]:.4g} [{v[1]:.4g}, {v[2]:.4g}]")


if __name__ == "__main__":
    main()
