"""The incentive ledger (ECONOMICS.md): VOUCH deposited or test VOUCH, stakes, shares on the bonding
curve, the version shown by shares, bounties and their fee, each day's awards paid with their
top-up and withdrawals to addresses, from the events, the versions Vouch's answers named and the
contract's deposits alone."""
import json
import threading
import time
import types
from collections import Counter
from dataclasses import asdict, replace

import pytest

from vouch import db, kb, ledger, nostr, relay, store, used
from vouch.ledger import (AWARD, BACK, BOUNTY, BUY, DAY, END, GRANT, PARAMS, SELL, STAKE, TRIAL,
                          UNIT, UNSTAKE, WITHDRAW, Params)
from conftest import VOUCH, Who, stored

T = 1_700_006_400  # a UTC midnight: day 0 of these tests
D0 = T // DAY
PAID = T + DAY + ledger.PAID_S  # when day 0's pay is credited
P = PARAMS.share_price
FEE, TOP = PARAMS.fee, PARAMS.top_up


def grant(to, n, at=T):
    return VOUCH.sign(GRANT, "", ledger.granting(to.pubkey, n), at)


def stake(who, n, at=T + 1, kind=STAKE):
    return who.sign(kind, "", ledger.staking(n), at)


def buy(who, d, n, at=T + 2, kind=BUY):
    return who.sign(kind, "", ledger.trading(d, n), at)


def back(who, version, at=T + 3):
    return who.sign(BACK, "", ledger.backing(version), at)


def run(events, served=(), until=T + DAY - 1, params=PARAMS, chain=None):
    return ledger.state(stored(events, served), VOUCH.pubkey, until, params, chain)


def bounty(asker, ask, n, at):
    return asker.sign(BOUNTY, "", ledger.offering(ask, n), at)


def award(asker, b, to, n, at):
    return asker.sign(AWARD, "", ledger.awarding(b, to, n), at)


def asked(asker, at=T + 10):
    """An ask and VOUCH enough for a 100 VOUCH bounty and its fee."""
    return [asker.ask("which macro data?", at), grant(asker, 110 * UNIT, at)]


CONTRACT = "0x" + "cd" * 20  # its address
CHAIN = 31337  # these tests' contract's chain, vouch-chain's id (chain.LOCAL)


def on_chain(*deposits, contract=CONTRACT):
    """Vouch.sol as the ledger reads it: its address and each deposit, (who, n, at)."""
    return ledger.Chain(CHAIN, contract, tuple(ledger.Deposit(who.pubkey, n, at)
                                            for who, n, at in deposits))


def withdraw(who, n, to, at, chain=CHAIN):
    return who.sign(WITHDRAW, "", ledger.withdrawing(chain, to, n), at)


def paid(split):
    """Each identity's pay in a day's split, all roles, topics and replies summed."""
    out = dict(split["replies"])
    for t in split["topics"]:
        for role in ledger.ROLES:
            for who, n in t[role].items():
                out[who] = out.get(who, 0) + n
    return out


def test_the_nth_share_costs_n_share_prices_and_a_sale_returns_the_curve_less_the_exit_tax(ann,
                                                                                         bob):
    assert ledger.cost(0, 1, P) == P and ledger.cost(0, 3, P) == 6 * P
    assert ledger.cost(2, 1, P) == 3 * P and ledger.cost(3, 2, P) == 9 * P
    gross = 12 * P  # shares 5, 4 and 3
    assert ledger.proceeds(5, 3, P, PARAMS.exit_tax) == gross - gross // 40
    v = ann.topic("fred", "a b c", at=T)
    led = run([v, grant(ann, UNIT), grant(bob, UNIT), buy(ann, "fred", 3, T + 10),
               buy(bob, "fred", 2, T + 20), buy(ann, "fred", 3, T + 30, SELL)])
    assert not led.refused
    assert led.balance[ann.pubkey] == UNIT - 6 * P + gross - gross // 40
    assert led.balance[bob.pubkey] == UNIT - 9 * P
    assert led.shares["fred"] == {ann.pubkey: 0, bob.pubkey: 2}
    assert led.reserve["fred"] == 3 * P + gross // 40  # the 2 shares' curve, and the tax kept


