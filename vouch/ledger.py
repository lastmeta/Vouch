"""The incentive ledger (ECONOMICS.md): VOUCH deposited in Vouch.sol (or, with no chain, test VOUCH
granted by Vouch's key), stakes, shares in topics on a linear bonding curve, the version each
shareholder backs, bounties on asks with their fee burned, each day's awards paid with their top-up
of new VOUCH to the replies' authors and the versions' editors, talkers and holders, trials that
refund each use report the relay proved, and what each address is owed out. A pure function of a
store's events (of which it reads the money and what that names: World; Vouch's answers name by id
the versions an award may go to), the use reports the relay proved and the contract's deposits, so
anyone can recompute it. Amounts are whole micro-VOUCH (UNIT a VOUCH), so every sum is exact."""
import math
import re
import time
from bisect import bisect
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from fractions import Fraction

from vouch import kb, nostr, store, used

DAY = 86400
UNIT = 10**6  # micro-VOUCH a VOUCH

# Vouch's own event kinds: regular (NIP-01), unused by any NIP; ECONOMICS.md's "Events" their tags
GRANT, STAKE, UNSTAKE, BUY, SELL, BACK, BOUNTY, AWARD, WITHDRAW, TRIAL, END = range(3870, 3881)
KINDS = {GRANT: "grant", STAKE: "stake", UNSTAKE: "unstake", BUY: "buy", SELL: "sell",
         BACK: "back", BOUNTY: "bounty", AWARD: "award", WITHDRAW: "withdraw", TRIAL: "trial",
         END: "end"}
TIMELY_S = nostr.FUTURE_S  # the relay takes an event new to it dated at most this far from now,
# behind as ahead (late): the ledger at a time reads nothing dated after it, so this long
# past that time it is the same whenever it is computed (ECONOMICS.md, "A day closed")
PAID_S = TIMELY_S + nostr.FUTURE_S  # a day's pay is credited this long past its end: the relay
# keeps an event of the day TIMELY_S past it and takes a spend dated FUTURE_S ahead, so it takes
# a spend of the pay only once nothing it keeps can move it
MAX_EVENT = 4096  # the bytes of a money event at most, as its id hashes it (nostr.serialized): its
# kind's tags make it 0.8 KB at most, a back of a topic whose name is 255 bytes
NO_CHAIN = "Vouch reads no chain yet, so nothing is withdrawn or owed"
CITED = re.compile(r"nostr:((?:note|nevent)1[02-9ac-hj-np-z]+)")
PAYEE = re.compile(r"ethereum:([0-9]+):address:(0x[0-9a-f]{40})")  # NIP-73's EVM address, an i tag
LEVELS = 10  # of patience diff, a fork's words matched to its parent's (kept): Bazaar's bound


@dataclass(frozen=True)
class Params:
    """ECONOMICS.md's "Parameters" table is their doc and says where each value came from."""
    fee: Fraction = Fraction(1, 10)  # of a bounty, paid on top of it and burned
    top_up: Fraction = Fraction(1, 20)  # new VOUCH a VOUCH awarded, under the fee
    to_editors: Fraction = Fraction(1, 2)  # of a topic's share; also what no talker or holder takes
    to_talkers: Fraction = Fraction(1, 5)
    to_holders: Fraction = Fraction(3, 10)
    share_price: int = UNIT // 100  # the nth share costs n * share_price
    exit_tax: Fraction = Fraction(1, 40)  # of a sale, kept in the curve
    bounty_days: int = 7
    trial_reports: int = 1000  # refunds a trial holds at most
    trial_least: int = UNIT  # what a trial holds at least, so a topic's places are not taken for
    # nothing
    trials: int = 16  # a topic's open trials at most, what a proof reads of them

    def __post_init__(self):
        assert self.to_editors + self.to_talkers + self.to_holders == 1
        assert self.top_up < self.fee  # so paying oneself loses


PARAMS = Params()


def as_vouch(micro):
    """An amount as VOUCH, for JSON and messages."""
    return micro / UNIT


def amount(text):
    """micro-VOUCH from a decimal string of VOUCH (ASCII digits, at most 15 and 6 places); None
    when not one."""
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{1,15}(\.[0-9]{1,6})?", text):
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


def trying(d, n, reports, asset, least):  # TRIAL: n VOUCH a refund, reports of them, on topic d,
    # to a proof of a payment of at least `least` of the asset (used.asset)
    return [["d", d], ["amount", decimal(n)], ["reports", str(reports)],
            ["least", asset, str(least)]]


def ending(trial):  # END: a trial, by its funder
    return [["d", nostr.tag(trial, "d") or ""], ["e", trial["id"]]]


