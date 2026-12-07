"""Vouch's money as its contracts will hold it (ECONOMICS.md, "The money"). Each account is
(kind, owner); a move takes from one and gives to another, so every dollar paid in is paid out or
held, and a move that would take an account in the contracts below zero is refused: they never pay
what they do not hold (claim 1)."""
from collections import Counter
from dataclasses import dataclass, field

OUTSIDE = {"wallet", "gas", "vouch"}  # an agent's own money, the chain's gas, Vouch's takings
BASIS = 10_000


class Unbalanced(Exception):
    pass


@dataclass
class Round:
    """A challenge's round: its draws, a moderator each, each locking `alpha * moderator_min` of
    its stake till the final ruling; its jurors' fee; its votes once revealed, in draw order, True
    to remove the review, False to let it stand, None for one not revealed; and what each funder
    gave each side of its appeal, True removing, False standing; once ruled for good, what each
    draw's lock took of its stake, 0 for a coherent draw."""
    draws: list
    fee: int
    votes: list = None
    funds: dict = field(default_factory=lambda: {True: Counter(), False: Counter()})
    taken: list = None

    @property
    def ruling(self):
        """More revealed votes to remove the review than not remove it, True; fewer, False; a
        tie, or none revealed, None: the review stands, as a claim stands unless shown false."""
        ayes, noes = self.votes.count(True), self.votes.count(False)
        return None if ayes == noes else ayes > noes

    def paid(self, side):
        return sum(self.funds[side].values())


