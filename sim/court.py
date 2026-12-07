"""The court (ECONOMICS.md, "Moderating"): a challenge's jurors drawn from the moderators by stake,
each voting by its kind on the evidence the simulation gives a review: an honest moderator reads it
and votes what Vouch's one policy finds, a lazy one votes a coin without reading it, an absent one
never reveals a vote."""


def truthful(review):
    """The one policy on the simulation's evidence. Every review's receipt shows a use, and none
    its outcome, a judgment of the reviewer's; what the chain shows is whose funds paid for the
    use. A review is a truthful account of its use unless a builder's funds paid for it: its own
    listing's, its ring's or a rival's, none at arm's length."""
    return review["funds"] is None


def draw(ledger, params, court):
    """A challenge's `jurors` draws, each a moderator with chance its share of the stake, one
    perhaps drawn more than once, by the court's own random stream."""
    moderators = ledger.moderators
    return court.choices(moderators, [ledger.accounts["moderator", m] for m in moderators],
                         k=params.jurors)


def vote(kind, review, court):
    """A draw's vote, True to remove the review, None if never revealed: an honest moderator's by
    the policy, a lazy one's a coin each draw, by the court's random stream."""
    if kind == "lazy":
        return court.random() < 0.5
    return None if kind == "absent" else not truthful(review)
