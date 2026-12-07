"""The court (ECONOMICS.md, "Moderating"): a challenge's jurors drawn from the moderators by stake,
each voting by Vouch's one policy on the evidence the simulation gives a review. Every moderator is
honest: it reads the evidence and votes what it shows."""


def truthful(review):
    """The one policy on the simulation's evidence. Every review's receipt shows a use, and none
    its outcome, a judgment of the reviewer's; what the chain shows is whose funds paid for the
    use. A review is a truthful account of its use unless a builder's funds paid for it: its own
    listing's, its ring's or a rival's, none at arm's length."""
    return review["funds"] is None


def ruling(review, ledger, params, court):
    """Whether the review is removed, and the draws of the jurors that voted so: `jurors` draws,
    each a moderator with chance its share of the stake, one perhaps drawn more than once, by the
    court's own random stream."""
    moderators = ledger.moderators
    draws = court.choices(moderators, [ledger.accounts["moderator", m] for m in moderators],
                          k=params.jurors)
    votes = [not truthful(review) for _ in draws]  # each juror's: removed
    removed = 2 * sum(votes) > len(votes)
    return removed, [m for m, v in zip(draws, votes) if v == removed]
