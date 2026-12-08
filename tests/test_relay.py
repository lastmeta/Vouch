"""The relay over a real WebSocket, as any Nostr client speaks to it (NIP-01, 09, 11, 50), and
what it takes of one address (OVERVIEW.md, "What the relay takes")."""
import json
import sqlite3
import time
import urllib.request

import pytest
from websockets.exceptions import InvalidStatus

from vouch import relay
from conftest import VOUCH


@pytest.fixture
def tight(monkeypatch):
    """The relay's bounds made small; named before vouch, so set before the relay starts."""
    monkeypatch.setattr(relay, "WRITES", (3, 60))
    monkeypatch.setattr(relay, "CALLS", (6, 30))
    monkeypatch.setattr(relay, "CONNECTIONS", 2)


def test_an_event_is_kept_and_a_req_gives_it_then_eose(client, ann):
    e = ann.sign(1, "hello vouch", [["t", "vouch"]])
    assert client.publish(e) == ["OK", e["id"], True, ""]
    assert client.publish(e) == ["OK", e["id"], True, "duplicate: already have this event"]
    assert client.req("s", {"authors": [ann.pubkey]}) == [e]
    assert client.req("s2", {"#t": ["vouch"], "kinds": [1]}) == [e]
    assert client.req("s3", {"kinds": [7]}) == []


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
    made = [ann.sign(1, f"n{t}", at=1_700_000_000 + t) for t in range(5)]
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
    t = 1_700_000_000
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
    weak = ann.sign(1, "rates are data", at=1_700_000_003)
    strong = ann.sign(1, "interest rates and rate data: daily interest rates", at=1_700_000_001)
    none = ann.sign(1, "nothing here", at=1_700_000_002)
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


def test_nip11_names_the_relay_its_key_and_nips(vouch):
    asked = urllib.request.Request(vouch.url + "/", headers={"accept": "application/nostr+json"})
    with urllib.request.urlopen(asked) as r:
        doc = json.load(r)
        assert r.headers["content-type"].startswith("application/nostr+json")
        assert r.headers["access-control-allow-origin"] == "*"
    assert doc["name"] == "Vouch" and doc["pubkey"] == VOUCH.pubkey
    assert {1, 9, 11, 22, 50, 54} <= set(doc["supported_nips"])
    assert "a public ledger of test VOUCH" in doc["description"]  # it reads no chain
    assert doc["limitation"] == {
        "max_message_length": 128 * 1024, "max_subscriptions": 20, "max_limit": 500,
        "auth_required": False, "payment_required": False, "restricted_writes": True}
    with urllib.request.urlopen(vouch.url + "/") as r:
        assert "Nostr relay" in r.read().decode()


def test_a_kind_not_vouchs_own_is_blocked_and_not_kept(client, ann):
    for kind in (3, 4, 10002, 20001, 30023):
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


def test_an_address_holds_so_many_connections(tight, vouch):
    held = [vouch.ws(), vouch.ws()]
    with pytest.raises(InvalidStatus):
        vouch.ws()
    held.pop().close()
    for _ in range(100):  # once the relay has seen it close
        try:
            held.append(vouch.ws())
            break
        except InvalidStatus:
            time.sleep(0.05)
    assert len(held) == 2 and held[1].req("s", {}) == []
    for c in held:
        c.close()


def test_a_req_holds_so_many_filters(client):
    client.send("REQ", "many", *[{"kinds": [1]}] * 11)
    assert client.read() == ["CLOSED", "many", "invalid: a REQ holds at most 10 filters"]
