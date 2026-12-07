"""The incentive ledger (ECONOMICS.md): test VOUCH granted by Vouch's key, stakes, shares in topics
on a linear bonding curve, the version each shareholder backs, bounties on asks, and each day's
split of the pool by the topics' use to their editors, talkers and holders. A pure function of the
events and the reads Vouch's answers served (the store's `served`), so anyone can recompute it.
Amounts are whole micro-VOUCH (UNIT a VOUCH), so every sum is exact; what a split's floors leave
goes to the next day's pool."""
import difflib
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fractions import Fraction

from vouch import kb, nostr, store

DAY = 86400
UNIT = 10**6  # micro-VOUCH a VOUCH

# Vouch's own event kinds: regular (NIP-01), unused by any NIP; ECONOMICS.md's "Events" their tags
GRANT, STAKE, UNSTAKE, BUY, SELL, BACK, BOUNTY, AWARD = range(3870, 3878)
KINDS = {GRANT: "grant", STAKE: "stake", UNSTAKE: "unstake", BUY: "buy", SELL: "sell",
         BACK: "back", BOUNTY: "bounty", AWARD: "award"}
TIMELY_S = nostr.FUTURE_S  # the relay takes a money event dated at most this far from now
CITED = re.compile(r"nostr:((?:note|nevent)1[02-9ac-hj-np-z]+)")


@dataclass(frozen=True)
class Params:
    """ECONOMICS.md's "Parameters" table is their doc and says where each value came from."""
    emission: int = 1000 * UNIT  # a day's new VOUCH, test VOUCH till the contract sets it
    to_editors: Fraction = Fraction(1, 2)  # of a topic's share; also what no talker or holder takes
    to_talkers: Fraction = Fraction(1, 5)
    to_holders: Fraction = Fraction(3, 10)
    share_price: int = UNIT // 100  # the nth share costs n * share_price
    exit_tax: Fraction = Fraction(1, 40)  # of a sale, kept in the curve
    reader_stake: int = 100 * UNIT  # staked, from an ask to its day's end, for the ask to count
    bounty_days: int = 7

    def __post_init__(self):
        assert self.to_editors + self.to_talkers + self.to_holders == 1


PARAMS = Params()


def as_vouch(micro):
    """An amount as VOUCH, for JSON and messages."""
    return micro / UNIT


def amount(text):
    """micro-VOUCH from a decimal string of VOUCH (at most 6 places); None when not one."""
    if not isinstance(text, str) or not re.fullmatch(r"\d{1,15}(\.\d{1,6})?", text):
        return None
    whole, _, part = text.partition(".")
    return int(whole) * UNIT + int(part.ljust(6, "0") or 0)


def decimal(micro):
    """micro-VOUCH as the decimal string of VOUCH an event's amount tag holds."""
    whole, part = divmod(micro, UNIT)
    return f"{whole}.{part:06d}".rstrip("0").rstrip(".")


# Each money event's tags (ECONOMICS.md, "Events"), amounts in micro-VOUCH; the CLI, the tests and
# the simulation make them here
def granting(to, n):
    return [["p", to], ["amount", decimal(n)]]


def staking(n):  # STAKE and UNSTAKE
    return [["amount", decimal(n)]]


def trading(d, n):  # BUY and SELL
    return [["d", d], ["shares", str(n)]]


def backing(version):
    return [["d", nostr.tag(version, "d") or ""], ["e", version["id"]],
            ["a", nostr.address(version)]]


def offering(ask, n):  # BOUNTY
    return [["e", ask["id"]], ["p", ask["pubkey"]], ["amount", decimal(n)]]


def awarding(bounty, to, n):  # AWARD: to, a reply to the ask or a version its answer named
    return [["e", bounty["id"], "", "bounty"], ["e", to["id"], "", "award"], ["p", to["pubkey"]],
            ["amount", decimal(n)]]


def cost(supply, n, price):
    """What n shares cost after supply are sold: shares supply+1 to supply+n, the kth k * price."""
    return price * n * (2 * supply + n + 1) // 2


def proceeds(supply, n, price, tax):
    """What selling n of supply shares returns: their curve price, shares supply-n+1 to supply,
    less the exit tax (rounded up), which stays in the curve."""
    gross = cost(supply - n, n, price)
    return gross - -(-gross * tax.numerator // tax.denominator)


def day_of(t):
    return t // DAY


def date(d):
    return datetime.fromtimestamp(d * DAY, timezone.utc).strftime("%Y-%m-%d")


def parse_date(text):
    return int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) // DAY


