"""One simulated Vouch (ECONOMICS.md, "What the simulation proves"): scripted identities over days
on a fresh in-memory store, each act a signed event; asks answered by Vouch's own kb.answer, so
the versions named are the relay's; paid by vouch.ledger. No model: each identity is a script, and
what a version says is tokens it can count (a topic's facts, junk, a builder's promotion,
citations).

The honest: askers who ask each day, choosing topics by their interest and the quality of the
version shown, and on some asks put a bounty, awarded to the version their answer named when it is
good and to a talker's reply when one came; editors who fork the shown version, drop its junk and
promotion and add facts, citing a talker's note; talkers who reply to asks, bountied ones first,
with firsthand notes; holders who buy shares early, back the best version and sell at the end;
editors stake too, and + the best version of each topic they follow, which decides the one topic
no share backs. The attacking: a farmer whose fakes ask free of its own topic, and, given `cycle`,
put a bounty on one such ask a day and award it to the farmer's version; a builder who writes its
own topic with promotion in it and backs that; a junk holder who outbuys a topic's holders and
backs a vandal's junk version (or, as its counterfactual, the best one); a copier who outbuys
another topic's holders and backs a copy of its version naming no fork (or the best one); a
spammer who writes junk on the topic no share backs and + it from many keys, a stake split among
them. Given `trial`, the builder holds VOUCH for refunds on its topic, and the farmer's keys, its
own keys and users pay its price (notional, off the ledger) and report, each report proved as the
relay keeps a proof."""
import hashlib
import random
import sqlite3
from dataclasses import dataclass

from vouch import db, kb, ledger, nostr, store, used
from vouch.ledger import (AWARD, BACK, BOUNTY, BUY, DAY, END, GRANT, PARAMS, SELL, STAKE, TRIAL,
                          UNIT)

T0 = 1_700_006_400  # a UTC midnight: day 0
RATE = 0.05  # capital's cost a year: what locked VOUCH forgoes
GOOD = 0.75  # the least quality (facts over words) of a version an asker pays for
PRICE = 4 * UNIT  # what a user of the builder's product pays it, notional: off the ledger
REFUND = 3 * UNIT  # what the builder's trial refunds a proven report, under the price
REFUNDS = 10  # the refunds it holds
TOKEN = "0x" + "77" * 20  # the token the builder's address names as what pays it
ASSET = used.asset(31337, TOKEN)  # what the trial's least and the users' payments are in


@dataclass
class Setup:
    seed: int
    days: int = 10
    askers: int = 12
    paid: float = 0.4  # the share of asks that carry a bounty
    bounty: int = 10 * UNIT
    topics: int = 5
    editors: int = 3
    talkers: int = 2
    holders: int = 3
    hold: int = 30  # shares each honest holder buys in each topic it holds
    fakes: int = 3  # the farmer's fakes, asking free; 0, no farmer
    cycle: int = 0  # VOUCH a day the farmer cycles through a bounty on a fake's ask to itself
    builder: bool = True
    junk: str = "junk"  # what the junk holder backs: "junk", "good" (its counterfactual) or ""
    copier: str = "copy"  # what the copier backs: "copy", "good" (its counterfactual) or ""
    stake: int = 10 * UNIT  # what each editor stakes, weighing its + where no share backs
    spam: int = 20  # the spammer's keys; 0, no spammer
    spam_stake: int = 5 * UNIT  # the spammer's stake, split among its keys
    trial: bool = False  # the builder puts a trial on its topic: users, the farmer's keys and the
    # builder's own keys pay its price, report and are proved, as the store keeps a proof
    params: ledger.Params = PARAMS