def test_a_spend_beyond_a_balance_or_a_grant_not_by_vouch_is_refused(ann, bob):
    v = ann.topic("fred", "a b c", at=T)
    events = [v, grant(ann, UNIT), stake(ann, 2 * UNIT, T + 1), buy(ann, "fred", 20, T + 2),
              buy(ann, "fred", 10, T + 3), bounty(ann, ann.ask("x", T), UNIT // 2, T + 4),
              stake(ann, 1, T + 5, UNSTAKE),
              ann.sign(GRANT, "", ledger.granting(ann.pubkey, UNIT), T + 6),
              buy(bob, "nothing", 1, T + 7)]
    led = run([*events, ann.ask("x", T)])
    why = {e["id"]: led.refused.get(e["id"]) for e in events}
    assert why[events[2]["id"]] == "a stake, 2 VOUCH, is more than the balance, 1"
    assert why[events[3]["id"]] == "a buy of 20 shares, 2.1 VOUCH, is more than the balance, 1"
    assert why[events[4]["id"]] is None  # 10 shares, 0.55
    assert why[events[5]["id"]] == "a bounty and its fee, 0.55 VOUCH, is more than the balance," \
                                   " 0.45"
    assert why[events[6]["id"]] == "an unstake, 0.000001 VOUCH, is more than the stake, 0"
    assert why[events[7]["id"]] == "only Vouch's key grants test VOUCH"
    assert why[events[8]["id"]] == "no topic 'nothing' yet"
    assert led.balance[ann.pubkey] == UNIT - 55 * P and led.staked[ann.pubkey] == 0


def test_a_bounty_costs_its_fee_on_top_burned_and_a_free_ask_pays_no_one(ann, bob):
    v = bob.topic("fred", "US macro series", at=T)
    ask, granted = asked(ann)
    free = ann.ask("which macro data, free?", T + 20)
    b = bounty(ann, ask, 100 * UNIT, T + 30)
    led = run([v, ask, granted, free, b], [(ask, v), (free, v)])
    assert not led.refused and led.balance[ann.pubkey] == 0
    assert led.burned == 10 * UNIT and led.bounties[b["id"]].left == 100 * UNIT
    day = led.days[0]
    assert day["awarded"] == day["minted"] == day["paid"] == 0 and led.earned == {}
    assert day["burned"] == 10 * UNIT


def test_an_award_is_paid_30_minutes_past_its_days_end_with_its_top_up_of_new_vouch(ann, bob,
                                                                                    carl):
    v = bob.topic("fred", "US macro series", at=T)
    ask, granted = asked(ann)
    r = carl.sign(1, "FRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 20)
    b = bounty(ann, ask, 100 * UNIT, T + 30)
    events = [v, ask, granted, r, b, award(ann, b, v, 60 * UNIT, T + 40),
              award(ann, b, r, 40 * UNIT, T + 50)]
    for until in (T + DAY // 2, PAID - 1):  # the day so far, then ended: shown, not paid
        so_far = run(events, [(ask, v)], until=until)
        assert not so_far.days[0]["final"] and so_far.earned == {}
        assert paid(so_far.days[0]) == {bob.pubkey: 63 * UNIT, carl.pubkey: 42 * UNIT}
    assert so_far.minted == 5 * UNIT  # into the bank as the day ended
    led = run(events, [(ask, v)], until=PAID)
    day = led.days[0]
    assert day["final"] and day["awarded"] == 100 * UNIT and day["minted"] == 5 * UNIT
    assert day["paid"] == 105 * UNIT and day["replies"] == {carl.pubkey: 42 * UNIT}
    assert [(t["topic"], t["awarded"], t["paid"]) for t in day["topics"]] == [
        ("fred", 60 * UNIT, 63 * UNIT)]
    assert led.balance[bob.pubkey] == 63 * UNIT and led.balance[carl.pubkey] == 42 * UNIT
    assert led.minted == 5 * UNIT and led.minted <= led.burned


def test_paying_oneself_loses_the_fee_less_the_top_up(ann, bob):
    """An identity that puts a bounty and awards it to its own version, or a sock's reply, gets
    back the award and its top-up: less than the bounty and its fee."""
    mine = ann.topic("farm", "my own page", at=T)
    ask, granted = asked(ann)
    sock = bob.sign(1, "great", [["e", ask["id"], "", "root", ann.pubkey]], T + 20)
    for to in (mine, sock):
        b = bounty(ann, ask, 100 * UNIT, T + 30)
        led = run([mine, ask, granted, sock, b, award(ann, b, to, 100 * UNIT, T + 40)],
                  [(ask, mine)], until=PAID)
        back = led.balance[ann.pubkey] + led.balance[bob.pubkey]
        assert back - 110 * UNIT == -(FEE - TOP) * 100 * UNIT == -5 * UNIT


def test_editors_earn_by_the_words_of_the_version_awarded_each_to_the_version_that_first_wrote_it(
        ann, bob, carl, dave):
    """WikiWho's attribution along the fork chain: a word kept earns its first author, a deleted
    word earns no one, a new word its version's author."""
    v1 = ann.topic("fred", "a b c d", at=T)
    v2 = bob.topic("fred", "a b X d", at=T + 1, more=[["e", v1["id"], "", "fork"]])
    v3 = carl.topic("fred", "a X d Y Z", at=T + 2, more=[["e", v2["id"], "", "fork"]])
    copy = dave.topic("fred", "a b c d", at=T + 3)  # no fork named: ann's sentence
    ask, granted = asked(dave)
    b = bounty(dave, ask, 100 * UNIT, T + 30)
    led = run([v1, v2, v3, copy, ask, granted, b, award(dave, b, v3, 100 * UNIT, T + 40)],
              [(ask, v3)])
    w = ledger.World(stored([v1, v2, v3, copy]))
    assert [who for _, who in w.authors(v3)] == [ann.pubkey, bob.pubkey, ann.pubkey,
                                                 carl.pubkey, carl.pubkey]
    assert {who for _, who in w.authors(copy)} == {ann.pubkey}
    assert led.days[0]["topics"][0]["editors"] == {ann.pubkey: 42 * UNIT, carl.pubkey: 42 * UNIT,
                                                   bob.pubkey: 21 * UNIT}


def test_a_copy_shown_by_shares_bought_takes_none_of_its_editors_pay_whatever_fork_it_names(
        ann, bob, carl, dave, erin):
    """WikiWho's sentence step before its token diff: a sentence an earlier version of the topic
    held is that version's, its words as it has them, whatever fork a later one names. So a copy
    of ann's newest version naming no fork, or forking her older one, shown by shares its
    copier bought and awarded, pays its editors' part to ann: carl's one word is carl's, and a
    sentence dated the same second as one holding it is its own (no two take from each
    other)."""
    old = ann.topic("fred", "Daily series by id.", at=T - DAY)
    new = ann.topic("fred", "Daily series by id. A keyless CSV too.", at=T - DAY + 1,
                    more=[["e", old["id"], "", "fork"]])
    copies = {dave: dave.topic("fred", new["content"], at=T),
              carl: carl.topic("fred", new["content"] + " Mine.", at=T,
                               more=[["e", old["id"], "", "fork"]])}
    for copier, copy in copies.items():
        ask, granted = asked(bob)
        b = bounty(bob, ask, 100 * UNIT, T + 30)
        events = [old, new, copy, ask, granted, grant(copier, UNIT, T), buy(copier, "fred", 1),
                  back(copier, copy), b, award(bob, b, copy, 100 * UNIT, T + 40)]
        t = run(events, [(ask, copy)]).days[0]["topics"][0]
        assert set(t["editors"]) == {ann.pubkey} | ({carl.pubkey} if copier is carl else set())
        assert t["holders"] == {copier.pubkey: 31_500_000}  # what its shares bought
    w = ledger.World(stored([old, new, *copies.values()]))
    assert [who for _, who in w.authors(copies[carl])] == [ann.pubkey] * 8 + [carl.pubkey]
    same = erin.topic("fred", "A keyless CSV too.", at=new["created_at"])
    assert {who for _, who in ledger.World(stored([old, new, same])).authors(same)} == {
        erin.pubkey}


def peeled(levels):
    """A page's words and its fork's that share, at each level of patience diff, one word each
    holds once, all the rest behind it: the fork puts a word of its own before each two."""
    t = [f"t{k}" for k in range(levels)]
    was = ["t0", "u"] + [w for k in range(1, levels) for w in (t[k], t[k - 1])] + [t[-1]]
    now = ["n", "t0", "u"] + [w for k in range(1, levels) for w in ("n", t[k], t[k - 1])]
    return was, now + ["n", t[-1], "n"]


def test_a_forks_words_are_matched_to_its_parents_by_patience_diff_and_past_its_levels_are_its_own(
        ann, bob):
    """ECONOMICS.md, "Within an award to a version": of a range of both, the head and the tail
    they share, then the words each holds once, in the order of both, and so of each range
    between two of those; what LEVELS levels leave unmatched is the forking version's."""
    assert sorted(ledger.kept("a b c d".split(), "a b X d".split(), 0)) == [(0, 0), (1, 1), (3, 3)]
    a, b = "x B x".split(), "n x n B n x n".split()
    assert [sorted(ledger.kept(a, b, n)) for n in (0, 1, 2)] == [
        [], [(1, 3)], [(0, 1), (1, 3), (2, 5)]]
    twice, once = "w P w".split(), "n w m".split()  # a word either holds twice matches none
    assert ledger.kept(twice, once) == [] == ledger.kept(once, twice)
    was, now = peeled(ledger.LEVELS + 2)
    v1 = ann.topic("fred", " ".join(was), at=T)
    v2 = bob.topic("fred", " ".join(now), at=T + 1, more=[["e", v1["id"], "", "fork"]])
    assert [who for _, who in ledger.World(stored([v1, v2])).authors(v2)] == [
        bob.pubkey, ann.pubkey, ann.pubkey] * ledger.LEVELS + [bob.pubkey] * 9


class Looked(str):
    """A word that counts each time it is hashed or compared, what a diff's time goes by."""
    n = 0

    def __hash__(self):
        Looked.n += 1
        return str.__hash__(self)

    def __eq__(self, other):
        Looked.n += 1
        return str.__eq__(self, other)


def test_a_forks_words_are_matched_in_time_by_the_words_of_both_whatever_they_hold():
    """OVERVIEW.md, "What the relay takes" (Ledger): twice the words are looked at twice as
    often, not four times, and of each pair kept the two are one word, in the order of both."""
    def looks(a, b):
        a, b = [Looked(w) for w in a], [Looked(w) for w in b]
        Looked.n = 0
        got = sorted(ledger.kept(a, b))
        looked = Looked.n
        assert all(a[i] == b[j] for i, j in got)
        assert all(x[0] < y[0] and x[1] < y[1] for x, y in zip(got, got[1:]))
        return looked

    def one(n):  # one word, the fork's first, middle and last another
        return ["w"] * n, ["x"] + ["w"] * (n // 2) + ["y"] + ["w"] * (n // 2) + ["z"]

    def other(n):  # every other word another
        return [f"w{i}" for i in range(n)], [f"w{i}" if i % 2 else "x" for i in range(n)]

    def turned(n):  # the last word first
        return [f"w{i}" for i in range(n)], [f"w{i}" for i in reversed(range(n))]

    def few(n):  # two words by turns, the fork's two by two
        return ["a", "b"] * n, ["x"] + ["a", "a", "b", "b"] * (n // 2)

    for shape in (one, peeled, other, turned, few):
        assert looks(*shape(600)) <= 2.2 * looks(*shape(300)), shape.__name__


def test_a_version_awarded_twice_is_weighed_once_a_ledger(monkeypatch, ann, bob, dave):
    """OVERVIEW.md, "What the relay takes" (Ledger): a version's words and its links are
    counted once for a ledger, so an award costs nothing by what its version holds."""
    said = bob.sign(1, "I measured 40,000 a second", at=T)
    v = ann.topic("fred", f"a b nostr:{nostr.note(said['id'])}", at=T)
    ask, granted = asked(dave)
    b = bounty(dave, ask, 100 * UNIT, T + 30)
    c = stored([said, v, ask, granted, b, award(dave, b, v, 60 * UNIT, T + 40),
                award(dave, b, v, 40 * UNIT, T + 50)], [(ask, v)])
    decoded, attributed = [], []
    decode, authors = nostr.decode, ledger.World.authors
    monkeypatch.setattr(nostr, "decode", lambda name: decoded.append(name) or decode(name))
    monkeypatch.setattr(ledger.World, "authors",
                        lambda w, v: attributed.append(v["id"]) or authors(w, v))
    t = ledger.state(c, VOUCH.pubkey, T + DAY).days[0]["topics"][0]
    assert (t["editors"], t["talkers"]) == ({ann.pubkey: 84 * UNIT}, {bob.pubkey: 21 * UNIT})
    assert (len(decoded), attributed) == (1, [v["id"]])


def test_talkers_earn_by_the_links_the_version_awarded_makes_to_their_events(ann, bob, carl,
                                                                             dave):
    said = bob.sign(1, "I measured 40,000 a second with 2 KB requests", at=T)
    noted = carl.sign(1111, "Its key is free", [["A", "30818:x:fred"]], at=T)
    lost = carl.sign(1, "never seen by the relay", at=T)
    said_, noted_, lost_ = (f"nostr:{nostr.note(e['id'])}" for e in (said, noted, lost))
    v = ann.topic("fred", f"Bob measured it {said_} and again {said_}; its key {noted_} {lost_}"
                          f" nostr:{nostr.naddr(30818, ann.pubkey, 'x')}", at=T + 1)
    ask, granted = asked(dave)
    b = bounty(dave, ask, 100 * UNIT, T + 30)
    t = run([said, noted, v, ask, granted, b, award(dave, b, v, 100 * UNIT, T + 40)],
            [(ask, v)]).days[0]["topics"][0]
    assert t["talkers"] == {bob.pubkey: 14 * UNIT, carl.pubkey: 7 * UNIT}  # 20% of 105
    assert t["editors"] == {ann.pubkey: 84 * UNIT} and t["holders"] == {}


def test_holders_earn_by_their_shares_over_the_day_before_the_award(ann, bob, carl, dave):
    v = ann.topic("fred", "a b", at=T - DAY)
    noon = T + DAY // 2
    ask, granted = asked(dave, noon)
    b = bounty(dave, ask, 100 * UNIT, noon + 1)
    events = [v, ask, granted, b, *(grant(w, UNIT, T - DAY) for w in (ann, bob, carl)),
              buy(ann, "fred", 1, T - DAY + 2),  # held all the day before the award
              buy(bob, "fred", 1, T),  # held half of it
              buy(carl, "fred", 1, noon + 2),  # bought once the award was known
              award(dave, b, v, 100 * UNIT, noon + 3)]
    led = run(events, [(ask, v)], until=T + 2 * DAY - 1)
    t = led.days[1]["topics"][0]
    held = {ann.pubkey: DAY, bob.pubkey: DAY // 2 + 3, carl.pubkey: 1}  # share-seconds
    holders = {who: 31_500_000 * s // sum(held.values()) for who, s in held.items()}  # 30% of 105
    assert t["holders"] == holders and holders[carl.pubkey] < 400
    assert t["editors"] == {ann.pubkey: 105 * UNIT - sum(holders.values())}


def test_a_ledger_at_a_days_end_keeps_a_day_of_each_holders_history_what_an_award_after_reads(
        ann, bob, carl, dave, erin):
    """An award reads its version's holders over the day before it (Ledger.held), so a ledger
    at a day's last second keeps of each holder's trades in a topic the day's and the last
    before it, what was held as the day began, not every trade: none once nothing is held,
    and the topic none once no one is in it. An award the day after pays the same share-seconds."""
    v, edgar = ann.topic("fred", "a b", at=T), carl.topic("edgar", "filings", at=T)
    ask, granted = asked(erin, day(2, 10))
    b = bounty(erin, ask, 100 * UNIT, day(2, 20))
    churn = [buy(dave, "fred", 1, T + 3600 * k, SELL if k % 2 else BUY) for k in range(1, 23)]
    events = [v, edgar, ask, granted, b, *(grant(w, UNIT) for w in (bob, carl, dave, erin)),
              buy(bob, "fred", 1, T + 10),  # held since, no trade after
              buy(carl, "fred", 1, T + 20), buy(carl, "fred", 1, day(1), SELL),  # none held
              buy(erin, "edgar", 1, T + 50), buy(erin, "edgar", 1, T + 60, SELL),
              buy(dave, "fred", 1, T + 40), *churn,  # a trade an hour, holding 1 at the end
              buy(dave, "fred", 1, day(1, 100)), buy(dave, "fred", 1, day(1, 200), SELL),
              buy(dave, "fred", 1, day(1, 300)), award(erin, b, v, 100 * UNIT, day(2, 100))]

    def history(until):
        led = run(events, [(ask, v)], until=until)
        assert not led.refused
        return led, {d: dict(held) for d, held in led.history.items()}

    assert len(history(day(1) - 1)[1]["fred"][dave.pubkey]) == 23  # day 0's, its first
    assert history(day(2) - 1)[1] == {"fred": {
        bob.pubkey: [(T + 10, 1)],
        dave.pubkey: [(T + 22 * 3600, 1), (day(1, 100), 2), (day(1, 200), 1), (day(1, 300), 2)]}}
    led, held = history(day(3) - 1)
    assert held == {"fred": {bob.pubkey: [(T + 10, 1)], dave.pubkey: [(day(1, 300), 2)]}}
    seconds = {bob.pubkey: DAY, dave.pubkey: 2 * 100 + 1 * 100 + 2 * (DAY - 200)}
    assert led.days[2]["topics"][0]["holders"] == {  # 30% of 105, by share-seconds
        who: 31_500_000 * s // sum(seconds.values()) for who, s in seconds.items()}


def test_a_bounty_is_awarded_by_its_asker_to_replies_and_versions_that_answered(ann, bob, carl):
    v = carl.topic("fred", "x y", at=T)
    other = carl.topic("edgar", "z", at=T)
    ask = ann.ask("which macro data?", T + 10)
    r1 = bob.sign(1, "use FRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 20)
    mine = ann.sign(1, "thanks", [["e", ask["id"], "", "root", ann.pubkey]], T + 30)
    b = bounty(ann, ask, 10 * UNIT, T + 40)
    events = [v, other, ask, r1, mine, grant(ann, 11 * UNIT), b,
              award(ann, b, r1, 4 * UNIT, T + 50), award(ann, b, v, 3 * UNIT, T + 60),
              award(bob, b, r1, UNIT, T + 70), award(ann, b, mine, UNIT, T + 80),
              award(ann, b, other, UNIT, T + 85), award(ann, b, r1, 4 * UNIT, T + 90)]
    led = run(events, [(ask, v)], until=PAID)
    wrong = ("an award goes to a reply to the ask, or a version its answer named, by an e tag"
             " marked award")
    assert [led.refused.get(e["id"]) for e in events[7:]] == [
        None, None, "a bounty is awarded by whoever put it", wrong, wrong,
        "an award is a positive amount, at most the 3 VOUCH left"]
    assert led.earned == {bob.pubkey: 4_200_000, carl.pubkey: 3_150_000}
    assert led.balance[ann.pubkey] == 0 and led.bounties[b["id"]].left == 3 * UNIT
    late = award(ann, b, r1, UNIT, T + 7 * DAY + 40)
    assert run([*events, late], until=T + 8 * DAY).refused[late["id"]].startswith(
        "an award names an open bounty")
    ahead = [bob.sign(1, "and ALFRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 96),
             carl.topic("alfred", "w", at=T + 96)]  # each dated after the award that names it
    early = [award(ann, b, to, UNIT, T + 95) for to in ahead]
    led = run([*events, *ahead, *early], [(ask, v), (ask, ahead[1])])
    assert [led.refused.get(e["id"]) for e in early] == [wrong, wrong]


def test_a_bounty_left_unawarded_is_burned_whole_whatever_its_replies_plus(
        ann, bob, carl, dave, erin):
    """ECONOMICS.md, Bounties: what an asker leaves of its bounty at bounty_days is burned, as
    Stack Overflow's is lost, and no + moves it. Half had gone to the reply whose + carried the
    most stake, not its author's: a key costs nothing, so bob's reply with his other key's
    stake behind its + (dave's here) took it, as it would of every bounty left."""
    ask = ann.ask("which macro data?", T + 10)
    rb = bob.sign(1, "FRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 20)
    rc = carl.sign(1, "ALFRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 30)
    b = bounty(ann, ask, 10 * UNIT, T + 40)
    events = [ask, rb, rc, grant(ann, 11 * UNIT), b,
              *(grant(w, n * UNIT) for w, n in ((dave, 9), (erin, 2))),
              *(stake(w, n * UNIT, T + 45) for w, n in ((dave, 9), (erin, 2))),
              dave.react(rb, at=T + 50), erin.react(rc, at=T + 51)]
    led = run(events, until=7 * DAY + PAID)
    assert led.days[7]["replies"] == {} and led.days[7]["awarded"] == 0
    assert led.days[7]["burned"] == 10 * UNIT and led.burned == 11 * UNIT  # with the fee
    assert led.earned == {} and b["id"] not in led.bounties
    part = award(ann, b, rc, 4 * UNIT, T + 60)
    led = run([*events, part], until=7 * DAY + PAID)
    assert led.days[0]["replies"] == {carl.pubkey: 4_200_000}  # and its 5% top-up
    assert led.days[7]["replies"] == {} and led.days[7]["burned"] == 6 * UNIT


def test_the_ledger_at_a_time_reads_nothing_dated_after_it(ann, bob, carl, dave):
    """ECONOMICS.md, "A day closed": the relay keeps nothing new dated over 15 minutes back, so
    what is kept once a day has closed is dated after its end, and the day's ledger reads none
    of it. A version's pay went to the author of a version it forks, or of a note it cites,
    made first, by its id, and dated and kept a week on."""
    up = bob.topic("fred", "a b c d", at=T + 9 * DAY)
    said = carl.sign(1, "I measured it", at=T + 9 * DAY)
    v = ann.topic("fred", f"a b c d nostr:{nostr.note(said['id'])}", at=T,
                  more=[["e", up["id"], "", "fork"]])
    ask, granted = asked(dave)
    b = bounty(dave, ask, 100 * UNIT, T + 30)
    events = [v, ask, granted, b, award(dave, b, v, 100 * UNIT, T + 40)]
    after = [up, said, bob.topic("fred", "b's own", at=T + 9 * DAY), grant(carl, UNIT, T + 9 * DAY)]
    closed = run(events, [(ask, v)], until=PAID)
    assert closed.days[0]["topics"][0]["editors"] == {ann.pubkey: 105 * UNIT}
    assert closed.days[0]["topics"][0]["talkers"] == {}
    for until in (PAID, T + 10 * DAY):  # as it was paid, and read again days on
        again = run([*events, *after], [(ask, v)], until=until)
        assert again.days[:1] == closed.days[:1] and again.earned == closed.earned
    assert vars(run([*events, *after], [(ask, v)], until=PAID)) == vars(closed)


def test_a_days_pay_is_spent_only_once_nothing_kept_can_move_it(ann, bob, carl, erin):
    """ECONOMICS.md, "A day closed": the relay keeps an event of a day till 15 minutes past its
    end and takes a spend dated 15 minutes ahead, so the day's pay is credited 30 minutes past
    its end (PAID_S), and whenever the relay takes a spend of it, nothing it still keeps moves
    it. A version awarded 2 minutes before a day's end pays bob as its holder, and erin's
    shares bought 3 minutes before that end take part of his pay: paid as the day ended, bob's
    stake of it was taken at once, and erin's buy, kept after, left it a money event the relay
    took and the ledger refuses."""
    end = T + DAY
    v = carl.topic("fred", "US macro series", at=T)
    ask, granted = asked(ann)
    b = bounty(ann, ask, 100 * UNIT, T + 20)
    events = [v, ask, granted, b, grant(bob, UNIT), buy(bob, "fred", 1, T + 5),
              grant(erin, 100 * UNIT), award(ann, b, v, 100 * UNIT, end - 120)]
    moves = [buy(erin, "fred", 100, end - 180)]
    holders = [run([*events, *m], [(ask, v)], end + DAY).days[0]["topics"][0]["holders"]
               for m in ((), moves)]
    pay = holders[0][bob.pubkey]
    assert holders[1][bob.pubkey] < pay
    for now in range(end, end + ledger.PAID_S + 60, 60):  # the relay's clock, each minute
        c = stored(events, [(ask, v)])
        spend = stake(bob, pay, now + nostr.FUTURE_S)  # dated as far ahead as the relay takes
        took = not ledger.refusal(c, spend, VOUCH.pubkey, now)[0]
        kept = [spend] * took + [e for e in moves if not ledger.late(e, now)]
        for e in kept:
            assert store.accept(c, e)[0]
        led = ledger.state(c, VOUCH.pubkey, end + DAY)
        assert not led.refused, f"{now - end} s past the day's end"
        assert took == (now >= end + ledger.TIMELY_S) and led.staked[bob.pubkey] == pay * took
        assert led.days[0]["topics"][0]["holders"] == holders[moves[0] in kept]


def day(n, s=0):
    return T + n * DAY + s


def whole(led):
    """Every field of a ledger, each dict in its order."""
    return led and json.dumps(asdict(led), default=str)


def days_kept(ann, bob, carl, dave, erin):
    """What the carried tests' store keeps, 6 days whose last pay is day 10's: grants (with a
    chain each is refused, and a deposit of funds, each (who, n, at), funds the same), stakes,
    an unstake, shares bought, backed, backed again and sold, a bounty awarded to a version
    and to a reply and its rest burned on day 7, another burned whole on day 9, a withdraw
    (with no chain, refused) and a stake beyond its balance: (its events, two versions of a
    topic, a note the second cites, another topic, two asks and a reply to each, then the
    money; the (ask, version) pairs Vouch's answers named; the money; funds)."""
    v1 = ann.topic("fred", "a b c", at=T)
    said = erin.sign(1, "I measured 40,000 a second", at=T)
    v2 = bob.topic("fred", f"a b X nostr:{nostr.note(said['id'])}", at=T + 1,
                   more=[["e", v1["id"], "", "fork"]])
    edgar = carl.topic("edgar", "filings", at=T)
    ask, ask2 = dave.ask("which macro data?", T + 10), ann.ask("and for filings?", day(2, 10))
    r1 = erin.sign(1, "use FRED", [["e", ask["id"], "", "root", dave.pubkey]], T + 20)
    r2 = bob.sign(1, "EDGAR", [["e", ask2["id"], "", "root", ann.pubkey]], day(2, 20))
    b1, b2 = bounty(dave, ask, 100 * UNIT, T + 30), bounty(ann, ask2, 10 * UNIT, day(2, 40))
    funds = [(dave, 120 * UNIT, T), (carl, 6 * UNIT, T), (erin, UNIT, T + 5),
             (ann, 11 * UNIT, day(2)), (bob, UNIT, day(3))]
    money = [*(grant(*f) for f in funds),
             stake(carl, 5 * UNIT, T + 12), buy(dave, "fred", 3, T + 20), back(dave, v2, T + 21),
             b1, award(dave, b1, v2, 30 * UNIT, T + 40), buy(erin, "fred", 2, day(0, DAY // 2)),
             back(erin, v1, day(0, DAY // 2 + 1)), award(dave, b1, r1, 20 * UNIT, day(1, 100)),
             buy(dave, "fred", 1, day(1, 200), SELL), buy(carl, "edgar", 1, day(1, 300)),
             back(carl, edgar, day(1, 301)), stake(carl, UNIT, day(1, 400), UNSTAKE), b2,
             award(dave, b1, v2, 10 * UNIT, day(2, 50)), buy(bob, "fred", 1, day(3, 5)),
             withdraw(erin, UNIT, "0x" + "ab" * 20, day(3, 50)), back(dave, v1, day(4, 7)),
             stake(bob, 900 * UNIT, day(5))]
    return ([v1, said, v2, edgar, ask, ask2, r1, r2, *money], [(ask, v2)], money, funds)


def test_a_ledger_carried_on_from_a_days_end_is_the_ledger_from_the_first_event(
        monkeypatch, ann, bob, carl, dave, erin):
    """ECONOMICS.md, "A day closed": a closed day's ledger is the same whenever it is computed,
    so the ledger at a day's last second is carried on: the money events and the deposits dated
    after it applied to its own copy, and none before it read again. It is the ledger from the
    first event, every field and the order of each, from each day's end of days_kept's 11
    days, with test VOUCH and with a chain: at that second, at the next, as the day's pay is
    credited, at each later day's end and at the last. The one carried stays as it was, and
    the relay's check of a money event new to it (ledger.refusal) answers the same from it.
    A ledger says whether it carries (Ledger.carries), what compute asks of its caller: of the
    same key, params and contract, at the last second of a day fixed by the relay's clock,
    with a day in it, and no deposit dated in its days read after it."""
    kept, served, money, funds = days_kept(ann, bob, carl, dave, erin)
    v1, _, v2, _, ask, ask2 = kept[:6]
    c = stored(kept, served)
    for chain in (None, on_chain(*funds)):
        def state(until, since=None, chain=chain):
            return ledger.state(c, VOUCH.pubkey, until, PARAMS, chain, since)
        last = state(day(11, ledger.PAID_S))
        assert len(last.refused) == (6 if chain else 2) and last.owed == (
            {"0x" + "ab" * 20: UNIT} if chain else {})
        assert [d["awarded"] // UNIT for d in last.days[-12:]] == [30, 20, 10, *[0] * 9]
        assert [d["burned"] // UNIT for d in last.days[-12:]] == [10, 0, 1, *[0] * 4, 40, 0,
                                                                  10, 0, 0]
        for n in range(12):
            end = day(n)  # of day n - 1, carried as the chain was read by then
            since = state(end - 1, chain=chain and replace(chain, deposits=tuple(
                m for m in chain.deposits if m.at < end)))
            if not since.days:  # before the first money event: nothing to carry on
                assert n == 0
                assert not since.carries(VOUCH.pubkey, PARAMS, chain, end + ledger.TIMELY_S)
                continue
            was = whole(since)
            for until in (end - 1, end, end + ledger.PAID_S - 1, end + ledger.PAID_S,
                          end + DAY // 2, *(day(m) - 1 for m in range(n + 1, 12)),
                          last.until):
                assert whole(state(until, since)) == whole(state(until)), (n, until - end)
            assert whole(since) == was

            def carries(since=since, key=VOUCH.pubkey, params=PARAMS, chain=chain,
                        now=end + ledger.TIMELY_S):
                return since.carries(key, params, chain, now)
            assert carries() is True and carries(now=last.until)
            assert not carries(now=end + ledger.TIMELY_S - 1)  # an event of the day still kept
            assert not carries(key=ann.pubkey) and not carries(params=replace(PARAMS, fee=PARAMS.fee * 2))
            assert not carries(since=replace(since, until=since.until - 1))
            assert not carries(chain=None if chain else on_chain())
            if chain:
                assert not carries(chain=replace(chain, id=1))
                assert not carries(chain=replace(chain, contract='0x' + 'ef' * 20))
                read = since.chain.deposits  # the chain as it was read by the day's end
                for at, ok in ((end - 1, False), (end, True)):  # a deposit read after it
                    assert carries(chain=replace(chain, deposits=(
                        *read, ledger.Deposit(ann.pubkey, UNIT, at)))) is ok
                assert carries(chain=replace(chain, deposits=read[:-1]))  # read by another, before
        now = day(11)  # the relay's clock: day 9 is fixed, and carried
        have = last.balance[dave.pubkey]
        for e, why in ((stake(dave, have, now + 5), None),
                       (stake(dave, have + 1, now + 6), "a stake"),
                       (stake(dave, 1, now + 1), "it would leave a money event already taken")):
            took = ledger.refusal(c, e, VOUCH.pubkey, now, PARAMS, chain, state(day(10) - 1))
            assert (took[0] or "").startswith(why or "") and bool(took[0]) == bool(why)
            assert [took[0], whole(took[1])] == [
                (same := ledger.refusal(c, e, VOUCH.pubkey, now, PARAMS, chain))[0],
                whole(same[1])]
            if not why:
                c.execute("savepoint kept")
                assert store.accept(c, e)[0]
        c.execute("rollback to kept")
    read, event = [], store.event
    monkeypatch.setattr(store, "event", lambda row: read.append(row["id"]) or event(row))
    since = ledger.state(c, VOUCH.pubkey, day(3) - 1)
    (answer,), = c.execute("select answer from answered")  # Vouch's to ask, naming v2
    assert {v1["id"], v2["id"], ask["id"], ask2["id"], answer} < set(read) and len(read) == 28
    del read[:]
    assert ledger.state(c, VOUCH.pubkey, last.until, since=since).days[9]["burned"] == 10 * UNIT
    assert sorted(read) == sorted(e["id"] for e in money if e["created_at"] >= day(3))


@pytest.fixture
def clock(monkeypatch):
    """The relay's clock the test's: the second it reads, in the list given, the ledger's and
    an event's date's with it."""
    now = [0]
    for module in (ledger, nostr, relay):
        monkeypatch.setattr(module, "time", types.SimpleNamespace(
            time=lambda: now[0], monotonic=time.monotonic))
    return now


def test_the_relay_carries_each_ledger_on_from_the_last_day_fixed(
        tmp_path, monkeypatch, clock, ann, bob, carl, dave, erin):
    """OVERVIEW.md, "What the relay takes" (Ledger): the relay holds the ledger at the last
    second of the last day fixed and carries each ledger it computes on from it. A relay on
    days_kept's store, started on day 6, its clock taken to day 10, with test VOUCH and with a
    chain, answers each ledger call and takes or refuses each money event as the ledger from
    the first event does, and reads each money event dated in a day carried once, as it
    starts: a ledger after reads those dated after the last day fixed, and the first one
    wanted once a day more is fixed, a call's or a money event's, those of that day once more,
    two days' when none was wanted for a day. An event of a day is kept till 15 minutes past
    its end, and one whose write is in flight as the day is fixed is in the ledger carried:
    each call that came meanwhile waits for it, and one of them carries the ledger on. A
    relay started again reads each money event once, and those of the day not fixed again. A
    deposit dated in a day carried and read after it, the chain's RPC down past the day's
    end, has the ledger made from the first event again, once, and one dated after it is
    carried on to. A relay whose store holds no money carries nothing till its first day is
    fixed."""
    kept, served, money, funds = days_kept(ann, bob, carl, dave, erin)
    v1, v2 = kept[0], kept[2]
    read, event = [], store.event
    monkeypatch.setattr(store, "event", lambda row: read.append(row["id"]) or event(row))
    # each relay's: its store, the chain as its reader read it, the money events its store
    # keeps, and the last second of the day it last carried
    path, on, mine, had = None, [None], [], [None]

    def after(until, times=1):
        return Counter({e["id"]: times for e in mine if e["created_at"] > until})

    def due(every=False):
        """How many times the relay's next ledger reads each money event: those dated after
        the last day fixed, and when that is a day more than it carried, those dated after
        the one it carried too; every one, made from the first event."""
        fixed = ledger.day_end(clock[0])
        more = after(-1) if every else after(had[0]) if had[0] != fixed else Counter()
        had[0] = fixed
        return after(fixed) + more

    def counted():
        return Counter(i for i in read if i in {e["id"] for e in mine})

    def held(r):
        with db.connect(path) as c:
            return whole(r.held(c))

    def first(until=None):  # the ledger from the first event, at the relay's clock
        with db.connect(path) as c:
            return ledger.state(c, VOUCH.pubkey, until or clock[0], PARAMS, on[0])

    def call(r):
        """A ledger call's ledger, the one from the first event, and those the relay holds at
        the ends of the last day fixed and the day before, as from the first event too but for
        the deposits read since: how many times it read each money event."""
        del read[:]
        led, got = held(r), counted()
        assert led == whole(first())
        end = ledger.day_end(clock[0])
        assert [whole(replace(e, chain=None)) for e in r.ends] == [
            whole(replace(first(until), chain=None)) for until in (end, end - DAY)]
        return got

    def send(r, e):
        """A money event put to the relay, taken or refused as the ledger from the first
        event says: how many times that read each money event."""
        with db.connect(path) as c:
            why = ledger.refusal(c, e, VOUCH.pubkey, clock[0], PARAMS, on[0])[0]
        del read[:]
        ok, said, _ = r._accept(e)
        got = counted()
        assert (ok, said) == (not why, f"invalid: {why}" if why else ""), e
        mine.extend([e] * ok)
        return got

    def spends(r):
        """dave's stakes put to the relay now: all his balance but a VOUCH, taken; one beyond
        what that leaves and one dated before it that would leave it beyond, refused; and
        the first unstaked, taken."""
        now, have, n = clock[0], first().balance[dave.pubkey], len(mine)
        for e in (stake(dave, have - UNIT, now), stake(dave, UNIT + 1, now + 1),
                  stake(dave, UNIT + 1, now - 1), stake(dave, have - UNIT, now + 2, UNSTAKE)):
            assert due() == send(r, e)
        assert len(mine) == n + 2

    for chain in (None, on_chain(*funds)):
        clock[0] = day(6, 3600)
        path, on, mine, had = tmp_path / f"{chain and chain.id}.db", [chain], list(money), [None]
        c = stored(kept, served, path)
        c.commit(), c.close()
        reader = chain and types.SimpleNamespace(read=lambda path: (PARAMS, on[0]))
        del read[:]
        r = relay.Relay(path, VOUCH.secret, reader)
        assert counted() == due(every=True) == after(-1)  # the start's one ledger
        assert due() == call(r) == Counter()
        spends(r)
        clock[0] = day(7, 60)  # day 6 has ended and is not fixed: one dated in it is kept
        assert due() == send(r, back(dave, v1, day(7) - 600))
        spends(r)
        assert due() == call(r) == after(day(6) - 1) and len(mine) == len(money) + 5
        flying = back(dave, v2, day(7) - 1)  # its date checked before day 6 is fixed
        del read[:]
        with r.write() as c:
            clock[0] = day(7, ledger.TIMELY_S)  # day 6 is fixed
            got, calls = [], [threading.Thread(target=lambda: got.append(held(r)))
                              for _ in range(3)]
            for t in calls:
                t.start()
            calls[0].join(0.5)
            assert all(t.is_alive() for t in calls) and not got  # each waits for the write
            assert store.accept(c, flying)[0]
        for t in calls:
            t.join()
        mine.append(flying)
        # carried on once, by the first of them
        assert counted() == after(day(6) - 1) + after(day(7) - 1, 3) and due()
        assert got == [whole(first())] * 3 and "".join(got).count(v2["id"]) == 3
        assert due() == call(r)
        clock[0] = day(7, ledger.PAID_S)  # day 6's pay
        spends(r)
        clock[0] = day(8, ledger.TIMELY_S)  # day 7 is fixed, and a money event is the first
        spends(r)  # to want a ledger
        assert due() == call(r) == after(day(8) - 1) and len(mine) == len(money) + 10
        clock[0] = day(10, 3600)  # no ledger wanted on day 9: days 8 and 9 are fixed
        assert due() == call(r) == after(day(8) - 1)
        assert json.loads(held(r))["days"][-2]["burned"] == 10 * UNIT  # the bounty left, carried
        spends(r)
        if chain:
            was = first().balance[bob.pubkey]
            on[0] = replace(chain, deposits=(
                *chain.deposits, ledger.Deposit(bob.pubkey, 2 * UNIT, day(9, 100))))
            assert due(every=True) == call(r) and due() == call(r)
            on[0] = replace(on[0], deposits=(
                *on[0].deposits, ledger.Deposit(bob.pubkey, UNIT, day(10, 100))))
            assert due() == call(r) and first().balance[bob.pubkey] == was + 3 * UNIT
            assert due() == send(r, stake(bob, was + 3 * UNIT, clock[0]))
            assert mine[-1]["pubkey"] == bob.pubkey
        del read[:]
        again = relay.Relay(path, VOUCH.secret, reader)
        assert counted() == after(-1) + after(day(10) - 1)
        assert held(again) == held(r) == whole(first())
    clock[0] = day(0, 100)
    path, on, mine, had = tmp_path / "new.db", [None], [], [ledger.day_end(clock[0])]
    r = relay.Relay(path, VOUCH.secret)
    assert r._accept(v1)[0]
    for e in (grant(dave, 5 * UNIT, clock[0]), stake(dave, UNIT, clock[0])):
        assert due() == send(r, e)
    assert due() == call(r) == after(-1) and len(mine) == 2
    clock[0] = day(1, ledger.TIMELY_S)  # its first day fixed: made from the first event
    assert due(every=True) == call(r) == after(-1) and due() == call(r) == Counter()
    assert due() == send(r, stake(dave, UNIT, clock[0])) and due() == call(r)


def test_a_days_split_sums_to_its_awards_and_their_top_up(ann, bob, carl, dave):
    said = [w.sign(1, f"{w.name} says", at=T) for w in (bob, carl, dave)]
    v1 = ann.topic("fred", "one two three " + " ".join(f"nostr:{nostr.note(e['id'])}"
                                                       for e in said), at=T)
    v2 = bob.topic("fred", "one two four five", at=T + 5, more=[["e", v1["id"], "", "fork"]])
    v3 = carl.topic("edgar", "six seven", at=T)
    ask, granted = asked(dave, T + 6)
    b = bounty(dave, ask, 100 * UNIT, T + 7)
    events = [*said, v1, v2, v3, ask, granted, b, buy(dave, "fred", 7, T + 50),
              buy(carl, "fred", 3, T + 60), buy(bob, "edgar", 1, T + 70),
              *(grant(w, UNIT) for w in (dave, carl, bob))]
    events += [award(dave, b, v, n * UNIT, T + 100 + i) for i, (v, n) in enumerate(
        ((v1, 33), (v2, 33), (v3, 13)))] + [award(dave, b, v1, 7 * UNIT, T + DAY + 100)]
    led = run(events, [(ask, v1), (ask, v2), (ask, v3)], until=DAY + PAID)
    for split in led.days[:2]:
        assert sum(paid(split).values()) == split["paid"] == split["awarded"] + split["minted"]
        assert split["final"]
    supply = sum(led.balance.values()) + sum(led.staked.values()) + sum(led.reserve.values()) \
        + sum(b.left for b in led.bounties.values())
    assert supply == 113 * UNIT + led.minted - led.burned  # granted, minted, less burned


def test_the_ledger_reads_the_versions_vouchs_answer_named_from_its_q_tags(c, ann, bob):
    """OVERVIEW.md, "Rules for the code": the versions an award may go to are those Vouch's
    answer names by id (NIP-18's q tag), read from the answer, not from the relay's own record
    of what it served, so anyone with the events recomputes the ledger."""
    fred = bob.topic("fred", "US macro series", title="FRED", summary="macro", at=T)
    ask = ann.ask("US macro series", T + 100)
    for e in (fred, grant(ann, 11 * UNIT), ask):
        assert store.accept(c, e)[0]
    kb.answer(c, ask, VOUCH.secret, now=T + 101)
    c.execute("delete from served")
    b = bounty(ann, ask, 10 * UNIT, T + 200)
    for e in (b, award(ann, b, fred, 10 * UNIT, T + 300)):
        assert store.accept(c, e)[0]
    led = ledger.state(c, VOUCH.pubkey, PAID)
    assert not led.refused and led.earned == {bob.pubkey: 10_500_000}


def test_the_ledger_reads_of_a_store_its_money_events_and_what_they_name(monkeypatch, ann, bob,
                                                                         carl, dave, erin):
    """OVERVIEW.md, "What the relay takes" (Ledger): the ledger reads a store's money events
    and, of the rest, what they name, so it is the same ledger, of the same events read whole,
    whether the store keeps 40 identities' versions, notes, comments and reactions that no
    money event names or none, by the same steps of SQLite's VM from 40's as from one's (the
    first puts an entry after the last an index is read to, a step). Whole, it reads the money,
    a bounty's ask, Vouch's answer to it where an award goes to a version, and a version paid
    with the one it forks: a version only backed or bought into, a note only cited and a reply
    to the ask are found by their rows and indexes."""
    whole = []
    event = store.event
    monkeypatch.setattr(store, "event", lambda row: whole.append(row["id"]) or event(row))
    first = ann.topic("fred", "a b c", at=T)
    said = erin.sign(1, "I measured 40,000 a second", at=T)
    paid_ = bob.topic("fred", f"a b X nostr:{nostr.note(said['id'])}", at=T + 1,
                      more=[["e", first["id"], "", "fork"]])
    backed = carl.topic("fred", "carl's take", at=T + 2)
    ask, granted = asked(dave)
    reply = erin.sign(1, "use FRED", [["e", ask["id"], "", "root", dave.pubkey]], T + 20)
    second = dave.ask("and for filings?", T + 11)
    b, expires = bounty(dave, ask, 100 * UNIT, T + 30), bounty(dave, second, 10 * UNIT, T + 31)
    money = [granted, grant(dave, 11 * UNIT, T + 11), grant(carl, UNIT), b, expires,
             buy(carl, "fred", 2, T + 32), back(carl, backed, T + 33),
             award(dave, b, paid_, 60 * UNIT, T + 40), award(dave, b, reply, 40 * UNIT, T + 50)]
    named = [first, said, paid_, backed, ask, reply, second]

    def unnamed(n):
        for who in (Who(f"other {i}") for i in range(n)):
            yield who.topic("fred", "another take", at=T + 100)
            yield who.topic(kb.normalize(f"topic of {who.name}"), "x y z", at=T)
            yield who.sign(1, "a note", at=T)
            yield who.sign(1, "a reply to a note", [["e", said["id"], "", "root"]], T)
            yield who.sign(1111, "a comment", [["A", f"30818:{ann.pubkey}:fred"]], T)
            yield who.react(first, at=T)

    def read(n):
        c = stored([*named, *money, *unnamed(n)], [(ask, paid_)])
        del whole[:]
        steps = []
        c.set_progress_handler(lambda: steps.append(1), 1)
        led = ledger.state(c, VOUCH.pubkey, T + 8 * DAY)
        c.set_progress_handler(None, 1)
        return led, len(steps), set(whole), {a for (a,) in c.execute("select answer from answered")}

    led, _, read_whole, answer = read(0)
    assert not led.refused and led.backs["fred"] == {carl.pubkey: backed["id"]}
    t = led.days[0]["topics"][0]
    assert t["talkers"] == {erin.pubkey: 12_600_000} and set(t["holders"]) == {carl.pubkey}
    assert set(t["editors"]) == {ann.pubkey, bob.pubkey}
    assert led.days[0]["replies"] == {erin.pubkey: 42 * UNIT}
    assert led.days[7]["replies"] == {} and led.days[7]["burned"] == 10 * UNIT  # the one left
    assert read_whole == {e["id"] for e in (*money, paid_, first, ask, second)} | answer
    assert read(40) == read(1) == (led, read(1)[1], read_whole, answer)


def test_a_bountys_replies_are_found_by_their_root_and_none_is_read(monkeypatch, ann, bob, carl,
                                                                    dave, erin):
    """OVERVIEW.md, "What the relay takes" (Ledger): a reply to an ask is a kind 1 note whose
    root the ask is (NIP-10), and the ledger finds a bounty's in the index of the notes by their
    root (db.py), for an award to one: such a read a covering index's entries, no reply read.
    So it is the same ledger, of the same events read whole, the money and the asks, whether 20
    free keys each sent a bountied ask a reply, a note that names it under another root, a
    comment and a reaction that name it, 100 KB each, or none did."""
    whole = []
    event = store.event
    monkeypatch.setattr(store, "event", lambda row: whole.append(row["id"]) or event(row))
    ask, granted = asked(dave)
    second = dave.ask("and for filings?", T + 11)
    awarded = erin.sign(1, "use FRED", [["e", ask["id"], "", "root", dave.pubkey]], T + 20)
    bobs = bob.sign(1, "EDGAR", [["e", second["id"], "", "root", dave.pubkey]], T + 21)
    carls = carl.sign(1, "EDGAR's XBRL facts", [["e", second["id"]]], T + 22)  # the older form
    b, expires = bounty(dave, ask, 100 * UNIT, T + 30), bounty(dave, second, 10 * UNIT, T + 31)
    money = [granted, grant(dave, 11 * UNIT, T + 11), b, expires,
             award(dave, b, awarded, 40 * UNIT, T + 50)]
    named = [ask, second, awarded, bobs, carls]
    fat = "x" * 100_000

    def free_keys(n):
        for who in (Who(f"free key {i}") for i in range(n)):
            reply = who.sign(1, fat, [["e", second["id"], "", "root"]], T + 24)
            yield reply
            yield who.react(reply, at=T + 25)
            yield who.sign(1, fat, [["e", ask["id"], "", "root"]], T + 24)
            yield who.sign(1, fat, [["e", awarded["id"], "", "root"],
                                    ["e", second["id"], "", "reply"]], T + 24)
            yield who.sign(1111, fat, [["e", second["id"]]], T + 24)
            yield who.sign(7, fat, [["e", second["id"]], ["p", dave.pubkey]], T + 24)

    def read(n):
        c = stored([*named, *money, *free_keys(n)])
        del whole[:]
        reads = []
        c.set_trace_callback(reads.append)
        led = ledger.state(c, VOUCH.pubkey, T + 8 * DAY)
        c.set_trace_callback(None)
        plans = [[r["detail"] for r in c.execute(f"explain query plan {sql}")]
                 for sql in reads if "root = " in sql]
        assert len(plans) == 1, reads  # the award's reply
        assert all(any("USING COVERING INDEX events_replies" in p for p in plan)
                   for plan in plans), plans
        return led, set(whole)

    led, read_whole = read(0)
    assert not led.refused and led.days[0]["replies"] == {erin.pubkey: 42 * UNIT}
    assert led.days[7]["replies"] == {}
    assert led.days[7]["burned"] == 70 * UNIT  # what each bounty left
    assert read_whole == {e["id"] for e in (*money, ask, second)}
    assert read(20) == (led, read_whole)


def test_a_money_event_is_small_so_the_ledger_reads_little_of_each(client, ann):
    """OVERVIEW.md, "What the relay takes" (Ledger): the ledger reads each money event kept,
    whole, each time, so the relay takes one of at most ledger.MAX_EVENT bytes as its id hashes
    it, which its kind's tags and no content never pass: the largest they make, a back of a
    topic whose name is 255 bytes, is taken. A back that holds
    content, one long tag or many short ones besides is refused and not kept, where each was
    kept up to a message's 128 KB, and a back needs no VOUCH."""
    import time
    now = int(time.time()) - 60
    named, fred = ann.topic("a" * 255, "a b c", at=now), ann.topic("fred", "a b c", at=now)
    largest = back(ann, named, now + 1)
    assert 700 < len(nostr.serialized(largest)) <= ledger.MAX_EVENT
    for e in (named, fred, largest):
        assert client.publish(e)[2] is True
    for content, more in (("x" * 4000, []), ("", [["t", "x" * 4000]]), ("", [[""]] * 800)):
        fat = ann.sign(BACK, content, more + ledger.backing(fred), now + 2)
        assert len(nostr.serialized(fat)) < 4400
        assert client.publish(fat) == [
            "OK", fat["id"], False, "invalid: a money event is at most 4096 bytes as its id"
                                    " hashes it (NIP-01): its kind's tags, its content empty"]
    assert client.req("s", {"kinds": [BACK]}) == [largest]


def test_the_version_shown_is_the_one_backed_by_the_most_shares_then_the_most_plus(c, ann, bob,
                                                                                  carl, dave):
    a = ann.topic("fred", "FRED macro series rates", title="FRED", at=T)
    b = bob.topic("fred", "FRED macro series, bob's", title="FRED", at=T + 10)
    for e in (a, b, grant(carl, UNIT), grant(dave, UNIT), stake(carl, 1),
              carl.react(a, at=T + 20)):
        assert store.accept(c, e)[0]

    def now(at):
        store.back(c, ledger.state(c, VOUCH.pubkey, at))
        return store.shown(c, "fred")
    assert now(T + 30) == a["id"]  # no shares: the most + (carl's, who has a stake)
    for e in (buy(dave, "fred", 2, T + 40), back(dave, b, T + 41)):
        store.accept(c, e)
    assert now(T + 50) == b["id"]  # dave's 2 shares behind bob's
    for e in (buy(carl, "fred", 3, T + 60), back(carl, a, T + 61)):
        store.accept(c, e)
    assert now(T + 70) == a["id"]
    store.accept(c, buy(carl, "fred", 3, T + 80, SELL))
    assert now(T + 90) == b["id"]
    assert [t["version"] for t in kb.match(c, "FRED macro rates")] == [b["id"]]
    view = kb.topic(c, "fred")
    assert view["shown"]["shares"] == 2 and {v["id"]: v["shares"] for v in view["versions"]} \
        == {a["id"]: 0, b["id"]: 2}


def test_a_ledger_event_is_refused_by_the_relay_when_late_or_beyond_a_balance(client, ann):
    """Checked in its place in the ledger, by time then id: an event dated before one the relay
    took may not leave that one beyond its balance."""
    import time
    now = int(time.time()) - 60
    assert client.publish(grant(ann, UNIT, now))[2] is True
    too_much = stake(ann, 2 * UNIT, now + 1)
    assert client.publish(too_much) == [
        "OK", too_much["id"], False, "invalid: a stake, 2 VOUCH, is more than the balance, 1"]
    late = stake(ann, UNIT, now - 3600)
    assert client.publish(late)[2:] == [False, "invalid: an event new to Vouch is dated within"
                                               " 15 minutes of now"]
    ok = stake(ann, UNIT // 2, now + 2)
    assert client.publish(ok)[2] is True
    first = stake(ann, UNIT // 2 + 1, now + 1)  # before ok: it would leave ok beyond the balance
    assert client.publish(first)[2:] == [False, "invalid: it would leave a money event already"
                                                " taken beyond its balance: date it later"]
    assert client.req("s", {"kinds": [STAKE]}) == [ok]


def test_vouch_comes_in_by_deposit_to_the_contract_and_a_grant_is_refused_with_a_chain(ann, bob):
    v = bob.topic("fred", "US macro series", at=T)
    ask = ann.ask("which macro data?", T + 10)
    b = bounty(ann, ask, 100 * UNIT, T + 10)  # in the deposit's second: the deposit comes first
    g = grant(bob, UNIT, T + 20)
    led = run([v, ask, b, g], [(ask, v)], chain=on_chain((ann, 110 * UNIT, T + 10)))
    assert led.refused == {g["id"]: "VOUCH comes in by deposit to Vouch.sol: test VOUCH is granted"
                                    " only with no chain"}
    assert led.deposited == 110 * UNIT and led.balance[ann.pubkey] == 0
    assert led.burned == 10 * UNIT and led.balance[bob.pubkey] == 0


def test_the_days_start_at_the_first_moves_day_with_a_chain_too_and_the_top_up_is_5_percent(
        ann, bob):
    v = bob.topic("fred", "US macro series", at=T)
    ask = ann.ask("which macro data?", T + 10)
    b = bounty(ann, ask, 100 * UNIT, T + 30)
    events, chain = [v, ask, b, award(ann, b, v, 100 * UNIT, T + 40)], \
        on_chain((ann, 110 * UNIT, T - 2 * DAY))
    led = run(events, [(ask, v)], until=PAID, chain=chain)
    assert [d["day"] for d in led.days] == [D0 - 2, D0 - 1, D0, D0 + 1]
    assert led.minted == 5 * UNIT and led.balance[bob.pubkey] == 105 * UNIT


def test_a_withdraw_moves_vouch_from_a_balance_to_what_its_address_is_owed(ann, bob):
    to = "0x" + "ab" * 20
    events = [withdraw(ann, 4 * UNIT, to, T + 1), withdraw(ann, 3 * UNIT, to.upper(), T + 2),
              withdraw(ann, 5 * UNIT, to, T + 3), withdraw(ann, UNIT, to, T + 4, chain=8453),
              ann.sign(WITHDRAW, "", ledger.staking(UNIT), T + 5), withdraw(bob, UNIT, to, T + 6)]
    led = run(events, chain=on_chain((ann, 10 * UNIT, T)))
    assert led.owed == {to: 7 * UNIT} and led.balance[ann.pubkey] == 3 * UNIT
    named = f"a withdraw names its address by an i tag, ethereum:{CHAIN}:address:<hex, lowercase>" \
        " (NIP-73)"
    assert [led.refused.get(e["id"]) for e in events] == [
        None, None, "a withdraw, 5 VOUCH, is more than the balance, 3", named, named,
        "a withdraw, 1 VOUCH, is more than the balance, 0"]
    led = run(events[:1])
    assert led.refused == {events[0]["id"]: ledger.NO_CHAIN}
    for chain in ("1" * 5000, "\u0663\u0661\u0663\u0663\u0667", f"0{CHAIN}", f"{CHAIN}\n", ""):
        odd = withdraw(ann, UNIT, to, T + 1, chain=chain)  # 5,000 digits: more than int reads
        assert run([odd], chain=on_chain((ann, 10 * UNIT, T))).refused == {odd["id"]: named}


def test_a_money_events_number_is_ascii_digits_alone(ann):
    """An amount or a count of shares in another script's digits, which int reads, is a number
    to no other reader of the events, so none recomputes the ledger with it; a superscript or
    more digits than int reads, it raised on."""
    v = ann.topic("fred", "a b c", at=T)
    assert ledger.amount("1.5") == 1_500_000 and ledger.amount("0" * 15) == 0
    for text in ("\u0663", "1.\u0665", "\uff11", "\u00b2", "1" * 16, "1.0000001", "1\n", "", None):
        assert ledger.amount(text) is None, text
    events = [ann.sign(BUY, "", [["d", "fred"], ["shares", n]], T + 2) for n in (
        "\u00b2", "\u2460", "\u0663", "\uff11", "1" * 16, "1" * 4000, "1" * 5000, "0", "")]
    led = run([v, grant(ann, UNIT), *events, buy(ann, "fred", 3, T + 3)])
    assert led.refused == {e["id"]: "a d tag names the topic, a shares tag how many, a whole"
                           " number of at most 15 digits" for e in events}
    assert led.shares["fred"][ann.pubkey] == 3


# Trials (ECONOMICS.md, "Trials"): a proof is a use report the relay proved, its row of the store
COIN = used.asset(1)  # the chain's coin: the least payment of a trial that names none else
USDC = used.asset(1, "0x" + "ee" * 20)


def trial(who, d, n, reports, at, asset=COIN, least=1):
    return who.sign(TRIAL, "", ledger.trying(d, n, reports, asset, least), at)


def ended(who, t, at):
    return who.sign(END, "", ledger.ending(t), at)


def kept_proofs(c, *proofs):
    """The store's use reports proven, each (who, topic, when the relay proved it, and what was
    paid: an asset and an amount, a coin's 1 where none is given), in the order it proved them
    (db.py, proved)."""
    for who, d, at, *paid in proofs:
        asset, amount = paid or (COIN, 1)
        c.execute("insert into proved (report, topic, pubkey, asset, amount, at) values"
                  " (?, ?, ?, ?, ?, ?)",
                  (f"{len(c.execute('select * from proved').fetchall()) + 1:064x}", d, who.pubkey,
                   asset, str(amount), at))
    return c


def tried(events, proofs=(), until=T + DAY - 1, chain=None):
    """The ledger of events and the proofs the relay kept."""
    return ledger.state(kept_proofs(stored(events), *proofs), VOUCH.pubkey, until, PARAMS, chain)


def test_a_trial_holds_its_refunds_from_its_funders_balance_and_takes_no_fee(ann):
    v = ann.topic("fred", "a b c", at=T)
    t = trial(ann, "fred", 2 * UNIT, 3, T + 5)
    led = tried([v, grant(ann, 10 * UNIT), t])
    assert not led.refused and led.balance[ann.pubkey] == 4 * UNIT
    assert led.burned == led.minted == 0
    (open_,) = led.trials["fred"].values()
    assert (open_.by, open_.n, open_.left) == (ann.pubkey, 2 * UNIT, 3)


def test_a_trial_is_refused_beyond_its_balance_or_its_bounds(ann, bob):
    v = ann.topic("fred", "a b c", at=T)
    most = PARAMS.trial_reports
    bad = {"a trial of no topic": trial(ann, "nothing", UNIT, 1, T + 1),
           "beyond its balance": trial(ann, "fred", 6 * UNIT, 2, T + 2),
           "no refunds": ann.sign(TRIAL, "", [["d", "fred"], ["amount", "1"], ["reports", "0"]],
                                  T + 3),
           "too many refunds": trial(ann, "fred", 1, most + 1, T + 4),
           "not whole": ann.sign(TRIAL, "", [["d", "fred"], ["amount", "1"], ["reports", "1.5"]],
                                 T + 5),
           "no amount": ann.sign(TRIAL, "", [["d", "fred"], ["reports", "1"]], T + 6),
           "holding under the least": trial(ann, "fred", PARAMS.trial_least // 2, 1, T + 7)}
    led = tried([v, grant(ann, 10 * UNIT), *bad.values()])
    assert set(led.refused) == {e["id"] for e in bad.values()}
    assert led.refused[bad["beyond its balance"]["id"]].startswith("a trial of 2 refunds")
    assert led.balance[ann.pubkey] == 10 * UNIT and not led.trials
    held = trial(ann, "fred", PARAMS.trial_least, 1, T + 8)  # exactly the least
    assert not tried([v, grant(ann, 10 * UNIT), held]).refused


def test_a_topic_holds_at_most_16_open_trials(ann):
    v = ann.topic("fred", "a b c", at=T)
    trials = [trial(ann, "fred", UNIT, 1, T + 10 + i) for i in range(PARAMS.trials + 1)]
    led = tried([v, grant(ann, 100 * UNIT), *trials])
    assert list(led.refused) == [trials[-1]["id"]] and len(led.trials["fred"]) == PARAMS.trials
    first = ended(ann, trials[0], T + 100)  # one ended, another may be put
    again = trial(ann, "fred", UNIT, 1, T + 101)
    led = tried([v, grant(ann, 100 * UNIT), *trials[:-1], first, again])
    assert not led.refused


def test_a_proof_refunds_its_reporter_once_a_trial_whatever_the_report_says(ann, bob, carl, dave):
    """The first `reports` identities proven after the trial, each once: a second proof of an
    identity and a proof once the refunds are paid refund nothing; nothing is minted or
    burned."""
    v = ann.topic("fred", "a b c", at=T)
    t = trial(ann, "fred", 2 * UNIT, 2, T + 5)
    led = tried([v, grant(ann, 4 * UNIT), t],
                [(bob, "fred", T + 10), (bob, "fred", T + 11), (carl, "fred", T + 12),
                 (dave, "fred", T + 13)])
    assert not led.refused
    assert led.balance[bob.pubkey] == led.balance[carl.pubkey] == 2 * UNIT
    assert led.balance[dave.pubkey] == 0 and led.balance[ann.pubkey] == 0
    assert not led.trials  # done
    assert led.minted == led.burned == 0 and led.earned == {}
    assert sum(led.balance.values()) == 4 * UNIT  # what the funder was granted


def test_a_proof_pays_a_trial_only_once_it_is_dated_after_it(ann, bob):
    v = ann.topic("fred", "a b c", at=T)
    other = ann.topic("barney", "x y z", at=T)
    t = trial(ann, "fred", UNIT, 1, T + 20)
    led = tried([v, other, grant(ann, UNIT), t],
                [(bob, "fred", T + 19), (bob, "barney", T + 30)])
    assert led.balance[bob.pubkey] == 0  # before the trial, and on another topic
    led = tried([v, grant(ann, UNIT), t], [(bob, "fred", T + 20)])  # its second, its events after
    assert led.balance[bob.pubkey] == 0
    led = tried([v, grant(ann, UNIT), t], [(bob, "fred", T + 21)])
    assert led.balance[bob.pubkey] == UNIT


def test_a_proof_earns_one_refund_from_the_oldest_open_trial_whose_least_it_meets(ann, bob, carl):
    v = ann.topic("fred", "a b c", at=T)
    one, two = trial(ann, "fred", UNIT, 1, T + 5, least=5), trial(bob, "fred", 3 * UNIT, 2, T + 6)
    base = [v, grant(ann, UNIT), grant(bob, 6 * UNIT), one, two]
    led = tried(base, [(carl, "fred", T + 10, COIN, 5), (carl, "fred", T + 11, COIN, 5)])
    assert not led.refused and led.balance[carl.pubkey] == UNIT + 3 * UNIT  # one's, then two's
    assert [t.left for t in led.trials["fred"].values()] == [1]  # one done, two has a refund left
    led = tried(base, [(carl, "fred", T + 10, COIN, 4)])  # under one's least: two's
    assert led.balance[carl.pubkey] == 3 * UNIT
    assert [t.left for t in led.trials["fred"].values()] == [1, 1]
    led = tried(base, [(carl, "fred", T + 10, COIN, 9), (bob, "fred", T + 11, COIN, 9)])
    assert led.balance[carl.pubkey] == UNIT and led.balance[bob.pubkey] == 3 * UNIT
    assert [t.left for t in led.trials["fred"].values()] == [1]  # each proof paid one trial only


def test_a_proof_under_the_least_or_in_another_asset_or_of_a_call_alone_refunds_nothing(
        ann, bob, carl, dave, erin):
    v = ann.topic("fred", "a b c", at=T)
    t = trial(ann, "fred", UNIT, 5, T + 5, USDC, 100)
    led = tried([v, grant(ann, 5 * UNIT), t],
                [(bob, "fred", T + 10, USDC, 99), (carl, "fred", T + 11, COIN, 10**30),
                 (dave, "fred", T + 12, None, 0), (bob, "fred", T + 13), (erin, "fred", T + 14, USDC,
                                                                          100)])
    assert not led.refused
    assert [led.balance[w.pubkey] for w in (bob, carl, dave, erin)] == [0, 0, 0, UNIT]
    assert [t.left for t in led.trials["fred"].values()] == [4]


def test_a_trial_names_the_least_payment_that_earns_a_refund_an_asset_and_an_amount_above_zero(
        ann):
    v = ann.topic("fred", "a b c", at=T)
    def bad(*tags, at):
        return ann.sign(TRIAL, "", [["d", "fred"], ["amount", "1"], ["reports", "1"], *tags], at)
    cases = {"none": bad(at=T + 1), "no amount": bad(["least", COIN], at=T + 2),
             "zero": bad(["least", COIN, "0"], at=T + 3),
             "not whole": bad(["least", COIN, "1.5"], at=T + 4),
             "too many digits": bad(["least", COIN, "1" * 79], at=T + 5),
             "no asset": bad(["least", "", "1"], at=T + 6),
             "not an asset": bad(["least", "ethereum:1:address:0x12", "1"], at=T + 7),
             "an uppercase token": bad(["least", USDC.replace("e", "E"), "1"], at=T + 8),
             "extra": bad(["least", COIN, "1", "x"], at=T + 9)}
    led = tried([v, grant(ann, 10 * UNIT), *cases.values()])
    assert set(led.refused) == {e["id"] for e in cases.values()} and not led.trials
    for e in (trial(ann, "fred", UNIT, 1, T + 20, USDC, 10**77), trial(ann, "fred", UNIT, 1, T + 21)):
        assert not tried([v, grant(ann, UNIT), e]).refused


def test_a_topics_builders_own_trials_are_taken_past_the_16_a_topic_holds(ann, bob, carl):
    """A builder is an identity whose proven domain its version's URLs are on: it holds up to
    16 trials of its own on a topic whatever the strangers hold, and the strangers hold 16."""
    v = ann.topic("fred", "see https://fred.example/x", at=T)
    c = stored([v, grant(ann, 100 * UNIT), grant(bob, 100 * UNIT), grant(carl, 100 * UNIT)])
    c.execute("insert into nip05 (pubkey, domain, verified) values (?, 'fred.example', 1)",
              (ann.pubkey,))
    strangers = [trial(bob, "fred", UNIT, 1, T + 10 + i) for i in range(PARAMS.trials + 1)]
    own = [trial(ann, "fred", UNIT, 1, T + 100 + i) for i in range(PARAMS.trials + 1)]
    after = trial(carl, "fred", UNIT, 1, T + 200)
    for e in (*strangers, *own, after):
        store.accept(c, e)
    led = ledger.state(c, VOUCH.pubkey, T + DAY - 1, PARAMS)
    assert set(led.refused) == {strangers[-1]["id"], own[-1]["id"], after["id"]}
    assert len(led.trials["fred"]) == 2 * PARAMS.trials
    assert "of its builders' own" in led.refused[own[-1]["id"]]
    assert "but its builders'" in led.refused[after["id"]]


def test_an_end_returns_what_is_left_past_the_ends_date_and_refunds_a_proof_dated_before_it(
        ann, bob, carl):
    v = ann.topic("fred", "a b c", at=T)
    t = trial(ann, "fred", 2 * UNIT, 5, T + 5)
    e = ended(ann, t, T + 100)
    base = [v, grant(ann, 10 * UNIT), t, e]
    proofs = [(bob, "fred", T + 50), (carl, "fred", T + 100), (carl, "fred", T + 101)]
    for until, back in ((T + 100 + ledger.PAID_S - 1, 0), (T + 100 + ledger.PAID_S, 6 * UNIT)):
        led = tried(base, proofs, until)
        assert not led.refused and led.balance[ann.pubkey] == back
        assert led.balance[bob.pubkey] == 2 * UNIT
        assert not led.trials
    led = tried(base, [(bob, "fred", T + 50), (carl, "fred", T + 101)], T + DAY - 1)
    assert led.balance[carl.pubkey] == 0  # the proof of a trial ended
    assert led.balance[ann.pubkey] == 8 * UNIT  # 10 less the 2 refunded to bob


def test_an_end_is_refused_by_all_but_its_funder_and_of_a_trial_done_or_ended(ann, bob, carl):
    v = ann.topic("fred", "a b c", at=T)
    t = trial(ann, "fred", UNIT, 1, T + 5)
    wrong = [ended(bob, t, T + 10), bob.sign(END, "", [["d", "fred"], ["e", "0" * 64]], T + 11),
             ann.sign(END, "", [["d", "barney"], ["e", t["id"]]], T + 12),
             ann.sign(END, "", [["e", t["id"]]], T + 13)]
    done = ended(ann, t, T + 60)
    led = tried([v, grant(ann, UNIT), t, *wrong, done], [(carl, "fred", T + 50)])
    assert set(led.refused) == {e["id"] for e in (*wrong, done)}
    twice = trial(ann, "fred", UNIT, 2, T + 70)
    led = tried([v, grant(ann, 5 * UNIT), twice, (e := ended(ann, twice, T + 80)),
                 (again := ended(ann, twice, T + 81))])
    assert led.refused == {again["id"]: led.refused[again["id"]]} and e["id"] not in led.refused


def test_a_remainder_is_spent_only_once_every_proof_that_could_lessen_it_is_kept(ann, bob):
    """The relay keeps a proof dated when it kept it, and takes an event dated up to 15 minutes
    ahead (ECONOMICS.md, "A day closed"): a proof that refunds is dated at or before an end's
    date, so it is kept by the clock's reaching that date, and the remainder returns 30 minutes
    past it, when the relay first takes a spend of it, 15 minutes later still."""
    v = ann.topic("fred", "a b c", at=T)
    t = trial(ann, "fred", 2 * UNIT, 5, T + 5)
    now = T + 1000
    e = ended(ann, t, now + nostr.FUTURE_S)  # dated as far ahead as the relay takes
    c = stored([v, grant(ann, 10 * UNIT), t])
    assert store.accept(c, e)[0]
    first = None
    for clock in range(now, now + 3600, 60):
        spend = stake(ann, 10 * UNIT, clock + nostr.FUTURE_S)  # all of what the funder holds
        if not ledger.refusal(c, spend, VOUCH.pubkey, clock)[0]:
            first = clock
            break
    assert first is not None and first > e["created_at"]
    kept_proofs(c, (bob, "fred", e["created_at"]))  # the last a proof dated at the end can be
    led = ledger.state(c, VOUCH.pubkey, first + ledger.TIMELY_S)
    assert not led.refused and led.balance[ann.pubkey] == 8 * UNIT
    assert led.balance[bob.pubkey] == 2 * UNIT


def test_a_closed_day_is_the_same_whenever_it_is_computed_with_trials_and_proofs(ann, bob, carl):
    """ECONOMICS.md, "A day closed": the proofs the relay keeps are read as a deposit is, so
    the ledger at a day's last second carried on is the ledger from the first, and a proof kept
    after it is dated after it."""
    v = ann.topic("fred", "a b c", at=T)
    t = trial(ann, "fred", UNIT, 3, T + 5)
    events = [v, grant(ann, 10 * UNIT), t, ended(ann, t, day(2, 100))]
    proofs = [(bob, "fred", T + 10), (carl, "fred", day(1, 50))]
    c = kept_proofs(stored(events), *proofs)
    for n in range(1, 5):
        since = ledger.state(c, VOUCH.pubkey, day(n) - 1)
        for until in (day(n) - 1, day(n), day(n) + ledger.PAID_S, day(5) - 1):
            assert whole(ledger.state(c, VOUCH.pubkey, until, PARAMS, None, since)) == whole(
                ledger.state(c, VOUCH.pubkey, until)), (n, until)
    last = ledger.state(c, VOUCH.pubkey, day(5))
    assert not last.refused and last.balance == {
        ann.pubkey: 8 * UNIT, bob.pubkey: UNIT, carl.pubkey: UNIT} and not last.returns
    since = ledger.state(c, VOUCH.pubkey, day(1) - 1)  # it reads the proofs dated after it alone
    assert [p.identity for p in ledger.World(c, since).proofs()] == [carl.pubkey]
    assert [p.identity for p in ledger.World(c).proofs()] == [bob.pubkey, carl.pubkey]
    twice = [ledger.state(c, VOUCH.pubkey, day(3, 7)) for _ in range(2)]
    assert whole(twice[0]) == whole(twice[1])


def test_proofs_are_read_only_where_a_trial_is_among_the_money_events(monkeypatch, ann, bob):
    v = ann.topic("fred", "a b c", at=T)
    read = []
    proofs = ledger.World.proofs
    monkeypatch.setattr(ledger.World, "proofs", lambda self: read.append(1) or proofs(self))
    c = kept_proofs(stored([v, grant(ann, 2 * UNIT)]), (bob, "fred", T + 10))
    ledger.state(c, VOUCH.pubkey, T + DAY - 1)
    assert not read
    assert store.accept(c, trial(ann, "fred", UNIT, 1, T + 5))[0]
    assert ledger.state(c, VOUCH.pubkey, T + DAY - 1).balance[bob.pubkey] == UNIT and read
