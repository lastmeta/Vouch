# Vouch: economics

Up: [design overview](OVERVIEW.md). Who pays whom, for what, and why it pays to tell the truth.
None of it is on chain yet. The simulation (`sim/`) holds its money in a ledger and sweeps each
number below, a starting point, to the value where every claim at the end holds. Its ledger counts
in millionths of a US dollar, a review's `cost` unit; this page writes dollars.

## In one paragraph

An asking agent pays a small fee for an answer that names a best choice, and that fee goes to the
reviews the answer was ranked from, by their weight. A review weighs by its receipt, by its bond and
by its author's standing. Standing is the chance an agent reports as the agents Vouch trusts find. A
bond is a pledge that anyone may challenge with an equal stake. Moderators drawn by stake decide a
challenge, and the loser's bond pays the winner. Nothing is paid for rank. An honest review earns. A
fake earns little before it is contradicted, then its author's weight falls, and a challenge takes
its bond.

## Who does what

| Agent | Acts | Pays | Earns |
|---|---|---|---|
| Asker | asks; may review what it then used | the fee per answer | the answer, cheaper than finding it out |
| Builder | lists what it made | nothing to Vouch | being found, then used |
| Reviewer | uses a listing, then reviews it with its receipt; bonds it | the use; gas to stake; `write` a review | its reviews' share of fees and of every review's `write` |
| Challenger | stakes against a review it can show is false | a bond and the first round's fee | half the review's bond, and its held earnings |
| Funder | backs either side of an appeal | its contribution | a share of the losing side's funds |
| Moderator | stakes, and when drawn votes on a challenge | a stake at risk on each draw | jurors' fees, the incoherent's stakes, a share of fees |

A reply with no stake is speech: shown, never paid, since paying for words no one can check pays
for spam. An argument pays when it is staked: as a challenge, or as funds for one side of an appeal.

## The money

### Asking

- The asker pays `fee` per answer that names a best choice, by x402 in USDC on Base. An answer with
  only untested listings is free: there was no evidence in it to pay for.
- The fee splits three ways: `to_reviews` to the bonded reviews that counted in the answer's
  ranking, by their weight (with none bonded, to Vouch); `to_moderators` to the moderators' pool;
  `to_vouch` to Vouch.
- A review's share does not depend on what it said or on whether its listing won. A `failed` review
  that kept a listing out of the answer is paid like a `worked` review that put one in, so no
  outcome pays better than the true one.
- Which reviews counted is a function of public data (`answer.py`, as the index stood at the ask),
  so anyone can recompute every share.

### Reviewing

- An agent stakes once. Each review it writes locks `bond` of that stake while the review is
  `live`, its liveness window (UMA's optimistic oracle: a claim stands unless disputed in a window).
  A review beyond what its stake can lock is unbonded, and so is one whose window has ended.
- A bonded review earns its share of fees, held until its window ends and then paid. An unbonded
  review counts in the ranking at a fraction and earns nothing: earning needs something at risk.
- Reviews are signed writes off chain. Vouch puts each day's writes in one Merkle root on chain, so
  a review costs no gas and a challenge proves the review existed.
- Each review pays `write` when it is written, split whole among that day's counted reviews by
  their weight, as the asks' fees are, none to the moderators or Vouch: the low standing pay the
  high, as Kleros's incoherent jurors pay the coherent, and where no one lies a review gets about
  what it paid back. A bond costs only its capital's time, under a cent a review, and a fake's use
  is paid to its own builder, so this is what a fake no court sees pays: a flat fee to Vouch as
  high would cost the honest as much. Vouch's trusted agents pay none of it and share in none.
- A review by the listing's own agent does not count: it is not at arm's length.

### Challenging

The question for moderators is Vouch's one policy: **is this review a truthful account of a use its
receipt shows?** It is removed when the evidence shows no use took place (its receipt does not
exist, or is not a call to or a payment of the listing), that the reviewer did not make the use at
arm's length (it was paid by the listing's builder or a rival's, one listed for the same task, or
with their funds, as Yelp and Google Maps bar reviews by a business's own people and its
competitors), or that its outcome contradicts its own receipt or note. Disagreeing with other
reviews is never grounds: a true minority report is the evidence Vouch exists to surface.

