"""The relay over a real WebSocket, as any Nostr client speaks to it (NIP-01, 09, 11, 50), and
what it takes of one address (OVERVIEW.md, "What the relay takes")."""
import asyncio
import itertools
import json
import math
import random
import re
import socket
import sqlite3
import string
import threading
import time
import types
import urllib.error
import urllib.request

import numpy as np
import pytest
from starlette.testclient import TestClient
from websockets.exceptions import ConnectionClosed, InvalidStatus

from vouch import db, kb, ledger, near, nostr, relay, server, store
from conftest import VOUCH, Served, Who, stored


@pytest.fixture
def tight(monkeypatch):
    """The relay's bounds made small; named before vouch, so set before the relay starts."""
    monkeypatch.setattr(relay, "WRITES", (3, 60))
    monkeypatch.setattr(relay, "CALLS", (6, 30))


@pytest.fixture
def freely(monkeypatch):
    """An address writing and calling freely; named before vouch, so set before the relay
    starts."""
    monkeypatch.setattr(relay, "WRITES", (1000, 60))
    monkeypatch.setattr(relay, "CALLS", (1000, 1))


@pytest.fixture
def behind(freely, monkeypatch):
    """A connection kept 300 KB of new events, three of the tests' here, its address writing and
    calling freely."""
    monkeypatch.setattr(relay, "UNSENT", 300_000)


@pytest.fixture
def unread(tmp_path):
    """A connection to a relay, the sockets between them holding little, so what it does not
    read waits in the relay, another to the same relay, and the relay served; named after what
    sets the relay's bounds."""
    listening, reading = socket.socket(), socket.socket()
    listening.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)  # each it accepts, as small
    listening.bind(("127.0.0.1", 0))
    vouch = Served(tmp_path / "events.db", sockets=[listening])
    reading.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    reading.connect(("127.0.0.1", vouch.port))
    slow, other = vouch.ws(sock=reading, max_queue=1, compression=None), vouch.ws()
    yield slow, other, vouch
    slow.close(), other.close()
    vouch.stop()


@pytest.fixture
def grown(freely, monkeypatch):
    """The relay's own bucket made small, 400 KB of its store's growth, a byte back each second,
    the last 150 KB the reserve, and the relay's clock the test's: the seconds it reads, in the
    list given, so nothing comes back till the test says. Named before vouch, so set before
    the relay starts."""
    now = [0]
    monkeypatch.setattr(relay, "GROWTH", (400_000, 1))
    monkeypatch.setattr(relay, "RESERVE", 150_000)
    monkeypatch.setattr(relay, "time", types.SimpleNamespace(monotonic=lambda: now[0],
                                                             time=time.time))
    return now


def file(path):
    """The bytes of a store's file, its pages as SQLite counts them."""
    with sqlite3.connect(path) as c:
        return (c.execute("pragma page_count").fetchone()[0]
                * c.execute("pragma page_size").fetchone()[0])


def big(who, n, words=""):
    """An event of 100 KB, the nth, its words before the rest."""
    return who.sign(1, f"{n} {words}" + "x" * 100_000, at=int(time.time()) + n)


def test_an_event_is_kept_and_a_req_gives_it_then_eose(client, ann):
    e = ann.sign(1, "hello vouch", [["t", "vouch"]])
    assert client.publish(e) == ["OK", e["id"], True, ""]
    assert client.publish(e) == ["OK", e["id"], True, "duplicate: already have this event"]
    assert client.req("s", {"authors": [ann.pubkey]}) == [e]
    assert client.req("s2", {"#t": ["vouch"], "kinds": [1]}) == [e]
    assert client.req("s3", {"kinds": [7]}) == []


def test_a_kept_money_event_sent_again_is_a_duplicate_as_any_other_is(client, monkeypatch, ann):
    """A client that lost its OK sends its event again, and a broadcaster sends old ones: the
    relay has it (NIP-01), a money event too, however long after, and computes no ledger for
    it. It was put to the ledger first, which counted it with the one kept: a stake of the
    whole balance was answered invalid:, more than the balance, and any, 15 minutes on, dated
    too far from now."""
    now = int(time.time()) - 60
    grant = VOUCH.sign(ledger.GRANT, "", ledger.granting(ann.pubkey, ledger.UNIT), now)
    stake = ann.sign(ledger.STAKE, "", ledger.staking(ledger.UNIT), now + 1)
    for e in (grant, stake):
        assert client.publish(e) == ["OK", e["id"], True, ""]
    computed = []
    compute = ledger.compute
    monkeypatch.setattr(ledger, "compute", lambda *a, **k: computed.append(1) or compute(*a, **k))
    assert client.publish(stake) == ["OK", stake["id"], True, "duplicate: already have this event"]
    monkeypatch.setattr(ledger, "TIMELY_S", 0)  # as 15 minutes on: none is taken new
    for e in (grant, stake):
        assert client.publish(e) == ["OK", e["id"], True, "duplicate: already have this event"]
    assert not computed


def test_an_event_new_to_the_relay_is_dated_within_15_minutes_of_now(client, monkeypatch, ann,
                                                                     bob):
    """ECONOMICS.md, "A day closed": the relay keeps no event new to it dated over 15 minutes
    back (NIP-11's created_at_lower_limit), whatever its kind, as none dated as far ahead, so
    nothing kept once a day has closed is dated in it; one it keeps, sent again, is a duplicate
    however old. A money event so dated is refused before a ledger is computed for it. Run
    12-09 on the ledger: an expired bounty's half had gone to bob's reply, and a reply of
    carl's with a bigger staker's + to it, both dated before the bounty was due and kept after
    its day had closed, made it carl's."""
    now = int(time.time())
    ask = ann.ask("which macro data?", now - 60)
    assert client.publish(ask)[2] is True
    reply, old = [["e", ask["id"], "", "root", ann.pubkey]], now - 16 * 60
    monkeypatch.setattr(ledger, "compute", None)
    for e in (bob.sign(1, "ALFRED", reply, old), bob.react(ask, at=old), bob.ask("which?", old),
              bob.topic("fred", "US macro series", at=old), bob.sign(5, "", [["e", "0" * 64]], old),
              bob.sign(1111, "its key is free", [["A", f"30818:{ann.pubkey}:fred"]], old),
              bob.sign(ledger.BACK, "", [["d", "fred"], ["e", "0" * 64]], old)):
        assert client.publish(e) == ["OK", e["id"], False, (
            "invalid: an event new to Vouch is dated within 15 minutes of now")]
    assert client.req("s", {"authors": [bob.pubkey]}) == []
    timely = bob.sign(1, "FRED", reply, now - 14 * 60)
    assert client.publish(timely) == ["OK", timely["id"], True, ""]
    ahead = bob.sign(1, "FRED", reply, now + 16 * 60)
    assert client.publish(ahead)[2:] == [False, "invalid: created_at is too far in the future"]
    monkeypatch.setattr(ledger, "TIMELY_S", 0)  # as 15 minutes on
    assert client.publish(timely) == ["OK", timely["id"], True, "duplicate: already have this event"]


def test_a_bad_signature_or_id_is_refused_and_not_kept(client, ann, bob):
    e = ann.sign(1, "mine")
    forged = {**e, "sig": bob.sign(1, "mine")["sig"]}
    said = client.publish(forged)
    assert said[:3] == ["OK", e["id"], False] and said[3].startswith("invalid: sig")
    altered = {**e, "content": "not mine"}
    assert client.publish(altered)[2:] == [False, "invalid: id is not the hash of the event"]
    assert client.req("s", {"authors": [ann.pubkey]}) == []


def test_a_subscription_gets_new_matches_live_till_close(vouch, client, ann, bob):
    old = ann.sign(1, "before", [["t", "vouch"]])
    client.publish(old)
    assert client.req("live", {"#t": ["vouch"]}) == [old]
    other = vouch.ws()
    new = bob.sign(1, "after", [["t", "vouch"]])
    assert other.publish(new)[2] is True
    assert client.read() == ["EVENT", "live", new]
    other.publish(bob.sign(1, "untagged"))
    assert client.quiet()
    client.send("CLOSE", "live")
    other.publish(bob.sign(1, "after close", [["t", "vouch"]]))
    assert client.quiet()
    other.close()


def test_filters_since_until_limit_newest_first(client, ann):
    now = int(time.time()) - 60
    made = [ann.sign(1, f"n{t}", at=now + t) for t in range(5)]
    for e in made:
        client.publish(e)
    assert client.req("a", {"authors": [ann.pubkey], "limit": 2}) == [made[4], made[3]]
    assert client.req("b", {"authors": [ann.pubkey], "since": made[1]["created_at"],
                            "until": made[2]["created_at"]}) == [made[2], made[1]]
    assert client.req("c", {"ids": [made[0]["id"]]}, {"ids": [made[0]["id"], made[3]["id"]]}) \
        == [made[0], made[3]]
    assert client.req("d", {"authors": [ann.pubkey], "limit": 0}) == []
    client.send("REQ", "bad", {"kinds": "1"})
    assert client.read() == ["CLOSED", "bad", "invalid: kinds is a list of integers"]
    client.send("PING")
    assert client.read()[0] == "NOTICE"


def test_an_addressable_events_versions_are_all_kept_the_newest_current(client, ann, bob):
    """NIP-01: one current version an author, kind and d; the store keeps every version, marked
    superseded, for the knowledge base's history. A version that comes late is kept, not
    current."""
    t = int(time.time()) - 60
    v1 = ann.topic("fred-api", "first", at=t)
    v3 = ann.topic("fred-api", "third", at=t + 20)
    v2 = ann.topic("fred-api", "second", at=t + 10)
    bobs = bob.topic("fred-api", "bob's", at=t + 5)
    for e in (v1, v3, v2, bobs):
        assert client.publish(e)[2] is True
    assert client.req("now", {"kinds": [30818], "#d": ["fred-api"]}) == [v3, bobs]
    assert client.req("old", {"ids": [v1["id"], v2["id"]]}) == [v2, v1]
    p1, p2 = ann.sign(0, '{"name":"ann"}', at=t), ann.sign(0, '{"name":"Ann"}', at=t + 1)
    client.publish(p1), client.publish(p2)
    assert client.req("profile", {"kinds": [0], "authors": [ann.pubkey]}) == [p2]