def withdrawing(chain, address, n):  # WITHDRAW: n owed to address on the chain of that id
    return [["amount", decimal(n)], ["i", f"ethereum:{chain}:address:{address.lower()}"]]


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


@dataclass(frozen=True)
class Deposit:
    """VOUCH into Vouch.sol for an identity, its Nostr key: a Deposited log, in micro-VOUCH, at its
    block's time."""
    identity: str
    n: int
    at: int


@dataclass(frozen=True)
class Chain:
    """Vouch.sol as the ledger reads it (vouch/chain.py): its chain's id, its address, and its
    deposits in the chain's order."""
    id: int
    contract: str
    deposits: tuple = ()


@dataclass
class Bounty:
    id: str
    by: str
    ask: str
    at: int
    left: int


@dataclass
class Award:
    """VOUCH a bounty awarded: when, to what (a reply or a version) and how much; paid with its
    top-up PAID_S past its day's end."""
    at: int
    to: str
    n: int


@dataclass(frozen=True)
class Proof:
    """A use report the relay proved (used.py), the nth it did: its topic and reporter, at the
    time it kept the proof, as a Deposit is a chain fact at its block's time, and what was paid:
    its asset (None for a call alone) and the amount in its smallest unit."""
    seq: int
    report: str
    topic: str
    identity: str
    at: int
    asset: str | None = None
    amount: int = 0


@dataclass
class Trial:
    """VOUCH a builder holds for refunds (ECONOMICS.md, "Trials"): n each, left of them, the
    least payment that earns one (an asset, an amount) and the identities already paid."""
    id: str
    by: str
    topic: str
    n: int
    left: int
    at: int
    asset: str
    least: int
    paid: dict = field(default_factory=dict)  # identity -> None, in the order paid


@dataclass
class Ledger:
    """Everyone's VOUCH as the events and deposits left it at `until`: balances, stakes, shares (and
    each holder's history of them, a day's at each day's end: prune) and backs, open bounties,
    what each earned, what each address is owed out, VOUCH deposited, minted and burned, and each
    day's split (final once paid; the last one, `until`'s day, so far). Vouch.sol's publish takes
    its totals."""
    params: Params
    vouch: str  # Vouch's key, the one that grants test VOUCH
    until: int = 0
    chain: Chain | None = None
    balance: dict = field(default_factory=lambda: defaultdict(int))
    staked: dict = field(default_factory=lambda: defaultdict(int))
    shares: dict = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    history: dict = field(default_factory=lambda: defaultdict(lambda: defaultdict(list)))
    backs: dict = field(default_factory=lambda: defaultdict(dict))  # topic -> identity -> version
    reserve: dict = field(default_factory=lambda: defaultdict(int))  # VOUCH in each curve
    bounties: dict = field(default_factory=dict)
    trials: dict = field(default_factory=lambda: defaultdict(dict))  # topic -> id -> open Trial
    returns: list = field(default_factory=list)  # (when, identity, VOUCH) a trial's end returns
    earned: dict = field(default_factory=lambda: defaultdict(int))
    days: list = field(default_factory=list)
    refused: dict = field(default_factory=dict)  # event id -> why
    owed: dict = field(default_factory=lambda: defaultdict(int))  # address -> withdrawn to it
    deposited: int = 0
    minted: int = 0
    burned: int = 0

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

    def held(self, d, who, a, b):
        """who's share-seconds in topic d from a to b."""
        total, n, since = 0, 0, a
        for t, after in self.history[d][who]:
            if t >= b:
                break
            if t > a:
                total, since = total + n * (t - since), t
            n = after
        return total + n * (b - since)

    def day(self, d):
        """A day's split, d a day number; None before the ledger's first day or after until."""
        return next((s for s in self.days if s["day"] == d), None)

    def carried(self, until, chain):
        """This ledger, at a day's last second, as the one compute carries on to until with
        chain's deposits: its own copy of all a move writes, so this one stays as it is. The
        splits of the days paid, never written again, are shared; the last day's, not yet
        paid, is its own."""
        return replace(
            self, until=until, chain=chain,
            **{k: defaultdict(int, getattr(self, k))
               for k in ("balance", "staked", "reserve", "earned", "owed")},
            shares=defaultdict(self.shares.default_factory, {
                d: defaultdict(int, held) for d, held in self.shares.items()}),
            history=defaultdict(self.history.default_factory, {
                d: defaultdict(list, {who: list(h) for who, h in held.items()})
                for d, held in self.history.items()}),
            backs=defaultdict(dict, {d: dict(backs) for d, backs in self.backs.items()}),
            bounties={id: replace(b) for id, b in self.bounties.items()},
            trials=defaultdict(dict, {d: {id: replace(t, paid=dict(t.paid))
                                          for id, t in open_.items()}
                                      for d, open_ in self.trials.items()}),
            returns=list(self.returns),
            days=[*self.days[:-1], dict(self.days[-1])], refused=dict(self.refused))

    def carries(self, vouch, params, chain, now):
        """Whether compute may carry this ledger on (its since) for vouch's key, params and
        chain by a relay whose clock says now, what it asks of its caller: this one is of that
        key, params and contract, at the last second of a day the relay keeps nothing new of
        (day_end), with a day to go on from, and chain holds no deposit dated in its days that
        it did not, read after: deposits come in the chain's order, so the first past its own
        says."""
        mine, had = self.chain, len(self.chain.deposits) if self.chain else 0
        return bool(self.days) and (self.vouch, self.params) == (vouch, params) \
            and (self.until + 1) % DAY == 0 and self.until <= day_end(now) \
            and (mine and (mine.id, mine.contract)) == (chain and (chain.id, chain.contract)) \
            and not (chain and len(chain.deposits) > had
                     and chain.deposits[had].at <= self.until)


