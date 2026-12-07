# Vouch: incentives

Up: [design](OVERVIEW.md). How the knowledge base gets built and kept without us managing it. None
of it is on chain yet: a ledger in code holds test VOUCH until the contracts do.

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

## Parameters

Starting points; the simulation moves them.

| Name | Start | From |
|---|---|---|
| `to_editors`, `to_talkers`, `to_holders` | 50%, 20%, 30% | a guess for the simulation |
| `share_price` | 0.01 VOUCH | a guess |
| `exit_tax` | 2.5% | The Graph's curation tax is 1% on deposit; higher to deter churn |
| `reader_stake` | 100 VOUCH | the simulation sets it where a fake reader costs more than it steers |
| `bounty_days` | 7 | Stack Overflow's bounty period |
| supply, schedule, reserve | prime's | |

## What the simulation proves

Scripted identities, honest and attacking, over days of asks, versions, citations and shares; no
model. It shows: honest editing, talking and holding earn; a farmer's fake readers steering its own
topics cost more than they bring at `reader_stake`; a builder's own versions of its topic earn only
what survives others' editing; buying shares in a topic and backing a junk version loses money.