def test_a_deletion_request_hides_its_authors_events_and_the_store_keeps_them(vouch, client,
                                                                              ann, bob):
    mine, theirs = ann.sign(1, "oops"), bob.sign(1, "bob's")
    article = ann.topic("x", "v1")
    for e in (mine, theirs, article):
        client.publish(e)
    request = ann.sign(5, "by accident", [["e", mine["id"]], ["e", theirs["id"]],
                                          ["a", f"30818:{ann.pubkey}:x"]])
    assert client.publish(request)[2] is True
    assert client.req("s", {"ids": [mine["id"], theirs["id"], article["id"]]}) == [theirs]
    assert client.req("r", {"kinds": [5]}) == [request]
    client.send("CLOSE", "r")
    late = ann.sign(1, "deleted before it came", at=mine["created_at"])
    client.publish(ann.sign(5, "", [["e", late["id"]]]))
    client.publish(late)
    assert client.req("l", {"ids": [late["id"]]}) == []
    kept = sqlite3.connect(vouch.path).execute("select count(*) from events where hidden_by is"
                                               " not null").fetchone()[0]
    assert kept == 3


def test_search_ranks_by_bm25_best_first(client, ann):
    """NIP-50: a search filter's events, best match first, words stemmed, limit after ranking."""
    now = int(time.time()) - 60
    weak = ann.sign(1, "rates are data", at=now + 3)
    strong = ann.sign(1, "interest rates and rate data: daily interest rates", at=now + 1)
    none = ann.sign(1, "nothing here", at=now + 2)
    article = ann.topic("fred-api", "series", title="FRED API", summary="interest rates daily")
    for e in (weak, strong, none, article):
        client.publish(e)
    assert client.req("q", {"search": "daily interest rates", "kinds": [1]}) == [strong, weak]
    assert client.req("q2", {"search": "interest", "limit": 1, "kinds": [1]}) == [strong]
    assert client.req("q3", {"search": "the of a"}) == []
    assert client.req("q4", {"search": "fred", "kinds": [30818]}) == [article]


def test_a_live_search_subscription_gets_new_matches(vouch, client, ann):
    assert client.req("s", {"search": "transcribe calls"}) == []
    hit, miss = ann.sign(1, "how do I transcribe phone calls?"), ann.sign(1, "unrelated")
    other = vouch.ws()
    other.publish(miss), other.publish(hit)
    assert client.read() == ["EVENT", "s", hit]
    assert client.quiet()
    other.close()


def test_a_live_searchs_words_are_read_as_its_req_comes_and_a_new_events_once(
        vouch, client, ann, monkeypatch):
    """Whoever searches: a new event's words are read once for every subscription, and none of
    their searches' again."""
    for n in range(5):
        assert client.req(f"s{n}", {"search": "transcribe calls"}, {"search": "or this"}) == []
    read = []
    monkeypatch.setattr(store, "words", lambda text, words=store.words: (read.append(text),
                                                                        words(text))[1])
    other, hit = vouch.ws(), ann.sign(1, "how do I transcribe phone calls?")
    assert other.publish(hit)[2] is True
    assert [client.read() for _ in range(5)] == [["EVENT", f"s{n}", hit] for n in range(5)]
    assert read == [hit["content"]]
    other.close()


def test_text_made_to_be_slow_to_read_is_answered_at_once(freely, vouch, client, ann):
    """One unbroken word of 100 KB held the relay's interpreter about a minute wherever its
    words were read: a search's (store.query), an ask's (kb.match), a new event's offered to a
    live search; and 60,000 links no ) closes held it 40 s as their event was kept
    (store.accept). Each is read in one pass now: all are answered, and another connection
    meanwhile, within the 5 s a client here waits."""
    word = "x" * 100_000
    assert client.req("live", {"search": "needle"}) == []
    assert client.req("stored", {"search": word}) == []
    client.send("CLOSE", "stored")
    made = [ann.ask(word), ann.sign(1, f"needle {word}"), ann.sign(1, "](" * 60_000)]
    other = vouch.ws()
    for e in made:
        client.send("EVENT", e)
    assert other.req("meanwhile", {"kinds": [0]}) == []
    said = [client.read() for _ in range(4)]  # each one's OK, and the note to the live search
    assert ["EVENT", "live", made[1]] in said
    assert sorted(m[1:] for m in said if m[0] == "OK") == sorted([e["id"], True, ""] for e in made)
    assert {e["id"] for e in other.req("kept", {"search": word})} == {made[0]["id"], made[1]["id"]}
    other.close()


def test_a_search_or_an_ask_of_more_words_than_are_matched_is_refused(freely, client, ann):
    """Each word is a seek of the index, so their number is bounded as Lucene bounds a query's
    clauses: one more is refused, saying so, and the ask is not kept. Stop words, repeats and
    NIP-50's key:value words are none of them, and a note that is no ask is matched on none."""
    most = " ".join(f"w{n}" for n in range(store.MAX_WORDS))
    assert store.MAX_WORDS == 1024
    client.send("REQ", "s", {"kinds": [1]}, {"search": most + " extra"})
    assert client.read() == ["CLOSED", "s", "invalid: a search holds at most 1024 different words"]
    ask = ann.ask(most + " extra")
    assert client.publish(ask) == ["OK", ask["id"], False,
                                   "invalid: an ask holds at most 1024 different words"]
    assert client.req("kept", {"ids": [ask["id"]]}) == []
    note = ann.sign(1, most + " extra")
    assert client.publish(note)[2] is True
    within = most + " w1 the of W2 site:example.com"
    assert client.req("q", {"search": within}) == [note]
    client.send("CLOSE", "q")
    assert client.publish(ann.ask(within))[2] is True


def test_words_and_link_targets_are_read_as_the_regexes_read_them():
    """store.words left NIP-50's key:value words out by one regex and store.accept a link's
    target by another, each quadratic in text made for it. Read in one pass now, they give what
    those gave: on every text of up to 6 (5 for links) of the characters each turns on, and on
    20,000 longer ones."""
    def words(text):
        text = re.sub(r"\S+:\S+", " ", text.lower())
        return list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", text) if w not in store.STOP))
    linked = re.compile(r"\]\([^)\s]*\)|^\[[^\]\n]+\]:[ \t]*\S+[ \t]*$", re.M)
    rng = random.Random(0)
    for was, now, few, most, many in (
            (words, store.words, "aB: .", 6, "ab:: \n\t.-_A\u00a0\x1c\u00e9"),
            (lambda text: linked.sub("]", text), store.unlinked, "[]():a \n", 5,
             "[[]](()):a \n\t")):
        short = ("".join(t) for n in range(most + 1) for t in itertools.product(few, repeat=n))
        longer = ("".join(rng.choices(many, k=rng.randrange(60))) for _ in range(20_000))
        for text in itertools.chain(short, longer):
            assert now(text) == was(text), repr(text)
    assert store.words("Which is best: site:example.com FRED's API, http://x.y/z or :rates: at"
                       " 12:30?") == ["best", "fred", "api", "rates"]
    assert store.unlinked("see [FRED](https://fred.stlouisfed.org/docs) and [x][1] (a](b c)\n"
                          "[1]: https://x.example/y  \nend") \
        == "see [FRED] and [x][1] (a](b c)\n]\nend"


def test_a_word_is_folded_as_fts5s_unicode61_folds_it_so_a_search_finds_what_an_event_holds(ann):
    """Python lowers İ to i and a dot, which split the word where FTS5 keeps it whole, and a
    letter and its accent apart (NFD) split it too."""
    notes = [ann.sign(1, text) for text in ("İstanbul ferries", "nai\u0308ve Bayes")]
    c = stored(notes)
    assert store.words("İSTANBUL nai\u0308ve") == ["istanbul", "naïve"]
    for search, note in (("İstanbul", notes[0]), ("istanbul", notes[0]), ("naïve", notes[1]),
                         ("nai\u0308ve", notes[1])):
        assert store.ids(c, {"search": search}) == [note["id"]], search


def test_a_word_is_letters_and_digits_as_fts5_splits_them_so_an_underscore_joins_none():
    assert store.words("snake_case x_z") == ["snake", "case", "x", "z"]
    assert store.too_many("_".join(f"w{i}" for i in range(store.MAX_WORDS + 1)), "an ask")


def test_nip11_names_the_relay_its_key_and_nips(vouch):
    asked = urllib.request.Request(vouch.url + "/", headers={"accept": "application/nostr+json"})
    with urllib.request.urlopen(asked) as r:
        doc = json.load(r)
        assert r.headers["content-type"].startswith("application/nostr+json")
        assert r.headers["access-control-allow-origin"] == "*"
    assert doc["name"] == "Vouch" and doc["pubkey"] == VOUCH.pubkey
    assert {1, 2, 9, 11, 22, 50, 54} <= set(doc["supported_nips"])
    assert "a public ledger of test VOUCH" in doc["description"]  # it reads no chain
    assert doc["limitation"] == {
        "max_message_length": 128 * 1024, "max_subscriptions": 20, "max_limit": 500,
        "max_event_tags": 2000, "created_at_lower_limit": 900, "created_at_upper_limit": 900,
        "auth_required": False, "payment_required": False, "restricted_writes": True}
    with urllib.request.urlopen(vouch.url + "/") as r:
        assert "Nostr relay" in r.read().decode()


def test_a_kind_not_vouchs_own_is_blocked_and_not_kept(client, ann):
    for kind in (4, 10002, 20001, 30023):
        e = ann.sign(kind, "not Vouch's conversation")
        said = client.publish(e)
        assert said[:3] == ["OK", e["id"], False] and said[3].startswith("blocked: "), said
    assert client.req("s", {"authors": [ann.pubkey]}) == []


def test_an_addresss_bucket_of_events_then_rate_limited(tight, vouch, client, ann):
    for n in range(3):
        assert client.publish(ann.sign(1, f"n{n}"))[2] is True
    other, late = vouch.ws(), ann.sign(1, "one more")  # the same address on another connection
    assert other.publish(late) == ["OK", late["id"], False, "rate-limited: an address's 3 events"
                                   " are taken, one comes back each 60 s: again in 60 s"]
    assert client.req("s", {"ids": [late["id"]]}) == []
    other.close()


def test_a_big_event_takes_one_of_its_addresss_events_for_each_4_kb_of_it(
        tight, vouch, client, ann):
    """An address's bucket counted events, whatever each held, so what an address had kept was
    30 of a message's 128 KB at once and 1,440 a day, 184 MB, each byte of a version about ten
    of the store's. An event now takes one for each EVENT bytes of it as its id hashes it, 4 KB
    (OVERVIEW.md, "What the relay takes"): one that takes more than its address has left is
    refused, told how many it takes, and not kept, and a smaller one is kept after it."""
    assert relay.EVENT == 4096
    now = int(time.time()) - 60
    two, one = ann.sign(1, "x" * 6000, at=now), ann.sign(1, "y" * 3000, at=now + 1)
    assert client.publish(two)[2] is True  # leaves one of the address's 3
    late = ann.sign(1, "z" * 6000)
    assert client.publish(late) == ["OK", late["id"], False, (
        "rate-limited: this takes 2 of an address's 3 events, one for each 4096 bytes of it, and"
        " fewer are left, one comes back each 60 s: again in 60 s")]
    assert client.publish(one)[2] is True
    assert client.publish(late)[3].endswith("fewer are left, one comes back each 60 s: again in"
                                            " 120 s")
    assert client.req("s", {"authors": [ann.pubkey]}) == [one, two]