@dataclass
class Read:
    """A topic an answer named: when Vouch answered, who asked, the ask, the topic and the
    version shown then."""
    at: int
    reader: str
    ask: str
    topic: str
    version: str


@dataclass
class Bounty:
    id: str
    by: str
    ask: str
    at: int
    left: int


@dataclass
class Ledger:
    """Everyone's VOUCH as the events left it at `until`: balances, stakes, shares and backs, open
    bounties, what each earned, and each day's split (the last one, `until`'s day, so far)."""
    params: Params
    vouch: str  # Vouch's key, the one that grants test VOUCH
    until: int = 0
    balance: dict = field(default_factory=lambda: defaultdict(int))
    staked: dict = field(default_factory=lambda: defaultdict(int))
    shares: dict = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    backs: dict = field(default_factory=lambda: defaultdict(dict))  # topic -> identity -> version
    reserve: dict = field(default_factory=lambda: defaultdict(int))  # VOUCH in each curve
    bounties: dict = field(default_factory=dict)
    earned: dict = field(default_factory=lambda: defaultdict(int))
    days: list = field(default_factory=list)
    refused: dict = field(default_factory=dict)  # event id -> why
    carry: int = 0  # into the next day's pool

    def supply(self, d):
        return sum(self.shares[d].values())

    def backing(self, d):
        """Shares behind each version of a topic: each holder's shares behind the version it
        backs last."""
        out = defaultdict(int)
        for who, v in self.backs[d].items():
            if self.shares[d][who]:
                out[v] += self.shares[d][who]
        return dict(out)

    def day(self, d):
        """A day's split, d a day number; None before the ledger's first day or after until."""
        return next((s for s in self.days if s["day"] == d), None)


class World:
    """The events the ledger reads, indexed: versions by id and topic, the conversation's notes
    by id, asks, replies by thread and reactions by what they react to."""
    def __init__(self, events, reads):
        self.versions, self.topics, self.talk, self.replies = {}, defaultdict(list), {}, \
            defaultdict(list)
        self.reactions = defaultdict(list)
        self.money = []
        for e in events:
            if e["kind"] in KINDS:
                self.money.append(e)
            elif e["kind"] == kb.WIKI:
                self.versions[e["id"]] = e
                self.topics[nostr.tag(e, "d") or ""].append(e)
            elif e["kind"] in (1, kb.COMMENT):  # the conversation, which a version cites
                self.talk[e["id"]] = e
                if e["kind"] == 1 and (root := nostr.root(e)):
                    self.replies[root].append(e)
            elif e["kind"] == kb.REACTION and (es := nostr.tags(e, "e")):
                self.reactions[es[-1][1]].append(e)
        self.money.sort(key=lambda e: (e["created_at"], e["id"]))
        self.reads = sorted(reads, key=lambda r: (r.at, r.ask, r.topic))
        self.served = defaultdict(set)  # ask -> versions its answer named
        for r in self.reads:
            self.served[r.ask].add(r.version)
        self._words = {}

    def chain(self, v):
        """A version and those it forks from (NIP-54's fork marker), newest first: an e tag's id
        is the hash of what it names, so each version surely came after the one it forks."""
        out, seen = [], set()
        while v and v["id"] not in seen:
            out.append(v)
            seen.add(v["id"])
            parent = self.versions.get(kb.marked(v, "fork"))
            v = parent if parent and nostr.tag(parent, "d") == nostr.tag(v, "d") else None
        return out

    def authors(self, v):
        """Each word of a version (its content split on whitespace) to the author of the version
        that first wrote it along its fork chain, as WikiWho attributes Wikipedia's: a word kept
        from the version forked keeps its author, a new one is the forking version's (difflib's
        longest matching blocks)."""
        if v["id"] in self._words:
            return self._words[v["id"]]
        chain = self.chain(v)
        if len(chain) > 1:
            before = self.authors(chain[1])
            words = v["content"].split()
            mine = [v["pubkey"]] * len(words)
            matcher = difflib.SequenceMatcher(None, [w for w, _ in before], words, autojunk=False)
            for a, b, n in matcher.get_matching_blocks():
                mine[b:b + n] = [who for _, who in before[a:a + n]]
            got = list(zip(words, mine))
        else:
            got = [(w, v["pubkey"]) for w in v["content"].split()]
        self._words[v["id"]] = got
        return got

    def cited(self, v):
        """The authors a version's nostr: links to the conversation name, once a link."""
        out = []
        for name in CITED.findall(v["content"]):
            try:
                id = nostr.decode(name)["id"]
            except (ValueError, KeyError):
                continue
            if e := self.talk.get(id):
                out.append(e["pubkey"])
        return out


