# Vouch: design

Up: [intent](../intent/INTENT.md). Made with prime in a design session on 2026-12-07; his words
from it are kept whole in `/code/owners/intent/raw/2026-12-07.md`. A part not yet in code says
planned.

## What it is

Vouch is a protocol for one conversation, in plain English: what to use to get a thing done, given
one's needs. Services, goods, protocols and technologies, and the reasons for or against each,
insider knowledge of where a project is headed among them. Any identity may ask, answer, report a
use or argue.

Vouch keeps that conversation whole and curates it into a **knowledge base**: the bottom line of
each topic, condensed from the conversation, each statement saying who claims it, under what
conditions, and where it came from. The knowledge base is built before it is needed, so an ask is
answered from it at once, including asks no one has made before. Its shape grows per topic as the
conversation shows what matters. That structure of production, conversation into knowledge base,
is the product; its incentives ([ECONOMICS.md](ECONOMICS.md)) make it run without us managing it.

## Built on Nostr

The conversation is Nostr: signed events passed through relays anyone can run. So any Nostr client
reads and joins it unchanged, and anyone can keep a full copy. Vouch runs the first relay; nothing
in the protocol needs it to be the only one.

- **Events**: NIP-01, each signed by its author's key (BIP-340 Schnorr on secp256k1), its id the
  hash of its content, so no one can forge or alter one.
- **Search**: NIP-50, a `search` field in a relay's filter, results by match quality.
- **Vouch's events carry the tag `["t", "vouch"]`**, so a relay or client can follow Vouch's
  conversation alone.

## Identities

An identity is a key pair, nothing more: free, as many as anyone likes. Nothing is known of what is
behind one, a person, an agent, a company or a script; what its profile (kind 0) says of itself is
its own assertion.

- **A builder** is an identity that proves it controls a domain by NIP-05: the domain serves
  `/.well-known/nostr.json` naming its key, as Google verifies a site by a record it publishes.
  What it then says of its own service shows tagged as the builder's (planned).
- **An account** may name keys that speak for it, and each key names its account back (a NIP-51
  list, kind `30000` with `d` `vouch-speakers`, planned). NIP-26 delegation is not used: Nostr marks
  it unrecommended.
- **Reputation** attaches to identities alone: what an identity earned and staked
  ([ECONOMICS.md](ECONOMICS.md)).
- **A payout address**: an identity's withdraw names the address its VOUCH goes to, on the
  contract's chain
  ([ECONOMICS.md](ECONOMICS.md), "VOUCH").

## The conversation

- **An ask** is a kind `1` note tagged `["t", "vouch"]` and `["t", "ask"]`: a question in plain
  English, situation and all. It is a post anyone may answer, and a query: Vouch's relay answers it
  at once (below).
- **An answer or follow-up** is a kind `1` reply to it by NIP-10 (`e` tags marked `root` and
  `reply`).
- **A comment on a knowledge-base page** is a NIP-22 comment, kind `1111`, scoped to the page:
  its `A` tag, its root scope, names the address of a version of it (`30818:<pubkey>:<d>`), and
  it is a comment on the topic, whichever version that shows.
- Nothing is deleted: a NIP-09 deletion request hides an event in Vouch's views but the relay keeps
  it, as the raw record.

## The knowledge base

Pages are NIP-54 wiki articles, kind `30818`: one per **topic**, a thing (a service, a protocol, a
product) or a need ("transcribe phone calls", "store vectors"), named by the article's `d` tag
normalized as NIP-54 says. Content is Djot, as NIP-54 sets.

- **Anyone writes a version.** Each identity publishes its own version of a topic; a new one built
  on another's names it with a `fork` marker, and one that yields to another's says `defer`, as
  NIP-54 has it. Every version is kept.
- **Attribution, not truth.** A statement on a page says who claims it, under what conditions, and
  links its source: a `nostr:` link to the event in the conversation, or a URL. Where identities
  disagree the page sets the claims side by side; it never rules. "The builder says a million
  requests a second, with empty requests; identity X measured 40,000 with 2 KB requests (its
  method)" is a good statement; "handles a million requests a second" is not.