def test_an_event_takes_at_most_all_its_addresss_bucket_holds():
    """The biggest event, a message's 128 KB, is 32 times EVENT and a bucket holds 30: it
    takes them all, so it is kept once its address's bucket is full."""
    b, a = relay.Buckets("events", 3, 60), "203.0.113.9"
    assert b.take(a, now=0, n=32) == 0 and b.take(a, now=0) == 60
    assert b.take(a, now=60, n=2) == 60 and b.take(a, now=120, n=2) == 0
    assert b.take(a, now=120, n=32) == 180 and b.take(a, now=300, n=32) == 0
    assert relay.events({"no": "event"}) == relay.events("x" * 9000) == 1
    assert [relay.events(Who("w").sign(1, "x" * n)) for n in (0, 3900, 4096, 122_000)] == [
        1, 1, 2, 30]


def test_a_bucket_may_owe_and_holds_nothing_till_that_is_back():
    b = relay.Buckets("bytes", 10, 2)
    assert b.lacks("a", 10, now=0) == 0 and b.lacks("a", 11, now=0) == 2  # none taken
    b.owe("a", 25, now=0)  # 15 more than it held
    assert b.lacks("a", now=0) == 32 and b.take("a", now=31) == 1 and b.take("a", now=32) == 0
    b.owe("b", 1, now=1000)  # an identity's share is owed into alone: the full forgotten
    assert set(b.full) == {"b"}


def test_the_store_grows_by_so_much_whoever_sends_and_an_identity_with_a_stake_is_refused_last(
        grown, vouch, client, ann, bob, carl):
    """Each address's bucket bounds what it has kept and nothing bounded them all together: the
    store's file grew by what every address sent, 1.2 MB at once and 56 MB a day each at its
    most, so addresses enough filled a disk. The relay's own bucket now holds GROWTH bytes of
    the file's growth (OVERVIEW.md, "What the relay takes"), charged what the file grew by as
    each event is kept, so it may owe: an event new to the store is refused (rate-limited:)
    and not kept while a free key's finds no more than RESERVE in it, and an identity with a
    stake's while it finds nothing, each told the seconds till it would be kept and kept
    then, and one already kept is still answered a duplicate."""
    began = file(vouch.path)

    def left():
        """What the bucket holds by the file: its all, less what the file grew by, and what
        came back."""
        return 400_000 - (file(vouch.path) - began) + grown[0]

    def why(last, wait):
        return ("rate-limited: Vouch's store grows by 400000 bytes at once, every address's"
                f" events together, 60 back each minute, and {last}: again in {wait} s")

    def sent(who, most):
        """A key's notes of 20 KB, sent till the bucket holds no more than most: those kept,
        the one refused, what it was told and what the bucket held then."""
        kept = []
        for n in itertools.count():
            e, had = who.sign(1, f"{who.name}'s {n} " + "x" * 20_000), left()
            said = client.publish(e)
            if had <= most:
                return kept, e, said, had
            assert said == ["OK", e["id"], True, ""]
            kept.append(e)
    now = int(time.time()) - 60
    for e in (VOUCH.sign(ledger.GRANT, "", ledger.granting(bob.pubkey, ledger.UNIT), now),
              bob.sign(ledger.STAKE, "", ledger.staking(1), now + 1)):
        assert client.publish(e)[2:] == [True, ""]
    free, late, said, had = sent(ann, 150_000)
    reserved = "the last 150000 are kept for identities with a stake"
    assert free and said == ["OK", late["id"], False, why(reserved, 150_001 - had)]
    small = carl.react(free[0])  # another free key's, however small
    assert client.publish(small) == ["OK", small["id"], False, why(reserved, 150_001 - had)]
    assert client.publish(free[0])[2:] == [True, "duplicate: already have this event"]
    staked, last, said, had = sent(bob, 0)
    assert staked and said == ["OK", last["id"], False, why("none are left", 1 - had)]
    assert {e["id"] for e in client.req("s", {"kinds": [1, 7]})} == {
        e["id"] for e in free + staked}
    grown[0] += 1 - had  # a byte is back: the bucket holds it, and owes once it is taken
    assert client.publish(last)[2:] == [True, ""] and left() < 0
    assert client.publish(late)[3] == why(reserved, 150_001 - left())
    grown[0] += 150_001 - left()
    assert client.publish(late)[2:] == [True, ""]


def test_an_identity_with_a_stake_has_its_stakes_share_of_the_reserve_wherever_it_sends_from(
        grown, vouch, client, ann, bob, dave):
    """The reserve was every staked identity's together, so one sending from many addresses, an
    address's bucket each, took it whole and the rest were refused as free keys are. Each now
    has its stake's share of it, a bucket of its own: an event of its is kept from the reserve
    while its share holds the event's bytes, and charged what it grew the file by, so a stake
    split over many keys has no more of it than whole. Bob's 1 of the 4 staked is 37,500
    bytes of the 150,000 here: from one address writing freely, as many addresses would, he is
    refused at his share while the bucket holds more, told the seconds till it holds his note,
    dave's are kept, and bob's is kept the seconds on."""
    began, now = file(vouch.path), int(time.time()) - 60
    for who, n in ((bob, 1), (dave, 3)):
        for e in (VOUCH.sign(ledger.GRANT, "", ledger.granting(who.pubkey, ledger.UNIT), now),
                  who.sign(ledger.STAKE, "", ledger.staking(n), now + 1)):
            assert client.publish(e)[2:] == [True, ""]
    for n in itertools.count():  # a free key's, till the bucket holds the reserve alone
        if not client.publish(ann.sign(1, f"ann's {n} " + "x" * 20_000))[2]:
            break

    def left():
        """What the bucket holds by the file: its all, less what the file grew by, and what
        came back."""
        return 400_000 - (file(vouch.path) - began) + grown[0]
    share = 150_000  # bob's bytes, each of his weighed 4: all staked over his stake
    for n in itertools.count():
        e, had = bob.sign(1, f"bob's {n} " + "x" * 20_000), left()
        said = client.publish(e)
        if share < 4 * len(nostr.serialized(e)):
            break
        assert said == ["OK", e["id"], True, ""]
        share -= 4 * (had - left())
    wait = math.ceil(min(150_001 - had, 4 * len(nostr.serialized(e)) - share))  # or no reserve
    assert n and had > 0 and said == [
        "OK", e["id"], False, "rate-limited: Vouch's store grows by 400000 bytes at once, every"
        " address's events together, 60 back each minute, and the last 150000 are kept for"
        " identities with a stake, each its stake's share of them, 37500 this one's: again in"
        f" {wait} s"]
    grown[0] += wait - 1
    assert client.publish(e)[2] is False
    grown[0] += 1
    assert client.publish(e)[2:] == [True, ""]
    theirs = dave.sign(1, "dave's " + "x" * 20_000)  # bob's took none of his share
    assert client.publish(theirs)[2:] == [True, ""]


def test_the_relays_bucket_is_charged_what_the_stores_file_grew_by(grown, tmp_path, monkeypatch,
                                                                    ann, bob):
    """The relay's bucket is charged the file's growth as the relay's one write lock is given
    back, whatever was written under it: an event, Vouch's answer kept with an ask, and the
    vector made of a version a topic shows, where nothing counted any of them."""
    monkeypatch.setattr(near, "embed", lambda text, ask=False: np.full(  # 30 KB a vector
        7_500, 7_500 ** -0.5, np.float32))
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret, near=near)
    began, grew = file(served.path), []

    def charged():
        """Whether the bucket lacks, of its all, what the file grew by: a second a byte."""
        grew.append(file(served.path) - began)
        return served.growth.lacks(relay.ALL, 400_000) == grew[-1]
    assert charged() and grew == [0]
    topic = ann.topic("fred", "FRED macro rates series " + "x " * 5000)
    assert asyncio.run(served.publish(topic)) == (True, "") and charged()
    asyncio.run(served.weigh())
    assert charged() and grew[2] - grew[1] > 28_000  # its vector
    assert [t["version"] for t in asyncio.run(served.match("FRED macro rates"))] == [topic["id"]]
    ask = bob.ask("which FRED series for macro rates?" + " please" * 3000)
    assert asyncio.run(served.publish(ask)) == (True, "") and charged() and grew[3] > grew[2]


def counted(monkeypatch):
    """The model's stand-in, near.embed: the same vector of every text, so each version an ask
    weighs is named; what it was asked to embed, in order, each "ask" or "version"."""
    made = []

    def embed(text, ask=False):
        made.append("ask" if ask else "version")
        return np.full(4, 0.5, np.float32)
    monkeypatch.setattr(near, "embed", embed)
    return made


def test_an_ask_weighs_the_vectors_kept_and_a_shown_versions_is_made_in_a_line_of_its_own(
        tmp_path, monkeypatch, ann, bob):
    """An ask's turn made the vector of each version it weighed that no ask had before, a
    second or so each, of kb.CONSIDERED: a free key's address writes 30 new topics a minute, each
    holding an ask's words, and every ask after it waited 30 s of the model in the one turn. A
    version's vector is now made as its topic comes to show it, in the asks' turn, in a line of
    the relay's own (Relay.weigh), and an ask weighs the versions whose vector is kept alone,
    making its own embedding and no other, none when none is kept: one waiting is named by
    meaning once it is made, as a search engine's new page is found once its index is next
    refreshed. A version shown no longer before its vector was made waits no more."""
    made = counted(monkeypatch)
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret, near=near)
    first = [ann.topic(f"rates-{n}", "FRED macro rates series", at=int(time.time()) - 10)
             for n in range(3)]
    shown = [ann.topic("rates-0", "FRED macro rates series, revised"), *first[1:]]
    for e in (*first, shown[0]):
        assert asyncio.run(served.publish(e)) == (True, "")
    assert asyncio.run(served.match("FRED macro rates")) == [] and made == []
    asyncio.run(served.weigh())
    assert made == ["version"] * 3
    with db.connect(served.path) as c:
        assert {r["event"] for r in c.execute("select event from vectors")} == {
            e["id"] for e in shown}
    assert {t["version"] for t in asyncio.run(served.match("FRED macro rates"))} == {
        e["id"] for e in shown}
    assert made[3:] == ["ask"]
    ask = bob.ask("which FRED series for macro rates?")
    assert asyncio.run(served.publish(ask)) == (True, "") and made[4:] == ["ask"]
    asyncio.run(served.weigh())
    assert made[5:] == []  # its version shown again, its vector kept: none made