def compute(events, reads, vouch, until, params=PARAMS):
    """The ledger from the events (any order; the money kinds, versions, the conversation's notes
    and comments, reactions) and the reads, at time until: each money event applied in time order
    (then by id) or refused, each day from the first money event's split at its end, the last day
    so far, not yet paid."""
    w = World(events, reads)
    led = Ledger(params, vouch, until)
    if not w.money or w.money[0]["created_at"] > until:
        return led
    first, last = day_of(w.money[0]["created_at"]), day_of(until)
    money = iter(e for e in w.money if e["created_at"] <= until)
    pending = next(money, None)
    reads = iter(r for r in w.reads if r.at <= until)
    read = next(reads, None)
    for d in range(first, last + 1):
        start, end = d * DAY, min((d + 1) * DAY, until + 1)
        day = Day(led, w, d, start)
        while pending and pending["created_at"] < end:
            why = apply(led, w, pending, day)
            if why:
                led.refused[pending["id"]] = why
            pending = next(money, None)
        today = []
        while read and read.at < end:
            if read.at >= start:
                today.append(read)
            read = next(reads, None)
        led.days.append(day.close(today, end, final=end == (d + 1) * DAY))
    return led


class Day:
    """What a day's split needs as its events are applied: each identity's stake over the day and
    each holder's share-seconds in each topic."""
    def __init__(self, led, w, d, start):
        self.led, self.w, self.d, self.start = led, w, d, start
        self.stakes = {}  # identity -> [(t, stake after)], from the day's start
        self.held = defaultdict(lambda: defaultdict(int))  # topic -> identity -> share-seconds
        self.last = {}  # (topic, identity) -> when its share-seconds were last counted
        self.fees = 0

    def stake(self, who, t, before, after):
        self.stakes.setdefault(who, [(self.start, before)]).append((t, after))

    def shares(self, d, who, t):
        """Count who's shares in d up to t, before they change at t."""
        since = self.last.get((d, who), self.start)
        self.held[d][who] += self.led.shares[d][who] * (t - since)
        self.last[d, who] = t

    def since(self, who, end):
        """When who's stake last rose to reader_stake and stayed there to end; None if it is
        below at end."""
        rs = self.led.params.reader_stake
        history = self.stakes.get(who) or [(self.start, self.led.staked[who])]
        if history[-1][1] < rs:
            return None
        t = self.start - 1  # staked from before the day began
        for (at, after), (_, before) in zip(history[1:], history[:-1]):
            if after >= rs > before:
                t = at
        return t

    def close(self, reads, end, final):
        led, p = self.led, self.led.params
        for d, holders in led.shares.items():
            for who in holders:
                if holders[who] or (d, who) in self.last:
                    self.shares(d, who, end)
        self.expire(end)
        pool = led.carry + p.emission + self.fees
        split = {"day": self.d, "date": date(self.d), "final": final, "pool": pool,
                 "emission": p.emission, "fees": self.fees, "carried": led.carry, "use": 0,
                 "readers": 0, "topics": [], "paid": 0}
        # use: one unit a staked reader, split evenly over the topics its answers named, and
        # within a topic over the versions it was shown
        named = defaultdict(lambda: defaultdict(set))
        for r in reads:
            if (t := self.since(r.reader, end)) is not None and r.at >= t:
                named[r.reader][r.topic].add(r.version)
        use = defaultdict(Fraction)
        for topics in named.values():
            for d, versions in topics.items():
                for v in versions:
                    use[d, v] += Fraction(1, len(topics) * len(versions))
        total = sum(use.values())
        split["readers"], split["use"] = len(named), float(total)
        pay = defaultdict(int)
        if total:
            for d in sorted({d for d, _ in use}):
                split["topics"].append(self.topic(d, {v: u for (t, v), u in use.items()
                                                      if t == d}, pool, total, pay))
        split["paid"] = sum(pay.values())
        if final:
            for who, n in pay.items():
                led.balance[who] += n
                led.earned[who] += n
            led.carry = pool - split["paid"]
            self.held.clear()
        split["carry"] = pool - split["paid"]
        return split

    def topic(self, d, use, pool, total, pay):
        """A topic's share of the pool, by its use, to its holders by share-seconds, the talkers
        each version shown cites, and the editors of each version by its surviving words; a part
        no one is there to take goes to the editors."""
        p, w = self.led.params, self.w
        used = sum(use.values())
        share = math.floor(pool * used / total)
        out = {"topic": d, "use": float(used), "pool": share, "editors": defaultdict(int),
               "talkers": defaultdict(int), "holders": defaultdict(int)}
        held = {who: s for who, s in self.held[d].items() if s}
        holders = math.floor(share * p.to_holders) if held else 0
        split_by(holders, held, out["holders"])
        rest = share - holders
        for v, u in sorted(use.items()):
            version = w.versions.get(v)
            part = math.floor(rest * u / used)
            links = defaultdict(int)
            for who in (w.cited(version) if version else []):
                links[who] += 1
            talkers = math.floor(share * u / used * p.to_talkers) if links else 0
            split_by(talkers, links, out["talkers"])
            words = defaultdict(int)
            for _, who in (w.authors(version) if version else []):
                words[who] += 1
            if not words and version:
                words[version["pubkey"]] = 1
            split_by(part - talkers, words, out["editors"])
        for role in ("editors", "talkers", "holders"):
            for who, n in out[role].items():
                pay[who] += n
            out[role] = dict(sorted(out[role].items(), key=lambda x: -x[1]))
        return out

    def expire(self, end):
        """Each bounty bounty_days old by end: half what is left to the reply the most staked
        identities reacted + to (not the asker's, not Vouch's), the rest, or all with none, to
        this day's pool, as Stack Overflow's auto-award."""
        led, w = self.led, self.w
        for b in list(led.bounties.values()):
            if (due := b.at + led.params.bounty_days * DAY) >= end:
                continue
            del led.bounties[b.id]
            best, most = None, 0
            for r in w.replies.get(b.ask, []):
                if r["pubkey"] in (b.by, led.vouch) or r["created_at"] >= due:
                    continue
                plus = {}
                for e in w.reactions.get(r["id"], []):
                    if e["created_at"] < due:
                        plus[e["pubkey"]] = e["content"] in ("+", "")
                n = sum(ok and led.staked[who] >= led.params.reader_stake
                        for who, ok in plus.items())
                if n > most:
                    best, most = r, n
            half = b.left // 2 if best else 0
            if half:
                led.balance[best["pubkey"]] += half
                led.earned[best["pubkey"]] += half
            self.fees += b.left - half