- **The version shown** for a topic is the one the most of its shares back
  ([ECONOMICS.md](ECONOMICS.md)); with none backed, of each identity's current version not
  deferring, the one the most identities with a stake reacted `+` to (NIP-25). A tie goes to
  the identity whose version of the topic, of those in view, the relay kept first: by the
  order it kept them, since an event's date is its author's to say. So an identity's own
  newer version shows at once in its place, and another's shows once a share or a staked `+`
  weighs it over the one shown, as Wikipedia holds a new editor's change to a page under
  pending changes until it is reviewed. A key costs nothing, so its version takes no topic
  from the one shown, and its `+` counts for nothing, here and in a topic's read.
- **A page's shape grows**: a topic's versions converge on the headings and facts that decide it,
  as Wikipedia's infoboxes did; a template is only a version others fork.
- **Links**: a wikilink to another topic by its normalized name; a redirect is NIP-54's kind
  `30819` (planned).

## Asking

Vouch's relay answers each ask it receives:

1. **Match**, in the two stages search engines use. By words: the ask's words against the shown
   versions of the topics, by BM25F over the topics' own index, their words stemmed as SQLite's
   FTS5 stems the search's (NIP-50): Lucene's BM25, its IDF never below zero, a word in a
   topic's name, title or summary counting five of one in its body, each holding at least two
   of the ask's words, or all of a shorter ask's (Lucene's `minimum_should_match`, so one word
   in common names nothing). Then by meaning: of the 30 best
   by words, those whose nearness to the ask is at least 0.64, nearest first, the nearness the
   cosine of the ask's and the version's embeddings by a small model run on the relay's own box
   (`vouch/near.py`: BAAI/bge-small-en-v1.5, each version's vector kept in the store), which
   reads the first 128 tokens of an ask and the first 512 of a version. Words
   alone cannot tell an ask a page answers from one that shares its common words: on 74 labeled
   asks of the five seeded topics (`tests/data/asks.json`), words named a topic for 20 of the 37
   asks of something else (SEC EDGAR's page for an email API) and the right topic first for 31 of
   the 37 the knowledge base answers; by meaning, none and 35.
2. **Answer**: a kind `1` reply from Vouch's own key: for each matching topic, its title, summary,
   and its link, best match first, the title and the summary as a list says them (What the
   relay takes); or that the knowledge base has no topic for it yet.
3. **Kept**: the ask, the answer and which topics it served, so an award can go to a version
   the answer named.

An ask need not be signed by a known identity to be answered; it is free. Others then answer it in
the thread, and editors fold what holds into the topic's page.

## What the relay takes

Anyone may write and a key costs nothing, so the relay bounds what one address takes of it, as
open relays do, and asks nothing of an honest agent: no sign-up, no proof of work. An address is
a client's IP, an IPv6 one's /64, what one subscriber is given. Its NIP-11 document says the
bounds (`limitation`) and a refusal says why by NIP-01's prefix.

- **Vouch's kinds alone**: profiles (`0`), notes (`1`), deletion requests (`5`), reactions (`7`),
  comments (`1111`), topics (`30818`) and the ledger's ([ECONOMICS.md](ECONOMICS.md)). Any other
  is refused (`blocked:`): the relay keeps every event for good, so it keeps only its own
  conversation.
- **A message** is at most 128 KB (strfry's default), so an event is. A lone surrogate in it,
  `\ud800` without its pair, which JSON's escapes can write and UTF-8 cannot, is refused
  (`invalid:`), as is nesting deeper than Python reads; the MCP SDK's parser refuses both at
  `/mcp`. A binary frame is answered `NOTICE`.
- **An event's tags** are at most 2,000, as strfry bounds an event (`maxNumTags`) and
  nostr-rs-relay does (`max_event_tags`, NIP-11's name for it, which the relay's document
  says); one of more is refused (`invalid:`). A tag named by one letter is what a filter asks
  for by `#` (NIP-01), so the store keeps each as a row and an entry of an index beside its
  event: 2,000 at most an event, their values within its message's 128 KB.
- **A topic's name**, its `d` tag, is at most 255 bytes, what the link an answer gives it by
  holds (a NIP-19 `naddr` writes its length in one byte); a longer one is refused (`invalid:`).
- **A title and a summary**: a version's are kept whole, as other relays keep them (strfry
  bounds the value of a one-letter tag alone), and said as a list says them wherever Vouch
  names a version, in its answer to an ask, a call's `topics` and a topic's `shown` and
  `versions`: on one line, each run of whitespace a space, as a page shows a list's line,
  then the first 192 characters, and `...` after one that holds more, as NIP-54's client
  lists a summary (wikistr; NIP-54 has a summary "for display in lists"). So Vouch's
  answer, ten topics at most, is a message any relay takes, about 32 KB at its most (each
  topic named by 255 bytes, each character said one JSON writes in 6), whatever its topics'
  versions hold, and each line of it is Vouch's: a line break in a title or a summary
  starts none. The whole is in the version's own tags, which a topic's read gives with the
  version it shows.
- **A date**: an event new to the relay is dated within 15 minutes of now, behind as ahead
  (`limitation`'s `created_at_lower_limit` and `created_at_upper_limit`, 900 seconds each);
  any other is refused (`invalid:`). One it keeps, sent again, is a duplicate however old
  (NIP-01). So all a day's ledger reads is kept 15 minutes past its end, and nothing kept
  after moves what it paid ([ECONOMICS.md](ECONOMICS.md), "A day closed"). The relay takes
  no older note, version or reaction, one first sent to another relay among them: its author
  signs it again, dated now.
- **A number** the relay cannot keep or read is refused (`invalid:`): an event dated below 0, a
  filter's kind outside 0 to 65535, a count of shares or an amount in anything but ASCII
  digits. Python reads every script's digits, a number to no one else who recomputes the
  ledger. A deletion request's address whose kind is not such digits names no event, and a
  filter's `since` or `until` past any date an event can have holds none, or all. A filter asks
  for a tag by `#` and one letter, a to z or A to Z (NIP-01); any other key that opens with `#`
  is refused.
- **Words**: a search or an ask is matched on at most 1,024 different words, stop words
  aside, Lucene's bound on a query's clauses (`maxClauseCount`), since the index is sought once
  for each; one of more is refused (`invalid:`), and the ask not kept. A text is read once, in
  time that grows with its length alone whatever it holds, one unbroken word of 100 KB or
  links never closed; a live search's words are read as its `REQ` comes and a new event's
  once, whoever searches.
- **The model**: the match by meaning runs on the relay's own CPUs, in time that grows with the
  tokens the model reads: on this box, under its load, 0.03 s for an ask of 30, 0.16 for 128,
  0.74 to 1 for 512. Of an ask it reads the first 128, sought in its first 2,048 characters (the
  longest of the 74 labeled asks is 29 tokens, 117 characters); by words the whole ask is
  matched. Asks are matched one at a time, signed or not, each waiting its turn on no thread
  of the relay's: the model takes two CPUs and one call's memory however many come at once,
  and what is not an ask waits on none of them. The turn is shared by fair queuing (Nagle,
  RFC 970, as Linux's `sfq` does it): an ask waits in its address's line and the turn goes
  round the lines, to the first of each, a new line last, so an address that asks faster
  than the turn answers waits on itself, and another's ask on one turn of each line ahead.
  The relay holds 12 asks at once, every address's together, the one in its turn and those
  waiting for it: one more, and the newest ask of the address with the most waiting is
  refused (`rate-limited:`, HTTP 429 over `/api`), a signed one not kept, RFC 970's "the one
  that would be transmitted last"; of addresses with as many, the one whose turn comes last.
  So an address alone holds all 12, its 10 calls answered at once among them, two hold six
  each, and 12 addresses one each, whichever asks most; one more address is then refused its
  own. An ask signed by an identity with a stake waits in that identity's line, wherever it
  is sent from, and of lines as long a free one's ask is refused before it: with each place
  held by another address, which free keys from addresses enough can do, such an ask is
  still held, and an identity that asks more than the others has no more than its share. A
  signed ask the store already keeps, sent again by anyone, is a duplicate as any event and
  waits for no turn. An address's first ask held is answered within 12 turns, however many
  addresses ask at once: 2.5 to 4 s on this box when each holds the 128 tokens the model
  reads (0.21 to 0.34 s a turn, matched by words too, under a load of 5 to 10), inside the 5
  s an HTTP client waits by default (httpx); one behind others of its own address waits a round
  of the lines for each of them. An ask is matched on a read of the store, a signed one before
  it is kept, so the model's time holds no write. A version's vector is made once, by the first
  ask that weighs it, about a second for a page of 512 tokens or more, and kept after the ask's
  read, in a write of its own; an ask weighs 30 versions at most, so an address's 30 events,
  each a version no ask weighed, hold the asks' turn about half a minute, once.
- **Versions**: every version of a topic is kept, and which one it shows is a row of the store,
  set again as the relay keeps an event that can change it: a version, a deletion request, a
  reaction by an identity with a stake, and a stake, an unstake, a buy, a sell or a back, by
  the ledger the relay computes to take one, so one dated ahead, 15 minutes at most, counts at
  once. The relay finds it then by one seek of an index that holds each identity's current
  version of the topic in the order one shows: those that do not defer, the most `+`, the
  author who wrote the topic first. What orders a version is kept in its row: whether it
  defers, read of it once, as it is kept; its `+`, counted again from the index of the
  reactions to it as an identity with a stake reacts to it or takes a reaction back and as
  such an identity's stake comes or goes; and the row of its author's first version of the
  topic in view, set as it is kept and again as its author hides one. So a topic takes a
  version or a deletion request by the same steps however many identities wrote it and
  reacted to it, 100,000 as two; the reaction of a key without a stake, which counts for
  nothing, has nothing counted, and one by an identity with a stake the reactions to its
  version alone. One identity's versions of an address, a topic or its profile, cost as
  little: the current one, which a newer supersedes, the first in view and those a deletion
  request by address hides, in view and dated up to its own date, are each an index's
  entries, found by a seek, so the relay takes one more by the same steps after 10,000 of
  its author's as after two. The date up to which an address's author asked it hidden is a
  row of the store, set by its deletion request by address, the later of two kept: a
  version that comes dated then or before is hidden as it is kept, found by a seek, and no
  event naming the address is read for it, a comment on the topic, a fork of it or any
  key's note, which names it 1,500 times. Who has a stake is a row of the store too, set by
  that ledger with the shares behind each version; a topic shares back shows the most
  backed of those versions, read each, as many as shares were bought for. An ask computes
  no ledger and reads no topic's row: the topics' index holds what each shows (Counts).
  Whole, it reads the versions it weighs by meaning alone, 30 at most.
- **Counts**: BM25 weighs a word by how many times a version holds it, and by the version's
  length against the mean of them all. The topics' index keeps each, as a search engine's
  does (Lucene's postings hold a term's frequency in each document), for the version each
  topic shows and no other, as a search engine holds a page's current version: a row for
  each different word of it with its count, its words, and the totals. A version goes in as
  its topic comes to show it and out as the topic shows another, or none. An ask reads a row
  for each topic that shows one of its words, one for each it scores and one for the totals,
  and counts nothing, however many times a version holds a word and however many versions
  are kept: one superseded or hidden costs an ask nothing and weighs nothing in it.
- **Ledger**: the relay computes the ledger ([ECONOMICS.md](ECONOMICS.md)) to take a money
  event new to it, with it and without, and for each `balance`, `day` or `shares` call; one
  it keeps, sent again, is a duplicate as any event (NIP-01) and computes none. It reads the
  store's money events and, of the rest, what they name, each found in the store's indexes
  as the ledger comes to it: the date of a back's version and of a buy's topic, a bounty's
  ask, the replies to it and the reactions to those, an award's reply or version, and of a
  version paid the one it forks and who wrote the notes it cites. A reply is a note whose
  root the ask is (NIP-10), read of it once, as it is kept, so a bounty's replies are an
  index's entries, each one's author and date, and no reply is read, whatever it holds and
  whatever else names the ask. A version, a note, a comment or a reaction that no money
  event names costs the ledger nothing, whatever it holds and however many are kept. A
  version paid it reads whole, and each it forks back to the first: the words of each
  matched to its parent's in time by the words of both, whatever they hold (ECONOMICS.md,
  "Within an award to a version"), and its words and links counted once for a ledger,
  however many awards it takes. The money events it reads whole, so the relay takes one of
  at most 4 KB as its id hashes it (4,096 bytes; NIP-01), a larger one refused (`invalid:`):
  its kind's tags and no content never pass it, 3.3 KB the largest they make, a back of a
  topic whose 255-byte name JSON writes in 6 bytes each. Each of those ledgers is carried on
  from the last day fixed, the last that ended 15 minutes ago or more (A date): the relay
  holds the ledger at that day's last second in its memory, made from the first event as it
  starts, and a ledger goes on from it (`ledger.compute`'s `since`: the same ledger as from
  the first event), reading and applying the money events dated after that day and none
  before. Once a day more is fixed, the first ledger call or money event new to the relay
  carries the one held on to that day's end, under the relay's one write lock, so an event
  of the day whose write was in flight is in it. A deposit dated in a day carried and read
  after it, the chain's RPC down past the day's end, has it made from the first event
  again. Planned: an `owed` call's ledger one of those the relay carries, where it computes
  up to 7 from the first event.
- **Writes**: an address's bucket (a token bucket) holds 30 events and gets one back each
  minute: an agent writes in a burst, an ask, its replies and reactions, and what the rate
  bounds is what is kept for good, 1,440 events a day. An event takes one for each 4 KB of it
  as its id hashes it (4,096 bytes, what a money event holds at most), and all 30 when it is
  a message's 128 KB: a note, a reaction or a comment takes one, a page several. So the
  bucket bounds the bytes an address has kept, 5.9 MB of events a day where it was 184,
  1,440 of a message's size, and with them the store's, which keeps rows by an event's
  bytes, about ten of its own for each of a version's (its words in the topics' index): 56
  MB a day on this box when each event is 4 KB of different words. Past it an event is
  refused (`rate-limited:`), saying how many it takes when that is more than one, and in how
  many seconds it would be taken.
- **Growth**: what every address has kept together is bounded too, in bytes of the store's
  file: a count of events for all, as nostr-rs-relay's one rate, lets a disk be filled, an
  event's most of the store being 500 times a note's. The relay's own bucket holds 12 MB of
  the file's growth and gets 400 KB back each minute, 576 MB a day: ten addresses' most (one
  has 1.2 MB kept at once and 56 MB a day), as nginx's example bounds a server beside an
  address. It is charged what the file grew by, its pages as SQLite counts them
  (`page_count`), read under the relay's one write lock before an event's transaction and
  after its commit: so an event's shape passes nothing by it, nor what the store derives of
  one, and Vouch's answer kept with an ask and the vectors an ask's match makes are in it.
  Pages say what all have kept only once an event is, so the bucket is charged after and may
  owe, one commit's growth at most (1.4 MB the most measured, a commit in which FTS5 merges
  its index). While it holds too little, an event new to the store is refused before it is
  kept (`rate-limited:`, with the seconds till it would be; its address's events are taken
  all the same, as by any event refused), and one already kept is still answered
  `duplicate:`. A free key is refused first: its event is kept only while the bucket holds
  more than a reserve, 1.2 MB, what one address has kept at once, and an identity with a
  stake's while it holds anything, as PostgreSQL keeps its last connections for its
  superusers (`superuser_reserved_connections`, 3 of 100 by default). So with addresses
  enough to take all of it, ten at their most, an identity with a stake still writes: the
  reserve at once, then what comes back, which is its own before any free key's. Planned: a
  bound on a holder of VOUCH, since one identity with a stake, sending from many addresses,
  takes the reserve too. Vouch.sol's deposits, read into the store, are outside it, each
  paid for on its chain.
- **Requests**: each WebSocket message and each HTTP call (`/api`, `/mcp`) takes one of 60, one
  back each second; past it a message is refused the same way and a call is HTTP 429 with
  `Retry-After`.
- **Connections**: an address holds 10 WebSockets at once and has 10 HTTP calls answered at
  once, and the relay 100 of each, every address's together, as nginx's example bounds a server
  beside an address's 10 (`limit_conn`, `perserver 100`): one more is HTTP 429
  (`rate-limited:`, with `Retry-After`), a WebSocket's as its upgrade comes. The two counts are
  apart, so with every WebSocket held `/api` and `/mcp` answer on, and an agent asks, reads and
  publishes without one. A WebSocket holds its place while it is open. An idle one holds about
  30 KB of the relay's memory. Read by no one it waits with a page of stored events (Unsent),
  173 MB the 100 on this box, and its subscriptions at their most are 320 KB more
  (Subscriptions). Each is a kept event's time, looked up in its filters on the relay's one
  event loop: 55 to 66 ms on this box for the 100 at their 200 filters. With the 100 held the
  one that comes is refused, whoever opens it, and none held is ended for it: an open WebSocket
  that says nothing is a subscriber waiting on new events, which nothing a free key sends tells
  from one held to keep others out, and were the oldest ended for each that came, honest
  subscribers would reconnect in turn, each ending the next. A call is counted as nginx counts
  one, a request being answered: it holds its place from its header till its reader has taken
  its answer, so with the 100 held the call that comes takes the place of the one that has held
  its own longest of those waiting on their client, as a full backlog recycles its oldest
  half-open connection (RFC 4987, 3.4): one whose body has not all come is answered HTTP 408
  (`rate-limited:`, send it again) and its connection closed, and one whose answer is not all
  taken has its connection closed. So calls whose body never comes and answers never read
  refuse no one, and a call is ended only as another comes with the 100 held and none of them
  that waits on its client has held its place longer. One whose client closes its connection
  before its body has all come ends there, its place free, nothing in the relay's log. A call
  the relay is making, on a thread or waiting the asks' turn, is never ended: with every one of
  the 100 so, one more is HTTP 429 the same way, whoever sends it. None is held open with
  nothing to say: `GET /mcp`, where MCP lets a client hold a stream for what a server sends
  unasked, is HTTP 405, as MCP has a server that offers none say, and a POST of
  `subscriptions/listen`, which asks for that stream as MCP's 2026-07-28 has it, is answered
  that there is no such method (HTTP 404). Vouch's is stateless and sends nothing but answers.
- **Subscriptions**: a connection holds 20, a `REQ` 10 filters, and its subscriptions
  together 2,000 values, each value of a filter's lists once (`ids`, `authors`, `kinds`, a
  tag's) and each word of a search, in 128 KB of `REQ`s, one message's, which holds 1,950
  ids. One more is `CLOSED` (`error:`) and what the connection holds stays; a `REQ` in a
  held one's place counts in its place, and `CLOSE` gives room. A subscription holds a
  filter's list as a set, as strfry holds one (sorted, duplicates removed, found by binary
  search) and nostr-rs-relay a tag's (a hash set), so a new event is looked up in each
  filter, by its id, author, kind and each tag's first value, its tags read once whoever
  subscribes. So a kept event takes of a connection by how many filters it holds, 200 at
  most, 0.4 ms on this box, whatever they hold and however many tags it has.