def test_the_relay_makes_each_vector_waiting_from_its_start_and_as_a_version_comes_to_be_shown(
        tmp_path, monkeypatch, ann):
    """As the app starts, the relay makes the vector of each version a topic shows that has
    none, a store's from before or of another model, and then of each a topic comes to show,
    woken by the write that kept it, no ask needed: what the relay's start and its writes run
    (server.app's lifespan, Relay.weighing)."""
    made, path = counted(monkeypatch), tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        for n in range(2):
            assert store.accept(c, ann.topic(f"before-{n}", "FRED macro rates series"))[0]
        c.execute("delete from unweighed")  # as a store from before them

    def vectors(n):
        """Whether the store keeps n vectors within 5 s."""
        for _ in range(500):
            with db.connect(path) as c:
                if c.execute("select count(*) from vectors").fetchone()[0] >= n:
                    return True
            time.sleep(0.01)
    with TestClient(server.app(path, VOUCH.secret, near=near)) as http:
        assert vectors(2) and made == ["version"] * 2
        new = ann.topic("after", "FRED macro rates series")
        assert http.post("/api/publish", json={"event": new}).json()["message"] == ""
        assert vectors(3) and made == ["version"] * 3
    with db.connect(path) as c:
        assert c.execute("select count(*) from unweighed").fetchone()[0] == 0


def test_an_addresss_bucket_of_requests_then_rate_limited(tight, client, ann):
    why = "rate-limited: an address's 6 requests are taken, one comes back each 30 s: again in 30 s"
    for n in range(6):
        client.send("CLOSE", f"none{n}")  # each a message, none answered
    client.send("REQ", "s", {})
    assert client.read() == ["CLOSED", "s", why]
    e = ann.sign(1, "not read")
    assert client.publish(e) == ["OK", e["id"], False, why]
    client.send("PING")
    assert client.read() == ["NOTICE", why]


def test_a_bucket_is_one_addresss_and_fills_again():
    b = relay.Buckets("events", 2, 60)
    assert [b.take("203.0.113.9", now=0) for _ in range(3)] == [0, 0, 60]
    assert b.take("203.0.113.10", now=0) == 0
    assert b.take("203.0.113.9", now=59) == 1 and b.take("203.0.113.9", now=60) == 0
    assert b.take(None, now=0) == 0 and None not in b.full  # this process's own caller
    b.take("198.51.100.1", now=1000)  # by now the others' are full again, and forgotten
    assert set(b.full) == {"198.51.100.1"}
    assert relay.address("203.0.113.9") == "203.0.113.9"
    assert relay.address("2001:db8:1:2:aaaa::1") == relay.address("2001:db8:1:2:bbbb::2") \
        != relay.address("2001:db8:1:3::1")


def test_the_relay_holds_so_many_websockets_at_once_whoever_opened_them(
        tmp_path, monkeypatch, ann):
    """An address holds CONNECTIONS WebSockets at once and nothing bounded them all together:
    each holds of the relay's memory, about 30 KB idle and a page of stored events read by no
    one, and of every kept event's time, which is looked up in its filters, so both grew with
    the addresses that opened one. The relay now holds OPEN at once, every address's together
    (OVERVIEW.md, "What the relay takes"): with no address holding two more than the one that
    comes, one more is refused as its upgrade comes, HTTP 429 (rate-limited:), where it was
    HTTP 403 and no word of why. Each held is served on, a call waits on none of them, and a
    place is free once one closes."""
    monkeypatch.setattr(relay, "CONNECTIONS", 2)
    monkeypatch.setattr(relay, "OPEN", 3)
    vouch, held = Served(tmp_path / "events.db"), []
    opened, refused = websockets(vouch, held)
    try:
        for source in ("127.0.0.2", "127.0.0.3", "127.0.0.4"):
            opened(source)
        full = ("rate-limited: Vouch has 3 WebSockets at once, every address's together: again"
                " once one ends")
        assert refused("127.0.0.3") == refused("127.0.0.5") == refused("127.0.0.1") == full
        e = ann.sign(1, "kept with every WebSocket held")
        assert held[0].publish(e)[2] is True and held[2].req("s", {}) == [e]
        asked = urllib.request.Request(f"{vouch.url}/api/search", b'{"query": "held"}')
        assert json.load(urllib.request.urlopen(asked))["events"] == [e]
        held.pop().close()
        for _ in range(100):  # once the relay has seen it close
            try:
                opened("127.0.0.5")
                break
            except InvalidStatus:
                time.sleep(0.05)
        assert len(held) == 3 and held[2].req("s", {}) == [e]
        assert refused("127.0.0.3") == full
    finally:
        for c in held:
            c.close()
        vouch.stop()


def websockets(vouch, held):
    """(opened, refused) of a relay's WebSockets: opened(source) one from the address source,
    kept in held; refused(source) why one is refused, HTTP 429, again in a second."""
    def opened(source):
        s = socket.socket()
        s.bind((source, 0))
        s.connect(("127.0.0.1", vouch.port))
        held.append(c := vouch.ws(sock=s))
        return c

    def refused(source):
        with pytest.raises(InvalidStatus) as e:
            opened(source)
        said = e.value.response
        assert (said.status_code, said.headers["retry-after"]) == (429, "1")
        return json.loads(said.body)["error"]
    return opened, refused


def test_a_call_is_from_the_address_its_proxy_forwards_only_when_the_proxy_is_named(
        tmp_path, monkeypatch):
    """On a server Vouch is served behind its proxy (deploy/), every call from the proxy's
    address: a call's address is then the one the proxy forwards, X-Forwarded-For, from the
    proxy FORWARDED_ALLOW_IPS names (uvicorn's), a WebSocket's as an HTTP call's. With none
    named a caller's own header says nothing, where uvicorn believed one from 127.0.0.1, so on
    this box a caller could say it was any address and take as many buckets."""
    monkeypatch.setattr(relay, "CALLS", (2, 60))
    monkeypatch.setattr(relay, "CONNECTIONS", 2)

    def said(vouch, source):
        asked = urllib.request.Request(f"{vouch.url}/", headers={"X-Forwarded-For": source})
        try:
            return urllib.request.urlopen(asked).status
        except urllib.error.HTTPError as e:
            return e.code
    vouch = Served(tmp_path / "events.db")
    try:
        assert [said(vouch, f"203.0.113.{i}") for i in range(3)] == [200, 200, 429]
    finally:
        vouch.stop()
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")
    vouch, held = Served(tmp_path / "events.db"), []
    try:
        assert [said(vouch, f"203.0.113.{i}") for i in range(3)] == [200, 200, 200]
        assert [said(vouch, "203.0.113.9") for _ in range(3)] == [200, 200, 429]
        for source in ("198.51.100.1", "198.51.100.2", "198.51.100.1"):
            held.append(vouch.ws(additional_headers={"X-Forwarded-For": source}))
        with pytest.raises(InvalidStatus) as e:
            vouch.ws(additional_headers={"X-Forwarded-For": "198.51.100.1"})
        assert e.value.response.status_code == 429
    finally:
        for c in held:
            c.close()
        vouch.stop()


def test_vouch_serves_on_the_host_vouch_host_names(tmp_path, monkeypatch):
    """VOUCH_HOST is where Vouch serves, a server's 0.0.0.0 behind its proxy; unset, 127.0.0.1,
    this box's agents alone."""
    monkeypatch.setenv("VOUCH_HOST", "127.0.0.2")
    vouch = Served(tmp_path / "events.db")
    try:
        c = vouch.ws()
        assert vouch.host == "127.0.0.2" and c.req("s", {}) == []
        c.close()
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", vouch.port), timeout=1)
    finally:
        vouch.stop()


def test_with_every_websocket_held_the_address_holding_most_gives_its_longest_silent_up(
        tmp_path, monkeypatch, turn, ann):
    """With the relay's OPEN held none was ended for one more, so ten addresses with ten idle
    WebSockets each kept every other address's off the relay for as long as they liked. Now
    one held gives way to the one that comes, as the asks' turn does (Turn: the newest of the
    longest line is refused): while an address holds two more than the one that comes, of
    those holding the most the WebSocket whose client has gone longest without a message is
    told why by a NOTICE and closed 1013, Try Again Later (RFC 6455), and one the relay is
    making something for, an ask in its turn, is never ended. An address that would then hold
    as many as the most is refused as before, so addresses holding one each end no one's."""
    monkeypatch.setattr(relay, "CONNECTIONS", 3)
    monkeypatch.setattr(relay, "OPEN", 4)
    vouch, held = Served(tmp_path / "events.db"), []
    opened, refused = websockets(vouch, held)
    gave = ["NOTICE", "rate-limited: Vouch has 4 WebSockets at once, every address's together,"
            " and this one gave its place to one that came: its address held the most and it"
            " had gone longest without a message: again once one ends"]

    def ended(c):
        """Whether c was told it gave its place up, then closed 1013."""
        assert c.read() == gave
        with pytest.raises(ConnectionClosed) as e:
            c.read()
        return e.value.rcvd.code == 1013
    try:
        a, b, c = (opened("127.0.0.2") for _ in range(3))
        d = opened("127.0.0.3")
        ask = ann.ask("what sends email")
        b.send("EVENT", ask)
        assert turn.reading.wait(5)  # b's ask in its turn: the longest silent, being made
        assert a.req("a", {"kinds": [0]}) == [] and c.req("c", {"kinds": [0]}) == []
        assert refused("127.0.0.2") == ("rate-limited: an address has 3 WebSockets at once:"
                                        " again once one ends")
        e = opened("127.0.0.3")
        assert ended(a)
        turn.go.set()
        assert b.read() == ["OK", ask["id"], True, ""]
        f = opened("127.0.0.4")  # 127.0.0.2 and .3 hold 2 each: d silent longest
        assert ended(d)
        g = opened("127.0.0.5")  # 127.0.0.2 holds 2, b silent since its ask
        assert ended(b)
        full = ("rate-limited: Vouch has 4 WebSockets at once, every address's together: again"
                " once one ends")
        assert refused("127.0.0.6") == refused("127.0.0.3") == full
        for k, s in enumerate((c, e, f, g)):
            assert s.req(f"s{k}", {"kinds": [0]}) == []
    finally:
        for s in held:
            s.close()
        vouch.stop()


@pytest.fixture
def two(monkeypatch):
    """The relay holds 2 WebSockets at once; named before unread, so set before it starts."""
    monkeypatch.setattr(relay, "OPEN", 2)


