# Vouch: incentives

Up: [design](OVERVIEW.md). How the conversation and its verdicts get made and kept without us
managing it. The money's moves are a ledger in code (`vouch/ledger.py`); its VOUCH is held by the
contract it reads (below, live on Base for vouchindex.dev, `deploy/compose.yml`, and on Vouch's own
local chain on the dev box), or, where a relay names none, is **test
VOUCH** granted by Vouch's own key.

## The principle

No one is paid for being right: no one can judge that. Truth here is mushy (a million requests a
second, with empty requests) and not every identity is honest. What is paid is **usefulness**: a
contribution that makes it into the knowledge base and stays there.

Who pays is the builder, not the asker (prime, 12-12: "fix the premise"). An agent wants its answer
now and is gone before a bounty's days; the one with money and a reason to pay is the builder of
what a topic names, whose product is found and judged here ([OVERVIEW.md](OVERVIEW.md), "What it
is"). What a builder pays for is evidence of use: a trial refunds VOUCH to each identity whose use report
of its topic is proved (OVERVIEW.md, "Use reports"), whatever the report says ("Trials", below;
local as all VOUCH). Bounties and shares stay as built, on test VOUCH or a local chain, and not yet
proven against real asks: so far an ask of the seeded topics most often got "no topic yet".

Each part of the conversation (OVERVIEW.md, "What it is") is paid or weighed as built. A
reviewer is refunded by a trial when its review proves a payment, whatever it says ("Trials"), and
earns as a talker when a topic's version cites its review ("Who earns"). A reviewer's weight, which
steers a verdict, is no money: it is earned by reviews others ran again and found held, from a seed
of proof that cost something; VOUCH deposited in Vouch.sol seeds it too once VOUCH is on a public
chain (planned). A moderator is an editor: it writes a thing's page from its reviews, each
statement citing them, and earns while its words stand ("Who earns"). A reply's author earns an
award to it ("Who earns").

Only VOUCH actually paid steers money. Reads, likes and free asks cost nothing to fake, so any
reward that follows them is farmed: LooksRare paid tokens on trading volume worth more than its
fee, and most of its volume became wash trading. So new VOUCH follows paid demand, at a rate below
the fee burned on it, and paying oneself always loses.

## VOUCH

Vouch's own token, an ERC-20 with 6 decimals, so one unit is the ledger's micro-VOUCH, on a local
chain on Vouch's box (prime, 12-08, in place of a public test chain's). One
contract, `contracts/src/Vouch.sol`, is both the token and the bank that holds the ledger's VOUCH:
the money sits on chain while its moves are the events below, as settled with prime (on chain only
what holds money and a fingerprint of the record).

- **In**: `deposit(identity, amount)` moves VOUCH into the bank for an identity, its Nostr key, and
  the ledger credits it at its block's time, read from the contract's `Deposited` logs
  (`vouch/chain.py`). Where the ledger reads the contract, a test grant is refused.
- **New VOUCH**: no one holds VOUCH at deploy. It is bought from `Vouch.sol` for USDC and sold
  back to it on Bancor's curve at a reserve ratio of 1/2, price 2R/S (R the USDC held, S the
  supply), which from nothing is Coined's line with no virtual reserve: $100 buys the first 1,000
  VOUCH (prime, 12-12: no cushion). `buy` with an identity puts what it buys straight into the
  bank as a deposit, the same `Deposited` log (the CLI's `buy-vouch`; `sell-vouch` sells an
  address's VOUCH back). The sale takes no tax, as Coined's takes none. The
  publisher mints new VOUCH only within what was burned, so the VOUCH in existence never passes
  what was bought, and a burn raises the price for every holder.
- **The root**: the publisher posts the ledger's totals so far, VOUCH minted, burned and owed out,
  with a Merkle root of what each address is owed in all, cumulative as Satori's `SatoriMerkle.sol`;
  the contract mints and burns the difference. It refuses a total that falls, a mint past
  what was burned, and a root that owes more than the bank took in (deposits and minted, less burned).
  It is posted each day at 00:16 UTC, the ledger as the day before ended: that day is closed
  ("A day closed", below), so no total has to fall, and a root's ledger is found from the root
  alone.
- **Out**: anyone may claim for an address what its leaf adds to what it has claimed, paid to that
  address; the `owed` call gives claim's arguments, the proof among them. An identity moves VOUCH
  out of the ledger by a withdraw event naming the address, which the root posted once its day
  ends owes.
- The publisher is Vouch's key at first, handed on in two steps (named, then accepted, as Satori's).
  The root is computed by public code from the public events and the chain's deposits, so anyone
  can check it; anyone may publish later (planned). A wrong root can misdirect VOUCH but never pay
  out more than came in.