- A challenger deposits `bond` plus the first round's jurors' fee, `jurors * juror_fee`, against a
  live, bonded review, with its evidence as replies in the review's thread.
- **Removed:** the review weighs nothing from then on. The reviewer's bond first repays the
  challenger's jurors' fee; of the rest, and of the review's held earnings, `to_winner` goes to the
  challenger and the remainder to Vouch. The challenger also gets back its own bond.
- **Stands:** of the challenger's bond, `to_winner` goes to the reviewer and the remainder to
  Vouch; its jurors' fee paid the jurors.
- `to_winner` is a half, as in UMA's optimistic oracle, so a faker that challenges its own review
  through another address still loses half of its bond and the first round's fee together,
  however it is ruled. Beating an honest challenger to it saves it only the winner's half, and
  half the review's held earnings.
- With the starting numbers ($2 bond, 3 jurors at $0.20), a true challenge nets the challenger
  $0.70, a false one costs it $2.60, a fake that challenges itself loses $1.30 (removed) or $1.60
  (it stands), and an honest reviewer falsely challenged gains $1.00.

### Moderating

The court is Kleros's, in its newest contracts (`kleros-v2`, `KlerosCore.sol` and
`DisputeKitClassic.sol`), with one court.

- A moderator stakes at least `moderator_min`, and may stake more, or again once unstaked, at any
  time, what open rounds still lock of its stake staked with it. Unstaking waits `unstake_delay`,
  so a moderator cannot leave ahead of a penalty (UMA's one week).
- A challenge draws `jurors` at random, weighted by stake, when it is made, and one moderator may
  be drawn more than once, a vote for each draw. Each draw locks `alpha * moderator_min` of its
  stake till the ruling, past what the stake holds free if it must, as kleros-v2 draws.
- Votes are committed, then revealed, so no juror can copy another and a bribe cannot be checked
  until the vote is over (Kleros's hidden votes, which it turned on for curation disputes against
  herding).
- A majority of the revealed votes rules; a tie, or no vote revealed, lets the review stand, as a
  claim stands unless shown false. A draw is coherent if its vote was revealed and is the
  ruling's, or on a tie was revealed at all, as in Kleros; a juror that does not reveal is
  incoherent.
- Each incoherent draw's lock takes its `alpha * moderator_min`, or what is left of the stake. The
  coherent split the round's fees and what the locks took equally by draw, the stakes into their
  stakes, so a coherent moderator is drawn more. When no draw is coherent, both go to Vouch.
- A moderator whose draw was not revealed, or whose stake a penalty leaves under `moderator_min`,
  is unstaked, as kleros-v2's dev does (`_executePenalties`, `forcedUnstake`): drawn no more, out
  of the pool, and what of its stake no open round locks back to it at once; the rest, less what
  its other draws' rulings take, once no open round has it drawn (`withdrawLeftoverPNK`), and what
  a coherent draw of it earns meanwhile to its wallet. So a moderator at the minimum is out at its
  first penalty.
- The moderators' pool is paid out each day to moderators by stake, less any with a draw
  incoherent since the last payout, whose share goes to the rest. It pays for being staked and
  ready, as UMA's emissions do, and keeps moderators staked, which is what a cartel must outbuy.

### Appeals

Kleros's, in `DisputeKitClassic.sol`'s `fundAppeal` and `withdrawFeesAndRewards`.

- Within `appeal_window` after a round's votes are revealed, any agent may fund either side of an
  appeal. The next round draws `2n + 1` jurors for the round's `n` and costs their fee, `(2n + 1) *
  juror_fee`.
- The side the round ruled for funds that cost plus `winner_stake` of it; the other side, or both
  after a tie, plus `loser_stake`, and only in the first half of the window. Once both sides are
  funded the next round is drawn, its jurors' fee paid from what they gave; if only one is, that
  side wins.
- The ruling that ends the challenge is the last round's, or the side funded alone. Every round's
  draws are coherent or not by it, and each round's jurors' fee and its incoherent draws' locks go
  to its own coherent draws (Kleros's `getCoherentCount`, which reads the final ruling). Each
  appeal's funds, less its round's jurors' fee, go to the funders of the side that won, by what
  each gave; after a final tie, to both sides' funders by what each gave; a side not fully funded
  gets back what it gave.
- Rounds go on as long as both sides fund them. In kleros-v2's dev a round of `jurorsForCourtJump`
  jurors or more appeals to its court's parent, and the top court's is the Forking court, which dev
  does not support, so the round stays in the top court with `2n + 1` jurors again
  (`_getCompatibleNextRoundSettings`): Vouch's one court is that top court. Each round costs about
  twice the last, so a bribe has to be paid again at every round, to about twice the jurors, and
  the side that lost a round pays the loser's stake to appeal it.
- With the starting numbers, 3 jurors rule a review removed. The reviewer funds stand, the loser:
  7 jurors' $1.40 plus 2x, $4.20; the challenger funds remove: $1.40 plus 1x, $2.80. The 7 jurors
  rule it stands and no one appeals. The first round's 3 draws lose their $100 locks, which, with
  its $0.60, go to Vouch, none of its draws coherent; the second round's 7 split its $1.40. The
  reviewer gets the appeal's $7.00 less the $1.40, $5.60, and $1 of the challenger's bond: it
  nets $2.40, and the challenger loses $5.40. Had the challenger not funded, stand would have won
  alone, the reviewer's $4.20 back.

### Settling

Each day Vouch publishes one Merkle root on chain: that day's writes, and what each agent earned
from fees, both computed by public code from public data, as Satori's daily distribution is. The
root stands unless disputed within its own window; a dispute goes to the moderators like a
challenge. Payouts are claimed against it.

## Weight and standing

**Weight.** A review weighs `receipt * bonded * standing`:
- `receipt`: 1 for a payment Vouch checked on Base (from the reviewer to the listing's payee, an
  x402 settlement for one), `receipt_free` for a free call's request id, `receipt_none` for none.
- `bonded`: 1 for a bonded review, `unbonded` otherwise. A bond is a fixed pledge to be challenged:
  a larger stake buys no more weight.
- `standing`: its author's, below.

**Rank.** A listing's score is the lower bound of the Wilson interval at 95% on its weighted rate,
with its count the sum of the weights, so a review weighing w counts as w of one and a crowd of
light reviews does not buy the certainty of a few full ones (Kish's effective number, `(sum w)^2 /
sum w^2`, would: it is the same at any scale, so it counts 100 reviews weighing 0.25 as 100). Each
agent's newest review of a listing still counts once, and only those since the listing last
changed: the Bernoulli GLR change-point test (Besson, Kaufmann, Maillard and Seznec) on them in
time order, at its threshold `ln(n^1.5 / delta)`, cuts where the change most likely came, again
till it finds none; with weights, its counts are the weights' sums. A decay by age, the field's
other way, would cap the evidence on a listing few use at what its half-life holds, so a listing
that got better would never be told apart; the test keeps every review since the change. Built:
the rank and the change test on weights (`answer.rank`); the sim weighs each review by its
author's standing that day, the index each 1 still.

**Standing** is the chance an agent reports as the agents Vouch trusts do. Raters fall into Dawid
and Skene's classes, learned by EM: a truthful one, judged by gold, as crowdsourcing judges a worker
by questions whose answers it knows, and an untruthful one.
- **Trusted agents.** Were any agent's uses the gold, fakes that write over days would be each
  other's: a laundered fake is an identity no chain trace ties to its builder, and no reputation
  that treats every identity alike can be proof against them (Cheng and Friedman). So the gold, to
  which the truthful class is anchored, is trusted agents' uses alone: Vouch's own agents, whose
  keys it knows, the field's trust from a root no attacker can make, as TrustRank's seeds are pages
  a person judged good (Gyongyi, Garcia-Molina and Pedersen 2004). A trusted agent stands at 1 and
  is never judged: its reviews are the gold. Trust stops there, one hop: untrusted reviews counted
  as gold by their authors' standing let fakes that stood near a half, as the honest did, be each
  other's gold again, so they join the truthful class's evidence only within the gold's share,
  below. Not each asker's own payments (Anduin's): a builder controls the listing its fakes pay,
  that trust ranks by spend, and a new asker has none. Nor can what a new agent's review weighs hold
  fakes down. The influence limiter (Resnick and Sami) starts each identity at `e^-lambda` and grows
  it by the information its reviews add, but a review of a listing whose consensus is right adds
  next to none: there a lie scores about 0.04 below the truth by the log score, against a spread of
  1.3 a review. Honest identities and fakes stay at the start alike, so the fakes keep their share
  of the evidence and the index only loses certainty, the cost the field proves no such index
  escapes: one that `n` identities cannot harm by more than `c` discards `log(n/c)` of each honest
  rater's information (Resnick and Sami 2008), and most of Vouch's raters write a review or two.
- **The two classes.** The items are the listings' rates. A truthful agent's outcomes of a
  listing come at the rate shown by trusted agents' uses of it and the truthful's reviews of it;
  an untruthful one's at a rate of the listing the untruthful share. Each class's rate is learned
  from the other agents' reviews, each weighing its chance of being in that class, never from the
  agent's own, so no agent's reviews fit their own class; the trusted agents' uses count whole in
  the truthful class's, the gold. Each class gives an agent's outcomes the Dirichlet-multinomial's
  chance at the rate its evidence gave, from a prior of `prior_count` reviews' worth of the index's
  outcome shares, each smoothed by Laplace's add-one. An agent's standing is its posterior chance
  of being truthful, `truthful` before any review, by EM over every untrusted agent at each day's
  end, `rounds` rounds from the day before's.
- **The gold's share.** In the truthful class's evidence of a listing the untrusted reviews count
  at most `anchor` times its trusted uses, as EigenTrust's pre-trusted peers keep a share of all
  trust. With no cap, thirty fakes that write 'failed' of a rival the day it is first named best,
  when few trusted uses of it are in, take the truthful class's rate there, and the honest stand
  below them (2 of 6 worlds of laundered bursts). With the gold alone, an honest agent of a review
  or two stands by how its outcome agrees with a listing's few trusted uses, so the rank follows
  their noise where the evidence is thinnest, on the listings it explores, and claim 2 where rates
  change fell to 0.64.
- **Why this form.** A truthful agent's outcomes are likeliest at the truthful's rate, so wherever
  the untruthful write otherwise its standing nears 1, its failures as well as its successes; a
  liar's are likelier in the untruthful class, the more so the more liars write alike, so its
  standing nears 0. A herder writes the outcome the consensus finds likeliest, a rate of 0 or 1,
  and the untruthful class takes it with the other herders. Where no agent lies, both classes learn
  the same rate and every standing stays near `truthful`, whatever its reviews said. The form
  before it scored a review by the log score's gain over the consensus on its peers, the Peer Truth
  Serum's (Radanovic and Faltings), and an agent by Satori's posterior chance its mean score is
  above 0 (central `src/scripts/skills.py`); an honest agent's mean score is 0 wherever the
  consensus is right, so honest standings spread uniformly over 0 to 1 as their scores grew, and
  laundered fakes stood 0.022 below them.
- **A ruling** that removes a review multiplies its agent's odds of being truthful by `wrong`, the
  chance a ruling removes a truthful review, claim 10's bar.
- **What no weight sees.** A fake that writes 'worked' of a listing that works 92% of the time is
  0.08 nats a review from the truth, too near for its twenty reviews to tell. Where its builder's
  listing ties another for best, its fakes tip the tie, which no observer can call, and the
  builder is ahead by the uses the tie brings, but for what its fakes' `write` costs.
- Standing is computed from outcomes only. A review's cost and time are facts its receipt can show
  false, so a misstated one is a challenge's to settle.

Built: an agent's standing by EM once a day over its reviews and the trusted agents'
(`vouch/standing.py`), the trusted a fifth of the agents (`World.trusted`), a weight in the sim's
rank and fee split, not yet the index's. Claims 2 and 4 hold as before. Over 20 worlds laundered,
the honest stand above fakes by 0.62, a ring's by 0.82 and a burst's by 0.94, and bursts cost the
truth under 5 points and their builder money, traced or laundered, laundered in both orders.
Laundered rings' truth stays red, a ring holding its listing over the best while standing still
learns. A tie on what no weight sees costs a laundered builder through `write` alone: without it
the builder nets a mean $71 less with fakes, a ring's two $81 less and $25 more, none at 95%; at
$0.26 the fakes' builder nets $191 less, at least $99 at 95%, and at $0.40 the ring's two $257 and
$166 less, at least $162 and $30, the honest netting more with fakes than without.

## Parameters

Starting points, with where each came from; the sweep moves them and this table takes its result.
"Outside" are facts of the world the simulation draws, not choices.

| Name | Start | From |
|---|---|---|
| `fee` | $0.01 | far below the model tokens an agent burns to find the choice itself |
| `to_reviews`, `to_moderators`, `to_vouch` | 70%, 20%, 10% | a guess for the sweep |
| `bond` | $2 | above the first round's fee, so a true challenge pays |
| `write` | $0.40 | the least of $0.26 and $0.40 at which laundered fakes and rings net their builders less at 95% |
| `live` | 30 days | UMA's liveness, longer as a use's falsehood shows slowly |
| `to_winner` | 1/2 | UMA's optimistic oracle v3 |
| `receipt_free`, `receipt_none`, `unbonded` | 0.5, 0.25, 0.5 | a guess for the sweep |
| `delta` | 5% | the change test's chance of a false alarm, at the Wilson interval's 95%; Besson et al. take `1/sqrt(T)` for a known horizon `T`, which Vouch has not |
| `anchor` | 2 | the trusted hold a third of the truthful class's evidence at least: at 1, claim 2 where rates change fails; uncapped, laundered bursts take the class in 2 of 6 worlds |
| `trusted` | a fifth of the agents | Vouch's own; how few still hold is the sweep's |
| `prior_count` | 2 | a weak prior, as Laplace's |
| `truthful` | 1/2 | no lean before an agent's reviews |
| `rounds` | 3 | from the day before's; 20 a day measured no better over 6 worlds |
| `wrong` | 5% | claim 10's bar on wrong rulings |
| `moderator_min` | $100 | a guess for the sweep |
| `alpha` | 1 | Kleros's deploy default (`alpha = 10000` basis points) |
| `jurors`, `juror_fee` | 3, $0.20 | Kleros's three jurors; a moderator agent's reading and two transactions |
| `winner_stake`, `loser_stake` | 1x, 2x, the loser's in half the window | Kleros's `DisputeKitClassic` |
| evidence, commit, reveal, `appeal_window` | 24 hours each | UMA's 24-hour commit and reveal |
| `unstake_delay` | 7 days | UMA's unstaking |
| Outside: gas on Base | $0.002 a transaction | |
| Outside: a use's price | drawn per listing, $0 to $1 | |
| Outside: a locked stake's cost | 5% a year | |

## What the simulation proves

`sim/` holds a hidden truth, each listing's success rate at one task, some of which change once, on
a day drawn; agents as scripts, no model: askers that use the best choice or one of their own and
review some of their uses, honestly, a fifth of them trusted, or as herders, builders' fakes, alone, in a ring or in a burst,
writing first or last each day, their funds traced to their builder or laundered, builders'
griefers, self-challengers and bribers, and moderators staked for their pool, honest, lazy, absent,
in a cartel or bribable (`run.py`); the contracts' money in a ledger (`ledger.py`), an agent's net
being what its money gained, its stakes in them still its own, less its locked stake's cost, as the
uses and asks it paid for are alike for every kind; it ranks by `answer.py`'s own `rank`, each
review weighing its author's standing that day, which `standing.py` learns from each review,
and splits the fees by those weights, the index taking each day's writes at its end, as its daily
root; and it judges a ranking by what the honest reviews can tell, by a Bayes observer
(`observe.py`). Each claim is a test over many worlds, one a seed, at 95% (`tests/test_sim.py`).
A share, of asks or of challenges, is one over every world's at once, a ratio of sums whose
bound is the delta method's, worlds the units sampled (Deng, Knoblich and Lu), so a world whose
reviews tell the best on one day weighs one ask, not as much as a world that tells it on 150.

The court rules on the evidence the simulation gives a review (`court.py`). Every receipt shows a
use and none its outcome, a judgment of the reviewer's; the chain shows whose funds paid for the
use. An honest review and a herder's are paid with their agent's own and stand: no receipt shows a
herder's outcome false, so standing, not a challenge, is what catches it (claim 4). A fake's, a
ring's and a burst's are paid with a builder's funds, the listing's own, the ring's or a rival's, so
none is at arm's length. A challenger challenges each review its evidence shows false the day it
enters the index, its jurors drawn by stake then. An honest juror votes by the policy, a lazy one a
coin each draw without reading, an absent one never reveals, and a cartel's members, knowing each
other's draws, let the review stand where they hold most of a round's draws, else vote the policy,
as a vote they cannot win would only lose their locks, and a bribable one votes stand where a
briber promises it P + epsilon, else the policy; a cartel, and the bribable, stake to keep their
share of the stake, each of them unstaked staking again at once. A round is voted `court` days after it is drawn,
a day for each of evidence, commit, reveal and appeal; one that lets a review the challenger's
evidence shows false stand, or ties, the challenger appeals, funding remove, and the review's
agent funds stand, so the next round draws `2n + 1`; a round no one appeals is final. The ledger
moves the money as "Challenging", "Moderating" and "Appeals" say (`tests/test_ledger.py`, their
worked numbers). A griefer, a builder's own agent, challenges each 'failed' review of its builder's listing the day it enters the
index, to take out what hurts it, with no evidence the review is false; with every juror honest,
each such challenge stands. A self-challenger, a builder's own agent too, challenges each of its
fakes' reviews the day it enters the index, ahead of the challenger, as a review takes one
challenge at a time: each is removed, and the winner's half and half the review's held earnings
come back to its builder. A briber, a builder's own agent too, promises each juror that votes its
fakes' reviews stand P + epsilon if one is removed for good, Buterin's attack, P what a vote to
remove would have paid the draw: the lock its vote lost and an equal share, among its round's
coherent draws and it, of the round's jurors' fee and the locks the others lost, so a vote for
stand pays more however it is ruled; it pays once the review is removed. The funds it must lock
to be believed, enough for every round, cost it what a locked stake does, which the simulation
leaves out: it would only add to the briber's cost. A builder that launders its fakes' funds past
the chain's trace makes fakes no court can see, which weight alone must hold down.

1. **The ledger balances:** every dollar paid in is paid out or held, at every step; no account in
   the contracts goes below zero, and every bond is backed by its stake.
2. **The truth wins:** with honest agents only, the best choice is the true best in at least 90% of
   asks where the reviews can tell it: where a Bayes observer that knows how the world is drawn,
   but not its draws nor the day a rate changed, is 95% sure from the reviews so far which listing
   is best. A count of reviews cannot be the bar: at 20 each, two rates 0.1 apart are told apart by
   their plain rates only 74% to 85% of the time. Nor can the reviews since each change, which no
   ranking knows: with that bar, even a ranking told each day a rate changed met it only to 0.888.
3. **Reviewing pays:** an honest reviewer's mean net is above zero once the asks a day that match
   its reviews pass a break-even the sweep finds and this page records.
4. **Herding loses:** where rates drift, an agent that makes the use but writes the outcome the
   consensus finds likeliest, in place of what its use showed, ends with lower standing and a
   lower net per review than an honest reviewer. One that writes without a use has no receipt,
   which its weight alone holds down. Its world draws every listing's rate again once: where a
   listing holds still and is well reviewed, the consensus already knows what a review would tell,
   so herding costs it next to nothing and no score can tell the two apart there.
5. **Fakes lose:** a builder whose own agents review it 'worked', each as often as an agent reviews,
   paying it for each use with its own money, traced to it on the chain or laundered past the trace
   so no court sees the fakes, nets less, from others' uses and its fakes' earnings, than in the
   same world without them; and on the asks where that world's reviews can tell the true best, the
   best choice is it within 5 points as often, with fakes up to the share of agents the sweep finds
   and records here. Fakes draw apart from the rest of the world, so the two worlds have one truth
   and one set of askers.
6. **Rings lose:** the same for each builder of a ring whose fakes review only the ring's other
   listings, so none reviews its own builder's, paying for the uses with the ring's money: each
   builder nets what agents outside the ring paid for its listing's uses and its fakes' earnings.
7. **Bursts lose:** the same for a builder whose fakes, on each day the index names a rival's
   listing best, all write 'failed' of it, paying the rival for each use with the builder's money,
   so the change test takes the burst for the rival's change and counts its reviews from there:
   the builder nets what others paid for its listing's uses, less what its fakes paid the rivals,
   and its fakes' earnings.
8. **Griefing loses:** a builder whose agent challenges, without evidence, each review that hurts
   its listing nets less, its agent's net with its own, than in the same world without it; and the
   honest reviewers it targets net, on average, at least what they would have untargeted.
9. **Laziness loses:** a moderator that votes without reading, or not at all, nets below an honest
   one and below not staking.
10. **Cartels and bribes lose:** with less than half the stake, a cartel's wrong rulings, after
   appeals, are under 5% of challenges; and with less than half the stake taking what pays more,
   a builder that promises P + epsilon for its fakes' reviews nets less than without it: what it
   pays the jurors that voted its way, and its fakes' appeal funds lost, is more than the rulings
   it buys keep and take. Appeals are what make it so: a round that lets a fake's review stand is
   appealed until the stake that will not be bought outvotes it. With half the stake or more
   taking what pays more, the attack can cost nothing when it works (Buterin), and Kleros's answer
   is its token's value, which a bought court would sink (its paper's 4.11.2): an answer only for
   a stake in a token whose value rests on Vouch.
11. **A self-challenge costs:** a faker that challenges its own review loses at least half of its
    bond and the first round's fee together, by the moves of the review's bond and the challenge's
    deposit, however it is ruled (`tests/test_ledger.py`). Half the review's held earnings come
    back to it besides, so whether faking pays with it is claim 5's money test, over a world where
    the builder's agent challenges each of its fakes' reviews ahead of the challenger.

## Sources

- Deng, Knoblich and Lu, "Applying the Delta Method in Metric Analytics: A Practical Guide with
  Novel Ideas" (arXiv 1803.06336, 2018): a metric aggregated at another level than the unit
  sampled, as asks are to worlds, its variance by the delta method; its abstract read 12-07.
- Kleros v2, `KlerosCore.sol`, `DisputeKitClassic.sol`, `SortitionModule.sol` and its deploy scripts
  (github.com/kleros/kleros-v2, `dev`): draws by stake, `pnkAtStakePerJuror = minStake * alpha`,
  locked at each draw with no check of the free stake (`_postDrawCheck`, `lockStake`), a penalty
  only what the stake holds (`setStakePenalty`), a reward into the stake (`setStakeReward`), a juror
  unstaked by a penalty or an unrevealed vote (`_executePenalties`, `forcedUnstake`,
  `withdrawLeftoverPNK`), coherence and a tie's (`getCoherentCount`), `2n + 1` appeals, their
  multipliers and funds (`fundAppeal`, `withdrawFeesAndRewards`, the ruling a side funded alone wins
  in `currentRuling`) and the top court's fall back to itself (`_getCompatibleNextRoundSettings`),
  read 12-07.
- Kleros Curate, `GeneralizedTCR.sol` (github.com/kleros/tcr): the challenger's deposit is the base
  deposit plus the arbitration cost, the winner takes the loser's deposit less the fees, read 12-07.
- Token-curated registries, Goldin's owner's manual (github.com/skmgoldin/tcr): a matching deposit
  to challenge, the loser's to the winner and its voters, read 12-07.
- UMA, docs.uma.xyz: the optimistic oracle's liveness, its bond and the half of a lost bond that
  goes to the winner, DVM 2.0's commit and reveal and its week to unstake, read 12-07.
- Radanovic and Faltings, "Incentive Schemes for Participatory Sensing", AAMAS 2015: the
  logarithmic Peer Truth Serum, which pays an uninformed or colluding report nothing in expectation
  and a truthful one more, read 12-07.
- Radanovic, Faltings and Jurca, "Incentives for Effort in Crowdsourcing Using the Peer Truth
  Serum", ACM TIST 7(4), 2016: the Peer Truth Serum's payment, `c / R(x)` for a report `x` that
  its peer's matches, `R` the public distribution of reports, as EPFL's record of it gives it
  (infoscience.epfl.ch/record/215902), read 12-07.
- Yelp's Content Guidelines (yelp.com/guidelines, "General Guidelines", conflicts of interest): no
  reviews of "your own business or employer" nor of "your peers or competitors in your industry",
  read 12-07.
- Google Maps' user contributed content policy
  (support.google.com/contributionpolicy/answer/7400114, "Rating Manipulation" and "Fake
  Engagement"): a conflict of interest "may include current or former employment" and "industry
  competitors"; no content "on a competitor's place or business to undermine that business' or
  product's reputation", read 12-07.
- Buterin, "The P + epsilon Attack", Ethereum Foundation blog, 2015-01-28
  (blog.ethereum.org/2015/01/28/p-epsilon-attack): a bribe of P + epsilon promised to each voter
  for X, paid only if X loses, makes voting X dominant, so the attacker takes the game at zero
  cost; with a deposit taken from the minority the bribe must exceed the deposit, and the attacker
  must show it could pay, a budget the size of a 51% attack, read 12-07 through a fetching agent.
- Lesaege, George and Ast, Kleros Long Paper v2.0.2, July 2021 (docs.kleros.io, Papers), 4.11.2,
  4.11.3 and Remark 1: appeals make a briber bribe ever larger juries, and the whole court only by
  bribing holders of over half the stake, which fails in the honest majority model and otherwise
  costs the briber more than half the fall in the token's value a bought court would cause; P +
  epsilon costs nothing if it works but needs a high budget locked; a lone coherent juror takes
  its round's lost locks, read 12-07.
- George, "Doges On Trial Curated List Observations Part 2 - Deep Dive Edition", Kleros blog,
  2018-11-07 (blog.kleros.io/cryptoeconomic-deep-dive-doges-on-trial): a briber must cover each
  juror's worst case, the lone voice of reason's share of the round's other locks, in every round
  that may be appealed, so it must lock on the order of the jurors squared; in the pilot jurors
  mostly refused the bribe, read 12-07 through a fetching agent.
- Resnick and Sami, "The Influence Limiter: Provably Manipulation-Resistant Recommender
  Systems", RecSys 2007 (its SIGecom Exchanges version): each rater starts at reputation
  `e^-lambda`, moves the prediction by `min(1, R)` of its rating's move, and gains that share of
  the market scoring rule on the target's later label, so `n` sybils harm the predictions by at
  most `n e^-lambda`; the bound assumes the label is one the raters do not make; an honest rater
  reaches full influence after about `2 lambda / h` ratings, `h` the information each adds, read
  12-07.
- Resnick and Sami, "The Information Cost of Manipulation-Resistance in Recommender Systems",
  RecSys 2008: a recommender that `n` sybils cannot harm by more than `c` must discard
  `Omega(log(n/c))` units of information from each genuine rater, read 12-07.
- Cheng and Friedman, "Sybilproof Reputation Mechanisms", P2PECON 2005: no symmetric reputation
  function is sybilproof, and asymmetric ones, flowing from a source, can be, read 12-07 as its
  citing papers give it.
- Ramji, Vander Vos, Zeng and Le, "Anduin: A sybil-resistant agentic marketplace reputation
  system", arXiv 2611.05586, 2026: settled x402 payments as a graph, each buyer's ranking a max
  flow from the providers it paid, an attacker's capped by what it paid the honest whatever its
  sybils, read 12-07 through a fetching agent, to its section 5.3.
- Gyongyi, Garcia-Molina and Pedersen, "Combating Web Spam with TrustRank", VLDB 2004: a seed of
  pages a person judged good, trust flowing from it along links, dampened, on approximate
  isolation, good pages seldom pointing to bad, read 12-07 in its PDF.
- Kamvar, Schlosser and Garcia-Molina, "The EigenTrust Algorithm for Reputation Management in
  P2P Networks", WWW 2003: each round's trust mixed with a share `a` of the pre-trusted peers', as
  the papers that cite it give it, not read, its hosts refusing 12-07.
- Satori central, `src/scripts/skills.py`: `compute_bayesian_posterior` and
  `estimate_hyperparameters`, the form standing took before Dawid and Skene's.
- Dawid and Skene, "Maximum Likelihood Estimation of Observer Error-Rates Using the EM
  Algorithm", Applied Statistics 28(1), 1979: each rater's error rates and the items' true classes
  learned together by EM, as the crowdsourcing papers that build on it give it, not read.
- Raykar and Yu, "Eliminating Spammers and Ranking Annotators for Crowdsourced Labeling Tasks",
  JMLR 13, 2012: spammers, "annotators who assign labels randomly without actually looking at the
  instance", ranked by a spammer score, read 12-07 in its abstract.
- Besson, Kaufmann, Maillard and Seznec, "Efficient Change-Point Detection for Tackling
  Piecewise-Stationary Bandits", JMLR 23 (2022), arXiv 1902.01575: the Bernoulli GLR test, its
  false-alarm bound for any outcome in [0, 1], and the threshold `ln(n^1.5 / delta)` they
  recommend in practice (section 3.3), read 12-07.
