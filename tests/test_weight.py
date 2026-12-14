"""A reviewer's weight: EigenTrust over the reviews each key ran again, from the seeds' keys."""
import json
import time

import pytest

from conftest import Who
from test_used import review
from vouch import nip05, store, weight


def test_eigentrust_mixes_the_seeds_into_the_trust_each_key_places_and_reaches_no_one_else():
    """Kamvar et al.'s t = (1 - a) C^T t + a p: each key's trust in another, what it held of
    the other's reviews less what it did not, clipped at 0 and normalized; a key trusting none
    trusts the seeds. A collective that only runs its own reviews again weighs nothing."""
    t = weight.eigentrust({("a", "b"): 1}, {"a"})
    assert t["a"] == pytest.approx(1 / (2 - weight.A), abs=1e-6)  # t_a = (1-a) t_b + a
    assert t["b"] == pytest.approx((1 - weight.A) / (2 - weight.A), abs=1e-6)  # t_b = (1-a) t_a
    t = weight.eigentrust({("a", "b"): 3, ("a", "c"): 1, ("a", "x"): -2, ("b", "c"): 2,
                           ("d", "e"): 9, ("e", "d"): 9}, {"a"})
    assert set(t) == {"a", "b", "c"} and sum(t.values()) == pytest.approx(1)
    assert t["c"] > t["b"] > 0  # a gives b 3/4 of its trust, c 1/4 and b's all
    assert weight.eigentrust({("a", "b"): 1}, set()) == {}
    assert weight.ranks({"a": 0.5, "b": 0.2, "c": 0.004}) == {"a": 100, "b": 40, "c": 1}


def test_a_key_weighs_what_seeded_keys_running_its_reviews_again_held(c, ann, bob, carl, dave,
                                                                       erin):
    """The seeds are the keys whose proof cost something: a domain's own by NIP-05, and one that
    proved a payment to another builder than the one a topic's went to (crossed). Each key's
    newest review of another's review counts, held or not; one by the review's own author, on
    another root or hidden counts nothing, and a key no seed reaches weighs nothing."""
    left, now = {"id": "pkg:npm/left-pad"}, int(time.time()) - 100
    first, second = review(bob, left, "0.9", at=now), review(carl, left, "0.2", at=now + 1)
    events = [
        ann.sign(0, json.dumps({"nip05": "_@ann.dev"}), [], now),
        review(ann, left, "0.1", first, now + 2), review(ann, left, "0.8", first, now + 3),
        review(ann, left, "0.9", second, now + 4),  # not held: carl's said it failed
        review(bob, left, "1", first, now + 5),  # its own author's
        review(dave, {"id": "pkg:npm/right-pad"}, "1", second, now + 6),  # another root
        review(erin, left, "0.3", first, now + 7)]
    events.append(erin.sign(5, "", [["e", events[-1]["id"]]], now + 8))
    for e in (first, second, *events):
        assert store.accept(c, e)[0], e
    nip05.keep(c, ann.pubkey, "ann.dev", True, now)
    assert weight.trust(c) == {(ann.pubkey, bob.pubkey): 1, (ann.pubkey, carl.pubkey): -1}
    assert weight.seeds(c) == {ann.pubkey}
    assert set(weight.weights(c)) == {ann.pubkey, bob.pubkey}
    c.execute("insert into reporters (topic, pubkey, proven, crossed, paid) values ('t', ?, 1,"
              " 1, 1)", (dave.pubkey,))
    assert weight.seeds(c) == {ann.pubkey, dave.pubkey}


def test_the_weights_are_published_as_nip85_ranks_each_kept_only_when_it_changed(
        c, ann, bob, carl, monkeypatch):
    """Each key the seeds reach is given its rank by the weight key, NIP-85's assertion of a user
    (kind 30382, d the key, rank 0 to 100), with that key's profile saying what it computes; each
    kept again only when it changed, and a key ranked before that no seed reaches now ranked 0,
    as it weighs nothing."""
    left, now, by = {"id": "pkg:npm/left-pad"}, int(time.time()) - 100, Who("weight")
    first = review(bob, left, "0.9", at=now)
    for e in (ann.sign(0, json.dumps({"nip05": "_@ann.dev"}), [], now), first,
              review(ann, left, "0.8", first, now + 1)):
        assert store.accept(c, e)[0], e
    nip05.keep(c, ann.pubkey, "ann.dev", True, now)

    def published():
        return {r["d"]: json.loads(r["tags"]) for r in c.execute(
            "select d, tags from events where kind = 30382 and pubkey = ? and superseded_by is"
            " null", (by.pubkey,))}
    ranks = weight.ranks(weight.weights(c))
    assert weight.publish(c, by.secret, now + 10) == (2, 3)
    assert published() == {k: [["d", k], ["rank", str(r)]] for k, r in ranks.items()}
    said = store.current(c, 0, by.pubkey)
    assert json.loads(said["content"]) == weight.PROFILE and "30382" in said["content"]
    assert weight.publish(c, by.secret, now + 20) == (2, 0)  # nothing changed, nothing kept

    assert store.accept(c, review(carl, left, "1", first, now + 21))[0]  # unseeded: no change
    assert weight.publish(c, by.secret, now + 30) == (2, 0)
    c.execute("update nip05 set verified = 0")  # ann's domain no longer names it: no seed
    assert weight.publish(c, by.secret, now + 40) == (0, 2)
    assert published() == {k: [["d", k], ["rank", "0"]] for k in ranks}
    assert weight.publish(c, by.secret, now + 50) == (0, 0)
    monkeypatch.setitem(weight.PROFILE, "about", "computed otherwise")
    assert weight.publish(c, by.secret, now + 60) == (0, 1)
    assert json.loads(store.current(c, 0, by.pubkey)["content"])["about"] == "computed otherwise"