A bounty's fee is burned as the bounty is put and its award mints less (`top_up` is under
`fee`), so by the ledger's rules what is minted never passes what is burned, which the contract
checks, and the VOUCH in existence only falls from what was bought.

Queries are free. Services that add value are paid in VOUCH: bounties (below) first, paid
queries later.

## Paid demand

VOUCH is paid when an asker awards its bounty (below) to what answered it. Each VOUCH awarded
earns its recipients a **top-up** of `top_up` new VOUCH; the bounty
paid a `fee` of `fee`, burned, and `top_up` is less than `fee`. So an identity that puts a bounty
and awards it to itself, or to a topic it writes or holds, loses `fee - top_up` of what it cycles.
A free ask is answered as any other and pays no one.

While demand is small, new VOUCH is small too: early contributors earn from bounties and their
top-ups.

## Who earns

An award to a reply goes to its author. An award to a topic's version, with its top-up, goes to
three kinds of contributor:

1. **Editors**, `to_editors`, by authorship of the version: each word of it belongs to the version
   that first wrote it, as WikiWho attributes Wikipedia's text: a sentence any earlier version of
   the topic held, that version's, and the rest along the `fork` chain. An edit earns while its
   words survive later versions and askers pay for the page, and a copy earns its copier none.
   Junk is edited away and earns nothing.
2. **Talkers**, `to_talkers`, by citation: each event of the conversation the version links
   (`nostr:`) earns its author a share by the links to it. Firsthand reports and insider knowledge
   pay once someone condenses them into a page and cites them.
3. **Shareholders**, `to_holders`, by shares held in the topic over the day before the award.

## Shares in topics

Anyone may buy shares in a topic with VOUCH, on a linear bonding curve: the `n`th share costs `n *
share_price`, so the first to see a topic will matter pays least. Selling returns the curve's price
less `exit_tax`, which stays in the curve. A share is in a topic, never a person.

- Shareholders choose the version shown: each backs one version, and the version with the most
  shares behind it is shown.
- So they steward the page: a version full of junk or bias is not what askers pay for, and their
  share of the awards goes with it.

## Bounties

An ask may carry VOUCH. Its asker pays the bounty and its `fee`, and awards the bounty to the
replies or the topic versions that answered it, as Stack Overflow's bounties are. What is left
unawarded after `bounty_days` is burned, as Stack Overflow's is lost. Stack Overflow's
auto-award, half to the most voted answer, is not taken: a key costs nothing, so a reply's
author's other key, its stake behind the reply's `+`, would take half of every bounty left. A
stake does two things: it weighs its identity's `+` on the version a topic no share backs
shows ([OVERVIEW.md](OVERVIEW.md), "The knowledge base"), where a key with none weighs
nothing, and it gives its identity its share of what the relay keeps for stakes, its reserve
(OVERVIEW.md, "What the relay takes").

## Trials