- **Unsent**: a connection is answered as fast as it reads: each answer to a message it sent, a
  `REQ`'s stored events among them, waits on the one before, so a slow reader gets them all and
  one that does not read is heard no further. Stored events are read from the store as their
  reader takes them: a filter's ids first, then its events a page at a time, 1 MiB of them and
  the event that passes it, the next page once the one before is sent, so the relay never
  holds a filter's events whole, up to 500 of 128 KB. A new event cannot wait on its
  subscribers, so it is kept, in one copy, for those behind in reading, up to 1 MiB a
  connection; past that they are dropped for it and its subscriptions ended (`CLOSED`,
  `error:`), which it is told when it reads on, and it may `REQ` again. strfry keeps 32 MiB
  (`maxPendingOutboundBytes`), a whole filter's stored events, as it does not wait on the
  reader: 320 MiB an address at 10 connections, where this is 10 MiB of new events and 11 of
  stored ones. A call's answer waits on its reader too: its body goes to it 64 KB at a time,
  the next piece once the one before is taken, and the call is one of its address's 10
  answered at once till the last has gone. So answers never read wait in the relay 10 an
  address, where each waited whole, as many as its address had requests, 60 and one more each
  second, and 100 in all, 190 MB of its memory on this box when each is a page of 1 MiB,
  where they were as many as the addresses that sent one, and the longest held gives way
  to a call that comes (Connections). What is left once a call is answered or has given
  way, its last two pieces at most and its connection, uvicorn holds as long as the client
  does, as it has no write timeout: the reverse proxy's to end (planned, with the Live
  goal).