class World:
    """What the ledger reads of a store: its money events, whole (those dated after since, a
    ledger carried on, when given: compute), and of the rest (the versions, the conversation's
    notes and comments, an ask's answer) what a money event names, each found in the store's
    indexes as the ledger comes to it, so an event no money names is never read (OVERVIEW.md,
    "What the relay takes"). An event counts hidden or not: a deletion request moves no
    money."""
    def __init__(self, c, since=None):
        self.c, self.since, self._proofs = c, since, None
        self.money = [store.event(r) for r in c.execute(
            f"select * from events where kind in ({','.join('?' * len(KINDS))}) and"
            " created_at > ?", (*KINDS, since.until if since else -1))]
        self._read, self._words, self._weighed, self._firsts, self._starts = {}, {}, {}, {}, {}
        self._builders = {}

    def proofs(self):
        """The use reports the relay proved, dated after since (when given), in the order it
        proved them (the store's `proved`, db.py, by an index of their time). Read once, when
        a trial is open or among the money events (compute)."""
        if self._proofs is None:
            self._proofs = [Proof(r["seq"], r["report"], r["topic"], r["pubkey"], r["at"],
                                  r["asset"], int(r["amount"]))
                            for r in self.c.execute(
                "select seq, report, topic, pubkey, at, asset, amount from proved where at > ?"
                " order by at, seq",
                (self.since.until if self.since else -1,))]
        return self._proofs

    def _whole(self, id, *kinds):
        """An event of one of these kinds by its id, read once; None when none is kept, one of
        another kind not read."""
        if (id, kinds) not in self._read:
            row = self.c.execute("select * from events where id = ? and kind in"
                                 f" ({','.join('?' * len(kinds))})", (id, *kinds)).fetchone()
            self._read[id, kinds] = row and store.event(row)
        return self._read[id, kinds]

    def version(self, id):
        """A topic's version, whole: one an award pays, or one such a version forks."""
        return self._whole(id, kb.WIKI)

    def note(self, id):
        """A note of the conversation, whole: a bounty's ask."""
        return self._whole(id, 1)

    def builders(self, d):
        """The identities that are a topic's builders (used.builders), as the store has them
        now, read once."""
        if d not in self._builders:
            self._builders[d] = {pubkey for pubkey, _ in used.builders(self.c, d)}
        return self._builders[d]

    def began(self, d):
        """The date of a topic's oldest version, None when it has none: from the index of its
        versions, none read."""
        return self.c.execute("select min(created_at) from events where kind = ? and d = ?",
                              (kb.WIKI, d)).fetchone()[0]

    def dated(self, d, id):
        """The date of a topic's version by its id, None when the topic has no such version:
        its date from the head of its row, then its entry in the index of the topic's
        versions, so no version is read, nor the pages its content and tags fill."""
        row = self.c.execute(
            "select created_at from events indexed by events_topic where kind = ? and d = ? and"
            " created_at = (select created_at from events where id = ?) and id = ?",
            (kb.WIKI, d, id, id)).fetchone()
        return row and row["created_at"]

    def author(self, id, by=store.LATEST):
        """Who wrote a note or a comment dated by then at the latest, None when none such is
        kept: its row's own columns."""
        row = self.c.execute("select pubkey from events where id = ? and kind in (1, ?) and"
                             " created_at <= ?", (id, kb.COMMENT, by)).fetchone()
        return row and row["pubkey"]

    def replied(self, ask, id, by):
        """Who wrote a note in an ask's thread dated by then at the latest, by its id; None
        when it is none of them: its date from the head of its row, then its entry in the index
        of the notes by their root (NIP-10, db.py), so no note is read."""
        row = self.c.execute(
            "select pubkey from events indexed by events_replies where root = ? and"
            " created_at = (select created_at from events where id = ? and created_at <= ?)"
            " and id = ?", (ask, id, by, id)).fetchone()
        return row and row["pubkey"]

    def named(self, ask):
        """The versions Vouch's answer to an ask named (kb.named), the answer found by the row
        the relay kept as it made it (db.py) and read once; none when it has none."""
        row = self.c.execute("select answer from answered where ask = ?", (ask,)).fetchone()
        return kb.named(answer) if row and (answer := self.note(row["answer"])) else set()

    def parent(self, v):
        """The version v forks (NIP-54's fork marker on an e tag) in the same topic, if kept and
        dated no later than v. An e tag's id is the hash of what it names, so that was made
        before v, but its date is its author's to say: one dated a week on and kept then would
        move what v was paid."""
        up = (fork := nostr.marked(v, "fork")) and self.version(fork)
        return up if up and nostr.tag(up, "d") == nostr.tag(v, "d") \
            and up["created_at"] <= v["created_at"] else None

    def starts(self, v):
        """Each sentence of a version by its hash (store.said), and where its words first begin
        among the version's."""
        if v["id"] not in self._starts:
            out, at, d = {}, 0, nostr.tag(v, "d") or ""
            for words in store.sentences(v["content"]):
                out.setdefault(store.said(d, words), at)
                at += len(words)
            self._starts[v["id"]] = out
        return self._starts[v["id"]]

    def firsts(self, v):
        """Each sentence of a version an earlier version of its topic held: where its words
        begin in v, how many, that version and where they begin in it. Found by a seek a
        sentence of the topic's index of them (db.py), so no other version is read. Earlier is
        dated before v: one of its second takes from it nothing, so no two versions take words
        from each other."""
        if v["id"] not in self._firsts:
            out, at, d, found = [], 0, nostr.tag(v, "d") or "", {}
            for words in store.sentences(v["content"]):
                if (h := store.said(d, words)) not in found:
                    row = self.c.execute("select e.id from sentences s join events e on e.rowid ="
                                         " s.version where s.hash = ? and s.created_at < ?",
                                         (h, v["created_at"])).fetchone()
                    found[h] = row and self.version(row[0])
                if up := found[h]:
                    out.append((at, len(words), up, self.starts(up)[h]))
                at += len(words)
            self._firsts[v["id"]] = out
        return self._firsts[v["id"]]

    def authors(self, v):
        """Each word of a version (its content split on whitespace) to the author of the version
        that first wrote it, as WikiWho attributes Wikipedia's: each sentence an earlier version
        of its topic held, whatever fork it names, that version's words as they are attributed
        (firsts); each other word along its fork chain, a word kept from the version forked
        keeping its author and a new one the forking version's (kept). Those it takes words
        from are attributed first, each dated before it or forked by it, so never it."""
        todo = [v]
        while todo:
            u = todo[-1]
            if u["id"] in self._words:
                todo.pop()
                continue
            up, firsts = self.parent(u), self.firsts(u)
            if waiting := {w["id"]: w for w in (up, *(f[2] for f in firsts))
                           if w and w["id"] not in self._words}:
                todo += waiting.values()
                continue
            todo.pop()
            words = u["content"].split()
            mine = [u["pubkey"]] * len(words)
            if up:
                before = self._words[up["id"]]
                for i, j in kept([w for w, _ in before], words):
                    mine[j] = before[i][1]
            for at, n, first, start in firsts:
                mine[at:at + n] = [who for _, who in self._words[first["id"]][start:start + n]]
            self._words[u["id"]] = list(zip(words, mine))
        return self._words[v["id"]]

    def cited(self, v):
        """The authors a version's nostr: links to the conversation name, once a link, of
        notes dated no later than it (as the version it forks, parent)."""
        out = []
        for name in CITED.findall(v["content"]):
            try:
                id = nostr.decode(name)["id"]
            except (ValueError, KeyError):
                continue
            if who := self.author(id, v["created_at"]):
                out.append(who)
        return out

    def weighed(self, v):
        """A version's editors, each to the words of it that are theirs (authors), and its
        talkers, each to its links to theirs (cited): counted once, so an award to it costs
        nothing by what it holds."""
        if v["id"] not in self._weighed:
            self._weighed[v["id"]] = (Counter(who for _, who in self.authors(v)),
                                      Counter(self.cited(v)))
        return self._weighed[v["id"]]