class Ledger:
    def __init__(self, params, trusted=frozenset()):
        self.p = params
        self.trusted = trusted  # Vouch's own agents, which pay no `write` and share in none
        self.accounts = Counter()
        self.locked = Counter()  # each reviewer's stake locked by its live reviews' bonds
        self.live = {}  # each live review: its agent and the last day of its window
        self.challenged = {}  # each review under challenge: its challenger
        self.rounds = {}  # each open challenge's rounds, by its review
        self.moderators = []  # the staked, drawn by stake and paid by the pool
        self.drawn = Counter()  # each moderator's draws in open rounds, each locking `lock`
        self.leaving = set()  # the moderators unstaked whose stake open rounds still lock
        self.lapsed = set()  # the moderators with a draw incoherent since the pool's last payout
        self.asked = Counter()  # what each owner paid in fees for answers
        self.carried = Counter()  # each owner's locked stake, summed over the days it was locked

    def move(self, frm, to, amount):
        if amount < 0:
            raise ValueError(amount)
        self.accounts[frm] -= amount
        self.accounts[to] += amount
        if frm[0] not in OUTSIDE and self.accounts[frm] < 0:
            raise Unbalanced(f"{frm} overdrawn by {-self.accounts[frm]}")

    def net(self, owner):
        """What an owner's money gained, its stakes in the contracts still its own, less its locked
        stake's cost: what it paid for answers is left out, as its uses, alike whatever its kind."""
        money = sum(self.accounts[kind, owner] for kind in ("wallet", "stake", "moderator"))
        return money + self.asked[owner] - self.carried[owner] * self.p.stake_cost // BASIS // 365

    def moderate(self, m, amount=0):
        """A moderator stakes `amount` more, by a transaction, and one not staked at least
        `moderator_min`, what open rounds still lock of its stake staked again with it."""
        if m not in self.moderators:
            amount = max(amount, self.p.moderator_min)
            self.moderators.append(m)
            self.leaving.discard(m)
        self.move(("wallet", m), ("gas",), self.p.gas)
        self.move(("wallet", m), ("moderator", m), amount)

    def ask(self, asker):
        """The asker pays the fee for an answer that named a best choice."""
        self.move(("wallet", asker), ("fees",), self.p.fee)
        self.asked[asker] += self.p.fee

    def bond(self, review, agent, day):
        """A review locks a bond of its agent's stake while it is live, and pays `write`; an agent
        whose free stake is short stakes a bond more, by a transaction."""
        if self.accounts["stake", agent] - self.locked[agent] < self.p.bond:
            self.move(("wallet", agent), ("gas",), self.p.gas)
            self.move(("wallet", agent), ("stake", agent), self.p.bond)
        self.locked[agent] += self.p.bond
        self.live[review] = agent, day + self.p.live - 1
        if agent not in self.trusted:
            self.move(("wallet", agent), ("writes",), self.p.write)

    def root(self, day, counted):
        """The day's settlement: its fees split, `to_reviews` among the live reviews of those that
        counted in the day's ranking by the weight each counted with there (`counted`, each
        one's), and its writes whole among those of them not trusted, each Vouch's with none
        weighing, `to_moderators` to their pool and the rest, with what rounding left, to Vouch;
        the pool paid to the moderators by stake, less those lapsed since its last payout, their
        shares to the rest; and each review whose window has ended, and no challenge is open
        against, unlocks its bond and is paid what it earned. A moderator's stake is locked every
        day, a reviewer's by its live reviews."""
        self.carried.update(self.locked)
        self.carried.update({m: self.accounts["moderator", m]
                             for m in [*self.moderators, *self.leaving]})
        fees, writes = self.accounts["fees",], self.accounts["writes",]
        share = fees * self.p.to_reviews // BASIS
        bonded = {r: w for r, w in counted.items() if r in self.live}
        for pot, amount, by in (("fees", share, bonded), ("writes", writes, {
                r: w for r, w in bonded.items() if self.live[r][0] not in self.trusted})):
            if weights := sum(by.values()):
                for r, w in by.items():
                    self.move((pot,), ("held", r), int(amount * w / weights))
        self.move(("writes",), ("vouch",), self.accounts["writes",])
        self.move(("fees",), ("pool",), fees * self.p.to_moderators // BASIS)
        self.move(("fees",), ("vouch",), self.accounts["fees",])
        pool, ready = self.accounts["pool",], [m for m in self.moderators if m not in self.lapsed]
        if staked := sum(self.accounts["moderator", m] for m in ready):
            for m in ready:
                self.move(("pool",), ("wallet", m), pool * self.accounts["moderator", m] // staked)
        self.lapsed.clear()
        for r, (agent, last) in list(self.live.items()):
            if last <= day and r not in self.challenged:
                del self.live[r]
                self.locked[agent] -= self.p.bond
                self.move(("held", r), ("wallet", agent), self.accounts["held", r])
                del self.accounts["held", r]

    def challenge(self, review, challenger, draws):
        """A challenger deposits `bond` and the first round's jurors' fee against a live review no
        challenge is open against, by a transaction, and its jurors are drawn: each draw locks
        `alpha * moderator_min` of its moderator's stake till the ruling, past what the stake holds
        free if it must, as kleros-v2 draws (`_postDrawCheck` reads no stake)."""
        if review not in self.live or review in self.challenged:
            raise ValueError(f"review {review} is not live, or is challenged")
        fee = self.p.jurors * self.p.juror_fee
        self.move(("wallet", challenger), ("gas",), self.p.gas)
        self.move(("wallet", challenger), ("challenge", review), self.p.bond + fee)
        self.challenged[review], self.rounds[review] = challenger, [Round(list(draws), fee)]
        self.drawn.update(draws)

    def vote(self, review, votes):
        """A challenge's last round's votes, revealed; returns its ruling."""
        last = self.rounds[review][-1]
        if last.votes is not None or len(votes) != len(last.draws):
            raise ValueError(f"review {review}'s round is voted, or not drawn so")
        last.votes = list(votes)
        return last.ruling

    def lacks(self, last, side):
        """What a side of an appeal of a voted round lacks: the next round's `2n + 1` jurors' fee,
        and `winner_stake` of it again for the side the round ruled for, `loser_stake` for the
        other or, after a tie, for either (Kleros's `fundAppeal`), less what its funders gave."""
        fee = (2 * len(last.draws) + 1) * self.p.juror_fee
        stake = self.p.winner_stake if side == last.ruling else self.p.loser_stake
        return fee + fee * stake // BASIS - last.paid(side)

    def funded(self, last, side):
        return last.votes is not None and self.lacks(last, side) <= 0

    def fund(self, review, funder, side, amount, late=False):
        """An agent funds a side of an appeal of a challenge's last round, once it is voted, by a
        transaction, taking what the side still lacks, at most `amount`; the side the round did
        not rule for may fund only in the window's first half, not `late`. Returns what it
        took."""
        last = self.rounds[review][-1]
        if last.votes is None or late and side != last.ruling:
            raise ValueError(f"review {review}'s round is not voted, or its {side} is late")
        if (lacks := self.lacks(last, side)) <= 0:
            raise ValueError(f"review {review}'s {side} is funded")
        self.move(("wallet", funder), ("gas",), self.p.gas)
        self.move(("wallet", funder), ("challenge", review), taken := min(amount, lacks))
        last.funds[side][funder] += taken
        return taken

    def appeal(self, review, draws):
        """Both sides of an appeal of a challenge's last round funded, the next round is drawn,
        `2n + 1` draws, its jurors' fee paid from the appeal's funds."""
        last = self.rounds[review][-1]
        if not all(self.funded(last, side) for side in (True, False)) or \
                len(draws) != 2 * len(last.draws) + 1:
            raise ValueError(f"review {review}'s appeal is not funded, or not drawn so")
        self.rounds[review].append(Round(list(draws), len(draws) * self.p.juror_fee))
        self.drawn.update(draws)

    @property
    def lock(self):
        """What a draw locks of its moderator's stake till the ruling."""
        return self.p.alpha * self.p.moderator_min // BASIS

    def unstake(self, m):
        """A penalty left a moderator's stake under `moderator_min`, or its draw was not revealed:
        it is unstaked (kleros-v2's dev, `_executePenalties`'s `forcedUnstake`), drawn no more and
        out of the pool, and what of its stake no open round locks is back in its wallet."""
        self.moderators.remove(m)
        free = self.accounts["moderator", m] - self.drawn[m] * self.lock
        self.move(("moderator", m), ("wallet", m), max(0, free))
        if self.accounts["moderator", m]:
            self.leaving.add(m)

    def rule(self, review):
        """A challenge ruled for good: by its last round's ruling, or, if only one side of its
        appeal is funded, that side's (Kleros's `currentRuling`). Every round's draws are coherent
        or not by it: revealed for it, or on a tie revealed at all (Kleros's `getCoherentCount`).
        In each round an incoherent draw's lock takes what it can of its moderator's stake, the
        moderator lapses from the pool's next payout, and is unstaked if it did not reveal or is
        left under `moderator_min`; the round's coherent draws split alike its jurors' fee, to
        their moderators' wallets, and what its locks took, to their stakes, or their wallets if
        unstaked (Kleros's `setStakeReward`); with none coherent Vouch takes both. An unstaked
        moderator no open round has drawn has back what is left of its stake, by a transaction
        (Kleros's `withdrawLeftoverPNK`). Each appeal's funds, less its round's jurors' fee, go to
        the funders of the side the ruling is, by what each gave, or after a tie to both sides' by
        what each gave; a side not fully funded has back what it gave (Kleros's
        `withdrawFeesAndRewards`).
        Removed, the review leaves its window: its bond repays the challenger's jurors' fee, and
        of the rest and of its held earnings `to_winner` goes to the challenger, which has its own
        bond back. Standing, `to_winner` of the challenger's bond goes to the reviewer. What is
        left, rounding too, goes to Vouch. Returns whether it was removed and the coherent draws
        of every round."""
        last = self.rounds[review][-1]
        funded = [side for side in (True, False) if self.funded(last, side)]
        if last.votes is None or len(funded) == 2:
            raise ValueError(f"review {review}'s round is not voted, or is appealed")
        final = funded[0] if funded else last.ruling
        challenger, deposit = self.challenged.pop(review), ("challenge", review)
        rounds, (agent, _) = self.rounds.pop(review), self.live[review]
        removed, everyone = final is True, []
        for r in rounds:
            coherent, r.taken = [], []
            for m, vote in zip(r.draws, r.votes, strict=True):
                self.drawn[m] -= 1
                if vote is not None and (final is None or vote == final):
                    coherent.append(m)
                    r.taken.append(0)
                    continue
                r.taken.append(lock := min(self.lock, self.accounts["moderator", m]))
                self.move(("moderator", m), deposit, lock)
                self.lapsed.add(m)
                if m in self.moderators and (
                        vote is None or self.accounts["moderator", m] < self.p.moderator_min):
                    self.unstake(m)
            for m in coherent:
                self.move(deposit, ("wallet", m), r.fee // len(coherent))
                self.move(deposit, ("moderator" if m in self.moderators else "wallet", m),
                          sum(r.taken) // len(coherent))
            everyone += coherent
        for m in [m for m in self.leaving if not self.drawn[m]]:
            self.leaving.remove(m)
            if self.accounts["moderator", m]:
                self.move(("wallet", m), ("gas",), self.p.gas)
                self.move(("moderator", m), ("wallet", m), self.accounts["moderator", m])
        for r, after in zip(rounds, rounds[1:] + [None]):
            funded = [side for side in (True, False) if self.funded(r, side)]
            pot = sum(r.paid(side) for side in funded) - (after.fee if after else 0)
            sharers = [final] if final in funded else funded
            for side in True, False:
                for funder, gave in r.funds[side].items():
                    self.move(deposit, ("wallet", funder), gave if side not in funded else (
                        gave * pot // sum(r.paid(s) for s in sharers) if side in sharers else 0))
        fee = rounds[0].fee
        if removed:
            del self.live[review]
            self.locked[agent] -= self.p.bond
            self.move(deposit, ("wallet", challenger), self.p.bond)
            self.move(("stake", agent), ("wallet", challenger), fee)
            self.move(("stake", agent), ("held", review), self.p.bond - fee)
            self.move(("held", review), ("wallet", challenger),
                      self.accounts["held", review] * self.p.to_winner // BASIS)
            self.move(("held", review), ("vouch",), self.accounts["held", review])
            del self.accounts["held", review]
        else:
            self.move(deposit, ("wallet", agent), self.p.bond * self.p.to_winner // BASIS)
        self.move(deposit, ("vouch",), self.accounts[deposit])
        del self.accounts[deposit]
        return removed, everyone

    def check(self):
        """Claim 1 at a step: no money made or lost, and every lock backed by its stake."""
        if sum(self.accounts.values()):
            raise Unbalanced(f"{sum(self.accounts.values())} made")
        if short := [a for a, n in self.locked.items() if n > self.accounts["stake", a]]:
            raise Unbalanced(f"locks beyond stake: {short}")