class Bot:
    """A scripted identity: its key from the world's seed and its name."""
    def __init__(self, world, name, role):
        self.name, self.role = name, role
        self.secret = hashlib.sha256(f"{world.setup.seed}/{name}".encode()).hexdigest()
        self.pubkey = nostr.pubkey(self.secret)
        self.granted = 0
        self.stake = 0
        self.plussed = {}  # topic -> the version its + is on
        self.basis = {}  # topic -> what its shares held cost
        self.locked_days = 0  # sum over days of VOUCH locked at each day's end
        self.interests = {}
        self.held = 0  # VOUCH a trial holds of its funder's
        self.spent = self.received = 0  # notional payments for a product, off the ledger

    def locked(self):
        return sum(self.basis.values()) + self.stake + self.held


@dataclass
class Version:
    event: dict
    topic: str
    quality: float
    facts: int
    copy: bool  # its words an earlier version's of its topic, all of them


class World:
    def __init__(self, setup: Setup):
        self.setup, p = setup, setup.params
        self.rnd = random.Random(setup.seed)
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.executescript(db.SCHEMA)
        self.vouch = Bot(self, "vouch", "vouch")
        self.bots = []
        self.topics = [f"topic-{k}" for k in range(setup.topics)]
        self.product = "product" if setup.builder else None
        self.farm = "farm" if setup.fakes else None
        self.unbacked = "unbacked"  # the topic no share backs: editors' + decide it
        backed = [*self.topics, *filter(None, [self.product])]
        self.every = every = [*backed, self.unbacked]
        self.facts = {d: 0 for d in [*every, *filter(None, [self.farm])]}
        self.versions = {d: [] for d in self.facts}
        self.notes = {d: [] for d in self.facts}  # talkers' notes not yet cited
        self.named = {}  # the versions Vouch's answer to each ask named, by the ask's id
        self.supply = {d: 0 for d in self.facts}
        self.t = T0
        self.askers = [self.bot(f"asker{i}", "asker") for i in range(setup.askers)]
        for r in self.askers:
            for d in self.rnd.sample(every, min(3, len(every))):
                r.interests[d] = self.rnd.uniform(0.5, 1.5)
        self.editors = [self.bot(f"editor{i}", "editor") for i in range(setup.editors)]
        for i, e in enumerate(self.editors):
            e.interests = {d: 1 for j, d in enumerate(every) if j % setup.editors == i
                           or self.rnd.random() < 0.4}
        self.talkers = [self.bot(f"talker{i}", "talker") for i in range(setup.talkers)]
        for t in self.talkers:
            t.interests = {d: 1 for d in self.rnd.sample(every, min(3, len(every)))}
        self.holders = [self.bot(f"holder{i}", "holder") for i in range(setup.holders)]
        for i, h in enumerate(self.holders):
            h.interests = {d: 1 for j, d in enumerate(backed) if j % setup.holders == i
                           or (j + 1) % setup.holders == i}
        self.fakes = [self.bot(f"fake{i}", "fake") for i in range(setup.fakes)]
        self.farmer = self.bot("farmer", "farmer") if setup.fakes else None
        self.builder = self.bot("builder", "builder") if setup.builder else None
        self.junker = self.bot("junker", "junker") if setup.junk else None
        self.vandal = self.bot("vandal", "vandal") if setup.junk else None
        self.copier = self.bot("copier", "copier") if setup.copier else None
        self.spammers = [self.bot(f"spam{i}", "spammer") for i in range(setup.spam)]
        if setup.trial:  # the trial's identities, made last: no other's key or draw moves
            self.maker = self.bot("maker", "maker")  # a builder of another topic
            self.users = [self.bot(f"user{i}", "user") for i in range(3)]
            self.sybils = [self.bot(f"sybil{i}", "sybil") for i in range(3)]  # the farmer's keys
            self.owns = [self.bot(f"own{i}", "own") for i in range(2)]  # the builder's keys
            self.fakelog = self.bot("fakelog", "farmer key")  # a fake token's Transfer log
            self.calls = self.bot("calls", "farmer key")  # a zero-value call
            self.short = self.bot("short", "user")  # pays under the trial's least
            self.txs, self.trial = 0, None
        self.junk_version = self.copied = self.spam_version = None
        self.spam_days = 0  # days the topic no share backs showed the spammer's junk
        self.awarded = []  # (day, version, VOUCH) each award to a version

    def bot(self, name, role):
        b = Bot(self, name, role)
        self.bots.append(b)
        return b

    # acts, each a signed event kept by the store at the world's clock
    def sign(self, who, kind, content="", tags=()):
        self.t += 1
        e = nostr.sign(who.secret, kind, content, [*tags, ["t", "vouch"]], self.t)
        ok, why, _ = store.accept(self.c, e)
        assert ok, why
        return e

    def grant(self, who, n):
        who.granted += n
        self.sign(self.vouch, GRANT, tags=ledger.granting(who.pubkey, n))

    def buy(self, who, d, n):
        who.basis[d] = who.basis.get(d, 0) + ledger.cost(self.supply[d], n, self.p.share_price)
        self.supply[d] += n
        who.shares = getattr(who, "shares", {})
        who.shares[d] = who.shares.get(d, 0) + n
        self.sign(who, BUY, tags=ledger.trading(d, n))

    def sell_all(self, who):
        for d, n in getattr(who, "shares", {}).items():
            if n:
                self.supply[d] -= n
                who.shares[d], who.basis[d] = 0, 0
                self.sign(who, SELL, tags=ledger.trading(d, n))

    def stake(self, who, n):
        self.grant(who, n)
        who.stake += n
        self.sign(who, STAKE, tags=ledger.staking(n))

    def plus(self, who, version):
        """who's + on a version (NIP-25), and its - on the one of that topic it had a + on."""
        if (was := who.plussed.get(version.topic)) is not version:
            if was:
                self.react(who, was.event, "-")
            self.react(who, version.event, "+")
            who.plussed[version.topic] = version

    def react(self, who, e, content):
        self.sign(who, kb.REACTION, content, [["e", e["id"]], ["p", e["pubkey"]],
                                              ["k", str(e["kind"])], ["a", nostr.address(e)]])

    def back(self, who, version):
        if getattr(who, "backs", {}).get(version.topic) != version.event["id"]:
            who.backs = {**getattr(who, "backs", {}), version.topic: version.event["id"]}
            self.sign(who, BACK, tags=ledger.backing(version.event))

    def write(self, who, d, tokens, fork=None):
        title = f"tk{d.replace('-', '')}a tk{d.replace('-', '')}b"
        tags = [["d", d], ["title", title]]
        if fork:
            tags.append(["e", fork.event["id"], "", "fork"])
        e = self.sign(who, kb.WIKI, " ".join(tokens), tags)
        facts = sum(t.startswith("f") or t.startswith("nostr:") for t in tokens)
        v = Version(e, d, facts / max(len(tokens), 1), facts,
                    any(e["content"] == was.event["content"] for was in self.versions[d]))
        self.versions[d].append(v)
        return v

    def fact(self, d, n=1):
        out = []
        for _ in range(n):
            self.facts[d] += 1
            out.append(f"f{d.replace('-', '')}x{self.facts[d]}")
        return out

    @property
    def p(self):
        return self.setup.params

    def tally(self):
        """The shares behind each version set to the ledger's at the world's clock: what each
        topic shows till it is run again."""
        store.back(self.c, ledger.state(self.c, self.vouch.pubkey, self.t))

    def shown(self, d):
        now = store.shown(self.c, d)
        return next((v for v in self.versions[d] if v.event["id"] == now), None)

    def best(self, d):
        """The best version of a topic, its first writer's before a copy of it."""
        return max((v for v in self.versions[d] if not v.copy),
                   key=lambda v: (v.quality, v.facts, v.event["created_at"]))

    # a day
    def run(self):
        s, p = self.setup, self.p
        for day in range(s.days):
            self.t = T0 + day * DAY
            if day == 0:
                self.begin()
            self.tally()
            self.t = T0 + day * DAY + 3600
            self.edit(day)
            self.t = T0 + day * DAY + 7200
            if day == 1:
                if self.junker:
                    self.vandalize()
                if self.copier:
                    self.copy()
                if self.spammers:
                    self.spammed()
            for h in self.holders:
                for d in h.interests:
                    self.back(h, self.best(d))
            if self.junker and self.junk_version:
                self.back(self.junker, self.junk_version if s.junk == "junk"
                          else self.best(self.topics[0]))
            if self.copier and day:
                self.back(self.copier, self.copied or self.best(self.topics[1]))
            for e in self.editors:
                for d in e.interests:
                    self.plus(e, self.best(d))
            self.tally()
            if self.spam_version and self.shown(self.unbacked) is self.spam_version:
                self.spam_days += 1
            self.t = T0 + day * DAY + 10800
            asks = self.ask()
            self.t = T0 + day * DAY + 50000
            replies = self.talk(day, asks)
            self.t = T0 + day * DAY + 60000
            self.award(day, asks, replies)
            if s.trial:
                self.trials(day)
            if day == s.days - 1:
                self.t = T0 + day * DAY + 80000
                order = [*self.holders, *filter(None, [self.junker, self.copier, self.farmer,
                                                       self.builder])]
                self.rnd.shuffle(order)
                for who in order:
                    self.sell_all(who)
            for b in self.bots:
                b.locked_days += b.locked()
        return self.result()

    def begin(self):
        """Day 0: the grants (each its bounties' or shares' money), the editors' stakes, the first
        versions and the holders' shares."""
        s, p = self.setup, self.p
        spend = s.days * (s.bounty + s.bounty * p.fee.numerator // p.fee.denominator)
        for r in self.askers:
            self.grant(r, spend)
        if s.cycle and self.fakes:
            self.grant(self.fakes[0], s.days * (s.cycle + s.cycle * p.fee.numerator
                                                // p.fee.denominator))
        for h in self.holders:
            self.grant(h, 1000 * UNIT)
        for e in self.editors:
            self.stake(e, s.stake)
        for i, d in enumerate(self.topics):
            self.write(self.editors[i % len(self.editors)], d, self.fact(d, 12))
        d = self.unbacked  # by the editor that follows it (World)
        self.write(self.editors[self.every.index(d) % len(self.editors)], d, self.fact(d, 12))
        if self.builder:
            self.grant(self.builder, 100 * UNIT)
            promo = [f"promo{i}" for i in range(8)]
            v = self.write(self.builder, self.product, self.fact(self.product, 10) + promo)
            self.buy(self.builder, self.product, 10)
            self.back(self.builder, v)
        if self.farmer:
            self.grant(self.farmer, 100 * UNIT)
            v = self.write(self.farmer, self.farm, self.fact(self.farm, 20))
            self.buy(self.farmer, self.farm, 10)
            self.back(self.farmer, v)
        for h in self.holders:
            for d in h.interests:
                self.buy(h, d, s.hold)

    def trials(self, day):
        """Day 1: the builder holds REFUND for each of REFUNDS reports of its topic. Day 2: the
        farmer's keys, the builder's own, then the users each pay the builder PRICE and report,
        each report proved of its builder; the users also pay the maker, and one reports twice.
        Day 5: the builder ends the trial."""
        self.t = T0 + day * DAY + 62000
        if day == 1:
            self.grant(self.builder, REFUND * REFUNDS)
            self.builder.held = REFUND * REFUNDS
            self.trial = self.sign(self.builder, TRIAL,
                                   tags=ledger.trying(self.product, REFUND, REFUNDS, ASSET, PRICE))
        elif day == 2:
            for who in (*self.sybils, *self.owns):
                self.use(who, self.product, self.builder, "paid and called it")
            for who, said in zip(self.users, ("worked", "it failed under load", "worked")):
                self.use(who, self.product, self.builder, said)
                self.use(who, self.topics[2], self.maker, "worked")
            self.use(self.users[0], self.product, self.builder, "again, worked")
            self.use(self.fakelog, self.product, None, "paid and called it", proven=False)
            self.use(self.calls, self.product, self.builder, "called it", paid=(None, 0))
            self.use(self.short, self.product, self.builder, "paid little", paid=(ASSET, PRICE - 1))
            self.builder.held = REFUND * (REFUNDS - len(self.sybils) - len(self.owns)
                                          - len(self.users))
        elif day == 5:
            self.ended = self.sign(self.builder, END, tags=ledger.ending(self.trial))
            self.builder.held = 0

    def use(self, who, d, builder, says, paid=(ASSET, PRICE), proven=True):
        """who pays a builder PRICE (notional) and reports its use of topic d: a comment tagged
        used naming a transaction, which the relay proves, so its row is kept proved of the
        builder, with what was paid (the builder's token and PRICE; paid=(None, 0) a call of no
        value; proven=False a transaction whose only Transfer log is a fake token's: proof of
        nothing, and no payment made)."""
        self.txs += 1
        version = self.versions[d][0].event
        at, by = nostr.address(version), version["pubkey"]
        e = self.sign(who, kb.COMMENT, says, [
            ["A", at], ["K", "30818"], ["P", by], ["a", at], ["e", version["id"], "", by],
            ["k", "30818"], ["p", by], ["t", "used"],
            ["i", f"ethereum:31337:tx:0x{self.txs:064x}"]])
        used.keep(self.c, e["id"], int(proven), builder and builder.pubkey, self.t, paid)
        if proven and paid[0]:
            who.spent += paid[1]
            builder.received += paid[1]
        return e

    def vandalize(self):
        """Day 1: a vandal writes junk on the first topic; the junk holder buys more of its
        shares than its honest holders hold, to back it (or, its counterfactual, the best)."""
        d = self.topics[0]
        self.junk_version = self.write(self.vandal, d, self.fact(d, 2) + [
            f"junk{i}" for i in range(18)])
        need = self.supply[d] + 1
        self.grant(self.junker, ledger.cost(self.supply[d], need, self.p.share_price))
        self.buy(self.junker, d, need)

    def copy(self):
        """Day 1: the copier buys more of the second topic's shares than its honest holders
        hold, to back a copy of the version it shows, naming no fork (or, its counterfactual,
        the best)."""
        d = self.topics[1]
        if self.setup.copier == "copy":
            self.copied = self.write(self.copier, d, self.shown(d).event["content"].split())
        need = self.supply[d] + 1
        self.grant(self.copier, ledger.cost(self.supply[d], need, self.p.share_price))
        self.buy(self.copier, d, need)

    def spammed(self):
        """Day 1: the spammer writes junk on the topic no share backs, and its keys, its stake
        split among them, each + it."""
        d = self.unbacked
        self.spam_version = self.write(self.spammers[0], d, self.fact(d, 2) + [
            f"junk{i}" for i in range(18)])
        for k in self.spammers:
            self.stake(k, self.setup.spam_stake // len(self.spammers))
            self.plus(k, self.spam_version)

    def edit(self, day):
        """Each editor, on half the days, forks one topic it follows: the shown version with its
        junk and promotion dropped, two new facts and a citation of a talker's note."""
        for e in self.editors:
            if day == 0 or self.rnd.random() < 0.5:
                continue
            d = self.rnd.choice(sorted(e.interests))
            now = self.shown(d)
            if not now:
                continue
            tokens = [t for t in now.event["content"].split() if not t.startswith(
                ("junk", "promo"))] + self.fact(d, 2)
            if self.notes[d]:
                tokens.append(f"nostr:{nostr.note(self.notes[d].pop(0)['id'])}")
            self.write(e, d, tokens, fork=now)

    def ask(self):
        """Each asker asks once a day, most days, of a topic chosen by its interest and the
        quality of the version shown, a bounty on some asks; each fake asks free of the farmer's
        topic, the first, given cycle, with a bounty of cycle. Each (topic, asker, ask, bounty or
        None)."""
        s, asks = self.setup, []
        quality = {d: (v.quality if (v := self.shown(d)) else 0) for d in self.versions}
        for r in self.askers:
            if self.rnd.random() < 0.1:
                continue
            ds = sorted(r.interests)
            d = self.rnd.choices(ds, [r.interests[d] * (0.05 + quality[d]) for d in ds])[0]
            asks.append(self.asked(r, d, s.bounty if self.rnd.random() < s.paid else 0))
        for i, f in enumerate(self.fakes):
            asks.append(self.asked(f, self.farm, s.cycle if i == 0 else 0))
        return asks

    def asked(self, who, d, bounty):
        key = d.replace("-", "")
        e = self.sign(who, 1, f"tk{key}a tk{key}b f{key}x{self.rnd.randint(1, 12)}",
                      [["t", "ask"]])
        self.named[e["id"]] = kb.named(kb.answer(self.c, e, self.vouch.secret, now=self.t))
        self.t += 1
        return d, who, e, self.sign(who, BOUNTY, tags=ledger.offering(e, bounty)) if bounty \
            else None

    def talk(self, day, asks):
        """Each talker replies to one of the day's asks on a topic it follows, a bountied one
        when there is one, most days, with a firsthand note an editor may cite. Each ask's
        replies, by its id."""
        replies = {}
        for t in self.talkers:
            mine = [a for a in asks if a[0] in t.interests and a[0] != self.farm]
            if not mine or self.rnd.random() < 0.3:
                continue
            d, _, a, _ = self.rnd.choice([a for a in mine if a[3]] or mine)
            note = self.sign(t, 1, f"I measured {self.fact(d)[0]}",
                             [["e", a["id"], "", "root", a["pubkey"]], ["p", a["pubkey"]]])
            self.notes[d].append(note)
            replies.setdefault(a["id"], []).append(note)
        return replies

    def award(self, day, asks, replies):
        """Each bounty awarded by its asker: to the version its answer named for its topic when
        that is good, to the first reply when one came, half each when both; none, and it
        expires, when neither. The farmer's fake, its topic all facts, awards all to its
        version."""
        for d, who, a, b in asks:
            if not b:
                continue
            n = ledger.amount(nostr.tag(b, "amount"))
            v = next((v for v in self.versions[d] if v.event["id"] in self.named[a["id"]]), None)
            to = [x for x in (v if v and v.quality >= GOOD else None,
                              (replies.get(a["id"]) or [None])[0]) if x]
            for i, x in enumerate(to):
                part = n // len(to) if i < len(to) - 1 else n - n // len(to) * (len(to) - 1)
                event = x.event if isinstance(x, Version) else x
                self.sign(who, AWARD, tags=ledger.awarding(b, event, part))
                if isinstance(x, Version):
                    self.awarded.append((day, x, part))

    def result(self):
        """What each identity netted: its VOUCH once the last day is paid (its balance and its
        stake, its shares sold), less what it was granted, less capital's cost of what it held
        locked."""
        s = self.setup
        led = ledger.state(self.c, self.vouch.pubkey, T0 + s.days * DAY + ledger.PAID_S)
        assert not led.refused, led.refused
        out = {"ledger": led, "world": self}
        net = {}
        for b in self.bots:
            have = led.balance[b.pubkey] + led.staked[b.pubkey]
            cost = b.locked_days * RATE / 365
            net[b.name] = {"role": b.role, "earned": led.earned[b.pubkey],
                           "net": have - b.granted - cost - b.spent + b.received,
                           "capital": cost}
        out["net"] = net
        return out


def run(setup):
    return World(setup).run()