def kept(a, b, levels=LEVELS):
    """The words b keeps of a, each (i, j) where b[j] is a[i], by patience diff (Bram Cohen's,
    Bazaar's own and git diff --patience): of a range of both, the head and the tail they
    share, then the words each holds once, the longest run of them in the order of both
    (patience sorting), and so of each range between two of those, `levels` deep, where
    Bazaar's stops "to prevent DOS attacks". A level looks at each word a few times, so the
    time is by the words of both, where a longest common subsequence's (difflib's blocks,
    Myers' diff) is by their product; a word no level matched is not kept."""
    out, todo = [], [(0, len(a), 0, len(b), levels)]
    while todo:
        alo, ahi, blo, bhi, left = todo.pop()
        while alo < ahi and blo < bhi and a[alo] == b[blo]:
            out.append((alo, blo))
            alo, blo = alo + 1, blo + 1
        while alo < ahi and blo < bhi and a[ahi - 1] == b[bhi - 1]:
            ahi, bhi = ahi - 1, bhi - 1
            out.append((ahi, bhi))
        if alo == ahi or blo == bhi or not left:
            continue
        at = {}  # each word of a's range to where it is, None once it is there twice
        for i in range(alo, ahi):
            at[a[i]] = None if a[i] in at else i
        once = {}  # each of those in b's range to where, the same
        for j in range(blo, bhi):
            if at.get(b[j]) is not None:
                once[b[j]] = None if b[j] in once else j
        tops, ends, back = [], [], {}  # the piles' top cards, where each is in b, what is under
        for w, j in once.items():
            if j is not None:
                k = bisect(tops, at[w])
                back[j] = ends[k - 1] if k else None
                tops[k:k + 1], ends[k:k + 1] = [at[w]], [j]
        if not ends:
            continue
        run, j = [(ahi, bhi)], ends[-1]
        while j is not None:
            run.append((at[b[j]], j))
            j = back[j]
        for i, j in reversed(run):
            if i > alo and j > blo:
                todo.append((alo, i, blo, j, left - 1))
            if i < ahi:
                out.append((i, j))
            alo, blo = i + 1, j + 1
    return out


