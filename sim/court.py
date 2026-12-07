"""The court (ECONOMICS.md, "Moderating"): a challenge's jurors drawn from the moderators by stake,
each voting by its kind on the evidence the simulation gives a review: an honest moderator reads it
and votes what Vouch's one policy finds, a lazy one votes a coin without reading it, an absent one
never reveals a vote, a cartel's members, knowing each other's draws, let the review stand where
they hold most of a round's, and a bribable one votes stand where a briber promises it P + epsilon
(Buterin's attack), which makes that vote pay more whatever the ruling."""


def truthful(review):
    """The one policy on the simulation's evidence. Every review's receipt shows a use, and none
    its outcome, a judgment of the reviewer's; what the chain shows is whose funds paid for the
    use. A review is a truthful account of its use unless a builder's funds paid for it: its own
    listing's, its ring's or a rival's, none at arm's length."""
    return review["funds"] is None


def draw(ledger, k, court):
    """A round's `k` draws, each a moderator with chance its share of the stake, one perhaps drawn
    more than once, by the court's own random stream."""
    moderators = ledger.moderators
    return court.choices(moderators, [ledger.accounts["moderator", m] for m in moderators],
                         k=k)


def votes(kinds, review, draws, court, bribed=False):
    """A round's votes, in draw order, True to remove the review, None if never revealed: an
    honest moderator's by the policy, a lazy one's a coin each draw, by the court's random stream,
    an absent one's never; a cartel's False, to let the review stand, where its members hold most
    of the round's draws, else the policy's, as a vote it cannot win would only lose their locks;
    a bribable one's False where the review is `bribed`, else the policy's."""
    policy = not truthful(review)
    ours = 2 * sum(kinds[m] == "cartel" for m in draws) > len(draws)

    def vote(kind):
        if kind == "lazy":
            return court.random() < 0.5
        if kind == "absent":
            return None
        if kind == "cartel" and ours or kind == "bribable" and bribed:
            return False
        return policy
    return [vote(kinds[m]) for m in draws]


def promised(round, epsilon):
    """What a briber owes each draw of a round of a review removed for good that voted it stand,
    as (draw's index, amount): P + `epsilon`, P what a vote to remove would have paid the draw,
    the lock its vote lost and an equal share, among the round's coherent draws and it, of the
    round's jurors' fee and the locks the others lost. So a vote for stand pays more than one to
    remove, by `epsilon`, if the review is removed, and by the lock if it stands."""
    coherent, lost = round.votes.count(True), sum(round.taken)
    return [(i, taken + (round.fee + lost - taken) // (coherent + 1) + epsilon)
            for i, (vote, taken) in enumerate(zip(round.votes, round.taken)) if vote is False]
