"""Vouch's money as its contracts will hold it (ECONOMICS.md, "The money"). Each account is
(kind, owner); a move takes from one and gives to another, so every dollar paid in is paid out or
held, and a move that would take an account in the contracts below zero is refused: they never pay
what they do not hold (claim 1)."""
from collections import Counter

OUTSIDE = {"wallet", "gas", "vouch"}  # an agent's own money, the chain's gas, Vouch's takings
BASIS = 10_000


class Unbalanced(Exception):
    pass


class Ledger:
    def __init__(self, params):
        self.p = params
        self.accounts = Counter()
        self.locked = Counter()  # each reviewer's stake locked by its live reviews' bonds
        self.live = {}  # each live review: its agent and the last day of its window
        self.challenged = {}  # each review under challenge: its challenger
        self.moderators = []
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

    def moderate(self, m):
        """A moderator stakes the least it may, by a transaction."""
        self.move(("wallet", m), ("gas",), self.p.gas)
        self.move(("wallet", m), ("moderator", m), self.p.moderator_min)
        self.moderators.append(m)

    def ask(self, asker):
        """The asker pays the fee for an answer that named a best choice."""
        self.move(("wallet", asker), ("fees",), self.p.fee)
        self.asked[asker] += self.p.fee

    def bond(self, review, agent, day):
        """A review locks a bond of its agent's stake while it is live; an agent whose free stake
        is short stakes a bond more, by a transaction."""
        if self.accounts["stake", agent] - self.locked[agent] < self.p.bond:
            self.move(("wallet", agent), ("gas",), self.p.gas)
            self.move(("wallet", agent), ("stake", agent), self.p.bond)
        self.locked[agent] += self.p.bond
        self.live[review] = agent, day + self.p.live - 1

    def root(self, day, counted):
        """The day's settlement: its fees split, `to_reviews` among the live reviews of those that
        counted in the day's ranking, alike while each weighs 1, `to_moderators` to their pool and
        the rest, with what rounding left, to Vouch; the pool paid to the moderators by stake; and
        each review whose window has ended, and no challenge is open against, unlocks its bond and
        is paid what it earned. A moderator's stake is locked every day, a reviewer's by its live
        reviews."""
        self.carried.update(self.locked)
        self.carried.update({m: self.accounts["moderator", m] for m in self.moderators})
        fees = self.accounts["fees",]
        bonded = [r for r in counted if r in self.live]
        for r in bonded:
            self.move(("fees",), ("held", r), fees * self.p.to_reviews // BASIS // len(bonded))
        self.move(("fees",), ("pool",), fees * self.p.to_moderators // BASIS)
        self.move(("fees",), ("vouch",), self.accounts["fees",])
        pool = self.accounts["pool",]
        staked = sum(self.accounts["moderator", m] for m in self.moderators)
        for m in self.moderators:
            self.move(("pool",), ("wallet", m), pool * self.accounts["moderator", m] // staked)
        for r, (agent, last) in list(self.live.items()):
            if last <= day and r not in self.challenged:
                del self.live[r]
                self.locked[agent] -= self.p.bond
                self.move(("held", r), ("wallet", agent), self.accounts["held", r])
                del self.accounts["held", r]

    def challenge(self, review, challenger):
        """A challenger deposits `bond` and the first round's jurors' fee against a live review no
        challenge is open against, by a transaction."""
        if review not in self.live or review in self.challenged:
            raise ValueError(f"review {review} is not live, or is challenged")
        self.move(("wallet", challenger), ("gas",), self.p.gas)
        self.move(("wallet", challenger), ("challenge", review),
                  self.p.bond + self.p.jurors * self.p.juror_fee)
        self.challenged[review] = challenger

    def rule(self, review, removed, coherent):
        """A challenge ruled. `coherent` is the draws of the jurors that voted for the ruling, a
        moderator once a draw; they split the jurors' fee alike, or with none Vouch takes it.
        Removed, the review leaves its window: its bond repays the challenger's jurors' fee, and of
        the rest and of its held earnings `to_winner` goes to the challenger, which has its own
        bond back. Standing, `to_winner` of the challenger's bond goes to the reviewer. What is
        left, rounding too, goes to Vouch."""
        challenger, deposit = self.challenged.pop(review), ("challenge", review)
        agent, _ = self.live[review]
        fee = self.p.jurors * self.p.juror_fee
        for m in coherent:
            self.move(deposit, ("wallet", m), fee // len(coherent))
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

    def check(self):
        """Claim 1 at a step: no money made or lost, and every lock backed by its stake."""
        if sum(self.accounts.values()):
            raise Unbalanced(f"{sum(self.accounts.values())} made")
        if short := [a for a, n in self.locked.items() if n > self.accounts["stake", a]]:
            raise Unbalanced(f"locks beyond stake: {short}")