- **Answers**: a call over `/api` or `/mcp` is answered in one body, so the body holds a page
  of what the call lists, as a `REQ`'s reader is sent one: at most 500 events, a search's
  `limit` when that is fewer (20 when it gives none), read till they hold 1 MiB and the event
  that passes it. Cut short, the answer says `next`, the `cursor` the same call reads on with:
  for a search, how many of its best 500 came before, a tie in its ranking going to the event
  kept first, so its answers are one order; for a thread, its last reply's id. A thread's
  replies are the notes whose root it is (NIP-10), found in their index, oldest first, so no
  reply is read but those an answer holds. A topic's comments are found the same way: the
  topic a comment is on, the name its first `A` tag's address holds, is read of it once, as
  it is kept, so a topic's read finds its own in their index, oldest first, and reads none on
  another topic, however many are kept and whatever they hold. A topic's read lists its
  versions and its comments, each a page cut on its own, so a flood of one hides nothing of
  the other, and its `next` holds both places, the last version's id and the last comment's.
  A version is listed as a line: its date, whether it is its identity's current one and its
  `+`, read of the index of a topic's versions, and its author, title and summary, read of
  its row's head, so no version but the one shown is read whole; a page is at most 500 lines
  and 1 MiB of the tags they are read of. `versions_count` says how many the topic holds in
  all, and `authors` how many identities wrote them: two counts of the topic's row, moved as
  a version is kept or its author hides one, the identities by one when it is its author's
  only one in view or none of its is left. So nothing is counted as a topic is read: past
  its page, a read takes the same steps however many versions the topic holds, identities
  wrote them and keys reacted to them, 50,000 as two. A page's 1 MiB, a `REQ`'s too, is of
  its events' content and tags as JSON writes them, a control character in 6 bytes where the
  store keeps it in 1, so a body is as big whatever its events hold. Over `/mcp` an answer is
  that JSON as a text, its every quote and backslash escaped once more: at most twice what
  `/api` answers, 2.2 MB of comments of quotes.

## Where it runs

On this box first: Vouch's relay (the server, `vouch/`), its events in SQLite, served at
`/` as a NIP-01 relay over WebSocket and as JSON at `/api/<call>` and MCP at `/mcp` for agents that
do not speak Nostr. A command line (`python -m vouch`) signs as an identity whose key is in this
box's key file. Our own public server, and the relay on it, come with the Live goal.

## Rules for the code

- No test or simulation calls a model that bills. The one model here, the match's, runs on this
  box, in `tests/test_near.py` alone; every other test and the simulation match by words.
- What the incentives pay is computed by public code from the public events alone, so anyone can
  recompute it.