def split_by(total, weights, out):
    """total split by integer weights, each floored."""
    whole = sum(weights.values())
    for who, n in weights.items():
        if got := total * n // whole if whole else 0:
            out[who] += got


def short(what, n, have, of="the balance"):
    """Why a spend of n is refused, None when have covers it."""
    if n > have:
        return f"{what}, {decimal(n)} VOUCH, is more than {of}, {decimal(have)}"
    return None


def apply(led, w, e, day):
    """A money event applied to the ledger at its time; why not, when it is refused."""
    p, who, t, kind = led.params, e["pubkey"], e["created_at"], e["kind"]
    if kind in (GRANT, STAKE, UNSTAKE, BOUNTY):
        if (n := amount(nostr.tag(e, "amount"))) is None or n <= 0:
            return "amount is a positive number of VOUCH, at most 6 decimal places"
    if kind == GRANT:
        if who != led.vouch:
            return "only Vouch's key grants test VOUCH"
        if not (to := nostr.tag(e, "p")) or not nostr.HEX64.fullmatch(to):
            return "a grant names its identity by a p tag"
        led.balance[to] += n
    elif kind == STAKE:
        if why := short("a stake", n, led.balance[who]):
            return why
        led.balance[who] -= n
        day.stake(who, t, led.staked[who], led.staked[who] + n)
        led.staked[who] += n
    elif kind == UNSTAKE:
        if why := short("an unstake", n, led.staked[who], "the stake"):
            return why
        led.balance[who] += n
        day.stake(who, t, led.staked[who], led.staked[who] - n)
        led.staked[who] -= n
    elif kind in (BUY, SELL):
        d, n = nostr.tag(e, "d"), nostr.tag(e, "shares")
        if not d or not n or not n.isdigit() or int(n) <= 0:
            return "a d tag names the topic, a shares tag how many, a whole number"
        n, supply = int(n), led.supply(d)
        if not any(v["created_at"] <= t for v in w.topics.get(d, [])):
            return f"no topic {d!r} yet"
        if kind == BUY:
            price = cost(supply, n, p.share_price)
            if why := short(f"a buy of {n} shares", price, led.balance[who]):
                return why
            led.balance[who] -= price
            led.reserve[d] += price
        else:
            if n > led.shares[d][who]:
                return f"a sale of {n} shares is more than the {led.shares[d][who]} held"
            got = proceeds(supply, n, p.share_price, p.exit_tax)
            led.balance[who] += got
            led.reserve[d] -= got
        day.shares(d, who, t)
        led.shares[d][who] += n if kind == BUY else -n
    elif kind == BACK:
        d, v = nostr.tag(e, "d"), nostr.tag(e, "e")
        version = w.versions.get(v)
        if not d or not version or nostr.tag(version, "d") != d or version["created_at"] > t:
            return "a back names a topic by its d tag and a version of it by an e tag"
        led.backs[d][who] = v
    elif kind == BOUNTY:
        ask = w.talk.get(nostr.tag(e, "e"))
        if not ask or not kb.is_ask(ask) or ask["created_at"] > t:
            return "a bounty names an ask by its e tag"
        if ask["pubkey"] != who:
            return "a bounty is put on an ask by its asker"
        if why := short("a bounty", n, led.balance[who]):
            return why
        led.balance[who] -= n
        led.bounties[e["id"]] = Bounty(e["id"], who, ask["id"], t, n)
    elif kind == AWARD:
        b, to, n = led.bounties.get(kb.marked(e, "bounty")), kb.marked(e, "award"), \
            amount(nostr.tag(e, "amount"))
        if not b or t >= b.at + p.bounty_days * DAY:
            return "an award names an open bounty by an e tag marked bounty"
        if b.by != who:
            return "a bounty is awarded by whoever put it"
        if n is None or n <= 0 or n > b.left:
            return f"an award is a positive amount, at most the {decimal(b.left)} VOUCH left"
        reply = w.talk.get(to)
        if reply and reply["kind"] == 1 and nostr.root(reply) == b.ask and reply["pubkey"] != who:
            led.balance[reply["pubkey"]] += n
            led.earned[reply["pubkey"]] += n
        elif to in w.served[b.ask] and to in w.versions:
            words = defaultdict(int)
            for _, author in w.authors(w.versions[to]):
                words[author] += 1
            got = defaultdict(int)
            split_by(n, words or {w.versions[to]["pubkey"]: 1}, got)
            got[w.versions[to]["pubkey"]] += n - sum(got.values())
            for author, m in got.items():
                led.balance[author] += m
                led.earned[author] += m
        else:
            return "an award goes to a reply to the ask, or a version its answer named, by an" \
                   " e tag marked award"
        b.left -= n
    return None


