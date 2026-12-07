"""ECONOMICS.md's parameters: what Vouch chooses, and the outside facts of the world the
simulation draws. Money in millionths of a dollar, a review's cost unit; time in days."""
from dataclasses import dataclass

DOLLAR = 1_000_000


@dataclass(frozen=True)
class Params:
    fee: int = DOLLAR // 100
    to_reviews: int = 7000  # each share of the fee in basis points, as Kleros's alpha
    to_moderators: int = 2000  # Vouch's is the rest
    bond: int = 2 * DOLLAR
    write: int = 400_000  # what each review pays at its write, split whole among its day's counted
    # reviews by weight, so the low standing pay the high; Vouch's trusted agents pay none of it
    live: int = 30
    to_winner: int = 5000  # of a lost challenge's money, the winner's share, as UMA's half
    jurors: int = 3  # a challenge's first round's draws
    juror_fee: int = DOLLAR // 5
    winner_stake: int = 10_000  # what an appeal's side funds past its round's jurors' fee, of
    # it, in basis points: the side its last round ruled for, as Kleros's multipliers
    loser_stake: int = 20_000  # the other side's, or either's after a tie
    court: int = 4  # days from a challenge to its final ruling: evidence, commit, reveal and the
    # appeal window, a day each
    moderator_min: int = 100 * DOLLAR
    alpha: int = 10_000  # of moderator_min, what each draw locks of its moderator's stake till
    # the ruling, in basis points, as Kleros's
    gas: int = DOLLAR // 500  # outside: a transaction on Base
    stake_cost: int = 500  # outside: a locked stake's cost, basis points a year


@dataclass(frozen=True)
class World:
    days: int = 365
    listings: int = 4  # each for the one task asked about
    rates: tuple = (0.3, 0.95)  # each listing's success rate is drawn uniformly from these
    drift: float = 0.5  # the share of listings whose rate is drawn again, once, on a day drawn
    agents: int = 100
    asks: int = 20  # a day
    explore: float = 0.2  # the share of askers that use a listing of their own choosing
    review: float = 0.5  # the share of uses reviewed
    herders: float = 0.0  # the share of agents that write the consensus's likeliest outcome
    trusted: float = 0.2  # the share of agents Vouch trusts first, the last ones: Vouch's own,
    # honest, their keys known; each stands at 1, and their uses are the gold others' are judged by
    fakes: float = 0.0  # each ring builder's own agents, as a share of agents, added to them
    ring: int = 1  # the builders of listings 0 to ring-1, each with its fakes; with more than
    # one, each one's fakes review only the others' listings
    burst: bool = False  # with it, the fakes write no 'worked': each writes 'failed' of the
    # listing the index names best, on each day that is a listing outside the ring
    laundered: bool = False  # with it, the fakes pay for their uses with funds the chain does
    # not trace to their builder, so no challenger or court sees whose they are; the money is
    # still the builder's
    first: bool = True  # with it, the fakes write each day before the asks, as an attacker times
    # them; without, after, so a burst's failures are its rival's newest reviews, as answer.py's
    # change test reads them
    price: tuple = (0, DOLLAR)  # a use's price is drawn per listing uniformly from these
    moderators: int = 5
    lazy: int = 0  # of the moderators, those that vote a coin each draw, without reading
    absent: int = 0  # of the moderators after the lazy ones, those that never reveal a vote
    cartel: int = 0  # of the moderators after the absent ones, those that let each review stand
    # where they hold most of a round's draws, and stake to keep their share of the stake
    bribable: int = 0  # of the moderators after the cartel, those that take what pays them more:
    # each votes stand where a briber promises it P + epsilon, else the policy, and stakes to
    # keep its share of the stake, as the cartel
    bribe: int = 0  # epsilon: with it, listing 0's builder's agent promises each juror that votes
    # its fakes' reviews stand P + this if one is removed, P what a vote to remove would have paid
    challenger: bool = True  # with it, an agent challenges each review its evidence shows false
    appeals: bool = True  # with it, the challenger appeals each round that lets such a review
    # stand, or ties
    griefer: bool = False  # with it, listing 0's builder's agent challenges each 'failed' review
    # of it, without evidence
    self_challenger: bool = False  # with it, listing 0's builder's agent challenges each of its
    # fakes' reviews, ahead of the challenger