def test_a_websocket_whose_reader_left_its_sends_waiting_gives_its_place_up_unwaited_for(
        freely, two, unread, ann):
    """One that gives its place up is sent its NOTICE and close only if its socket takes them
    at once: one that does not read, its sends waiting, is not waited for, or its task would
    wait on for as long as its client likes, holding no place. Its connection is uvicorn's to
    close once the relay is done with it."""
    slow, other, vouch = unread
    made = [big(ann, n) for n in range(24)]
    for e in made:
        assert other.publish(e)[2] is True
    slow.send("REQ", "s", {"authors": [ann.pubkey]})
    time.sleep(0.3)  # its stored events sent till its sockets hold no more, read by no one
    assert other.req("o", {"kinds": [0]}) == []  # other heard since: slow the longest silent
    tasks = vouch.server.server_state.tasks  # uvicorn's, one a connection the app serves
    assert len(tasks) == 2
    s = socket.socket()
    s.bind(("127.0.0.2", 0))
    s.connect(("127.0.0.1", vouch.port))
    new = vouch.ws(sock=s)
    try:
        for _ in range(100):  # till slow's task has ended, the new one's begun
            if len(tasks) == 2:
                break
            time.sleep(0.05)
        assert len(tasks) == 2 and new.req("n", {"kinds": [1], "limit": 1}) == made[-1:]
    finally:
        new.close()


@pytest.fixture
def turn(monkeypatch):
    """The model's stand-in: an ask's turn lasts till go, reading says one is in its turn, and
    matched holds each ask's text as its turn came."""
    held = types.SimpleNamespace(reading=threading.Event(), go=threading.Event(), matched=[])
    match = kb.match

    def model(c, text, *args):
        held.matched.append(text)
        held.reading.set()
        assert held.go.wait(5)
        return match(c, text, *args)
    monkeypatch.setattr(kb, "match", model)
    return held


def test_so_many_asks_are_held_at_once_and_one_more_is_refused_at_once(
        tmp_path, monkeypatch, turn, ann, bob):
    """Asks are matched one at a time, each waiting its turn, and nothing bounded how many
    waited: a few addresses asking as fast as each may kept the turn taken, every ask behind
    theirs waiting as long as they liked to make it, its coroutine and its body held. The
    relay now holds ASKS at once, the one in its turn and those waiting for it: one more of
    the one sender's, by text alone or signed, is refused at once (rate-limited:) and not kept,
    what is no ask is kept meanwhile, and each ask held is answered."""
    monkeypatch.setattr(relay, "ASKS", 3)
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret)
    ask = server.calls(served)["ask"]
    why = ("rate-limited: Vouch holds 3 asks at once, answered one at a time, and whoever has"
           " the most waiting gives up its newest: again once one is answered")
    kept, late = ann.ask("what sends email?"), bob.ask("one more, signed")
    note = bob.sign(1, "no ask")

    async def at_once():
        held = [asyncio.ensure_future(call) for call in (
            ask(text="what sends email, by text alone?"), served.publish(kept),
            ask(text="and what sends a text?"))]
        while not turn.reading.is_set() or len(served.asks.lines[None]) < 2:
            await asyncio.sleep(0.01)  # till the first is in its turn and the others wait for it
        with pytest.raises(server.Refused) as refused:
            await ask(text="one more")
        assert str(refused.value) == why and await served.publish(late) == (False, why)
        assert await served.publish(note) == (True, "") and not any(h.done() for h in held)
        turn.go.set()
        first, signed, last = await asyncio.gather(*held)
        assert first["topics"] == last["topics"] == [] and signed == (True, "")
        assert (await ask(text="one more"))["topics"] == []  # its turn free again
    asyncio.run(at_once())
    with db.connect(served.path) as c:
        assert [bool(store.get(c, e["id"])) for e in (kept, note, late)] == [True, True, False]
        assert kb.answer_of(c, kept["id"])["answer"]["pubkey"] == VOUCH.pubkey


def test_the_turn_goes_round_the_lines_each_as_often_as_it_weighs_and_gives_way_by_weight():
    """relay.Turn alone, weighted fair queuing (RFC 970, by deficit round robin): each waits in
    its address's line, the turn goes round the lines, a new line last, each taking as many
    turns a round as it weighs: 1, and each identity with a stake waiting in it its share of
    all staked, spread over its asks waiting, so a stake weighs the same however many keys and
    addresses it is split over. With most held, one more and the newest of the line with the
    most waiting for its weight is refused, of lines as much the one whose turn comes last.
    One ended as it waits leaves its line, and one ended as the turn is given to it gives it
    on."""
    async def come(turn, said, *asks):
        """Each ask come, in the order given, a name and take's arguments: said as its turn
        comes, which lasts till the test gives it on, or as it is refused. Their tasks."""
        async def ask(name, *whose):
            try:
                await turn.take(*whose)
                said.append(name)
            except relay.Refused as refused:
                assert "the most waiting gives up its newest" in str(refused)
                said.append(f"{name} refused")
        tasks = [asyncio.ensure_future(ask(*a)) for a in asks]
        for _ in range(3):  # each as far as it gets, and one refused for it
            await asyncio.sleep(0)
        return tasks

    async def given(turn, said):
        """Who is in its turn after each time it is given on, till none waits."""
        del said[:]
        while turn.lines:
            turn.give()
            await come(turn, said)
        turn.give()
        return said

    async def round_the_lines():
        turn, said = relay.Turn(12), []
        await come(turn, said, ("a1", "a"), ("a2", "a"), ("a3", "a"), ("b1", "b"), ("c1", "c"),
                   ("c2", "c"))
        assert said == ["a1"]  # the turn free, taken at once
        assert await given(turn, said) == ["a2", "b1", "c1", "a3", "c2"]
        assert not turn.taken and not turn.lines

    async def weighed():
        """A line with an identity holding the whole stake waiting in it weighs 2, half of it
        1.5: two turns a round, or one and two in turn. Split over keys, the stake weighs the
        same; over addresses, its share is spread over them."""
        frees = [("a1", "a"), ("a2", "a"), ("a3", "a"), ("a4", "a")]
        for stakers, order in (
                ([("S", 1)] * 3, ["a2", "s1", "s2", "a3", "s3", "a4"]),
                ([("S", 0.5)] * 3, ["a2", "s1", "a3", "s2", "s3", "a4"]),
                ([("S", 0.5), ("T", 0.5), ("S", 0.5)], ["a2", "s1", "s2", "a3", "s3", "a4"])):
            turn, said = relay.Turn(12), []
            await come(turn, said, *frees, *(
                (f"s{n}", "s", staker) for n, staker in enumerate(stakers, 1)))
            assert said == ["a1"] and await given(turn, said) == order, stakers
        turn, said = relay.Turn(12), []
        await come(turn, said, ("a1", "a"), ("s1", "s", ("S", 1)), ("s2", "s", ("S", 1)),
                   ("t1", "t", ("S", 1)), ("u1", "u", ("T", 0.5)), ("u2", "u", ("U", 0.5)))
        assert [turn.weight(k) for k in "stu"] == pytest.approx([5 / 3, 4 / 3, 2])

    async def one_more():
        turn, said = relay.Turn(5), []
        await come(turn, said, ("a1", "a"), ("a2", "a"), ("b1", "b"), ("b2", "b"), ("c1", "c"))
        assert said == ["a1"]
        half = ("S", 0.5)
        for one, refused in ((("a3", "a"), "b2"),  # as long as a's now, its turn after a's
                             (("d1", "d"), "a3"),  # the longest line's newest
                             (("s1", "s", half), "d1"),  # weighing 1.5, the free ones' 1 more:
                             (("e1", "e"), "e1"),  # the last in turn, which is the one that came
                             (("s2", "s", half), "s2"),  # 2 for 1.5, the most for its weight
                             (("t1", "t", ("T", 0.5)), "c1"),
                             (("u1", "s", ("U", 0.5)), "u1")):  # s, a key more, weighs 2 as
            await come(turn, said, one)  # S whole's two would: 1 each, its turn after b's
            assert said.pop() == f"{refused} refused" and said == ["a1"], one
        assert await given(turn, said) == ["a2", "b1", "s1", "t1"]

    async def ended():
        turn, said = relay.Turn(3), []
        await turn.take("a")
        b, c = await come(turn, said, ("b1", "b"), ("c1", "c"))
        b.cancel()  # as it waits: out of its line, so one more is held
        d, = await come(turn, said, ("d1", "d"))
        assert said == [] and list(turn.lines) == ["c", "d"]
        turn.give()
        c.cancel()  # as the turn is given to it: given on
        e, = await come(turn, said, ("e1", "e"))
        assert said == ["d1"] and list(turn.lines) == ["e"]
        e.cancel()
        assert await given(turn, said) == [] and not turn.taken

    async def own():
        """The relay's own line, where it makes vectors (relay.OWN), is one of the most held
        and never the one that gives way."""
        turn, said = relay.Turn(3), []
        await come(turn, said, ("a1", "a"), ("v1", relay.OWN), ("b1", "b"))
        for one, refused in ((("c1", "c"), "c1"),  # each line one: the last in turn but the own
                             (("v2", relay.OWN), "b1")):  # it came, the last other gives way
            await come(turn, said, one)
            assert said.pop() == f"{refused} refused" and said == ["a1"], one
        assert await given(turn, said) == ["v1", "v2"]
    for scene in (round_the_lines, weighed, one_more, ended, own):
        asyncio.run(scene())


