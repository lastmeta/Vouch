"""The incentive ledger (ECONOMICS.md): test VOUCH, stakes, shares on the bonding curve, the
version shown by shares, bounties, and each day's split, from the events and the reads alone."""
import pytest

from vouch import kb, ledger, nostr, store
from vouch.ledger import (AWARD, BACK, BOUNTY, BUY, DAY, GRANT, PARAMS, SELL, STAKE, UNIT, UNSTAKE,
                          Read)
from conftest import VOUCH

T = 1_700_006_400  # a UTC midnight: day 0 of these tests
D0 = T // DAY
P = PARAMS.share_price
RS = PARAMS.reader_stake
E = PARAMS.emission


def grant(to, n, at=T):
    return VOUCH.sign(GRANT, "", ledger.granting(to.pubkey, n), at)


def stake(who, n, at=T + 1, kind=STAKE):
    return who.sign(kind, "", ledger.staking(n), at)


def buy(who, d, n, at=T + 2, kind=BUY):
    return who.sign(kind, "", ledger.trading(d, n), at)


def back(who, version, at=T + 3):
    return who.sign(BACK, "", ledger.backing(version), at)


def run(events, reads=(), until=T + DAY - 1):
    return ledger.compute(events, list(reads), VOUCH.pubkey, until)


def read(who, ask, version, at):
    return Read(at, who.pubkey, ask, nostr.tag(version, "d"), version["id"])


def paid(split):
    """Each identity's pay in a day's split, all roles and topics summed."""
    out = {}
    for t in split["topics"]:
        for role in ("editors", "talkers", "holders"):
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
              buy(ann, "fred", 10, T + 3), ann.sign(BOUNTY, "", ledger.offering(
                  ann.ask("x", T), UNIT), T + 4), stake(ann, 1, T + 5, UNSTAKE),
              ann.sign(GRANT, "", ledger.granting(ann.pubkey, UNIT), T + 6),
              buy(bob, "nothing", 1, T + 7)]
    led = run([*events, ann.ask("x", T)])
    why = {e["id"]: led.refused.get(e["id"]) for e in events}
    assert why[events[2]["id"]] == "a stake, 2 VOUCH, is more than the balance, 1"
    assert why[events[3]["id"]] == "a buy of 20 shares, 2.1 VOUCH, is more than the balance, 1"
    assert why[events[4]["id"]] is None  # 10 shares, 0.55
    assert why[events[5]["id"]] == "a bounty, 1 VOUCH, is more than the balance, 0.45"
    assert why[events[6]["id"]] == "an unstake, 0.000001 VOUCH, is more than the stake, 0"
    assert why[events[7]["id"]] == "only Vouch's key grants test VOUCH"
    assert why[events[8]["id"]] == "no topic 'nothing' yet"
    assert led.balance[ann.pubkey] == UNIT - 55 * P and led.staked[ann.pubkey] == 0


