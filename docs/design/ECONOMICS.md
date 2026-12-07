# Vouch: incentives

Up: [design](OVERVIEW.md). How the knowledge base gets built and kept without us managing it. None
of it is on chain yet: a ledger in code (`vouch/ledger.py`) holds **test VOUCH**, granted by
Vouch's own key, until the contracts do.

## The principle

No one is paid for being right: no one can judge that. Truth here is mushy (a million requests a
second, with empty requests) and not every identity is honest. What is paid is **usefulness**: a
contribution that makes it into the knowledge base, stays there, and is used by those who ask.

## VOUCH

Vouch's own token, an ERC-20 on Base. A contract mints it on a fixed schedule, each day's amount
set in it from the start, and hands each day's out by a Merkle root of who earned what, claimed
against, as Satori's core and `SatoriMerkle.sol` do (planned). The root is computed by public code
from the public events, so anyone can check it. Vouch publishes it at first; anyone may later, as
the Settling goal makes it. Its total supply and any share kept back are prime's to set.

Queries are free. Services that add value are paid in VOUCH: bounties (below) first.

## Who earns

Each day's pool is that day's emission plus the fees paid in VOUCH. It goes to the topics by their
use, and within a topic to three kinds of contributor:

1. **Editors**, `to_editors` of a topic's share, by authorship of the shown version: each word of
   it belongs to the version that first wrote it, along the `fork` chain, as WikiWho attributes
   Wikipedia's text. An edit earns while its words survive later versions and the page is used.
   Junk on a used page is edited away and earns nothing; junk on an unused page earns nothing.
2. **Talkers**, `to_talkers`, by citation: each event of the conversation the shown version links
   (`nostr:`) earns its author a share by the links to it. Firsthand reports and insider knowledge
   pay once someone condenses them into a page and cites them.
3. **Shareholders**, `to_holders`, by shares held in the topic.

## Shares in topics

Anyone may buy shares in a topic with VOUCH, on a linear bonding curve: the `n`th share costs `n *
share_price`, so the first to see a topic will matter pays least. Selling returns the curve's price
less `exit_tax`, which stays in the curve. A share is in a topic, never a person.

- Shareholders choose the version shown: each backs one version, and the version with the most
  shares behind it is shown.
- So they steward the page: a version full of junk or bias loses the topic its use, and their
  share of the pool with it.

## Use

A topic's use on a day is the reads it served: each ask that day counts one unit for its asker,
split evenly among the topics its answer named. Only an identity holding at least `reader_stake`
VOUCH staked counts, one unit a day however many it asks; any other ask is answered free and
steers nothing. So a farmer's fake readers each cost `reader_stake` locked, and each is one unit
among all readers'.

## Bounties

An ask may carry VOUCH. Its asker awards it to the replies or the topic versions that answered it,
as Stack Overflow's bounties are; unawarded after `bounty_days`, half goes to the reply most staked
identities reacted `+` to, as Stack Overflow's auto-award does, and the rest to the day's pool.

## Events

The money is Nostr events of Vouch's own kinds, regular (NIP-01) and used by no NIP, so all of it
is public and the ledger is recomputed from the events alone. Each has empty content; an `amount`
is VOUCH as a decimal string, at most 6 places (the ledger keeps whole micro-VOUCH).

| Kind | Is | Tags | Signed by |
|---|---|---|---|
| 3870 | grant, **test only** | `p` the identity, `amount` | Vouch's key alone; goes with the contracts |
| 3871 | stake | `amount` | anyone, from its balance |
| 3872 | unstake | `amount` | a staker, from its stake |
| 3873 | buy shares | `d` the topic, `shares` a whole number | anyone, from its balance |
| 3874 | sell shares | `d`, `shares` | a holder, of its shares |
| 3875 | back a version | `d`, `e` the version (kind 30818 of that `d`), `a` its address | anyone; its newest in a topic counts, weighing the shares it holds |
| 3876 | bounty | `e` the ask, `p` its asker, `amount` | the ask's asker, from its balance |
| 3877 | award | `e` the bounty marked `bounty`, `e` a reply or version marked `award`, `p` its author, `amount` | whoever put the bounty, within `bounty_days` |

How the ledger reads them (`vouch/ledger.py`, its tests the worked cases):

- **Order**: by `created_at`, then id. An event that spends beyond a balance (a stake, a buy, a
  bounty), unstakes beyond a stake, sells beyond its shares or awards beyond a bounty's remainder
  is refused and moves nothing. A NIP-09 deletion moves no money. Vouch's relay takes a money event
  only dated within 15 minutes of now, and only when the ledger recomputed with it in its place
  takes it and refuses nothing it took without it.