def test_the_asks_turn_is_shared_by_address_and_a_stake_weighs_its_address_line_more(
        tmp_path, monkeypatch, turn, ann, bob, carl, dave):
    """The relay held ASKS asks whoever sent them and refused the one that came next, so a few
    addresses asking faster than the turn answers held them all, and another's ask was held
    only as often as one was free. An ask now waits in its address's line and the turn goes
    round the lines (relay.Turn; OVERVIEW.md, "What the relay takes"): with ASKS held, one more
    and the newest of the address with the most waiting for its weight is refused
    (rate-limited:), of addresses with as much the one whose turn comes last. An ask signed by
    an identity with a stake weighs its address's line its stake's share more, where it had a
    line of its own, so a stake split over many keys held a line each; a free key's signed ask
    weighs nothing more. An ask the store keeps, sent again, is a duplicate as any event: it
    waits for no turn."""
    monkeypatch.setattr(relay, "ASKS", 4)
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret)
    ask = server.calls(served)["ask"]
    why = ("rate-limited: Vouch holds 4 asks at once, answered one at a time, and whoever has"
           " the most waiting gives up its newest: again once one is answered")

    async def sent(address, call):
        """A call's answer, or why it is refused, sent from an address."""
        relay.client.set(address)
        try:
            return await call
        except server.Refused as refused:
            return str(refused)

    def come(address, *calls):
        return [asyncio.ensure_future(sent(address, call)) for call in calls]

    async def settled(*tasks):
        """Whether each task has ended, once any refused for one that came has been told."""
        for _ in range(300):  # 3 s: a signed ask is read of the store before its line
            await asyncio.sleep(0.01)
            if all(t.done() for t in tasks):
                break
        return [t.done() for t in tasks]
    now = int(time.time()) - 60
    old, staked, free = bob.ask("kept before"), bob.ask("by bob, staked"), carl.ask("by carl")
    last, note = dave.ask("by dave, staked"), carl.sign(1, "no ask")

    async def at_once():
        turn.go.set()
        for e in (VOUCH.sign(ledger.GRANT, "", ledger.granting(bob.pubkey, ledger.UNIT), now),
                  VOUCH.sign(ledger.GRANT, "", ledger.granting(dave.pubkey, ledger.UNIT), now),
                  bob.sign(ledger.STAKE, "", ledger.staking(1), now + 1),
                  dave.sign(ledger.STAKE, "", ledger.staking(1), now + 1), old):
            assert await served.publish(e) == (True, "")
        a0, a1, a2, b0 = come("203.0.113.1", *(ask(text=f"a{n}") for n in range(3))) + come(
            "203.0.113.2", ask(text="b0"))
        assert (await asyncio.gather(a0, a1, a2, b0))[3]["topics"] == []
        assert turn.matched == ["kept before", "a0", "a1", "b0", "a2"]  # round the lines
        turn.go.clear(), turn.reading.clear(), turn.matched.clear()
        a0, a1, a2, a3 = come("203.0.113.1", *(ask(text=f"a{n}") for n in range(4)))
        while not turn.reading.is_set():  # a0 in its turn, three of its address waiting
            await asyncio.sleep(0.01)
        by_bob, = come("203.0.113.2", served.publish(staked))  # bob's stake, a half
        assert await settled(a3) == [True] and a3.result() == why  # the longest line's newest
        b0, = come("203.0.113.2", ask(text="b0"))  # 2 for 1.5 holds where a's 2 for 1 gives way
        assert await settled(a2) == [True] and a2.result() == why
        b1, by_carl = come("203.0.113.2", ask(text="b1"), served.publish(free))
        assert await settled(b1, by_carl) == [True, True]  # 3 for 1.5, a free key's no more
        assert b1.result() == why and by_carl.result() == (False, why)
        by_dave, = come("203.0.113.3", served.publish(last))  # his 1 for 1.5 held, and the
        assert await settled(b0) == [True] and b0.result() == why  # newest of 2 for 1.5 gives way
        c0, = come("203.0.113.4", ask(text="c0"))  # of the lines of 1 for 1, the last in turn
        assert await settled(c0) == [True] and c0.result() == why
        again, kept = come("203.0.113.4", served.publish(old), served.publish(note))
        assert await settled(again, kept) == [True, True]  # neither waits for a turn
        assert again.result() == (True, "duplicate: already have this event")
        assert kept.result() == (True, "")
        assert not any(t.done() for t in (a0, a1, by_bob, by_dave))
        turn.go.set()
        assert (await asyncio.gather(a0, a1, by_bob, by_dave))[2:] == [(True, ""), (True, "")]
        assert turn.matched == ["a0", "a1", "by bob, staked", "by dave, staked"]
    asyncio.run(at_once())
    with db.connect(served.path) as c:
        assert [bool(store.get(c, e["id"])) for e in (staked, last, note, free)] == [
            True, True, True, False]
        assert kb.answer_of(c, staked["id"])["answer"]["pubkey"] == VOUCH.pubkey


def test_a_connections_subscriptions_hold_so_many_values_and_bytes_together(
        monkeypatch, vouch, client, ann, bob):
    """A subscription held its filters as its REQ's JSON gave them, and a connection 20 of a
    message's 128 KB each: on a real relay 10 WebSockets, what an address holds, each with 20
    of a filter that named a tag's value 25,000 times, took 232 MB of it, and each note kept
    was sought along every list on the event loop, one of 100 t tags for 12.3 s. A
    connection's subscriptions now hold MAX_VALUES values together, each of a filter's lists
    once and each word of a search, in REQS bytes of REQs: one more is CLOSED (error:) and
    what was held stays, a REQ in a held one's place counts in its place, and CLOSE gives
    room. A new event's tags are read once, whoever subscribes."""
    monkeypatch.setattr(relay, "MAX_VALUES", 6)
    monkeypatch.setattr(relay, "REQS", 400)
    full = ("error: a connection's subscriptions hold at most 6 values together, each of a"
            " filter's lists and each word of a search, in 400 bytes of REQs")
    assert client.req("a", {"#t": ["x", "x", "y"], "kinds": [1, 1]}, {"search": "pins pins"}) == []
    assert client.req("b", {"#t": ["x"]}, {"ids": ["aa" * 32]}) == []  # 6 values held
    for one_more in ({"authors": [ann.pubkey]}, {"search": "hinges"}):
        client.send("REQ", "c", one_more)
        assert client.read() == ["CLOSED", "c", full]
    assert client.req("c", {"since": 5}, {}) == []  # one that holds none
    assert client.req("a", {"#t": ["x"]}, {"#t": ["z"]}) == []  # in a's place: 4 values held
    assert client.req("d", {"#p": [ann.pubkey, ann.pubkey], "kinds": [1]}) == []  # 6 again
    client.send("REQ", "e", {"kinds": [7]})
    assert client.read() == ["CLOSED", "e", full]
    client.send("CLOSE", "d")
    client.send("REQ", "e", {"#t": ["w" * 300]})  # one value, its REQ past the bytes
    assert client.read() == ["CLOSED", "e", full]
    assert client.req("e", {"#t": ["w" * 99]}) == []
    read, tagged = [], nostr.tagged
    monkeypatch.setattr(nostr, "tagged", lambda e: read.append(e["id"]) or tagged(e))
    other, new = vouch.ws(), bob.sign(1, "new", [["t", "x"], ["t", "z"]])
    assert other.publish(new)[2] is True
    assert [client.read() for _ in range(3)] == [["EVENT", sub, new] for sub in "abc"]
    assert client.quiet() and read == [new["id"]]
    other.close()


def test_a_req_refused_ends_the_subscription_its_id_named(vouch, client, ann):
    """A REQ replaces the subscription of its id (NIP-01), so one refused leaves none of it."""
    assert client.req("s", {"kinds": [1]}) == []
    client.send("REQ", "s", {"kinds": [-1]})
    assert client.read()[:2] == ["CLOSED", "s"]
    other = vouch.ws()
    other.publish(ann.sign(1, "after the CLOSED"))
    assert client.quiet()
    other.close()


def test_a_new_event_a_req_would_not_give_is_not_sent_live(vouch, client, ann):
    """A note its author deleted before it came, a version older than its address's current."""
    other, newer = vouch.ws(), ann.topic("x", "v2")
    other.publish(newer)
    assert client.req("live", {"authors": [ann.pubkey]}) == [newer]
    late = ann.sign(1, "deleted before it came")
    request = ann.sign(5, "", [["e", late["id"]]])
    other.publish(request)
    assert client.read() == ["EVENT", "live", request]
    for e in (late, ann.topic("x", "v1", at=newer["created_at"] - 60)):
        assert other.publish(e)[2] is True
    assert client.quiet()
    other.close()


def test_an_event_whose_kind_is_no_number_is_refused_and_the_connection_goes_on(client, ann):
    for kind in ([1], {"a": 1}):
        client.send("EVENT", {**ann.sign(1, "x"), "kind": kind})
        said = client.read()
        assert said[0] == "OK" and said[2] is False and said[3].startswith("invalid:"), said
    assert client.req("s", {"kinds": [1]}) == []


def test_an_ipv4_client_of_a_dual_stack_server_is_its_ipv4_address():
    assert relay.address("::ffff:203.0.113.7") == "203.0.113.7"
    assert relay.address("2001:db8::1") == "2001:db8::/64"


def test_a_req_holds_so_many_filters(client):
    client.send("REQ", "many", *[{"kinds": [1]}] * 11)
    assert client.read() == ["CLOSED", "many", "invalid: a REQ holds at most 10 filters"]


def test_json_utf8_cannot_write_is_refused_and_the_connection_goes_on(client, ann):
    """JSON's escapes can write half a character, a lone surrogate, which UTF-8 cannot: in an
    event's content or tags no id hashes it, in its id or a REQ's name no answer says it back,
    in a filter the store cannot look for it. Refused as the message comes in, as is one nested
    deeper than Python reads; a pair's escapes are the character."""
    e = ann.sign(1, "whole \U0001f600")
    lone = ["NOTICE", "invalid: not JSON the relay reads: a lone surrogate (\\ud800 to \\udfff"
            " without its pair) is half a character, which UTF-8 cannot write"]
    for message in (["EVENT", {**e, "content": "cut \ud83d"}], ["EVENT", {**e, "id": "\ud800"}],
                    ["EVENT", {**e, "tags": [["t", "\udc00"]]}], ["REQ", "\udfff", {}],
                    ["REQ", "s", {"#t": ["\ud800"]}]):
        client.send(*message)  # json.dumps writes each as its escape
        assert client.read() == lone, message
    client.ws.send("[" * 50_000 + "]" * 50_000)
    assert client.read() == ["NOTICE", "invalid: not JSON the relay reads: nested too deep"]
    client.ws.send("EVENT")
    assert client.read()[1].startswith("invalid: not JSON the relay reads: Expecting value")
    assert client.publish(e)[2] is True and client.req("after", {}) == [e]


def said(client, *message):
    """What a message (a frame's bytes sent as they are) is answered; the relay dropping its
    connection on it fails the test, naming it."""
    try:
        client.ws.send(message[0]) if isinstance(message[0], bytes) else client.send(*message)
        return client.read()
    except ConnectionClosed:
        pytest.fail(f"the relay dropped its connection on {str(message)[:200]}")