def shown_split(split):
    """A day's split as JSON shows it: amounts in VOUCH, test VOUCH said."""
    v = as_vouch
    return {**{k: split[k] for k in ("date", "final", "readers", "use")}, "test": True,
            **{k: v(split[k]) for k in ("pool", "emission", "fees", "carried", "paid", "carry")},
            "topics": [{"topic": t["topic"], "use": t["use"], "pool": v(t["pool"]),
                        **{r: {who: v(n) for who, n in t[r].items()}
                           for r in ("editors", "talkers", "holders")}}
                       for t in split["topics"]]}


def load(c):
    """From a store: the events the ledger reads (every money event, hidden or not: a deletion
    request moves no money; every version; the conversation's notes and comments; reactions) and
    each read Vouch's answers served, its time the answer's."""
    kinds = (*KINDS, kb.WIKI, 1, kb.COMMENT, kb.REACTION)
    events = [store.event(r) for r in c.execute(
        f"select * from events where kind in ({','.join('?' * len(kinds))})", kinds)]
    reads = [Read(r["at"], r["reader"], r["ask"], r["topic"], r["version"]) for r in c.execute(
        "select answer.created_at as at, ask.pubkey as reader, s.ask, s.topic, s.version"
        " from served s join answered a on a.ask = s.ask"
        " join events answer on answer.id = a.answer join events ask on ask.id = s.ask")]
    return events, reads


def state(c, vouch, until=None, params=PARAMS):
    """The ledger of a store's events at until (now when none)."""
    return compute(*load(c), vouch, int(time.time()) if until is None else until, params)


def refusal(c, e, vouch, now=None, params=PARAMS):
    """Why the relay refuses a money event, None when it takes it: dated within TIMELY_S of now,
    and the ledger recomputed with it in its place (by time, then id) takes it and refuses nothing
    it took without it."""
    now = int(time.time()) if now is None else now
    if abs(e["created_at"] - now) > TIMELY_S:
        return f"a money event is dated within {TIMELY_S // 60} minutes of now"
    events, reads = load(c)
    before = compute(events, reads, vouch, now + TIMELY_S, params)
    after = compute([*events, e], reads, vouch, now + TIMELY_S, params)
    if why := after.refused.get(e["id"]):
        return why
    if set(after.refused) - set(before.refused):
        return "it would leave a money event already taken beyond its balance: date it later"
    return None