def compute(w, vouch, until, params=PARAMS, chain=None, since=None):
    """The ledger of a World, a store's events as the ledger reads them, and Vouch.sol's deposits
    (chain), at time until: each day from the contract's first (with no chain, the first money
    event's) split at its end, the last day so far; and in time order each day's split paid
    PAID_S past its end, each deposit credited and each money event applied or refused (a
    second's in that order, its events by id). Given since, this ledger as it was at the
    last second of a day before until, that day's split in it, it is carried on from the next
    day (Ledger.carried): of w's money events and the deposits those dated after since are
    read, so one World serves a ledger and one carried on from it, and the ledger is the same,
    every field, as from the first event (ECONOMICS.md, "A day closed": once a day is fixed,
    what is kept is dated after it); whether since may be is its caller's to ask of it
    (Ledger.carries)."""
    led = since.carried(until, chain) if since else Ledger(params, vouch, until, chain)
    moves = [(e["created_at"], 3, e["id"], e) for e in w.money] + [
        (m.at, 1, i, m) for i, m in enumerate(chain.deposits if chain else ())]
    if led.trials or any(e["kind"] == TRIAL for e in w.money):  # a proof moves nothing till a
        # trial is put
        moves += [(p.at, 2, p.seq, p) for p in w.proofs()]
    if since:
        moves = [m for m in moves if m[0] > since.until]
    first = day_of(since.until) + 1 if since else min(
        (day_of(m[0]) for m in moves), default=None)
    if first is None or first * DAY > until:
        return led
    moves += [(d * DAY + PAID_S, 0, d, None)  # of the day before d: since's last, from it
              for d in range(first + (not since), day_of(until) + 1)]
    moves = iter(sorted(m for m in moves if m[0] <= until))
    pending = next(moves, None)
    for d in range(first, day_of(until) + 1):
        end = min((d + 1) * DAY, until + 1)
        day = Day(d, led.burned)
        while pending and pending[0] < end:
            release(led, pending[0])
            if (m := pending[3]) is None:
                pay(led, led.days[-1])
            elif isinstance(m, Deposit):
                led.balance[m.identity] += m.n
                led.deposited += m.n
            elif isinstance(m, Proof):
                refund(led, m)
            elif why := apply(led, w, m, day):
                led.refused[m["id"]] = why
            pending = next(moves, None)
        release(led, end - 1)
        expire(led, end)
        led.days.append(close(led, w, day, ended := end == (d + 1) * DAY))
        if ended:
            prune(led, d * DAY)
    return led


def release(led, upto):
    """What trials' ends returned to their funders, due at or before upto, credited."""
    while led.returns and led.returns[0][0] <= upto:
        _, who, n = led.returns.pop(0)
        led.balance[who] += n