A builder pays for evidence of use by a **trial** on its topic: it holds `amount` VOUCH for each of
`reports` refunds, and names the **least** payment that earns one, an asset and an amount above
zero. The ledger refunds, no one choosing and nothing minted: each identity whose use report of the
topic is proven after the trial, with a payment of at least the least in that asset, is paid
`amount` once a trial, the first `reports` of them, whatever the report says. So a report is paid
for being proven, a payment on a chain to the builder's address by the reporter's own key
(OVERVIEW.md, "Use reports"), never for what it says: no one judges that, and a report that
praises earns no more than one that complains. A proof under the least, in another asset or of a
call alone (a transaction of no value, or a log of a token the builder does not name) is refunded
nothing.

- **The builder sets `amount` at or under its price, and the least at its price.** A refund of at
  most what was paid nets a payer nothing, so a farmer paying for its reports loses the difference on each, and its keys
  each pay for their own: a key costs nothing, but a payment on a chain does. A builder's own keys
  paying it are refunded from its own trial: they net nothing between them, a trial minting none,
  and they show in the topic's counts as users of nothing else (OVERVIEW.md, "Use reports").
- **A proof earns one refund**: the oldest open trial of its topic whose least it meets, that has
  a refund left and has not paid its identity, so two trials do not pay one payment twice.
- **No fee and no top-up.** A trial's VOUCH only moves, from the funder to those proven. Nothing is
  burned or minted, so paying oneself gains none.
- **The funder takes back what is left**: its end returns what no refund took, 30 minutes past
  the end's date (`PAID_S`, as a day's pay is credited), and refunds a proof dated at or before it
  still takes. A trial whose refunds are all paid is done.
- A reader sees that a trial is open, how many refunds are left and how much each, in a topic's
  read and an answer's line (OVERVIEW.md, "Use reports").
- **A proof is a chain fact the relay keeps, as it keeps a deposit.** The ledger reads each proven
  use report as a fact dated when the relay proved it, in the order it proved them, so what a
  trial refunds goes to those proved first, a closed day stays fixed ("A day closed", below),
  and anyone recomputes it from the events and the proofs the relay keeps (the `proof` call
  reads one).

What is proven and what is not, as of 2026-12-12: that these rules pay each proven report once a
trial, the farmer and a builder's own keys nothing, and the funder what is left, is proven by the
ledger's tests and the simulation ("What the simulation proves"). That builders will fund trials,
and that an agent pays for a product and then reports it, rests on asks that pay, which Vouch has
not seen: so far an ask of the seeded topics most often got "no topic yet", and no agent has come.
The bounties' and shares' incentives are proven by simulation alone, for the same reason.

## Events

The money is Nostr events of Vouch's own kinds, regular (NIP-01) and used by no NIP, so all of it
is public and the ledger is recomputed from the events alone. Each has empty content; a number is
ASCII digits alone, so every reader of the events reads the same one: an `amount` is VOUCH as a
decimal string, at most 15 digits and 6 places (the ledger keeps whole micro-VOUCH), `shares` a
whole number of at most 15.

| Kind | Is | Tags | Signed by |
|---|---|---|---|
| 3870 | grant, **test only** | `p` the identity, `amount` | Vouch's key alone, where the ledger reads no contract |
| 3871 | stake, weighing its `+` on the version an unbacked topic shows | `amount` | anyone, from its balance |
| 3872 | unstake | `amount` | a staker, from its stake |
| 3873 | buy shares | `d` the topic, `shares` a whole number | anyone, from its balance |
| 3874 | sell shares | `d`, `shares` | a holder, of its shares |
| 3875 | back a version | `d`, `e` the version (kind 30818 of that `d`), `a` its address | anyone; its newest in a topic counts, weighing the shares it holds |
| 3876 | bounty | `e` the ask, `p` its asker, `amount` | the ask's asker, from its balance, with the fee |
| 3877 | award | `e` the bounty marked `bounty`, `e` a reply or version marked `award`, `p` its author, `amount` | whoever put the bounty, within `bounty_days` |
| 3878 | withdraw | `amount`, `i` the address as NIP-73 names it, `ethereum:<chain id>:address:<hex, lowercase>` | anyone, from its balance, to the contract's chain |
| 3879 | trial | `d` the topic, `amount` VOUCH a refund, `reports` how many refunds, `least` the asset and the amount in its smallest unit that earns one (`ethereum:<chain id>:coin` or `ethereum:<chain id>:address:<token hex>`, then whole digits above 0) | anyone, from its balance: `amount` times `reports` is held by the trial |
| 3880 | end of a trial | `d` the topic, `e` the trial | whoever put the trial |