def test_use_counts_staked_readers_one_unit_a_day_split_evenly_over_the_topics_named(ann, bob,
                                                                                    carl, dave):
    fred, edgar = ann.topic("fred", "f", at=T), ann.topic("edgar", "e", at=T)
    noon = T + DAY // 2
    events = [fred, edgar, *(grant(w, RS) for w in (ann, bob, carl, dave)), stake(ann, RS, T + 1),
              stake(bob, RS - 1, T + 1), stake(carl, RS, noon), stake(dave, RS, T + 1),
              stake(dave, RS, noon + 7200, UNSTAKE)]
    reads = [read(ann, "a1", fred, T + 100), read(ann, "a2", fred, T + 200),
             read(ann, "a2", edgar, T + 200), read(ann, "a3", edgar, T + 300),  # ann: one unit
             read(bob, "b1", fred, T + 100),  # below reader_stake
             read(carl, "c1", fred, noon - 60),  # before carl staked
             read(carl, "c2", edgar, noon + 60),
             read(dave, "d1", fred, noon)]  # dave unstaked before the day ended
    split = run(events, reads).days[0]
    assert split["readers"] == 2 and split["use"] == 2
    assert {t["topic"]: t["use"] for t in split["topics"]} == {"edgar": 1.5, "fred": 0.5}
    assert {t["topic"]: t["pool"] for t in split["topics"]} == {"edgar": 3 * E // 4,
                                                                "fred": E // 4}
    unstaked = run([e for e in events if e["kind"] != UNSTAKE], reads).days[0]
    assert unstaked["readers"] == 3 and unstaked["use"] == 3


def test_editors_earn_by_the_words_of_the_shown_version_each_to_the_version_that_first_wrote_it(
        ann, bob, carl, dave):
    """WikiWho's attribution along the fork chain: a word kept earns its first author, a deleted
    word earns no one, a new word its version's author."""
    v1 = ann.topic("fred", "a b c d", at=T)
    v2 = bob.topic("fred", "a b X d", at=T + 1, more=[["e", v1["id"], "", "fork"]])
    v3 = carl.topic("fred", "a X d Y Z", at=T + 2, more=[["e", v2["id"], "", "fork"]])
    copy = dave.topic("fred", "a b c d", at=T + 3)  # no fork named: its words are its own
    led = run([v1, v2, v3, copy, grant(ann, RS), stake(ann, RS)],
              [read(ann, "a1", v3, T + 100)])
    w = ledger.World([v1, v2, v3, copy], [])
    assert [who for _, who in w.authors(v3)] == [ann.pubkey, bob.pubkey, ann.pubkey,
                                                 carl.pubkey, carl.pubkey]
    assert {who for _, who in w.authors(copy)} == {dave.pubkey}
    split = led.days[0]
    assert split["topics"][0]["editors"] == {ann.pubkey: 2 * E // 5, carl.pubkey: 2 * E // 5,
                                             bob.pubkey: E // 5}
    assert paid(split) == {ann.pubkey: 400 * UNIT, carl.pubkey: 400 * UNIT,
                           bob.pubkey: 200 * UNIT}


def test_talkers_earn_by_the_links_the_shown_version_makes_to_their_events(ann, bob, carl):
    said = bob.sign(1, "I measured 40,000 a second with 2 KB requests", at=T)
    noted = carl.sign(1111, "Its key is free", [["A", "30818:x:fred"]], at=T)
    lost = carl.sign(1, "never seen by the relay", at=T)
    said_, noted_, lost_ = (f"nostr:{nostr.note(e['id'])}" for e in (said, noted, lost))
    v = ann.topic("fred", f"Bob measured it {said_} and again {said_}; its key {noted_} {lost_}"
                          f" nostr:{nostr.naddr(30818, ann.pubkey, 'x')}", at=T + 1)
    split = run([said, noted, v, grant(ann, RS), stake(ann, RS)],
                [read(ann, "a", v, T + 100)]).days[0]
    t = split["topics"][0]
    talkers = E // 5
    assert t["talkers"] == {bob.pubkey: talkers * 2 // 3, carl.pubkey: talkers // 3}
    assert t["editors"] == {ann.pubkey: E - talkers} and t["holders"] == {}
    assert split["paid"] + split["carry"] == split["pool"] and split["carry"] == 1


def test_holders_earn_by_their_shares_over_the_day(ann, bob):
    v = ann.topic("fred", "a b", at=T - DAY)
    events = [v, grant(ann, RS + UNIT, T - DAY), grant(bob, UNIT, T - DAY),
              stake(ann, RS, T - DAY + 1), buy(ann, "fred", 1, T - DAY + 2),
              buy(bob, "fred", 1, T + DAY // 2)]
    led = run(events, [read(ann, "a", v, T + 100)])
    t = led.days[1]["topics"][0]
    holders = 2 * E * 3 // 10
    assert t["holders"] == {ann.pubkey: holders * 2 // 3, bob.pubkey: holders // 3}
    assert t["editors"] == {ann.pubkey: 2 * E - holders}
    assert led.days[0]["paid"] == 0 and led.days[0]["carry"] == E  # no use: the pool carries
    assert led.days[1]["pool"] == 2 * E and led.days[1]["carried"] == E


def test_a_days_split_sums_to_its_pool_and_is_paid_when_the_day_ends(ann, bob, carl, dave):
    said = [w.sign(1, f"{w.name} says", at=T) for w in (bob, carl, dave)]
    v1 = ann.topic("fred", "one two three " + " ".join(f"nostr:{nostr.note(e['id'])}"
                                                       for e in said), at=T)
    v2 = bob.topic("fred", "one two four five", at=T + 5, more=[["e", v1["id"], "", "fork"]])
    v3 = carl.topic("edgar", "six seven", at=T)
    events = [*said, v1, v2, v3, *(grant(w, RS + 7 * UNIT) for w in (ann, bob, carl, dave)),
              *(stake(w, RS) for w in (ann, bob, carl)), buy(dave, "fred", 7, T + 50),
              buy(carl, "fred", 3, T + 60), buy(bob, "edgar", 1, T + 70)]
    reads = [read(ann, "a", v1, T + 100), read(bob, "b", v2, T + 200),
             read(carl, "c", v2, T + 300), read(carl, "c", v3, T + 300),
             read(ann, "d", v3, T + DAY + 100)]
    led = run(events, reads, until=T + 2 * DAY - 1)
    for split in led.days:
        assert sum(paid(split).values()) == split["paid"]
        assert split["paid"] + split["carry"] == split["pool"]
        assert 0 <= split["carry"] < 20
        assert split["final"]
    assert led.days[1]["carried"] == led.days[0]["carry"]
    assert led.earned[dave.pubkey] == paid(led.days[0])[dave.pubkey]  # a holder, the first day's
    so_far = run(events, reads, until=T + DAY // 2)
    assert not so_far.days[0]["final"] and so_far.earned == {}  # paid when the day ends


def test_the_version_shown_is_the_one_backed_by_the_most_shares_then_the_most_plus(c, ann, bob,
                                                                                  carl, dave):
    a = ann.topic("fred", "FRED macro series rates", title="FRED", at=T)
    b = bob.topic("fred", "FRED macro series, bob's", title="FRED", at=T + 10)
    for e in (a, b, grant(carl, UNIT), grant(dave, UNIT), carl.react(a, at=T + 20)):
        assert store.accept(c, e)[0]

    def now(at):
        return kb.shown(c, "fred", ledger.state(c, VOUCH.pubkey, at))["id"]
    assert now(T + 30) == a["id"]  # no shares: the most + (carl's)
    for e in (buy(dave, "fred", 2, T + 40), back(dave, b, T + 41)):
        store.accept(c, e)
    assert now(T + 50) == b["id"]  # dave's 2 shares behind bob's
    for e in (buy(carl, "fred", 3, T + 60), back(carl, a, T + 61)):
        store.accept(c, e)
    assert now(T + 70) == a["id"]
    store.accept(c, buy(carl, "fred", 3, T + 80, SELL))
    assert now(T + 90) == b["id"]
    held = ledger.state(c, VOUCH.pubkey, T + 90)
    assert [t["version"] for t in kb.match(c, "FRED macro rates", held)] == [b["id"]]
    view = kb.topic(c, "fred", held)
    assert view["shown"]["shares"] == 2 and {v["id"]: v["shares"] for v in view["versions"]} \
        == {a["id"]: 0, b["id"]: 2}


def test_a_bounty_is_awarded_by_its_asker_to_replies_and_versions_that_answered(ann, bob, carl):
    v = carl.topic("fred", "x y", at=T)
    ask = ann.ask("which macro data?", T + 10)
    r1 = bob.sign(1, "use FRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 20)
    mine = ann.sign(1, "thanks", [["e", ask["id"], "", "root", ann.pubkey]], T + 30)
    b = ann.sign(BOUNTY, "", ledger.offering(ask, 10 * UNIT), T + 40)

    def award(to, n, at, by=ann):
        return by.sign(AWARD, "", ledger.awarding(b, to, n), at)
    events = [v, ask, r1, mine, grant(ann, 10 * UNIT), b, award(r1, 4 * UNIT, T + 50),
              award(v, 3 * UNIT, T + 60), award(r1, UNIT, T + 70, by=bob),
              award(mine, UNIT, T + 80), award(r1, 4 * UNIT, T + 90)]
    led = run(events, [Read(T + 11, ann.pubkey, ask["id"], "fred", v["id"])])
    assert [led.refused.get(e["id"]) for e in events[6:]] == [
        None, None, "a bounty is awarded by whoever put it",
        "an award goes to a reply to the ask, or a version its answer named, by an e tag marked"
        " award", "an award is a positive amount, at most the 3 VOUCH left"]
    assert led.balance[bob.pubkey] == 4 * UNIT and led.balance[carl.pubkey] == 3 * UNIT
    assert led.balance[ann.pubkey] == 0 and led.bounties[b["id"]].left == 3 * UNIT
    late = award(r1, UNIT, T + 7 * DAY + 40)
    assert run([*events, late], until=T + 8 * DAY).refused[late["id"]].startswith(
        "an award names an open bounty")


def test_a_bounty_left_unawarded_goes_half_to_the_reply_most_staked_identities_backed(ann, bob,
                                                                                      carl, dave,
                                                                                      erin):
    ask = ann.ask("which macro data?", T + 10)
    rb = bob.sign(1, "FRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 20)
    rc = carl.sign(1, "ALFRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 30)
    b = ann.sign(BOUNTY, "", ledger.offering(ask, 10 * UNIT), T + 40)
    events = [ask, rb, rc, grant(ann, 10 * UNIT), grant(dave, RS), stake(dave, RS), b,
              dave.react(rc, at=T + 50), erin.react(rb, at=T + 60), erin.react(rb, at=T + 61)]
    led = run(events, until=T + 8 * DAY - 1)
    assert led.balance[carl.pubkey] == 5 * UNIT and led.balance[bob.pubkey] == 0
    assert led.days[7]["fees"] == 5 * UNIT and led.days[7]["pool"] == 8 * E + 5 * UNIT
    assert b["id"] not in led.bounties
    nobody = run([e for e in events if e["kind"] != 7], until=T + 8 * DAY - 1)
    assert nobody.days[7]["fees"] == 10 * UNIT and nobody.earned == {}


def test_the_ledger_of_a_store_counts_the_reads_vouchs_answers_served(c, ann, bob):
    fred = bob.topic("fred", "US macro series", title="FRED", summary="macro", at=T)
    ask = ann.ask("US macro series", T + 100)
    for e in (fred, grant(ann, RS), stake(ann, RS, T + 50), ask):
        assert store.accept(c, e)[0]
    answer = kb.answer(c, ask, VOUCH.secret, now=T + 101)
    assert answer["created_at"] == T + 101
    led = ledger.state(c, VOUCH.pubkey, T + DAY)
    assert led.days[0]["use"] == 1 and led.earned == {bob.pubkey: E}
    assert ledger.day_of(T + DAY) == D0 + 1 and led.days[1]["use"] == 0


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
    assert client.publish(late)[2:] == [False, "invalid: a money event is dated within 15"
                                               " minutes of now"]
    ok = stake(ann, UNIT // 2, now + 2)
    assert client.publish(ok)[2] is True
    first = stake(ann, UNIT // 2 + 1, now + 1)  # before ok: it would leave ok beyond the balance
    assert client.publish(first)[2:] == [False, "invalid: it would leave a money event already"
                                                " taken beyond its balance: date it later"]
    assert client.req("s", {"kinds": [STAKE]}) == [ok]