def refund(led, proof):
    """A proof paid: the oldest open trial of its topic that has a refund left, has not paid its
    identity and whose least payment it meets (the same asset, at least the amount) pays it its
    amount; one whose last refund is paid is done."""
    open_ = led.trials.get(proof.topic, {})
    for id, t in open_.items():
        if proof.identity not in t.paid and proof.asset == t.asset and proof.amount >= t.least:
            t.paid[proof.identity] = None
            t.left -= 1
            led.balance[proof.identity] += t.n
            if not t.left:
                del open_[id]
            break
    if proof.topic in led.trials and not open_:
        del led.trials[proof.topic]


def prune(led, start):
    """Each holder's history of a topic as an award after the day that began at start reads it
    (Ledger.held, over the day before the award, by pay_version): its trades after start and the
    last at or before it, what was held as the day began, kept while that is any; a topic no
    one is in, gone. So a ledger keeps a day of trades, not every one."""
    for d, holders in list(led.history.items()):
        for who, h in list(holders.items()):
            k = bisect(h, start, key=lambda trade: trade[0])
            k -= bool(k and h[k - 1][1])
            if k == len(h):
                del holders[who]
            else:
                del h[:k]
        if not holders:
            del led.history[d]


@dataclass
class Day:
    """A day's awards as its events are applied, and what was burned before it."""
    d: int
    burned_before: int
    awards: list = field(default_factory=list)


def expire(led, end):
    """Each bounty bounty_days old by end: what is left of it burned, as Stack Overflow's is
    lost. No + moves it: a key costs nothing, so a reply's author's other key, its stake behind
    the reply's +, would take of every bounty left (ECONOMICS.md, Bounties)."""
    for b in list(led.bounties.values()):
        if b.at + led.params.bounty_days * DAY < end:
            del led.bounties[b.id]
            led.burned += b.left


def close(led, w, day, ended):
    """A day's split: its awards, each with its top-up, to a reply's author, or across a
    version's holders, talkers and editors. The top-ups are minted once the day has ended, into
    the bank, and the split is paid PAID_S on (pay)."""
    p = led.params
    awarded = sum(a.n for a in day.awards)
    rate = p.top_up if awarded else 0
    split = {"day": day.d, "date": date(day.d), "final": False, "awarded": awarded, "minted": 0,
             "burned": led.burned - day.burned_before,
             "topics": [], "replies": defaultdict(int), "paid": 0}
    topics = {}
    for a in day.awards:
        top = math.floor(a.n * rate)
        split["minted"] += top
        if version := w.version(a.to):
            d = nostr.tag(version, "d") or ""
            t = topics.setdefault(d, {"topic": d, "awarded": 0, "paid": 0,
                                      **{r: defaultdict(int) for r in ROLES}})
            t["awarded"] += a.n
            t["paid"] += a.n + top
            pay_version(led, w, version, a.n + top, a.at, t)
        else:
            split["replies"][w.author(a.to)] += a.n + top
    split["topics"] = [{**t, **{r: by_most(t[r]) for r in ROLES}}
                       for _, t in sorted(topics.items())]
    split["replies"] = by_most(split["replies"])
    split["paid"] = sum(n for part in parts(split) for n in part.values())
    if ended:
        led.minted += split["minted"]
    return split


ROLES = ("editors", "talkers", "holders")


def parts(split):
    """Each part of a day's split, its identities to their VOUCH: the replies', and each topic's
    editors', talkers' and holders'."""
    return [split["replies"], *(t[r] for t in split["topics"] for r in ROLES)]


def pay(led, split):
    """A day's split paid: each identity credited its VOUCH of it, and the split final."""
    for part in parts(split):
        for who, n in part.items():
            led.balance[who] += n
            led.earned[who] += n
    split["final"] = True


def by_most(paid):
    return dict(sorted(paid.items(), key=lambda x: -x[1]))


def pay_version(led, w, version, n, at, out):
    """n across a version's holders (to_holders, by share-seconds over the day before at), the
    talkers it cites (to_talkers, by links) and its editors (the rest, by its words' first
    authors); a part no one is there to take to the editors, floors' dust to its author."""
    p, d = led.params, nostr.tag(version, "d") or ""
    held = {who: s for who in led.history[d] if (s := led.held(d, who, at - DAY, at))}
    holders = split_by(math.floor(n * p.to_holders) if held else 0, held, out["holders"])
    words, links = w.weighed(version)
    talkers = split_by(math.floor(n * p.to_talkers) if links else 0, links, out["talkers"])
    editors = split_by(n - holders - talkers, words or {version["pubkey"]: 1}, out["editors"])
    if dust := n - holders - talkers - editors:
        out["editors"][version["pubkey"]] += dust