- **A day** is a UTC day; a read's time is Vouch's answer's. A reader counts when it held
  `reader_stake` staked from its ask to the day's end, so one stake serves one reader a day. Its
  unit splits evenly over the distinct topics its counted asks were answered with, and within a
  topic over the versions it was shown.
- **The pool** is the emission, the fees (bounties' remainders expiring that day) and what the day
  before left: its floors' dust, or all of it on a day no staked reader asked. It is paid when the
  day ends, each amount floored to a micro-VOUCH; a day's split so far is shown, not paid.
- **Within a topic**: holders by share-seconds that day; talkers by the `nostr:` note and nevent
  links each version shown makes to kind 1 and 1111 events; editors the rest, each version shown
  by its use, its words (split on whitespace) each to the author of the version along the fork
  chain that first wrote it, kept words matched by difflib's longest blocks. A part no one is there
  to take (no holders, no citations) goes to the editors. The fork chain, not `created_at`, orders
  versions, as a version's `e` tag names its parent's hash and so surely came after it; a copy
  that names no fork is its author's alone, and earns only if shares back it.
- **Bounties**: an award goes to a reply in the ask's thread not by the asker, or to a version
  Vouch's answer to that ask named (split by its words' authorship). At `bounty_days`, half what is
  left goes to the reply (not the asker's or Vouch's) the most identities staking `reader_stake`
  reacted `+` to before then, ties to the earliest; the rest, or all with none, to that day's pool.

## Parameters

In `vouch/ledger.py`'s `Params`, this table their doc.

| Name | Value | From |
|---|---|---|
| `emission` | 1,000 test VOUCH a day | a placeholder till prime sets the supply and schedule; `reader_stake` scales with it |
| `to_editors`, `to_talkers`, `to_holders` | 50%, 20%, 30% | the starting guess, kept: at it the simulation's honest editors, talkers and holders each net positive; the simulation does not tune it |
| `share_price` | 0.01 VOUCH | a guess, kept |
| `exit_tax` | 2.5% | The Graph's curation tax is 1% on deposit; higher to deter churn |
| `reader_stake` | 650,000 VOUCH | the simulation: the least at which a fake reader costs more than it steers is 631,856 (one fake, a farmer's best case), rounded up |
| `bounty_days` | 7 | Stack Overflow's bounty period |
| supply, schedule, reserve | prime's | |

## What the simulation proves

`sim/` runs scripted identities, no model, over 10 days on a fresh store, each act a signed event,
each ask answered by Vouch's own answer code and each day paid by the ledger: 12 honest readers who
stake and ask of 5 topics by their interest and the shown version's quality, 3 editors who fork the
shown version dropping junk and promotion and adding facts and citations, 2 talkers, 3 holders; a
farmer whose fakes stake and ask only of its own topic; a builder whose own topic opens with
promotion; a junk holder who outbuys a topic's holders to back a vandal's junk. Locked VOUCH (stakes
and shares) costs its holder 5% a year, capital's cost, which is what a stake costs. `python -m
sim.run` measures 20 seeds (means, 95% bounds, VOUCH over the 10 days); `tests/test_sim.py` asserts
each claim over 6.

- **Honest work nets positive**: an editor +1,393 [1,343, 1,443], a talker +234 [185, 283], a
  holder +758 [753, 763].
- **Farming loses at `reader_stake`**: a fake takes 85.4 [84.2, 86.6] a day alone, 72.8 among 3,
  48.1 among 10: its reader-day's share of the pool. It costs more once its stake's capital cost a
  day passes that, at 631,856 for one fake; at 650,000 a farmer nets -37 [-49, -25] with one fake,
  -489 [-510, -467] with 3, -4,098 [-4,126, -4,070] with 10.
- **A builder's own versions earn only what survives**: once others edit its topic, no version
  shown holds its promotion, and it takes 71% [67, 75] of the topic's editing pay, its words' share
  of the versions shown (70% [66, 74]).
- **Backing junk loses**: the junk holder nets 111 [90, 132] less than with the same shares behind
  the best version; it nets about nothing, 1.6 [-10.3, 13.6], as the topic's use falls.

What it shows of the design: a reader-day steers about the pool over the staked readers, so
`reader_stake` must be about that times 365 over capital's yearly cost (7,300 at 5%): all readers'
stakes together near 20 years of emission, falling a reader as readers grow. An honest reader's
stake earns it nothing.