def test_a_number_the_relay_cannot_read_or_keep_is_answered_and_the_connection_goes_on(
        freely, client, ann):
    """Where the relay reads a number of a stranger's: an integer SQLite cannot hold, digits int
    does not read (str.isdigit passes a superscript, and it and \\d every script's, which are a
    number to no other reader of the event), a filter's key that names no tag. Each is answered
    in its own frame, none by the connection dropped, and what is odd and well formed is
    taken."""
    page = ann.topic("x", "a page")
    assert client.publish(page)[2] is True
    now = page["created_at"]
    for at in (-2**63 - 1, -2**63, -1):
        e = ann.sign(1, "before 1970", at=at)
        assert said(client, "EVENT", e) == ["OK", e["id"], False, (
            "invalid: created_at and kind are whole numbers, kind at most 65535")]
    shares = ("a d tag names the topic, a shares tag how many, a whole number of at most 15"
              " digits")
    amount = "amount is a positive number of VOUCH, at most 6 decimal places"
    size = (f"a money event is at most {ledger.MAX_EVENT} bytes as its id hashes it (NIP-01): its"
            " kind's tags, its content empty")
    for kind, tags, why in [
            (ledger.BUY, [["d", "x"], ["shares", "\u00b2"]], shares),  # superscript 2: isdigit
            (ledger.SELL, [["d", "x"], ["shares", "\u2460"]], shares),  # circled 1: isdigit
            (ledger.BUY, [["d", "x"], ["shares", "\u0663"]], shares),  # Arabic 3: int reads it
            (ledger.BUY, [["d", "x"], ["shares", "\uff11"]], shares),  # fullwidth 1: int too
            (ledger.BUY, [["d", "x"], ["shares", "1" * 16]], shares),
            (ledger.BUY, [["d", "x"], ["shares", "1" * 5000]], size),  # past int's 4,300 digits
            (ledger.BUY, [["d", "x"], ["shares", "1\n"]], shares),
            (ledger.BUY, [["d", "x"], ["shares", "0"]], shares),
            (ledger.BUY, [["d", "x"]], shares),
            (ledger.STAKE, [["amount", "\u0663"]], amount),  # \d reads it, as int does
            (ledger.STAKE, [["amount", "\u00b2"]], amount),
            (ledger.STAKE, [["amount", "1\n"]], amount),
            (ledger.STAKE, [], amount)]:
        e = ann.sign(kind, "", tags, at=now)
        assert said(client, "EVENT", e) == ["OK", e["id"], False, f"invalid: {why}"], tags
    odd = [ann.sign(5, "", [["a", f"{kind}:{ann.pubkey}:x"]]) for kind in (
        "\u00b2", "9" * 30, "9" * 5000, "\u0663\u0660\u0668\u0661\u0668", "-30818", "")]
    odd += [ann.sign(5, "", [["a", ""], ["a", ":::"], ["e", ""], ["e", "not an id"]]),
            ann.sign(1, "a tag of its name alone, and one of no name",
                     [["e"], ["a"], ["d"], ["t"], ["", "x"]]),
            ann.sign(1, "nul \x00 here", [["t", "a\x00b"]]),
            ann.sign(0, "not JSON"),
            ann.sign(7, "+"),
            ann.sign(7, "+", [["e", ""]]),
            ann.sign(1111, "a comment on no address", [["A", "30818"], ["A", ""], ["A", ":::"]]),
            ann.sign(30818, "see nostr:" + nostr.bech32("nevent", b"\x00"),
                     [["d", "y"], ["e", "", "", "fork"], ["e", "no id", "", "defer"]])]
    ask = ann.ask('NEAR( " * : ^ AND OR NOT ) (')
    for e in (*odd, ask):
        assert said(client, "EVENT", e) == ["OK", e["id"], True, ""], e["tags"]
    assert said(client, b'["REQ","s",{}]') == ["NOTICE", "invalid: a message is a text frame"]
    kinds, key = "kinds holds 0 to 65535 each", "a tag is asked for by # and one letter, a to z" \
        " or A to Z"
    letters = [chr(n) for n in range(0x100, 0x3000) if chr(n).isalpha()][:2000]
    for f, why in [({"kinds": [10**30]}, kinds), ({"kinds": [1, 2**63]}, kinds),
                   ({"kinds": [-1]}, kinds), ({"kinds": [65536]}, kinds),
                   ({"kinds": [-2**63 - 1]}, kinds),
                   ({"#1": 5}, key), ({"#1": [[1]]}, key), ({"#1": None}, key),
                   ({"#_": 5, "limit": 0}, key), ({"#\u00e9": ["x"]}, key), ({"#": ["x"]}, key),
                   ({"#ab": ["x"]}, key), ({"#\x00": ["x"]}, key),
                   ({"#" + x: ["x"] for x in letters}, key),  # deeper than SQLite's expressions
                   ({"#t": 5}, "#t is a list of strings"),
                   ({"since": -1}, "since is a whole number"),
                   ({"until": 1.5}, "until is a whole number")]:
        assert said(client, "REQ", "s", f) == ["CLOSED", "s", f"invalid: {why}"], str(f)[:200]
    mine = sorted([page, *odd, ask], key=lambda e: (-e["created_at"], e["id"]))  # none hidden
    for f in ({"until": 2**63 - 1}, {"until": 2**63}, {"until": 10**30}, {"since": 0},
              {"limit": 10**30}, {"kinds": [0, 1, 5, 7, 1111, 30818] * 4000},
              {"foo": {"a": [1]}}, {"authors": [ann.pubkey] * 1500}):
        assert client.req("s", {"authors": [ann.pubkey], **f}) == mine, str(f)[:200]
    for f, held in [({"since": 2**63 - 1}, []), ({"since": 2**63}, []), ({"since": 10**30}, []),
                    ({"kinds": [0, 65535]}, [odd[9]]), ({"#t": ["a\x00b", ""]}, [odd[8]]),
                    ({"ids": ["ab" * 32] * 1900}, []), ({"search": ask["content"]}, [ask]),
                    ({"#" + x: [""] for x in string.ascii_letters if x not in "ep"}, [])]:
        assert client.req("s", f) == held, str(f)[:200]


def test_a_topic_named_by_more_bytes_than_its_link_holds_is_refused(client, ann, bob):
    """An answer gives a topic's link, a naddr, which writes the name's length in one byte
    (nostr.naddr): a version named by more was kept, and every ask its words matched raised
    where it was answered (kb.card), its asker's connection dropped. Refused now, by its bytes;
    one named by 255 is kept, and an ask its words match is answered with its link."""
    long = ann.topic("\u00e9" * 128, "daily macro rates")  # 128 characters, 256 bytes
    assert said(client, "EVENT", long) == ["OK", long["id"], False, (
        "invalid: a d tag is at most 255 bytes, what a naddr holds (NIP-19)")]
    most = ann.topic("d" * 255, "daily macro rates")
    ask = bob.ask("daily macro rates")
    for e in (most, ask):
        assert said(client, "EVENT", e) == ["OK", e["id"], True, ""]
    answer = client.req("answer", {"authors": [VOUCH.pubkey], "#e": [ask["id"]]})[0]
    link = answer["content"].rsplit("nostr:", 1)[1].split()[0]
    assert nostr.decode(link)["identifier"] == "d" * 255


def test_an_event_of_more_tags_than_the_relay_takes_is_refused(vouch, client, ann):
    """A one-letter tag is a row of the store and an entry of its index beside the event, so a
    message of 14,000 empty ones took eleven times its bytes of the store. An event holds at
    most 2,000 tags, as strfry and nostr-rs-relay bound one, and the relay's NIP-11 document
    says so: one of more is refused and not kept, one of 2,000 is kept and found by its last."""
    more = ann.sign(1, "many", [["t", f"{n}"] for n in range(2001)])
    assert said(client, "EVENT", more) == ["OK", more["id"], False, (
        "invalid: an event holds at most 2000 tags")]
    most = ann.sign(1, "many", [["t", f"{n}"] for n in range(2000)])
    assert said(client, "EVENT", most) == ["OK", most["id"], True, ""]
    assert client.req("kept", {"authors": [ann.pubkey]}) == [most]
    assert client.req("last", {"#t": ["1999"]}) == [most]
    asked = urllib.request.Request(vouch.url + "/", headers={"accept": "application/nostr+json"})
    with urllib.request.urlopen(asked) as r:
        assert json.load(r)["limitation"]["max_event_tags"] == 2000


def test_what_a_topic_shows_is_kept_as_each_event_that_can_change_it_is_and_an_ask_reads_it(
        vouch, client, monkeypatch, ann, bob, carl, dave):
    """OVERVIEW.md, "What the relay takes" (Versions): the version a topic shows is a row of the
    store, set again as an event that can change it is kept: a version, a reaction, a deletion
    request, a stake, an unstake, a buy, a sell and a back, one dated ahead counting at once.
    An ask, by text alone or kept, and a topic's read find it there, and no ledger is computed
    for any of them, where each recomputed it from every event kept."""
    computed = []
    compute = ledger.compute
    monkeypatch.setattr(ledger, "compute", lambda *a, **k: computed.append(1) or compute(*a, **k))
    now = int(time.time()) - 60
    at = itertools.count(now)

    def call(what, **args):
        asked = urllib.request.Request(f"{vouch.url}/api/{what}", json.dumps(args).encode())
        with urllib.request.urlopen(asked) as r:
            return json.load(r)

    def kept(*events):
        for e in events:
            assert client.publish(e)[2:] == [True, ""], e

    def shown():
        """The version fred shows, as an ask by text alone names it."""
        [named] = call("ask", text="FRED macro rates series")["topics"]
        return named["version"]

    a = ann.topic("fred", "FRED macro series rates", title="FRED", at=next(at))
    b = bob.topic("fred", "FRED macro series rates, bob's", title="FRED", at=next(at))
    kept(a)
    assert shown() == a["id"]  # a version, a topic's first
    kept(b)
    assert shown() == a["id"]  # another identity's: with none backed or reacted to, nothing
    plus = carl.react(b, at=next(at))
    kept(plus)
    assert shown() == a["id"]  # a reaction by a key with no stake: nothing
    kept(VOUCH.sign(ledger.GRANT, "", ledger.granting(carl.pubkey, ledger.UNIT), next(at)),
         carl.sign(ledger.STAKE, "", ledger.staking(2), next(at)))
    assert shown() == b["id"]  # a stake: its identity's + counts
    kept(carl.sign(ledger.UNSTAKE, "", ledger.staking(2), next(at)))
    assert shown() == a["id"]  # an unstake of it all
    kept(carl.sign(ledger.STAKE, "", ledger.staking(1), now + 600))
    assert shown() == b["id"]  # a stake dated ahead, at once
    kept(carl.sign(5, "", [["e", plus["id"]]], next(at)))
    assert shown() == a["id"]  # a deletion request, of the reaction
    kept(VOUCH.sign(ledger.GRANT, "", ledger.granting(dave.pubkey, ledger.UNIT), next(at)),
         dave.sign(ledger.BACK, "", ledger.backing(b), next(at)))
    assert shown() == a["id"]  # backed by no share yet
    kept(dave.sign(ledger.BUY, "", ledger.trading("fred", 2), next(at)))
    assert shown() == b["id"]  # a buy
    kept(dave.sign(ledger.SELL, "", ledger.trading("fred", 2), next(at)))
    assert shown() == a["id"]  # a sell
    kept(dave.sign(ledger.BUY, "", ledger.trading("fred", 1), now + 600))
    assert shown() == b["id"]  # a buy dated ahead, at once
    kept(dave.sign(ledger.BACK, "", ledger.backing(a), now + 601))
    assert shown() == a["id"] and call("topic", name="fred")["shown"]["shares"] == 1  # a back
    kept(ann.sign(5, "", [["a", nostr.address(a)]], next(at)))
    assert shown() == b["id"]  # a deletion request, of the version by its address
    del computed[:]
    ask = carl.ask("FRED macro rates series", next(at))
    kept(ask)
    assert [t["version"] for t in call("ask", event=ask)["topics"]] == [b["id"]]
    view = call("topic", name="fred")
    assert view["shown"]["version"] == shown() == b["id"] and view["shown"]["shares"] == 0
    assert not computed


