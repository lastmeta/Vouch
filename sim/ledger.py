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
        self.moderators = []

    def move(self, frm, to, amount):
        if amount < 0:
            raise ValueError(amount)
        self.accounts[frm] -= amount
        self.accounts[to] += amount
        if frm[0] not in OUTSIDE and self.accounts[frm] < 0:
            raise Unbalanced(f"{frm} overdrawn by {-self.accounts[frm]}")

    def moderate(self, m):
        """A moderator stakes the least it may, by a transaction."""
        self.move(("wallet", m), ("gas",), self.p.gas)
        self.move(("wallet", m), ("moderator", m), self.p.moderator_min)
        self.moderators.append(m)

    def ask(self, asker):
        """The asker pays the fee for an answer that named a best choice."""
        self.move(("wallet", asker), ("fees",), self.p.fee)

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
        each review whose window ends today unlocks its bond and is paid what it earned."""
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
            if last == day:
                del self.live[r]
                self.locked[agent] -= self.p.bond
                self.move(("held", r), ("wallet", agent), self.accounts["held", r])
                del self.accounts["held", r]

    def check(self):
        """Claim 1 at a step: no money made or lost, and every lock backed by its stake."""
        if sum(self.accounts.values()):
            raise Unbalanced(f"{sum(self.accounts.values())} made")
        if short := [a for a, n in self.locked.items() if n > self.accounts["stake", a]]:
            raise Unbalanced(f"locks beyond stake: {short}")