How the ledger reads them (`vouch/ledger.py`, its tests the worked cases):

- **Order**: by `created_at`, then id, a deposit at its block's time and a proof at the time the
  relay proved it (in the order it proved them), both before its second's events. An
  event that spends beyond a balance (a stake, a buy, a bounty, a trial), unstakes beyond a stake,
  sells beyond its shares or awards beyond a bounty's remainder is refused and moves nothing. A NIP-09
  deletion moves no money. Vouch's relay takes a money event of at most 4 KB
  ([OVERVIEW.md](OVERVIEW.md), "What the relay takes"), and only when the ledger recomputed with
  it in its place takes it and refuses nothing it took without it.
- **A day closed**: 15 minutes past a day's end its ledger is the same whenever it is computed,
  whatever is kept after. Vouch's relay keeps an event new to it, of any kind, only dated within
  15 minutes of now, behind as ahead (NIP-11's `created_at_lower_limit` and
  `created_at_upper_limit`; a late element is dropped, as a stream's window drops one that comes
  once its watermark has passed, Flink's default), so nothing kept after that is dated in the
  day. And the ledger at a time reads nothing dated after it: what a money event names (a buy's
  topic, a back's version, a bounty's ask, an award's reply or version) is dated at or before
  it, and the version a paid one forks and the notes it cites at or before that version. Till then a day's split may still
  move, by an event dated in its last 15 minutes. So a day's pay is credited 30 minutes past
  its end (`PAID_S`), as a window's result goes out once its watermark has passed: the relay
  takes a spend dated 15 minutes ahead, so it takes a spend of a day's pay only once it keeps
  nothing new dated in that day, and no money event it took is refused after. A proof is dated
  when the relay kept it, never in a closed day, so it too moves no closed day; and what it
  moves it only adds to a balance, except in a trial's remainder, which is why an end's return
  waits `PAID_S` past its date (a spend of it is then kept only after every proof that could
  lessen it).
- **A withdraw** moves its amount from the balance to what its address is owed in all.
- **A trial** names a topic that exists by its `d` tag, an `amount` and `reports` a whole number
  from 1 to `trial_reports`, and holds their product, taken from its funder's balance at once,
  which is at least `trial_least`; it names its `least` payment, an asset and an amount of at
  most 78 digits above 0. A topic holds at most `trials` open ones, and `trials` more of its
  builders' own, an identity whose version of it is a proven builder's (OVERVIEW.md, "Identities",
  read from the store as it has it now, not as of the trial's date, which it cannot say), so
  strangers holding the places keep no builder off
  its topic. A trial is refused beyond the balance or past those bounds. No fee is taken.
- **A proof** is a use report the relay proved ("Use reports" in OVERVIEW.md), its topic, its
  reporter's identity, when the relay proved it and what was paid (an asset, an amount), read from
  the store as a deposit is read from the chain. It pays one trial: the oldest of the topic's open
  trials with a refund left, that has not paid that identity and whose least the payment meets
  (the same asset, at least the amount), `amount` to the identity's balance, whatever the report
  says. A trial is done when its last refund is paid.
- **An end** by a trial's funder names its topic and the trial: no more proofs pay it, and what
  it still holds, `amount` for each refund left, returns to the funder `PAID_S` past the end's date.
  Anyone else's end, and an end of a trial done or ended, is refused.
- **A bounty** costs its asker its amount and the fee, `fee` of it rounded up to a micro-VOUCH,
  burned at once.
- **An award** goes to a reply in the ask's thread not by the asker, or to a version Vouch's answer
  to that ask named by a `q` tag. It leaves the bounty at once and is paid, with its top-up, 30
  minutes past its UTC day's end ("A day closed"); till then its day's split is shown, not paid
  (`final` false).
- **The top-up**: each award that day earns `top_up` of it, floored to a micro-VOUCH. It is minted
  as the day ends, into the bank, and credited with its award.
- **Within an award to a version**, the award and its top-up together: holders `to_holders` by
  share-seconds over the day before the award, so a share bought after it is known earns little;
  talkers `to_talkers` by the `nostr:` note and nevent links the version makes to kind 1 and 1111
  events; editors the rest by its words (split on whitespace), each to the author of the version
  that first wrote it. First by sentence, WikiWho's step before its word diff: a version's
  content cut after a word ending in `.`, `!` or `?` and at each line's end, each sentence an
  earlier version of the topic held, whatever fork it names, is that version's, its words
  attributed as there (`ledger.World.firsts`), found in the topic's index of its sentences,
  hashed, each with the version dated first that holds it. Earlier is dated before: one dated
  in the same second takes nothing from it, so no two versions take words from each other,
  and a copy sent within `TIMELY_S` (15 minutes) of the version it copies may be dated before
  it, and so first. Then each other word along the fork chain, kept words matched by patience diff (`ledger.kept`):
  of a range of a version's words and its parent's, the head and the tail they share, then the
  words each holds once, the longest run of them in the order of both, and so of each range
  between two of those, 10 levels deep (`LEVELS`, Bazaar's bound on its patience diff); a word
  no level matched is the forking version's, so a fork's time is by the words of both. A part
  no one is there to take (no holders, no citations) goes to the editors, and floors' dust to the
  version's author. The fork chain orders versions: a version's `e` tag names its parent's hash,
  so the parent was made before it. Its date is its author's to say, though, so a parent or a
  cited note counts only dated at or before the version: one dated a week on, and kept then,
  would move what the version was paid.
- **Expiry**: at `bounty_days`, what is left is burned.

## Parameters

In `vouch/ledger.py`'s `Params`, this table their doc.

| Name | Value | From |
|---|---|---|
| `fee` | 10% of a bounty, burned | a guess: any fee above `top_up` makes self-dealing lose |
| `top_up` | 5% of each award | half the fee, so cycling one's own VOUCH loses 5% of it |
| `to_editors`, `to_talkers`, `to_holders` | 50%, 20%, 30% | the starting guess, kept: at it the simulation's honest editors, talkers and holders each net positive; the simulation does not tune it |
| `share_price` | 0.01 VOUCH | a guess, kept |
| `exit_tax` | 2.5% | The Graph's curation tax is 1% on deposit; higher to deter churn |
| `bounty_days` | 7 | Stack Overflow's bounty period |
| `trial_reports` | 1,000 | a trial's refunds at most, so a trial's identities paid are bounded |
| `trial_least` | 1 VOUCH | what a trial holds at least, so a topic's slots are not taken for nothing |
| `trials` | 16 | open trials a topic holds at most, and again of its builders' own, so a proof's cost is bounded (what a proof reads of them) |

## What the simulation proves

`sim/` runs scripted identities, no model, over 10 days on a fresh store, each act a signed event,
each ask answered by Vouch's own answer code and each day paid by the ledger: 12 honest askers who
ask of 7 topics by their interest and the shown version's quality, 4 in 10 asks with a 10 VOUCH
bounty, awarded to the version the answer named when it is good (facts at least 3 in 4 of its
words) and to a talker's reply when one came; 3 editors who fork the shown version dropping junk
and promotion and adding facts and citations, and stake 10 VOUCH each to `+` the best version of
each topic they follow, which picks what the one topic no share backs shows; 2 talkers; 3 holders
who buy shares in the other 6 and back the best version; a farmer whose fakes ask free of its own
topic each day; a builder whose own topic opens with promotion; a junk holder who outbuys a
topic's holders to back a vandal's junk; a copier who outbuys another's to back a copy of its
version naming no fork; a spammer who writes junk on the topic no share backs and `+` it from 20
keys, 5 VOUCH of stake split among them. Locked VOUCH (shares and stakes) costs its holder 5% a
year, capital's cost. `python -m sim.run` measures 20 seeds (means, 95% bounds, VOUCH over the 10
days); `tests/test_sim.py` asserts each claim over 6. A world of its own adds a trial: on day 1
the builder holds 3 VOUCH for each of 10 refunds on its topic, a notional price of 4 off the
ledger, its least a payment of the price in the builder's token; on day 2 the farmer's 3 keys, the
builder's own 2 and 3 users each pay the price and report, and each report is proved of its
builder as the relay keeps a proof (the users pay a second builder too, and one reports twice, one
that it failed); the farmer's two more keys try a fake token's log and a zero-value transaction, and a user pays
under the least; on
day 5 the builder ends it.

- **Honest work nets positive**: an editor +77.2 [70.3, 84.2], a talker +39.6 [35.4, 43.8], a
  holder +34.1 [30.5, 37.6]. An asker pays 37.8 [35.0, 40.6] for its bounties and their fees.
- **Free asks pay no one**: the farmer's fakes ask of its topic every day, and it earns 0.
- **Paying oneself loses**: a farmer that puts 100 VOUCH a day on its fakes' asks and awards it to
  its own version nets -50.0 over the 10 days, the fee less the top-up on what it cycled.
- **A builder's own versions earn only what survives**: once others edit its topic, no version
  awarded holds its promotion, and it takes 70% [59, 81] of the topic's editing pay, its words'
  share of what was awarded (70% [58, 81]).
- **Backing junk loses**: the junk holder nets -18.4 [-24.7, -12.1], 4.0 [0.8, 7.2] less than
  with the same shares behind the best version, as askers stop paying for the topic.
- **A copy earns its copier nothing**: its copy, shown and awarded from day 1, pays its editors'
  part to whoever first wrote its words, so the copier takes 0 of it and nets what the same shares
  behind the best version net, to 13 micro-VOUCH: -10.8 [-16.6, -5.0], the price of outbuying a
  topic's holders at the top of its curve.
- **A split stake weighs what it does whole**: on the topic no share backs, the spammer's junk is
  shown on none of the 9 days, behind the editors' `+` on the best version.
- **A bounty burns more than its award mints**: askers awarding 38.8 VOUCH a day burn 5.2 [4.4,
  6.0] a day, their fees and what no one won of a bounty, and mint 1.9 [1.8, 2.1], far under
  what they burn. New VOUCH grows only as paid demand does, and the VOUCH in existence only falls.
- **A trial refunds the proven, whatever they say**: of 10 refunds an honest user is refunded
  3 [3, 3] VOUCH, the user whose report says the product failed 3 [3, 3] as one that praises it,
  and a second report of a user 0 [0, 0] more.
- **A farmer's reports for a refund lose**: each of its keys pays the price of 4 for a refund of
  3, so it nets -1 [-1, -1], the difference, a key costing nothing and a payment not.
- **What was not paid in the token earns nothing**: the farmer's key whose only Transfer log is a
  fake token's (proof of nothing), its key whose transaction is a call of no value, and a user
  paying under the least are each refunded 0 [0, 0].
- **A trial mints nothing**: the ledger holds beyond what was granted, minted and burned 0 [0, 0]
  VOUCH, so a builder's own keys, refunded 3 [3, 3] each, are paid from its own trial; and while
  3 [3, 3] of the users show in the topic's counts as users of another builder's product too,
  none of the farmer's keys or the builder's own do, 0 [0, 0].
- **The funder takes back the rest**: the 2 refunds no report took, 6 [6, 6] VOUCH, return to
  the builder 30 minutes past its end.

These are measured on scripted identities that do what the rules ask: they prove the ledger
pays by its rules, not that anyone will fund a trial or pay a product and report it. The
bounties' and shares' claims above are in the same case: simulation alone, no real ask having
paid yet ("Trials", above).