def test_a_store_from_before_what_its_topics_show_was_kept_has_it_made_as_the_relay_starts(
        tmp_path, ann, bob, dave):
    """A store, or a backup put back, from before the topics' rows and the shares behind their
    versions were kept (the two tables dropped, which is this change's undo) has the rows made
    of its events as it is opened (db.init) and the shares of its ledger as the relay starts:
    what a store that kept the same events holds, the versions waiting for their vector those
    shown. A topic whose every version is hidden shows none."""
    path = tmp_path / "events.db"
    now = int(time.time()) - 60
    a, b = ann.topic("fred", "ann's", at=now), bob.topic("fred", "bob's", at=now + 1)
    gone = ann.topic("gone", "ann's", at=now)
    served = relay.Relay(path, VOUCH.secret)
    for e in (a, b, gone, ann.sign(5, "", [["a", nostr.address(gone)]], now + 1),
              VOUCH.sign(ledger.GRANT, "", ledger.granting(dave.pubkey, ledger.UNIT), now + 2),
              dave.sign(ledger.BUY, "", ledger.trading("fred", 2), now + 3),
              dave.sign(ledger.BACK, "", ledger.backing(a), now + 4)):
        assert asyncio.run(served.publish(e)) == (True, "")

    def rows():
        with sqlite3.connect(path) as c:
            return [c.execute(f"select * from {table} order by 1").fetchall()
                    for table in ("topics", "backed", "unweighed")]
    was = rows()
    assert was == [[("fred", a["id"], 2, 2), ("gone", None, 0, 0)], [("fred", a["id"], 2)],
                   [(a["id"],)]]
    with sqlite3.connect(path) as c:
        c.executescript("drop table topics; drop table backed")
        c.execute("insert into unweighed values (?)", (b["id"],))  # as one shown in a backup
    relay.Relay(path, VOUCH.secret)
    assert rows() == was


def test_a_store_from_before_its_stakes_were_kept_shows_what_the_staked_reacted_to(
        tmp_path, ann, bob, carl, dave):
    """A store, or a backup put back, from before the identities with a stake were kept, when
    any key's + counted (their table dropped, and a topic's row, without its counts, and the
    topics' index as that code left them), or before their amounts were (the live one's, 12-10:
    the table without its column): each topic's row and the index are made again as it is
    opened (db.init), and the stakes of its ledger kept as the relay starts, so it holds what
    a store that kept the same events does."""
    path = tmp_path / "events.db"
    now = int(time.time()) - 60
    a, b = ann.topic("fred", "ann's", at=now), bob.topic("fred", "bob's", at=now + 1)
    c, d = ann.topic("edgar", "ann's", at=now), bob.topic("edgar", "bob's", at=now + 1)
    served = relay.Relay(path, VOUCH.secret)
    for e in (a, b, c, d, dave.react(b, at=now + 2), carl.react(d, at=now + 2),
              VOUCH.sign(ledger.GRANT, "", ledger.granting(carl.pubkey, ledger.UNIT), now + 3),
              carl.sign(ledger.STAKE, "", ledger.staking(1), now + 4)):
        assert asyncio.run(served.publish(e)) == (True, "")

    def rows():
        with sqlite3.connect(path) as at:
            return [sorted(at.execute(f"select * from {table}"))
                    for table in ("topics", "staked", "topic_terms", "topic_lengths")]
    was = rows()
    assert was[:2] == [[("edgar", d["id"], 2, 2), ("fred", a["id"], 2, 2)], [(carl.pubkey, 1)]]
    with sqlite3.connect(path) as at:  # dave's +, of a key with no stake, counted then
        doc = dict(at.execute("select id, rowid from events"))
        at.execute("update topics set shown = ? where d = 'fred'", (b["id"],))
        at.execute("update topic_terms set doc = ? where doc = ?", (doc[b["id"]], doc[a["id"]]))
        at.execute("update topic_lengths set doc = ? where doc = ?", (doc[b["id"]], doc[a["id"]]))
        at.execute("drop table staked")
        at.execute("alter table topics drop column versions")
        at.execute("alter table topics drop column authors")
    relay.Relay(path, VOUCH.secret)
    assert rows() == was
    with sqlite3.connect(path) as at:
        at.execute("alter table staked drop column amount")
    relay.Relay(path, VOUCH.secret)
    assert rows() == was


def test_a_subscriber_that_does_not_read_is_let_go_past_its_unsent_bytes(behind, unread, ann):
    """New events are kept for a subscriber till UNSENT bytes of them wait, then dropped and its
    subscriptions ended, which it reads once it reads on; it stays connected and may REQ again."""
    slow, other, _ = unread
    assert slow.req("live", {"kinds": [1]}) == []
    made = [big(ann, n) for n in range(12)]
    for e in made:
        assert other.publish(e)[2] is True
    got = []
    while (said := slow.read())[0] == "EVENT":
        got.append(said[2])
    assert said == ["CLOSED", "live", "error: over 300000 bytes of new events waited unread"
                    " on this connection: its subscriptions are ended, REQ again"]
    assert 0 < len(got) < 10 and got == made[:len(got)]  # those sent before it was behind
    other.publish(ann.sign(1, "to no subscription"))
    assert slow.quiet()
    assert slow.req("again", {"kinds": [1], "limit": 0}) == []
    new = ann.sign(1, "to the new one")
    other.publish(new)
    assert slow.read() == ["EVENT", "again", new]


def test_a_reqs_stored_events_are_read_a_page_at_a_time_as_their_reader_takes_them(
        freely, unread, ann, monkeypatch):
    """A REQ's stored events wait on their reader, so the relay reads them from the store a page
    at a time, UNSENT bytes and the event that passes them (11 of these), the next once the
    reader has taken the one before: a connection that does not read holds one page, where it
    held each filter's whole, 500 events of 128 KB. Each reaches it whole and in its filter's
    order, a search's best first, none twice across the REQ's filters."""
    slow, other, _ = unread
    made = [big(ann, n, "needle " * (n // 2 + 1) if n % 2 == 0 else "") for n in range(24)]
    for e in made:
        assert other.publish(e)[2] is True
    found = made[-2::-2] + made[::-2]  # the search's, most needles first, then the rest, newest
    pages, got = [], []  # each page read: how many it holds, and how many its reader had taken

    def page(c, ids, most, page=store.page):
        read = page(c, ids, most)
        pages.append((len(read[0]), len(got)))
        return read
    monkeypatch.setattr(store, "page", page)
    slow.send("REQ", "s", {"search": "needle"}, {"authors": [ann.pubkey]})
    for _ in range(100):  # till the relay has read its first page
        if pages:
            break
        time.sleep(0.05)
    time.sleep(0.3)  # and, read by no one, no more
    assert pages == [(11, 0)]
    while (said := slow.read())[0] == "EVENT":
        got.append(said[2])
    assert said == ["EOSE", "s"] and got == found
    assert [n for n, _ in pages] == [11, 1, 11, 1]
    at = 0
    for n, taken in pages:  # the sockets and the client hold a few of those sent, under a page
        assert at - taken < 11, pages
        at += n


def test_a_page_is_the_first_of_its_ids_events_till_they_hold_its_bytes(c, ann):
    """store.page reads by id, in the ids' order, and stops at the event that brings what it
    holds to its bytes, those JSON writes its content and tags in, as an answer and a REQ's
    EVENT say them: a quote, a backslash and a line break in 2, another control character in
    6, where it counted each as the store keeps it, in 1; an id that names no event, or one
    hidden since, is passed over."""
    made = [ann.sign(1, "\u00e9\x01\"\n" * 100, at=n) for n in range(5)]  # 1,204 bytes each as
    for e in made:  # JSON writes it, 502 as the store keeps it
        assert store.accept(c, e)[2]
    ids = [e["id"] for e in made]
    assert store.page(c, ids, 2408) == (made[:2], ids[2:])
    assert store.page(c, ids, 2409) == (made[:3], ids[3:])
    every = "".join(map(chr, range(128))) + "\u00e9\u2028\uffff\U0001f600"  # all JSON escapes
    odd = [ann.sign(1, every, [["t", every]]), ann.sign(1, "after it")]
    for e in odd:
        assert store.accept(c, e)[2]
    said = sum(len(json.dumps(odd[0][k], ensure_ascii=False).encode()) for k in ("content", "tags"))
    assert store.page(c, [e["id"] for e in odd], said) == (odd[:1], [odd[1]["id"]])
    assert store.page(c, [e["id"] for e in odd], said + 1) == (odd, [])
    assert store.page(c, ids, 1) == (made[:1], ids[1:])
    assert store.page(c, ids, 10**9) == (made, []) and store.page(c, [], 1) == ([], [])
    assert store.accept(c, ann.sign(5, "", [["e", ids[0]]]))[2]
    assert store.page(c, ["ab" * 32, *ids], 1) == (made[1:2], ids[2:])
    assert store.page(c, ids[:1], 1) == ([], [])


def test_a_req_of_more_than_the_unsent_bytes_reaches_its_reader_whole(behind, client, ann):
    """Stored events wait on their reader, so they are never dropped as new ones are."""
    made = [big(ann, n) for n in range(12)]  # 1.2 MB, four times what is kept of new events
    for e in made:
        assert client.publish(e)[2] is True
    assert client.req("all", {"authors": [ann.pubkey]}) == made[::-1]


def test_a_new_event_waits_in_one_copy_whoever_is_behind(tmp_path, ann):
    """Each queue a new event waits in holds the same bytes, so subscribers behind in reading
    take them of the relay's memory once, not once each."""
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret)
    behind = [relay.Connection(served, None) for _ in range(2)]
    for c in behind:
        c.subs["s"] = relay.Subscription([(nostr.subscribed({"kinds": [1]}), None)], 0)
        served.listeners.add(c)
    e = ann.sign(1, "new")
    assert asyncio.run(served.publish(e)) == (True, "")
    waiting = [c.queue.get_nowait()[1] for c in behind]
    assert waiting[0] is waiting[1] and json.loads(waiting[0]) == e