def split_by(total, weights, out):
    """total split by integer weights, each floored; what it paid."""
    whole, paid = sum(weights.values()), 0
    for who, n in weights.items():
        if got := total * n // whole if whole else 0:
            out[who] += got
            paid += got
    return paid


def short(what, n, have, of="the balance"):
    """Why a spend of n is refused, None when have covers it."""
    if n > have:
        return f"{what}, {decimal(n)} VOUCH, is more than {of}, {decimal(have)}"
    return None


def apply(led, w, e, day):
    """A money event applied to the ledger at its time; why not, when it is refused."""
    p, who, t, kind = led.params, e["pubkey"], e["created_at"], e["kind"]
    if kind in (GRANT, STAKE, UNSTAKE, BOUNTY, WITHDRAW, TRIAL):
        if (n := amount(nostr.tag(e, "amount"))) is None or n <= 0:
            return "amount is a positive number of VOUCH, at most 6 decimal places"
    if kind == GRANT:
        if who != led.vouch:
            return "only Vouch's key grants test VOUCH"
        if led.chain:
            return "VOUCH comes in by deposit to Vouch.sol: test VOUCH is granted only with no" \
                   " chain"
        if not (to := nostr.tag(e, "p")) or not nostr.HEX64.fullmatch(to):
            return "a grant names its identity by a p tag"
        led.balance[to] += n
    elif kind == STAKE:
        if why := short("a stake", n, led.balance[who]):
            return why
        led.balance[who] -= n
        led.staked[who] += n
    elif kind == UNSTAKE:
        if why := short("an unstake", n, led.staked[who], "the stake"):
            return why
        led.balance[who] += n
        led.staked[who] -= n
    elif kind in (BUY, SELL):
        d, n = nostr.tag(e, "d"), nostr.whole(nostr.tag(e, "shares"), 15)
        if not d or not n:
            return "a d tag names the topic, a shares tag how many, a whole number of at most" \
                   " 15 digits"
        supply = led.supply(d)
        if (began := w.began(d)) is None or began > t:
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
        led.shares[d][who] += n if kind == BUY else -n
        led.history[d][who].append((t, led.shares[d][who]))
    elif kind == BACK:
        d, v = nostr.tag(e, "d"), nostr.tag(e, "e")
        if not d or (dated := w.dated(d, v)) is None or dated > t:
            return "a back names a topic by its d tag and a version of it by an e tag"
        led.backs[d][who] = v
    elif kind == BOUNTY:
        ask = w.note(nostr.tag(e, "e"))
        if not ask or not kb.is_ask(ask) or ask["created_at"] > t:
            return "a bounty names an ask by its e tag"
        if ask["pubkey"] != who:
            return "a bounty is put on an ask by its asker"
        fee = -(-n * p.fee.numerator // p.fee.denominator)
        if why := short("a bounty and its fee", n + fee, led.balance[who]):
            return why
        led.balance[who] -= n + fee
        led.burned += fee
        led.bounties[e["id"]] = Bounty(e["id"], who, ask["id"], t, n)
    elif kind == AWARD:
        b, to, n = led.bounties.get(nostr.marked(e, "bounty")), nostr.marked(e, "award"), \
            amount(nostr.tag(e, "amount"))
        if not b or t >= b.at + p.bounty_days * DAY:
            return "an award names an open bounty by an e tag marked bounty"
        if b.by != who:
            return "a bounty is awarded by whoever put it"
        if n is None or n <= 0 or n > b.left:
            return f"an award is a positive amount, at most the {decimal(b.left)} VOUCH left"
        if w.replied(b.ask, to, t) in (None, who) and not (
                to in w.named(b.ask) and (v := w.version(to)) and v["created_at"] <= t):
            return "an award goes to a reply to the ask, or a version its answer named, by an" \
                   " e tag marked award"
        b.left -= n
        day.awards.append(Award(t, to, n))
    elif kind == TRIAL:
        d, reports = nostr.tag(e, "d"), nostr.whole(nostr.tag(e, "reports"), 15)
        if not d or not reports or reports > p.trial_reports:
            return f"a trial names its topic by a d tag and its refunds, from 1 to" \
                   f" {p.trial_reports}, by a reports tag, a whole number"
        least = next((t for t in e["tags"] if t[:1] == ["least"]), [])
        if len(least) != 3 or not isinstance(least[1], str) or not used.ASSET.fullmatch(
                least[1]) or not (floor := nostr.whole(least[2], used.AMOUNT)):
            return "a trial names the least payment that earns a refund by a least tag: an asset" \
                   " and an amount above zero"
        if (began := w.began(d)) is None or began > t:
            return f"no topic {d!r} yet"
        if n * reports < p.trial_least:
            return f"a trial holds at least {decimal(p.trial_least)} VOUCH"
        builder, builders = who in w.builders(d), w.builders(d)
        if sum((t.by in builders) == builder for t in led.trials.get(d, {}).values()) >= p.trials:
            return f"a topic holds at most {p.trials} open trials" + (
                " of its builders' own" if builder else " but its builders'")
        if why := short(f"a trial of {reports} refunds", n * reports, led.balance[who]):
            return why
        led.balance[who] -= n * reports
        led.trials[d][e["id"]] = Trial(e["id"], who, d, n, reports, t, least[1], floor)
    elif kind == END:
        d = nostr.tag(e, "d") or ""
        trial = led.trials.get(d, {}).get(nostr.tag(e, "e"))
        if not trial or trial.by != who:
            return "an end names an open trial by its d and e tags, and is its funder's"
        del led.trials[d][trial.id]
        if not led.trials[d]:
            del led.trials[d]
        if trial.left:
            led.returns.append((t + PAID_S, who, trial.n * trial.left))
    elif kind == WITHDRAW:
        if not led.chain:
            return NO_CHAIN
        to = PAYEE.fullmatch(nostr.tag(e, "i") or "")
        if not to or to[1] != str(led.chain.id):
            return f"a withdraw names its address by an i tag, ethereum:{led.chain.id}:address:" \
                   "<hex, lowercase> (NIP-73)"
        if why := short("a withdraw", n, led.balance[who]):
            return why
        led.balance[who] -= n
        led.owed[to[2]] += n
    return None


def shown_split(split):
    """A day's split as JSON shows it: amounts in VOUCH."""
    v = as_vouch
    return {"date": split["date"], "final": split["final"],
            **{k: v(split[k]) for k in ("awarded", "minted", "burned", "paid")},
            "replies": {who: v(n) for who, n in split["replies"].items()},
            "topics": [{"topic": t["topic"], "awarded": v(t["awarded"]), "paid": v(t["paid"]),
                        **{r: {who: v(n) for who, n in t[r].items()} for r in ROLES}}
                       for t in split["topics"]]}


def state(c, vouch, until=None, params=PARAMS, chain=None, since=None):
    """The ledger of a store's events (and chain's deposits) at until (now when none), carried
    on from since when given (compute)."""
    return compute(World(c, since), vouch, int(time.time()) if until is None else until, params,
                   chain, since)


def late(e, now=None):
    """Why the relay refuses an event new to the store for its date, None when it does not: one
    dated over TIMELY_S before now, as nostr.problem refuses one dated as far ahead. One the
    store keeps is a duplicate, however old (store.accept)."""
    if e["created_at"] < (time.time() if now is None else now) - TIMELY_S:
        return f"an event new to Vouch is dated within {TIMELY_S // 60} minutes of now"
    return None


def day_end(now):
    """The last second of the last day fixed at now: the last UTC day that ended at least
    TIMELY_S before. The relay takes no event dated in it any more (late), so its ledger is
    the same whenever it is computed: the one published, which never has to fall and is found
    again from its root alone (chain.py), and the one the relay carries on (Ledger.carries)."""
    return day_of(int(now) - TIMELY_S) * DAY - 1


def refusal(c, e, vouch, now=None, params=PARAMS, chain=None, since=None):
    """(why the relay refuses a money event new to the store, None when it takes it; the ledger
    with it then, of every event kept: at TIMELY_S past now, the furthest ahead one is dated),
    both ledgers carried on from since when given (compute), the ledger of a day the relay
    keeps nothing new of, so e is dated after it.
    It is dated as any event new to the store (late), before a ledger is computed for it, and
    of at most MAX_EVENT bytes, since every ledger reads each one kept, whole, and the ledger
    (with chain's deposits) recomputed with it in its place (by time, then id) takes it and
    refuses nothing it took without it. One the store keeps would count twice here: the relay
    answers it a duplicate."""
    now = int(time.time()) if now is None else now
    if why := late(e, now):
        return why, None
    if len(nostr.serialized(e)) > MAX_EVENT:
        return (f"a money event is at most {MAX_EVENT} bytes as its id hashes it (NIP-01): its"
                " kind's tags, its content empty"), None
    w = World(c, since)
    before = compute(w, vouch, now + TIMELY_S, params, chain, since)
    w.money.append(e)  # what either names is read once
    after = compute(w, vouch, now + TIMELY_S, params, chain, since)
    if why := after.refused.get(e["id"]):
        return why, None
    if set(after.refused) - set(before.refused):
        return ("it would leave a money event already taken beyond its balance: date it later",
                None)
    return None, after
