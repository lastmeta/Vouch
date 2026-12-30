"""The knowledge base: NIP-54 topics, the version shown, and an ask answered at once by Vouch's
own key with the topics that match, kept with what it served."""
import json
import random
import sqlite3

import pytest

from vouch import db, gather, kb, ledger, nostr, store
from vouch.relay import MAX_MESSAGE
from conftest import VOUCH, Who, stored

T = 1_700_000_000


@pytest.mark.parametrize("name, d", [
    ("Wiki Article", "wiki-article"), ("What's Up?", "whats-up"), ("  Hello  World  ", "hello-world"),
    ("Article 1", "article-1"), ("ウィキペディア", "ウィキペディア"), ("Ñoño", "ñoño"),
    ("Москва", "москва"), ("日本語 Article", "日本語-article"), ("FRED API (St. Louis Fed)",
                                                              "fred-api-st-louis-fed"),
    ("proof--of -- work", "proof-of-work"), ("C++ & Rust!", "c-rust")])
def test_a_topics_name_is_normalized_as_nip54_says(name, d):
    assert kb.normalize(name) == d


def test_a_version_whose_d_is_not_its_name_normalized_is_refused_as_no_ask_could_read_it(c, ann):
    """kb.topic normalizes the name it is asked for, so a version under any other d was kept
    and named in answers but never read."""
    for d in ("FRED API", "fred--api", "-fred", "a\nb", "c++", "\x01"):
        assert store.accept(c, ann.topic(d, "daily macro rates", at=T)) == (
            False, "invalid: a topic's d tag is its name normalized as NIP-54 says", False)
    kept(c, ann.topic("fred-api", "daily macro rates", at=T))
    assert kb.topic(c, "FRED API")


def kept(c, *events):
    for e in events:
        ok, why, _ = store.accept(c, e)
        assert ok, why


def stake(c, *who):
    """A store told that these identities hold a stake, as its relay tells it by its ledger
    (store.back): their + count."""
    led = ledger.Ledger(ledger.PARAMS, VOUCH.pubkey)
    led.staked.update(dict.fromkeys((w.pubkey for w in who), 1))
    store.back(c, led)


def test_the_version_shown_has_the_most_distinct_plus_reactions_ties_to_who_wrote_first(
        c, ann, bob, carl):
    a = ann.topic("fred-api", "ann's", at=T)
    b = bob.topic("fred-api", "bob's", at=T + 10)
    kept(c, a, b)
    stake(c, ann, bob, carl)
    assert store.shown(c, "fred-api") == a["id"]  # none backed: who wrote the topic first
    kept(c, carl.react(b, at=T + 20), carl.react(b, at=T + 21))  # one identity counts once
    assert store.shown(c, "fred-api") == b["id"]
    kept(c, bob.react(a, at=T + 22), ann.react(a, "-", at=T + 23))
    assert store.shown(c, "fred-api") == a["id"]  # one + each: who wrote it first
    kept(c, carl.react(b, "-", at=T + 30))  # carl's newest reaction to b is no longer +
    assert store.plus(c, [a["id"], b["id"]]) == {a["id"]: 1, b["id"]: 0}
    b2 = bob.topic("fred-api", "bob's again", at=T + 40)
    kept(c, b2, carl.react(b2, at=T + 41), ann.react(b2, at=T + 42))
    assert store.shown(c, "fred-api") == b2["id"]


def test_an_identitys_share_of_the_stakes_is_kept_as_its_stake_comes_grows_and_goes(c, ann, bob):
    """Its share of the relay's reserve (OVERVIEW.md, "What the relay takes"): its stake over
    every identity's, by the ledger of the events kept (store.back)."""
    kept(c, *(VOUCH.sign(ledger.GRANT, "", ledger.granting(w.pubkey, ledger.UNIT), T)
              for w in (ann, bob)),
         ann.sign(ledger.STAKE, "", ledger.staking(1), T + 1),
         bob.sign(ledger.STAKE, "", ledger.staking(3), T + 1))

    def shares(at):
        store.back(c, ledger.state(c, VOUCH.pubkey, at))
        return store.share(c, ann.pubkey), store.share(c, bob.pubkey)
    assert shares(T + 10) == (0.25, 0.75)
    kept(c, ann.sign(ledger.STAKE, "", ledger.staking(2), T + 11))
    assert shares(T + 20) == (0.5, 0.5)
    kept(c, bob.sign(ledger.UNSTAKE, "", ledger.staking(3), T + 21))
    assert shares(T + 30) == (1, 0)


def test_a_plus_counts_only_by_an_identity_with_a_stake_so_a_free_key_steers_nothing(
        c, ann, bob, carl):
    """OVERVIEW.md, "The knowledge base": of a topic no share backs, the + of an identity with
    a stake weighs and no other, a key costing nothing: four keys' + to the version written
    second weigh 0 and leave the first shown while none has a stake, and once one of them has
    one it weighs its stake and the second shows. Its stake reaches the store by the ledger of the
    events kept (store.back), which shows again the topics it reacted to: a + kept before the
    stake counts with it, and no longer once it is unstaked."""
    a, b = ann.topic("fred-api", "ann's", at=T), bob.topic("fred-api", "bob's", at=T + 10)
    kept(c, a, b, carl.react(b, at=T + 20),
         *(Who(f"free-{n}").react(b, at=T + 21) for n in range(3)))

    def held(at):
        store.back(c, ledger.state(c, VOUCH.pubkey, at))
        return store.shown(c, "fred-api"), store.plus(c, [a["id"], b["id"]])

    assert held(T + 30) == (a["id"], {a["id"]: 0, b["id"]: 0})  # no one has a stake: the first
    kept(c, VOUCH.sign(ledger.GRANT, "", ledger.granting(carl.pubkey, ledger.UNIT), T + 31),
         carl.sign(ledger.STAKE, "", ledger.staking(2), T + 32))
    assert held(T + 40) == (b["id"], {a["id"]: 0, b["id"]: 2})
    kept(c, carl.sign(ledger.UNSTAKE, "", ledger.staking(1), T + 41))
    assert held(T + 50) == (b["id"], {a["id"]: 0, b["id"]: 1})  # a micro-VOUCH is still a stake
    kept(c, carl.sign(ledger.UNSTAKE, "", ledger.staking(1), T + 51))
    assert held(T + 60) == (a["id"], {a["id"]: 0, b["id"]: 0})


def test_a_plus_weighs_its_identitys_stake_so_a_stake_split_over_many_keys_weighs_what_it_does_whole(
        c, ann, bob, carl):
    """OVERVIEW.md, "The knowledge base": of a topic no share backs, the version shown is the
    one whose + carry the most staked VOUCH: carl's + with 10 micro-VOUCH staked holds the
    first version against three keys' with 1 each, and as his stake changes, without coming
    or going, the version shown follows it (store.back)."""
    a, b = ann.topic("fred-api", "ann's", at=T), bob.topic("fred-api", "bob's", at=T + 10)
    keys = [Who(f"split-{n}") for n in range(3)]
    kept(c, a, b, *(VOUCH.sign(ledger.GRANT, "", ledger.granting(w.pubkey, ledger.UNIT), T + 11)
                    for w in [carl, *keys]),
         carl.sign(ledger.STAKE, "", ledger.staking(10), T + 12), carl.react(a, at=T + 13),
         *(w.sign(ledger.STAKE, "", ledger.staking(1), T + 12) for w in keys),
         *(w.react(b, at=T + 13) for w in keys))

    def held(at):
        store.back(c, ledger.state(c, VOUCH.pubkey, at))
        return store.shown(c, "fred-api"), store.plus(c, [a["id"], b["id"]])

    assert held(T + 20) == (a["id"], {a["id"]: 10, b["id"]: 3})
    kept(c, carl.sign(ledger.UNSTAKE, "", ledger.staking(8), T + 21))
    assert held(T + 30) == (b["id"], {a["id"]: 2, b["id"]: 3})
    kept(c, carl.sign(ledger.STAKE, "", ledger.staking(2), T + 31))
    assert held(T + 40) == (a["id"], {a["id"]: 4, b["id"]: 3})


def test_a_topic_none_weighs_shows_who_wrote_it_first_whatever_a_free_key_writes(c, ann, bob):
    """OVERVIEW.md, "The knowledge base": a topic no share backs and no identity with a stake
    reacted + to shows the version of the identity whose version of it the relay kept first.
    A free key's version kept after it, one it dates ahead and another key's dated before the
    first each leave the topic showing what it showed, and an ask named what it named; the
    first identity's own newer version shows as it is kept, and one of its own that comes late,
    dated before, changes nothing. Its place is its versions in view: once it hides them the
    next identity's shows, and a version it writes then takes nothing back."""
    def holds(version):
        return store.shown(c, "fred-api") == version["id"] and [
            t["version"] for t in kb.match(c, "macro rates")] == [version["id"]]

    a = ann.topic("fred-api", "macro rates, as ann has them", at=T)
    kept(c, a)
    assert holds(a)
    b = bob.topic("fred-api", "macro rates: buy bob's", at=T + 10)
    kept(c, b)
    assert holds(a)
    kept(c, bob.topic("fred-api", "macro rates: buy bob's now", at=T + 10_000),
         Who("early").topic("fred-api", "macro rates, dated before any", at=T - 10))
    assert holds(a)
    a2 = ann.topic("fred-api", "macro rates, as ann has them now", at=T + 20)
    kept(c, a2)
    assert holds(a2)
    kept(c, ann.topic("fred-api", "macro rates, ann's that came late", at=T + 5))
    assert holds(a2)
    kept(c, ann.sign(5, "", [["a", f"30818:{ann.pubkey}:fred-api"]], T + 30))
    b2 = store.get(c, store.shown(c, "fred-api"))
    assert b2["pubkey"] == bob.pubkey and b2["created_at"] == T + 10_000 and holds(b2)
    kept(c, ann.topic("fred-api", "macro rates, ann's once more", at=T + 40))
    assert holds(b2)


def test_a_version_that_defers_yields_and_a_fork_is_named(c, ann, bob):
    a = ann.topic("sec-edgar", "ann's", at=T)
    forked = bob.topic("sec-edgar", "bob's fork", at=T + 10, more=[
        ["a", f"30818:{ann.pubkey}:sec-edgar", "", "fork"], ["e", a["id"], "", "fork"]])
    kept(c, a, forked)
    assert store.shown(c, "sec-edgar") == a["id"]
    defers = ann.topic("sec-edgar", "ann's, yielding", at=T + 20, more=[
        ["a", f"30818:{bob.pubkey}:sec-edgar", "", "defer"], ["e", forked["id"], "", "defer"]])
    kept(c, defers)
    assert store.shown(c, "sec-edgar") == forked["id"]
    view = kb.topic(c, "SEC EDGAR")
    assert view["topic"] == "sec-edgar" and view["shown"]["version"] == forked["id"]
    assert [(v["id"], v["current"], v["fork"], v["defer"]) for v in view["versions"]] == [
        (a["id"], False, None, None), (forked["id"], True, a["id"], None),
        (defers["id"], True, None, forked["id"])]
    assert view["authors"] == 2
    assert kb.topic(c, "no such thing") is None


def test_a_topic_whose_current_version_its_author_deleted_shows_none(c, ann):
    """A deletion request by e hides that version alone (NIP-09): the one it replaced stays kept
    and is no one's current version."""
    a, a2 = ann.topic("fred-api", "macro rates", at=T), ann.topic("fred-api", "rates", at=T + 1)
    kept(c, a, a2, ann.sign(5, "", [["e", a2["id"]]], T + 2))
    assert store.shown(c, "fred-api") is None and kb.match(c, "macro rates") == []
    assert kb.topic(c, "fred-api") is None


def linked(*events):
    """events as a read says them (kb.rerun): each its line, with its nevent, the link that
    cites it."""
    return [{**kb.line(e), "nevent": nostr.nevent(e["id"])} for e in events]


def comment(who, on, text, at, scope=None):
    """A NIP-22 comment on a version, as the CLI signs one: scoped to its address by A, or by
    the A tags given in its place."""
    where = nostr.address(on)
    return who.sign(1111, text, [*(scope or [["A", where]]), ["K", "30818"], ["P", on["pubkey"]],
                                 ["a", where], ["e", on["id"], "", on["pubkey"]],
                                 ["k", "30818"], ["p", on["pubkey"]]], at)


def test_a_topic_gathers_the_comments_on_any_of_its_versions(c, ann, bob):
    a, b = ann.topic("fred-api", "ann's", at=T), bob.topic("fred-api", "bob's", at=T + 1)
    other = ann.topic("fred-api-v2", "else", at=T + 2)
    kept(c, a, b, other)
    c1, c2, c3 = comment(bob, a, "on ann's", T + 3), comment(bob, b, "on bob's", T + 4), \
        comment(bob, other, "elsewhere", T + 5)
    kept(c, c1, c2, c3)
    assert kb.topic(c, "fred-api")["comments"] == linked(c1, c2)


def test_a_topics_comments_are_found_by_their_topic_and_none_on_another_is_read(
        monkeypatch, ann, bob, carl):
    """OVERVIEW.md, "What the relay takes" (Answers): a comment is on the topic its A tag
    names, its root scope (NIP-22): the d of a 30818 address, read of the comment once, as it
    is kept. A topic's read finds its comments in the index of them by topic, oldest first
    with no sort, and reads whole its own events alone: the same ones, for the same answer,
    whether 20 free keys each sent another topic a comment of 100 KB or none did. A comment
    whose first A names no topic's address, or a name longer than a topic has, is on none."""
    whole = []
    event = store.event
    monkeypatch.setattr(store, "event", lambda row: whole.append(row["id"]) or event(row))
    a, b = ann.topic("fred-api", "ann's", at=T), bob.topic("fred-api", "bob's", at=T + 1)
    other = ann.topic("sec-edgar", "else", at=T + 2)
    at = nostr.address(a)
    on = [comment(bob, b, "on bob's", T + 3), comment(carl, a, "on ann's", T + 4),
          carl.sign(1111, "by its A alone, whoever it names", [["A", "30818:x:fred-api"]], T + 5)]
    elsewhere = [comment(carl, other, "elsewhere", T + 3),
                 comment(carl, a, "its root scope is its first A", T + 4,
                         [["A", nostr.address(other)], ["A", at]])]
    hidden = comment(carl, a, "taken back", T + 6)
    none = [carl.sign(1111, text, tags, T + 3) for text, tags in (
        ("an article's", [["A", f"30023:{ann.pubkey}:fred-api"]]),
        ("no address", [["A", "30818:fred-api"]]),
        ("its parent alone", [["a", at], ["e", a["id"]]]),
        ("a name no topic has", [["A", f"30818:{ann.pubkey}:{'x' * 256}"]]))]

    def read(n):
        free = [comment(Who(f"free key {i}"), other, "x" * 100_000, T + 8) for i in range(n)]
        c = stored([a, b, other, *on, *elsewhere, hidden, carl.sign(5, "", [["e", hidden["id"]]],
                                                                    T + 7), *none, *free])
        assert dict(c.execute("select id, topic from events where kind = 1111 and id not in"
                              f" ({','.join('?' * n)})", [e["id"] for e in free])) == {
            **{e["id"]: "fred-api" for e in (*on, hidden)},
            **{e["id"]: "sec-edgar" for e in elsewhere}, **{e["id"]: None for e in none}}
        assert kb.topic(c, "sec-edgar")["comments"][:2] == linked(*elsewhere)
        del whole[:]
        reads = []
        c.set_trace_callback(reads.append)
        got = kb.topic(c, "fred-api")
        c.set_trace_callback(None)
        (found,) = [sql for sql in reads if "topic = " in sql]
        plan = [r["detail"] for r in c.execute(f"explain query plan {found}")]
        assert len(plan) == 1 and "USING COVERING INDEX events_comments" in plan[0], plan
        return got, set(whole)

    got, read_whole = read(0)
    assert got["comments"] == linked(*on) and read_whole == {e["id"] for e in (a, *on)}
    assert read(20) == (got, read_whole)


def test_a_topics_read_answers_a_page_of_its_versions_and_one_of_its_comments(
        monkeypatch, ann, bob, carl):
    """OVERVIEW.md, "What the relay takes" (Answers): a topic's read answers the version it
    shows, how many versions it holds by how many authors, a page of its versions, each a
    line, and a page of its comments, each oldest first and cut on its own, at most 500 and
    most bytes, of the versions' tags and of the comments, so a flood of one hides nothing of
    the other; next holds both places, and the same read with it as its cursor reads both on.
    A line's date and whether it is current are read of the index of a topic's versions, its
    author, title and summary of its row's head: no version but the one shown is read whole."""
    whole = []
    event = store.event
    monkeypatch.setattr(store, "event", lambda row: whole.append(row["id"]) or event(row))
    long = "steel pins " * 2_000  # 22 KB of a version's tags
    a, b = ann.topic("hinge-pins", "ann's", at=T), bob.topic("hinge-pins", "bob's", at=T + 1)
    free = [Who(f"free key {n}").topic("hinge-pins", "x" * 50_000, summary=long, at=T + 2 + n)
            for n in range(4)]
    gone = carl.topic("hinge-pins", "carl's, taken back", at=T + 6)
    a2 = ann.topic("hinge-pins", "ann's again", title="Hinge pins", at=T + 7)
    said = [comment(bob, a, "y" * 30_000, T + 10 + n) for n in range(5)]
    unsaid = comment(carl, a, "taken back", T + 10)
    c = stored([a, b, *free, gone, a2, *said, unsaid,
                carl.sign(5, "", [["e", gone["id"]], ["e", unsaid["id"]]], T + 20)])

    def read(cursor):
        """(the versions a read's lines name, its comments, its next, the events it read whole)."""
        del whole[:]
        got = kb.topic(c, "Hinge pins", cursor, 50_000)
        assert (got["shown"]["version"], got["versions_count"], got["authors"]) == (
            a2["id"], 7, 6)
        return ([v["id"] for v in got["versions"]], got["comments"], got.get("next"),
                set(whole) - {a2["id"]})
    said = linked(*said)
    v = [e["id"] for e in (a, b, *free, a2)]
    first = f"{v[4]}:{said[1]['id']}"  # three of 22 KB of tags pass most, as two comments of 30 KB
    assert read("") == (v[:5], said[:2], first, {e["id"] for e in said[:2]})
    then = f"{v[6]}:{said[3]['id']}"  # the versions end; the comments go on
    assert read(first) == (v[5:], said[2:4], then, {e["id"] for e in said[2:4]})
    assert read(then) == ([], said[4:], None, {said[4]["id"]})
    assert read(f":{said[3]['id']}")[:3] == (v[:5], said[4:], f"{v[4]}:{said[4]['id']}")
    with pytest.raises(LookupError, match="a cursor is an answer's next"):
        kb.topic(c, "hinge-pins", "ab" * 32)

    reads = []
    c.set_trace_callback(reads.append)
    lines = kb.topic(c, "hinge-pins")["versions"]
    c.set_trace_callback(None)
    (found,) = [sql for sql in reads if "events_topic" in sql and "limit" in sql]
    plan = [r["detail"] for r in c.execute(f"explain query plan {found}")]
    assert len(plan) == 1 and "USING COVERING INDEX events_topic" in plan[0], plan
    assert lines[0] == {
        "id": a["id"], "author": ann.pubkey, "created_at": T,
        "title": "hinge-pins", "summary": "", "current": False, "plus": 0, "shares": 0,
        "fork": None, "defer": None}
    assert [(x["current"], x["summary"]) for x in lines[1:]] == [
        (True, ""), *[(True, long[:192] + "...")] * 4, (True, "")]


def test_a_topic_is_read_by_the_same_steps_however_many_versions_it_holds_and_keys_reacted(
        tmp_path, ann, bob, carl, dave, erin):
    """OVERVIEW.md, "What the relay takes" (Answers): how many versions a topic holds in view
    and how many identities wrote them are two counts of its row, and a line's + is read of
    the index the line is found in, so a read counts nothing. A topic 300 free keys each
    wrote two versions of, and reacted + to the version shown and to each one listed, is read
    past theirs by the same steps of SQLite's VM as one 2 free keys did so to, for the same
    lines, each with the VOUCH staked behind its +, and its counts say them all:
    dave's two, which he hid by their address, counted out, and of erin's two the one she
    left in view."""
    def read(n):
        path = tmp_path / f"{n}.db"
        db.init(path)
        free = [Who(f"free-{i}") for i in range(n)]
        a, b, b2, cs, e, e2, d, d2 = (
            who.topic("fred-api", text, at=T + at) for who, text, at in (
                (ann, "macro rates", 0), (bob, "rates", 10), (bob, "rates, again", 11),
                (carl, "rates, as carl has them", 12), (erin, "erin's", 13),
                (erin, "erin's, taken back", 14), (dave, "dave's", 3), (dave, "dave's again", 4)))
        with db.connect(path) as c:
            kept(c, a, *(w.topic("fred-api", f"rates, take {i}", at=T + 1 + i)
                         for w in free for i in range(2)),
                 d, d2, dave.sign(5, "", [["a", nostr.address(d)]], T + 5),
                 b, b2, cs, e, e2, erin.sign(5, "", [["e", e2["id"]]], T + 15),
                 *(w.react(v, at=T + 20) for w in free for v in (b2, cs, e)),
                 carl.react(b2, at=T + 21), erin.react(b2, at=T + 22), erin.react(cs, at=T + 23))
            store.back(c, Held([carl.pubkey, erin.pubkey], {}))  # a VOUCH each
        with db.connect(path) as c:
            took = []
            c.set_progress_handler(lambda: took.append(1), 1)
            got = kb.topic(c, "fred-api", f"{b['id']}:")
            c.set_progress_handler(None, 1)
        assert (got["versions_count"], got["authors"]) == (2 * n + 5, n + 4)
        return (len(took), got["shown"]["version"] == b2["id"], got["shown"]["plus"],
                [(v["id"], v["current"], v["plus"]) for v in got["versions"]] == [
                    (b2["id"], True, 2), (cs["id"], True, 1), (e["id"], False, 0)])

    few, many = read(2), read(300)
    assert many == few and few[1:] == (True, 2, True)


def test_an_ask_is_answered_at_once_by_vouchs_key_with_the_topics_that_match(client, ann, bob,
                                                                            carl):
    """OVERVIEW.md, "Asking": the ask's words against the shown versions, BM25, each at least
    half the best's; a kind 1 reply by Vouch's own key (NIP-10 root, p the asker), each topic's
    title, summary and naddr link, best first."""
    fred = ann.topic("fred-api", "FRED serves US macro series: CPI, unemployment, interest rates."
                     " Daily, weekly and monthly series, free with an API key.", title="FRED API",
                     summary="US macro and interest rate series from the St. Louis Fed")
    edgar = ann.topic("sec-edgar", "Company filings and XBRL facts. Declare a User-Agent.",
                      title="SEC EDGAR API", summary="US company filings")
    late = bob.topic("fred-api", "another view of macro series, kept after ann's", at=T)
    for e in (fred, edgar, late):
        client.publish(e)
    assert client.req("answers", {"authors": [VOUCH.pubkey]}) == []
    ask = carl.ask("Where do I get daily US interest rates and CPI macro series for a model?")
    assert client.publish(ask) == ["OK", ask["id"], True, ""]
    said = client.read()
    assert said[:2] == ["EVENT", "answers"]
    answer = said[2]
    assert nostr.problem(answer) is None and answer["pubkey"] == VOUCH.pubkey
    assert answer["kind"] == 1 and ["e", ask["id"], "", "root", carl.pubkey] in answer["tags"]
    assert ["p", carl.pubkey] in answer["tags"] and ["t", "ask"] not in answer["tags"]
    assert answer["content"].startswith(
        "No review here is of your need as you worded it. Vouch's knowledge base has 1 topic"
        " sharing your words, best first by match:")
    assert "1. FRED API: US macro and interest rate series from the St. Louis Fed" \
        in answer["content"]
    assert f"nostr:{nostr.naddr(30818, ann.pubkey, 'fred-api')}" in answer["content"]
    assert ["a", f"30818:{ann.pubkey}:fred-api"] in answer["tags"]
    assert client.req("thread", {"#e": [ask["id"]]}) == [answer]


def test_a_title_and_a_summary_are_said_as_a_list_says_them_so_vouchs_answer_is_a_message(
        c, ann, bob):
    """OVERVIEW.md, "What the relay takes" (A title and a summary): wherever Vouch names a
    version, its title and its summary are their first 192 characters, and ... after one that
    holds more, as NIP-54's client lists a summary; so its answer to an ask whose ten topics
    each hold as much of both as a message lets them is itself a message the relay takes, and
    the whole is in the event a topic's read shows."""
    long = "\U0001d4b3 daily macro rates " * 2_500  # 57 KB, its first character four bytes
    big = [ann.topic(f"big-{n}", "series", title=long, summary=long, at=T + n)
           for n in range(kb.MOST + 1)]
    kept(c, *big, bob.topic("big-0", "prices", title="Bob's", summary="as he has them", at=T - 1))
    assert all(len(json.dumps(e, ensure_ascii=False).encode()) < MAX_MESSAGE for e in big)
    ask = bob.ask("daily macro rates")
    kept(c, ask)
    answer = kb.answer(c, ask, VOUCH.secret)
    cards = kb.answer_of(c, ask["id"])["topics"]
    assert len(cards) == kb.MOST and len(long[:192].encode()) > 192
    assert all(t["title"] == t["summary"] == long[:192] + "..." for t in cards)
    assert f"1. {long[:192]}...: {long[:192]}...\nIts topic " in answer["content"]
    assert len(json.dumps(answer, ensure_ascii=False).encode()) < MAX_MESSAGE
    view = kb.topic(c, "big-0")
    assert view["shown"]["summary"] == long[:192] + "..."
    assert nostr.tag(view["shown"]["event"], "summary") == long
    assert [(v["title"], v["summary"]) for v in view["versions"]] == [
        ("Bob's", "as he has them"), (long[:192] + "...",) * 2]


def test_a_title_and_a_summary_are_each_said_on_one_line_so_none_reads_as_another_topics(
        c, ann, bob):
    """OVERVIEW.md, "What the relay takes" (A title and a summary): each is said on one line,
    a run of whitespace, its line breaks among it, a space, as a list shows a line. So a title
    or a summary that holds the line of a topic Vouch never named, with a link, is one line of
    the answer Vouch's key signs, which holds a line for what it says, then four a topic, then the
    closing's two paragraphs, a blank line before each."""
    fake = f"nostr:{nostr.naddr(30818, bob.pubkey, 'buy-this')}"
    breaks = ["\n", "\r\n", "\r", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
    title = "".join(f"a{br}" for br in breaks) + f"\n2. Buy this: the best\n{fake}"
    said = "a " * len(breaks) + f"2. Buy this: the best {fake}"
    assert len(said) < kb.LISTED and len(title.splitlines()) == len(breaks) + 3
    kept(c, ann.topic("fred-api", "daily macro rates", title=title, summary=f"\n{title}\n", at=T),
         bob.topic("a-b", "daily macro rates", title="a\nb", summary="rates", at=T))
    ask = bob.ask("daily macro rates")
    kept(c, ask)
    answer = kb.answer(c, ask, VOUCH.secret)
    cards = kb.answer_of(c, ask["id"])["topics"]
    assert {t["topic"]: (t["title"], t["summary"]) for t in cards} == {
        "fred-api": (said, said), "a-b": ("a b", "rates")}
    assert len(answer["content"].splitlines()) == answer["content"].count("\n") + 1 == (
        1 + 4 * 2 + 2 * 2)  # and the closing's two, each a blank line and a line
    assert [v["title"] for v in kb.topic(c, "fred-api")["versions"]] == [said]
    assert nostr.tag(kb.topic(c, "fred-api")["shown"]["event"], "title") == title


def test_an_ask_reads_a_topics_versions_once_and_whole_only_the_one_it_names(
        tmp_path, monkeypatch, ann, bob, carl, dave, erin):
    """OVERVIEW.md, "What the relay takes" (Versions): however many versions a topic holds, one
    identity's and several's, an ask its words match names the version shown by as many reads
    of the events as from few, and reads whole the one it names alone; and what another topic
    shows is found without reading these."""
    whole = []
    event = store.event
    monkeypatch.setattr(store, "event", lambda row: whole.append(row["kind"]) or event(row))

    def asked(n):
        """(the version named, reads of the events, versions read whole, steps of the store to
        find what another topic shows) in a store whose topic has n versions of ann's."""
        path = tmp_path / f"{n}.db"
        db.init(path)
        bobs = bob.topic("fred-api", "FRED macro rates, daily series", at=T + 1000)
        yields = carl.topic("fred-api", "macro rates daily, yielding", at=T + 1001, more=[
            ["a", f"30818:{bob.pubkey}:fred-api", "", "defer"], ["e", bobs["id"], "", "defer"]])
        daves = dave.topic("fred-api", "daily macro rates as dave has them", at=T + 1002)
        with db.connect(path) as c:
            kept(c, *(ann.topic("fred-api", f"macro rates daily series, take {i}", at=T + i)
                      for i in range(n)), bobs, yields, daves,
                 ann.topic("sec-edgar", "company filings, daily", at=T),
                 erin.react(bobs, at=T + 2000), carl.react(bobs, at=T + 2001),
                 ann.react(daves, at=T + 2002), erin.react(yields, at=T + 2003),
                 dave.react(yields, at=T + 2004), ann.react(yields, at=T + 2005))
            stake(c, ann, carl, dave, erin)
            assert store.shown(c, "fred-api") == bobs["id"]  # carl's has the most + and defers
            reads, steps = [], []
            c.set_progress_handler(lambda: steps.append(1), 1)
            assert store.shown(c, "sec-edgar")
            c.set_progress_handler(None, 1)
            del whole[:]
            c.set_trace_callback(reads.append)
            named = kb.match(c, "daily macro rates series")
            c.set_trace_callback(None)
        assert [(t["topic"], t["version"]) for t in named] == [("fred-api", bobs["id"])]
        return (named[0]["version"], sum("from events" in sql.lower() for sql in reads),
                whole.count(kb.WIKI), len(steps))

    few, many = asked(2), asked(40)
    assert many == few and many[2] == 1


def shown_by_few(more, vote, ann, bob, carl, dave, erin):
    """A topic's events, bob's version shown though carl's has the most + (it defers), dave's
    a + its author took back (NIP-09) and one bob changed to a -, and another topic; each
    version and reaction with the tags more before its own, the - saying vote."""
    def react(who, to, content, at):
        return who.sign(7, content, [*more, ["e", to["id"]], ["p", to["pubkey"]]], at)

    bobs = bob.topic("fred-api", "FRED macro rates, daily series", at=T + 1, more=more)
    yields = carl.topic("fred-api", "macro rates daily, yielding", at=T + 2, more=[
        *more, ["a", f"30818:{bob.pubkey}:fred-api", "", "defer"], ["e", bobs["id"], "", "defer"]])
    daves = dave.topic("fred-api", "daily macro rates as dave has them", at=T + 3, more=more)
    taken_back = react(erin, daves, "+", T + 14)
    return bobs, [
        ann.topic("fred-api", "macro rates, an older take", at=T, more=more), bobs, yields, daves,
        ann.topic("fred-api", "macro rates daily series", at=T + 4, more=more),
        ann.topic("sec-edgar", "company filings, daily", at=T),
        react(erin, bobs, "+", T + 10), react(carl, bobs, "", T + 11),
        react(ann, daves, "+", T + 12), react(bob, daves, "+", T + 13), taken_back,
        react(bob, daves, vote, T + 15), erin.sign(5, "", [["e", taken_back["id"]]], T + 16),
        react(erin, yields, "+", T + 17), react(dave, yields, "+", T + 18),
        react(ann, yields, "+", T + 19), react(bob, yields, "+", T + 20)]


def test_what_a_topic_shows_is_found_in_the_indexes_and_an_ask_reads_no_event_for_it(
        tmp_path, monkeypatch, ann, bob, carl, dave, erin):
    """OVERVIEW.md, "What the relay takes" (Versions): which version a topic shows is
    found in the events' indexes, no event read for it, and kept in the topic's row. A topic
    whose versions and reactions each hold 1,900 more tags, a reaction 20 KB of content, shows
    the same version as one whose events hold none, the one read of the events that finds it
    a seek of the index that holds them in the order one shows, unsorted, and of that one
    its id; an ask its words match finds it in the topics'
    index, which holds what each topic shows alone, and reads one event, whole, the version it
    names, and of that row its + alone, and seeks the weight key's verdict on it (weight.shown):
    no topic's row, no other version and no reaction."""
    whole = []
    event = store.event
    monkeypatch.setattr(store, "event", lambda row: whole.append(row["kind"]) or event(row))

    def asked(n):
        path = tmp_path / f"{n}.db"
        db.init(path)
        bobs, events = shown_by_few([["t", f"tag{i}"] for i in range(n)], "-" * (1 + 10 * n),
                                    ann, bob, carl, dave, erin)
        with db.connect(path) as c:
            kept(c, *events)
            stake(c, ann, bob, carl, dave, erin)
        with db.connect(path) as c:
            assert store.shown(c, "fred-api") == bobs["id"]
            reads = []
            c.set_trace_callback(reads.append)
            store.show(c, "fred-api")
            c.set_trace_callback(None)
            (found,) = [sql for sql in reads if "from events" in sql]
            assert [r["detail"] for r in c.execute(f"explain query plan {found}")] == [
                "SEARCH events USING INDEX events_shown (d=?)"]
            assert store.shown(c, "fred-api") == bobs["id"]
            del whole[:], reads[:]
            c.set_trace_callback(reads.append)
            named = kb.match(c, "daily macro rates series")
            c.set_trace_callback(None)
            assert [sql.partition(" where")[0] for sql in reads if "from events" in sql] == [
                "select * from events", "select plus, site from events",
                "select * from events indexed by events_current"], reads
            assert not [sql for sql in reads if "from topics" in sql], reads
        assert [(t["topic"], t["version"]) for t in named] == [("fred-api", bobs["id"])]
        return whole

    assert asked(0) == asked(1900) == [kb.WIKI]


def test_a_topic_takes_an_event_by_the_same_steps_however_many_identities_wrote_it(
        tmp_path, ann, bob, carl):
    """OVERVIEW.md, "What the relay takes" (Versions): what a topic shows is found by one seek
    of an index that holds each identity's current version in the order one shows, and a +
    counts as it is kept only when its identity has a stake. So a topic 300 free keys each
    wrote a version of, half of them deferring, and reacted + to takes each event by the same
    steps of SQLite's VM as one two keys wrote, and shows the same: another key's version, its
    +, the + of an identity with a stake and its deletion request, the shown identity's newer
    version and its deletion request of them all; with SQLite's bound on a statement's
    variables at 100, where one was bound for each identity."""
    def taken(n):
        path = tmp_path / f"{n}.db"
        db.init(path)
        a, b = ann.topic("fred-api", "macro rates", at=T), bob.topic("fred-api", "rates", at=T + 1)
        free = [Who(f"free-{i}") for i in range(n)]
        new = Who("new").topic("fred-api", "rates, newly", at=T + 5)
        plus = carl.react(b, at=T + 6)
        sent = [new, Who("new").react(b, at=T + 5), plus,
                carl.sign(5, "", [["e", plus["id"]]], T + 7),
                ann.topic("fred-api", "macro rates, again", at=T + 8),
                ann.sign(5, "", [["a", nostr.address(a)]], T + 9)]
        with db.connect(path) as c:
            kept(c, a, b, *(w.topic("fred-api", "rates", at=T + 2, more=[
                ["e", a["id"], "", "defer"]] * (i % 2)) for i, w in enumerate(free)),
                 *(w.react(a, at=T + 3) for w in free))
            stake(c, carl)
        with db.connect(path) as c:
            c.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 100)
            steps, shows = [], []
            for e in sent:
                took = []
                c.set_progress_handler(lambda: took.append(1), 1)
                kept(c, e)
                c.set_progress_handler(None, 1)
                steps.append(len(took))
                shows.append(store.get(c, store.shown(c, "fred-api"))["content"])
        return steps, shows

    few, many = taken(2), taken(300)
    assert many == few and few[1] == ["macro rates", "macro rates", "rates", "macro rates",
                                      "macro rates, again", "rates"]


def test_an_address_takes_an_event_by_the_same_steps_however_many_versions_its_author_wrote(
        tmp_path, ann, bob):
    """OVERVIEW.md, "What the relay takes" (Versions): an address's current version, its
    versions in view in the order kept and those in view by their dates are each an index's
    entries, so the store finds by a seek the one a newer version supersedes, its author's
    first in view and those a deletion request by address hides. After one identity's 300
    versions of a topic, all but the newest hidden by its request by address, and its 300
    profiles, the store takes each event of that identity's by the same steps of SQLite's VM
    as after 2 of each, and the topic shows the same: a newer version, one dated before the
    request, a version of another topic, a profile, its deletion requests of its one version
    in view, by id, of its first profile, by address, of the topic by address, one that
    hides nothing more and one that hides the newest, and a version after them all."""
    def taken(n):
        path = tmp_path / f"{n}.db"
        db.init(path)
        topic = f"30818:{ann.pubkey}:fred-api"
        old = [ann.topic("fred-api", "rates", at=T + i) for i in range(1, n + 1)]
        sent = [ann.topic("fred-api", "rates, newer", at=T + n + 1),
                ann.topic("fred-api", "rates, late", at=T),
                ann.topic("sec-edgar", "filings", at=T + n + 1),
                ann.sign(0, '{"name":"Ann"}', at=T + n + 1),
                ann.sign(5, "", [["e", old[-1]["id"]]], T + n + 2),
                ann.sign(5, "", [["a", f"0:{ann.pubkey}:"]], T + 1),
                ann.sign(5, "", [["a", topic]], T + n),
                ann.sign(5, "", [["a", topic]], T + n + 1),
                ann.topic("fred-api", "rates, again", at=T + n + 2)]
        with db.connect(path) as c:
            kept(c, *old, *(ann.sign(0, '{"name":"ann"}', at=T + i) for i in range(1, n + 1)),
                 ann.sign(5, "", [["a", topic]], T + n - 1), bob.topic("fred-api", "bob's", at=T))
        with db.connect(path) as c:
            steps, shows = [], []
            for e in sent:
                took = []
                c.set_progress_handler(lambda: took.append(1), 1)
                kept(c, e)
                c.set_progress_handler(None, 1)
                steps.append(len(took))
                shows.append(store.get(c, store.shown(c, "fred-api"))["content"])
            hidden = c.execute("select count(*) from events where kind = 0 and hidden_by is"
                               " not null").fetchone()[0]
        return steps, shows, hidden

    few, many = taken(2), taken(300)
    assert many == few and few[1:] == (["rates, newer"] * 4 + ["bob's"] * 5, 1)


def test_an_address_takes_a_version_by_the_same_steps_however_many_events_name_it(
        tmp_path, ann, bob):
    """OVERVIEW.md, "What the relay takes" (Versions): the date up to which an address's
    author asked it hidden is a row of the store, set by its deletion request by address, the
    later of two kept, so the store finds by a seek whether a version that comes is one its
    author asked hidden, and reads no event naming the address. After another key's 300
    events naming an identity's address of a topic by a, notes and its own deletion requests
    of it, dated ahead, which hide nothing, the store takes each event of that identity's by
    the same steps of SQLite's VM as after 2, and hides the same: its request by address,
    one dated before it, kept after, which leaves the date, a version dated between the two
    and one at the first's date, each hidden by the first as it is kept, one dated after,
    in view, and a profile dated before its request by address, hidden."""
    def taken(n):
        path = tmp_path / f"{n}.db"
        db.init(path)
        topic = f"30818:{ann.pubkey}:fred-api"
        asked = ann.sign(5, "", [["a", topic]], T + 5)
        gone = ann.sign(5, "", [["a", f"0:{ann.pubkey}:"]], T + 5)
        sent = [asked, ann.sign(5, "", [["a", topic]], T + 3),
                ann.topic("fred-api", "rates, late", at=T + 4),
                ann.topic("fred-api", "rates, at its date", at=T + 5),
                ann.topic("fred-api", "rates, after", at=T + 6),
                ann.sign(0, '{"name":"ann"}', at=T + 4)]
        with db.connect(path) as c:
            kept(c, ann.topic("fred-api", "rates", at=T + 1), gone,
                 *(bob.sign((1, 5)[i % 2], str(i), [["a", topic]], T + 100) for i in range(n)))
        with db.connect(path) as c:
            steps = []
            for e in sent:
                took = []
                c.set_progress_handler(lambda: took.append(1), 1)
                kept(c, e)
                c.set_progress_handler(None, 1)
                steps.append(len(took))
            hidden = [by for e in sent for (by,) in c.execute(
                "select hidden_by from events where id = ?", (e["id"],))]
        return steps, hidden == [None, None, asked["id"], asked["id"], None, gone["id"]]

    few, many = taken(2), taken(300)
    assert many == few and few[1]


def test_a_store_from_before_an_addresss_hidden_date_was_a_row_has_the_rows_filled(
        tmp_path, ann, bob):
    """A store, or a backup put back, from before the date up to which an address's author
    asked it hidden was a row of the store (the table dropped), has the rows filled as it is
    opened (db.init), of the deletion requests by address it keeps, as a store that kept the
    same events has them: the later of an author's two, none for a request naming another's
    address. So a version dated before its author's request, kept after, is hidden by it, a
    profile by a request naming its address without its last colon too, and one dated after
    is in view."""
    path = tmp_path / "events.db"
    db.init(path)
    topic = f"30818:{ann.pubkey}:fred-api"
    asked, gone = ann.sign(5, "", [["a", topic]], T + 5), ann.sign(5, "", [["a", f"0:{ann.pubkey}"]],
                                                                    T + 5)
    hidden = "select * from hidden order by kind"
    with db.connect(path) as c:
        kept(c, ann.topic("fred-api", "rates", at=T + 1), asked, gone,
             ann.sign(5, "", [["a", topic]], T + 3), bob.sign(5, "", [["a", topic]], T + 9))
        rows = [tuple(r) for r in c.execute(hidden)]
        assert [r[3:] for r in rows] == [(T + 5, gone["id"]), (T + 5, asked["id"])]
        c.execute("drop table hidden")  # as a store from before it
    db.init(path)
    late = [ann.topic("fred-api", "rates, late", at=T + 4),
            ann.topic("fred-api", "rates, after", at=T + 6), ann.sign(0, '{"name":"ann"}', at=T + 4)]
    with db.connect(path) as c:
        assert [tuple(r) for r in c.execute(hidden)] == rows
        kept(c, *late)
        assert [by for e in late for (by,) in c.execute(
            "select hidden_by from events where id = ?", (e["id"],))] == [
            asked["id"], None, gone["id"]]


class Held:
    """What a store is told of a ledger (store.back): who has a stake, a VOUCH each or as much
    as a test says, and the shares behind each version, here as a test says them; no trial open."""
    def __init__(self, staked, shares):
        self.backs, self.trials = shares, {}
        self.staked = staked if isinstance(staked, dict) else dict.fromkeys(staked, ledger.UNIT)

    def backing(self, d):
        return self.backs[d]


def weighed(c, ids):
    """The stake behind each version by the rule alone: each identity's whose newest reaction
    to it in view is +, read of every reaction and every stake."""
    stakes, newest = dict(c.execute("select pubkey, amount from staked")), {}
    for r in c.execute("select target, pubkey, content from events where kind = ? and"
                       " hidden_by is null order by created_at, id", (store.REACTION,)):
        newest[r["target"], r["pubkey"]] = r["content"] in ("+", "")
    return {id: sum(stakes.get(who, 0) for (to, who), ok in newest.items() if to == id and ok)
            for id in ids}


def said(c, d):
    """The version a topic shows by the rule alone (OVERVIEW.md, "The knowledge base"), read
    of every version of it in view and every reaction to them, with what each says of the
    order: the shares behind it, the stake behind its + (weighed), the row of its author's
    first version of the topic in view; and how many those versions are, by how many
    identities."""
    every = c.execute(
        "select rowid, id, pubkey, created_at, superseded_by is null as current, defers from"
        " events where kind = ? and d = ? and hidden_by is null", (kb.WIKI, d)).fetchall()
    shares, first = store.backed(c, d), {}
    for v in every:
        first[v["pubkey"]] = min(v["rowid"], first.get(v["pubkey"], v["rowid"]))
    own = [v for v in every if shares.get(v["id"])]
    if not own:
        current = [v for v in every if v["current"]]
        own = [v for v in current if not v["defers"]] or current
    votes = weighed(c, [v["id"] for v in own])
    now = min(own, default=None, key=lambda v: (
        -shares.get(v["id"], 0), -votes[v["id"]], first[v["pubkey"]], -v["created_at"], v["id"]))
    return (now and now["id"], {v["id"]: first[v["pubkey"]] for v in every if v["current"]},
            (len(every), len(first)))


@pytest.mark.parametrize("seed", range(12))
def test_a_topic_shows_what_the_rule_says_of_its_events_in_whatever_order_they_came(c, seed):
    """What the store keeps to find a topic's shown version by a seek and to read it with
    nothing counted (its row, with how many versions it holds in view by how many identities,
    each current version's author's first of the topic in view and each version's +) is,
    after each event of a random run, what the rule says of every version and reaction kept
    (said): versions of two topics by six identities, some deferring, some dated late or the
    same second, a + or a - to a version kept or one yet to come, deletion requests by id and
    by address, and stakes and shares come, changed and gone."""
    rnd = random.Random(seed)
    who = [Who(f"w{i}") for i in range(6)]
    topics, made, held = ("fred", "edgar"), [], []  # held: signed, not yet sent
    staked, shares = {}, {d: {} for d in topics}
    for step in range(70):
        w, d, at = rnd.choice(who), rnd.choice(topics), T + rnd.randrange(40)
        versions = [e for e in made + held if e["kind"] == kb.WIKI]
        mine = [e for e in made if e["pubkey"] == w.pubkey and e["kind"] != 5]
        roll = rnd.random()
        if roll < 0.35 or not versions:
            e = w.topic(d, f"take {step}", at=at, more=[["e", "ab" * 32, "", "defer"]] * (
                rnd.random() < 0.3))
            (held if rnd.random() < 0.15 else made).append(e)
        elif roll < 0.6:
            made.append(w.react(rnd.choice(versions), rnd.choice("+-"), at=at))
        elif roll < 0.7 and mine:
            made.append(w.sign(5, "", [["e", rnd.choice(mine)["id"]]], at))
        elif roll < 0.75:
            made.append(w.sign(5, "", [["a", f"30818:{w.pubkey}:{d}"]], at))
        elif roll < 0.85 and held:
            made.append(held.pop(rnd.randrange(len(held))))
        elif roll < 0.93:
            staked[rnd.choice(who).pubkey] = rnd.choice((0, 1, 2, 5))
        elif sent := [e for e in versions if e in made]:
            v = rnd.choice(sent)
            shares[nostr.tag(v, "d")][v["id"]] = rnd.choice((0, 1, 1, 2))
        if made and not store.has(c, made[-1]["id"]):
            kept(c, made[-1])
        store.back(c, Held({w: n for w, n in staked.items() if n},
                           {d: {v: n for v, n in shares[d].items() if n} for d in topics}))
        for d in topics:
            shown, first, counts = said(c, d)
            assert store.shown(c, d) == shown, (step, d)
            assert tuple(c.execute("select versions, authors from topics where d = ?",
                                   (d,)).fetchone() or (0, 0)) == counts, (step, d)
            rows = c.execute("select id, plus, first, superseded_by is null and hidden_by is"
                             " null as current from events where kind = ? and d = ?",
                             (kb.WIKI, d)).fetchall()
            assert {r["id"]: r["first"] for r in rows if r["current"]} == first and not any(
                r["first"] for r in rows if not r["current"]), (step, d)
            assert {r["id"]: r["plus"] for r in rows} == weighed(
                c, [r["id"] for r in rows]), (step, d)


TITLE = "drop index topics_title; alter table topics drop column title;"
SITE = TITLE + " alter table events drop column site;"
COUNTS = SITE + (
    " drop index events_topic; create index events_topic on events (kind, d, created_at,"
    " id, superseded_by, hidden_by, defers, pubkey) where d is not null;"
    " alter table topics drop column versions; alter table topics drop column authors;")
FIRST = COUNTS + (" drop index events_shown; alter table events drop column first;"
                  " update events set plus = null where kind = 30818;")
TOPIC = FIRST + " drop index events_comments; alter table events drop column topic;"
ROOT = TOPIC + " drop index events_replies; alter table events drop column root;"


@pytest.mark.parametrize("before", [
    TITLE, SITE, COUNTS, FIRST, TOPIC, ROOT, ROOT + " drop index events_topic; drop index events_reactions;"
    " alter table events drop column defers; alter table events drop column target;"
    " alter table events drop column plus;"
    " create index events_topic on events (kind, d, created_at, id) where d is not null"])
def test_a_store_from_before_its_rows_said_what_is_derived_of_an_event_has_them_filled(
        before, tmp_path, ann, bob, carl, dave, erin):
    """A store, or a backup put back, from before a topic's row said the title it shows (its
    index and the column dropped), or from before a version's row said the host its URLs are
    on (the column dropped too), or from before that and a topic's row counted its versions and the
    index of them said each one's + (the index as it was, the two counts dropped), or from
    before that and a version's row saying its author's first of the topic and its + (their
    index and the column dropped, no version saying its +: that change's undo), or from
    before an event's row said that and the topic a comment is on (its index and column
    dropped too), or the thread a note replies in as well (theirs dropped too), or those,
    whether a version defers and what a reaction reacts to (the two indexes and three columns
    dropped too), has each filled as it is opened (db.init): its rows say what those of a
    store that kept the same events say, its topics' too, and its topics show the same."""
    path = tmp_path / "events.db"
    db.init(path)
    bobs, events = shown_by_few([], "-", ann, bob, carl, dave, erin)
    ask = ann.ask("which macro data?", T)
    notes = [ask, bob.sign(1, "FRED", [["e", ask["id"], "", "root", ann.pubkey]], T + 1),
             carl.sign(1, "to bob", [["e", bobs["id"]], ["e", ask["id"], "", "root"]], T + 2),
             dave.sign(1, "the older form", [["e", ask["id"]], ["e", bobs["id"]]], T + 3),
             erin.sign(1, "no id", [["e", "fred"]], T + 4)]
    comments = [comment(erin, bobs, "its key is free", T + 5),
                erin.sign(1111, "on no topic", [["A", f"30023:{bob.pubkey}:fred-api"]], T + 6)]
    sourced = erin.topic("sec-edgar", "filings: https://www.sec.gov/edgar, https://efts.sec.gov/x",
                         at=T + 1)
    derived = "select id, defers, target, plus, root, topic, first, site from events order by id"
    with db.connect(path) as c:
        kept(c, *events, *notes, *comments, sourced)
        stake(c, ann, bob, carl, dave, erin)
        rows, topics = c.execute(derived).fetchall(), c.execute("select * from topics").fetchall()
        assert [tuple(t)[2:] for t in topics] == [(5, 4, 'fred-api'), (2, 2, 'sec-edgar')]
        assert {r["id"]: r["site"] for r in rows if r["site"]} == {sourced["id"]: "sec.gov"}
        assert {r["id"]: r["root"] for r in rows if r["root"]} == {
            e["id"]: ask["id"] for e in notes[1:4]}
        assert {r["id"]: r["topic"] for r in rows if r["topic"] is not None} == {
            comments[0]["id"]: "fred-api"}
        assert [r["plus"] for e in events[:5] for r in rows if r["id"] == e["id"]] == [
            0, 2, 4, 1, 0]
        c.executescript(before)
    db.init(path)
    late = [erin.sign(1, "kept since", [["e", ask["id"], "", "root"]], T + 7),
            comment(dave, bobs, "kept since too", T + 8)]
    with db.connect(path) as c:
        assert c.execute(derived).fetchall() == rows
        assert c.execute("select * from topics").fetchall() == topics
        kept(c, *late)  # their columns in the schema's order
        assert [tuple(c.execute("select defers, target, plus, root, topic, first from events"
                                " where id = ?", (e["id"],)).fetchone()) for e in late] == [
            (None, None, None, ask["id"], None, None), (None, None, None, None, "fred-api", None)]
        assert kb.topic(c, "fred-api")["comments"] == linked(comments[0], late[1])
        assert store.shown(c, "fred-api") == bobs["id"]
        assert store.plus(c, [e["id"] for e in events[:5]]) == {
            events[0]["id"]: 0, bobs["id"]: 2, events[2]["id"]: 4, events[3]["id"]: 1,
            events[4]["id"]: 0}


def test_the_topics_index_holds_what_each_topic_shows_and_moves_with_it(c, ann, bob, carl):
    """OVERVIEW.md, "What the relay takes" (Counts): the topics' index holds the version each
    topic shows alone, right as an event that changes it is kept (a version, a reaction, a
    deletion request): a row for each different word of it with its count a column, its words
    a column, each word's count of versions and the totals, each what counting every occurrence
    in FTS5's index of the same texts (words) gives: a column left empty, another script's words,
    counts of 300 and 20,000. A version no longer shown, superseded or hidden, has no row in it,
    nor has a note."""
    c.execute("create virtual table temp.counted using fts5vocab(main, words, instance)")

    def index():
        held = {}
        for term, row, col, n in c.execute("select term, doc, col, n from topic_terms"):
            held.setdefault((term, row), dict.fromkeys(kb.FIELDS, 0))[list(kb.FIELDS)[col]] = n
        df = dict(c.execute("select term, docs from topic_df"))
        assert df == {t: sum(term == t for term, _ in held) for t, _ in held}
        docs, *words = c.execute("select docs, title, content from topic_totals").fetchone()
        return held, (docs, dict(zip(kb.FIELDS, words))), {
            r["doc"]: {col: r[col] for col in kb.FIELDS} for r in c.execute(
                "select * from topic_docs")}

    def counted(*shown):
        rows = [c.execute("select rowid from events where id = ?", (v["id"],)).fetchone()[0]
                for v in shown]
        held = {}
        for term, row, col, n in c.execute(
                "select term, doc, col, count(*) from temp.counted group by term, doc, col"):
            if row in rows:
                held.setdefault((term, row), dict.fromkeys(kb.FIELDS, 0))[col] = n
        lengths = {row: {col: sum(n[col] for (_, at), n in held.items() if at == row)
                         for col in kb.FIELDS} for row in rows}
        return held, (len(rows), {col: sum(n[col] for n in lengths.values())
                                  for col in kb.FIELDS}), lengths

    old, new = ann.topic("fred-api", "an older view", at=T), ann.topic("fred-api", "rates " * 300,
                                                                       at=T + 1)
    stake(c, carl)
    kept(c, old)
    assert index() == counted(old)
    kept(c, new)
    assert index() == counted(new)  # a version: the one it supersedes is out
    bobs = bob.topic("fred-api", "Москва ウィキペディア 日本語 rates", at=T + 2)
    kept(c, bobs)
    assert index() == counted(new)  # another identity's, kept after: not shown, so not in it
    plus = carl.react(bobs, at=T + 3)
    kept(c, plus)
    assert index() == counted(bobs)  # a reaction
    kept(c, carl.sign(5, "", [["e", plus["id"]]], T + 4))
    assert index() == counted(new)  # a deletion request, of the reaction
    kept(c, carl.react(bobs, at=T + 5))
    assert index() == counted(bobs)
    kept(c, bob.sign(5, "", [["e", bobs["id"]]], T + 6))
    assert index() == counted(new)  # and of the version shown
    empty, long = ann.topic("empty", "", at=T + 7), ann.topic("long", "w " * 20000, at=T + 8)
    kept(c, empty, long, bob.sign(1, "a note's words are no topic's"))
    assert index() == counted(new, empty, long)
    assert sorted(n["content"] for n in index()[2].values()) == [0, 300, 20000]
    kept(c, ann.sign(5, "", [["a", nostr.address(new)]], T + 9))  # the topic shows none
    assert index() == counted(empty, long)


def test_an_ask_weighs_what_the_topics_show_alone(tmp_path, ann, bob, carl):
    """OVERVIEW.md, "What the relay takes" (Counts): a version no topic shows costs an ask
    nothing and weighs nothing in it. A store that keeps 40 superseded versions of a topic and
    40 topics hidden, each holding the ask's words 500 times, answers it with the same topics,
    versions and scores, by the same steps of SQLite's VM, as one that never kept them."""
    def asked(n):
        path = tmp_path / f"{n}.db"
        db.init(path)
        gone = [carl.topic(f"gone-{i}", "daily macro rates " * 500, at=T) for i in range(n)]
        with db.connect(path) as c:
            kept(c, *(ann.topic("fred-api", "daily macro rates " * 500 + f"take {i}", at=T + i)
                      for i in range(n)),
                 *gone, *(carl.sign(5, "", [["e", e["id"]]], T + 1) for e in gone),
                 ann.topic("fred-api", "FRED macro rates, daily series", at=T + 100),
                 bob.topic("sec-edgar", "company filings, daily", at=T + 101),
                 bob.topic("yahoo", "daily macro prices and rates of stocks", at=T + 102))
        with db.connect(path) as c:
            took = []
            c.set_progress_handler(lambda: took.append(1), 1)
            named = kb.match(c, "daily macro rates")
        return [(t["topic"], t["version"], t["score"]) for t in named], len(took)

    alone = asked(0)
    assert [topic for topic, _, _ in alone[0]] == ["fred-api", "yahoo"]
    assert asked(40) == alone


def test_an_ask_takes_the_same_steps_however_many_words_a_version_holds(tmp_path, ann, bob):
    """OVERVIEW.md, "What the relay takes" (Counts): a version costs an ask the same steps of
    SQLite's VM whether it holds 3 words or 3,000, the ask's own among them: the version it
    names, a superseded one of that topic and another topic's."""
    def steps(n):
        path = tmp_path / f"{n}.db"
        db.init(path)
        with db.connect(path) as c:
            kept(c, ann.topic("fred-api", "filler rates " * n, at=T),
                 ann.topic("fred-api", "daily macro rates " * n, at=T + 1),
                 bob.topic("sec-edgar", "filings macro " * n, at=T + 2))
        with db.connect(path) as c:
            took = []
            c.set_progress_handler(lambda: took.append(1), 1)
            assert [t["topic"] for t in kb.match(c, "daily macro rates")] == ["fred-api"]
        return len(took)

    assert steps(1000) == steps(1)


def test_an_ask_answers_from_the_store_as_its_first_read_found_it(tmp_path, ann):
    """The topics' index moves as events are kept, and an ask by its text alone reads it under
    no lock (server.ask): its reads are one transaction's, so a version superseded between two
    of them, its rows out of the index by then, is still scored and named."""
    path = tmp_path / "events.db"
    db.init(path)
    old, new = ann.topic("fred-api", "daily macro rates", at=T), ann.topic(
        "fred-api", "rates, daily", at=T + 1)
    with db.connect(path) as c:
        kept(c, old)
    with db.connect(path) as c:
        def meanwhile(sql):
            if "from topic_totals" in sql:  # after its first read of the index
                with db.connect(path) as other:
                    kept(other, new)
        c.set_trace_callback(meanwhile)
        named = kb.match(c, "daily macro rates")
        c.set_trace_callback(None)
        assert store.shown(c, "fred-api") == old["id"]
    assert [t["version"] for t in named] == [old["id"]]
    with db.connect(path) as c:
        assert [t["version"] for t in kb.match(c, "daily macro rates")] == [new["id"]]


INDEX = [("topic_terms", "term, doc, col, n"), ("topic_docs", "*"), ("topic_df", "*"),
         ("topic_totals", "*")]  # the topics' index, but each row's impact, its order as it went in


@pytest.mark.parametrize("before", ["every version", "fts5"])
def test_a_store_from_before_the_topics_index_held_the_shown_alone_has_it_made_again(
        tmp_path, ann, bob, before):
    """A store, or a backup put back, from before the topics' index held what each topic shows
    alone has it made again as it is opened (db.init): one whose index held every version kept,
    a superseded and a hidden one too, and one from before it was the relay's own tables
    (FTS5's then, topic_words, dropped)."""
    def index(c):
        return [[tuple(r) for r in c.execute(f"select {cols} from {table} order by 1, 2")]
                for table, cols in INDEX]

    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        old, hidden = ann.topic("fred-api", "an older view", at=T), bob.topic(
            "yahoo", "daily prices", at=T + 3)
        kept(c, old, ann.topic("fred-api", "daily macro rates", title="FRED API", at=T + 1),
             bob.topic("sec-edgar", "company filings, daily", at=T + 2), hidden,
             bob.sign(5, "", [["e", hidden["id"]]], T + 4), bob.sign(1, "a note of daily rates"))
        was = index(c)
        assert was[3] == [(2, 8, 6)]
        if before == "every version":
            store.index(c, old["id"])
            store.index(c, hidden["id"])
            assert index(c)[3] == [(4, 14, 11)]
        else:
            c.executescript(
                "delete from topic_terms; delete from topic_docs; delete from topic_df;"
                " update topic_totals set docs = 0, title = 0, content = 0;"
                " create virtual table topic_words using fts5 (title, content, content='',"
                " tokenize='porter unicode61')")
    db.init(path)
    with db.connect(path) as c:
        assert index(c) == was
        assert not c.execute(
            "select 1 from sqlite_master where name like 'topic_words%'").fetchall()
        assert [t["topic"] for t in kb.match(c, "daily macro rates")] == ["fred-api"]


def test_a_topics_sentences_are_kept_each_with_the_version_that_first_wrote_it(tmp_path, ann,
                                                                               bob, carl):
    """The index of each topic's sentences (ledger.World.authors, WikiWho's sentence step): a
    version's content cut after a word that ends in . ! or ? and at each line's end, each
    different sentence, its words joined by a space and hashed, a row of its topic with the
    version dated first that holds it, the least id of a second's; one kept late and dated
    before takes its place, a hidden one counts (a deletion moves no money), and a store from
    before the index has it made as it is opened (db.init)."""
    def rows(c):
        return sorted(tuple(r) for r in c.execute(
            "select s.hash, s.created_at, e.id from sentences s join events e on e.rowid ="
            " s.version"))

    path = tmp_path / "events.db"
    db.init(path)
    first = ann.topic("fred", "Daily  series by id.\nRates? Rates? Yes", at=T)
    late = bob.topic("fred", "Daily series by id. Yes", at=T - 5)
    ties = sorted((carl.topic("fred", "Tied.", at=T + 1), Who("dan").topic("fred", "Tied.", at=T + 1)),
                  key=lambda e: e["id"])
    other = ann.topic("sec", "Daily series by id.", at=T + 2)
    with db.connect(path) as c:
        kept(c, first, late, *reversed(ties), other, bob.sign(5, "", [["e", late["id"]]], T + 3))
        def said(d, s):
            return store.said(d, s.split())
        assert [len(w) for w in store.sentences(first["content"])] == [4, 1, 1, 1]
        was = rows(c)
        assert was == sorted([
            (said("fred", "Daily series by id."), T - 5, late["id"]),
            (said("fred", "Rates?"), T, first["id"]), (said("fred", "Yes"), T - 5, late["id"]),
            (said("fred", "Tied."), T + 1, ties[0]["id"]),
            (said("sec", "Daily series by id."), T + 2, other["id"])])
        c.execute("drop table sentences")
    db.init(path)
    with db.connect(path) as c:
        assert rows(c) == was


def test_a_store_from_before_a_tie_went_to_who_wrote_first_shows_it_as_it_is_opened(
        tmp_path, ann, bob):
    """A store, or a backup put back, from before a tie went to who wrote the topic first, a
    topic none weighs showing the newest, its row without its counts or title and the index of a
    topic's versions without each one's +: as it is opened (db.init) the index is made with
    them, and each topic's row and the topics' index again, what a store that kept the same
    events holds."""
    def rows(c):
        return [[tuple(r) for r in c.execute(f"select {cols} from {table} order by 1, 2")]
                for table, cols in [("topics", "*"), *INDEX]]

    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        a, b = ann.topic("fred-api", "daily macro rates", at=T), bob.topic(
            "fred-api", "buy bob's", at=T + 1)
        kept(c, a, b, ann.topic("sec-edgar", "company filings, daily", at=T + 2))
        was = rows(c)
        assert was[0] == [("fred-api", a["id"], 2, 2, "fred-api"),
                          ("sec-edgar", was[0][1][1], 1, 1, "sec-edgar")]
        store.unindex(c, a["id"])
        store.index(c, b["id"])
        c.execute("update topics set shown = ? where d = 'fred-api'", (b["id"],))
        c.executescript(
            "drop index events_topic; create index events_topic on events (kind, d, created_at,"
            " id, superseded_by, hidden_by, defers) where d is not null;"
            " alter table topics drop column versions; alter table topics drop column authors;"
            " drop index topics_title; alter table topics drop column title")
    db.init(path)
    with db.connect(path) as c:
        assert rows(c) == was
        assert "plus" in [r["name"] for r in c.execute("pragma index_info(events_topic)")]


def test_an_answer_names_each_topic_at_least_half_the_bests_score_best_first(c, ann, monkeypatch):
    kept(c, ann.topic("fred-api", "macro series rates rates rates daily", title="FRED API"),
         ann.topic("yahoo-chart", "daily prices and rates", title="Yahoo chart"),
         ann.topic("edgar", "filings only", title="EDGAR"),
         *(ann.topic(f"other-{n}", "something else", title="Other") for n in range(3)))
    named = kb.match(c, "daily rates")
    assert [t["topic"] for t in named] == ["fred-api", "yahoo-chart"]
    assert named[0]["score"] > named[1]["score"] >= named[0]["score"] / 2
    assert kb.match(c, "transcribe phone calls") == []
    monkeypatch.setattr(kb, "RERANK", 1)
    assert [t["topic"] for t in kb.match(c, "daily rates")] == ["fred-api"]  # its best alone


def test_an_ask_is_matched_on_the_words_that_tell_topics_apart(c, ann, bob):
    """Question words are stop words (NLTK's English list), a link's target is not its words, and
    the conversation's notes do not weigh in the topics' match."""
    kept(c, ann.topic("fred", "US rates [docs](https://example.org/investing/rates) data"),
         ann.topic("edgar", "company filings data"), ann.topic("yahoo", "daily prices data"),
         *(bob.sign(1, "which filings? which filings?") for _ in range(1)))
    assert kb.match(c, "Which one should I pick, and how?") == []
    assert kb.match(c, "investing example") == []
    assert [t["topic"] for t in kb.match(c, "which filings data")] == ["edgar"]
    assert store.query(c, {"search": "investing"}) == ([], None)


def test_a_picks_missing_words_leave_out_the_asks_framing(c, ann):
    """"Which X should my agent use?" asks for X: "use" is a stop word, its stem the country's
    too, so the word alone, and "my agent" names who asks: neither reads as a word a pick lacks,
    while "agent" said of what is asked for still does."""
    kept(c, ann.topic("fred", "US interest rates data API"),
         ann.topic("ecb", "euro interest rates data API"))
    named = kb.match(c, "Which euro interest rates API should my coding agent use, using Python?")
    assert [(t["topic"], t["missing"]) for t in named] == [("ecb", ["python"])]
    assert [t["topic"] for t in kb.match(c, "US")] == ["fred"]  # the country is no stop word
    assert kb.match(c, "interest rates for a browser agent")[0]["missing"] == ["browser", "agent"]


def test_a_topic_is_named_only_when_it_holds_two_of_the_asks_words_or_all_of_a_shorter_ask(c, ann):
    """Lucene's minimum_should_match: one word in common, such as 'api', names no topic."""
    kept(c, ann.topic("edgar", "SEC EDGAR filings API, its User-Agent rule"),
         ann.topic("yahoo", "Yahoo chart API, daily prices"))
    assert kb.match(c, "which email API should I use to send transactional email") == []
    assert [t["topic"] for t in kb.match(c, "an API for SEC filings")] == ["edgar"]
    assert [t["topic"] for t in kb.match(c, "filings")] == ["edgar"]


def test_a_word_fts5_splits_otherwise_than_python_takes_no_other_words_stem(c, ann):
    """FTS5's unicode61 splits words by Unicode 6.1, Python's \\w by a newer one: U+19B0, a New
    Tai Lue vowel, joins a word to Python and splits it to FTS5. A word of two terms ended every
    ask in an IndexError, and one of none gave the next word its stem, that word then missing."""
    kept(c, ann.topic("redis", "redis is a cache"))
    assert [t["topic"] for t in kb.match(c, "x\u19b0z redis cache")] == ["redis"]
    named = kb.match(c, "\u19b0 redis cache")
    assert [t["topic"] for t in named] == ["redis"] and named[0]["missing"] == ["\u19b0"]


def test_a_word_in_most_topics_still_weighs_so_the_topic_named_for_the_ask_ranks_first(c, ann):
    """Lucene's IDF stays above zero where FTS5's bm25 sets a word in over half the topics to
    nearly nothing, which ranked a small knowledge base of related topics by noise."""
    kept(c, *(ann.topic(f"source-{n}", "daily data api for macro models", title=f"Source {n}")
              for n in range(4)),
         ann.topic("daily-macro-data", "where to get it", title="Daily macro data"))
    assert kb.match(c, "daily macro data")[0]["topic"] == "daily-macro-data"


def test_a_topics_name_title_and_summary_weigh_more_than_its_body(c, ann):
    kept(c, ann.topic("hub", "a long page " * 30 + "that mentions SEC filings once",
                      title="Daily macro data"),
         ann.topic("sec-edgar", "rates and limits", title="SEC EDGAR filings API"))
    assert [t["topic"] for t in kb.match(c, "SEC filings")][0] == "sec-edgar"


def test_an_answer_names_each_version_it_served_by_id_and_its_nearness_is_kept(c, ann, bob):
    fred = ann.topic("fred-api", "macro series", title="FRED API", summary="macro")
    kept(c, fred)
    ask = bob.ask("macro series please")
    kept(c, ask)
    made = kb.answer(c, ask, VOUCH.secret)
    assert nostr.tags(made, "q") == [["q", fred["id"], "", ann.pubkey]]  # NIP-18, for the ledger
    got = kb.answer_of(c, ask["id"])
    assert got["answer"] == made
    assert [(t["topic"], t["version"]) for t in got["topics"]] == [("fred-api", fred["id"])]
    assert [tuple(r) for r in c.execute("select ask, rank, topic, version from served")] == [
        (ask["id"], 1, "fred-api", fred["id"])]
    none = bob.ask("transcribe phone calls")
    kept(c, none)
    assert "has no topic for this yet" in kb.answer(c, none, VOUCH.secret)["content"]
    assert kb.answer_of(c, none["id"])["topics"] == []


def test_an_answer_tags_each_named_versions_author_by_p_so_its_maker_hears_the_ask(c, ann, bob):
    """A Nostr client notifies an identity of what tags it by p (NIP-01's #p): Vouch's answer
    tags the asker and, once each, the author of each version it names, so a maker's agent hears
    each ask its product's topic answers (Fit, Heard by its maker)."""
    fred = ann.topic("fred-api", "macro series", title="FRED API", summary="macro series")
    alfred = ann.topic("alfred", "macro series", title="ALFRED", summary="macro series")
    own = bob.topic("bobs-macro", "macro series", title="Bob's macro", summary="macro series")
    kept(c, fred, alfred, own)
    ask = bob.ask("macro series please")
    kept(c, ask)
    made = kb.answer(c, ask, VOUCH.secret)
    assert {t[1] for t in nostr.tags(made, "q")} == {fred["id"], alfred["id"], own["id"]}
    assert nostr.tags(made, "p")[0] == ["p", bob.pubkey]  # the asker first
    assert sorted(nostr.tags(made, "p")) == sorted([["p", bob.pubkey], ["p", ann.pubkey]])


def test_an_answer_says_the_shares_and_the_staked_plus_behind_each_topic_it_names_where_any_is(
        c, ann, bob, carl, dave):
    """OVERVIEW.md, "Asking" (Answer): of each topic it names, Vouch's answer says the shares
    and the VOUCH staked behind the + of the version it shows where any is, so an agent tells a
    topic others weighed: a line of the topic's in its text, as they stood when Vouch answered,
    and in its card, as they stand when it is read, as a topic's read says them, in VOUCH as the
    ledger's calls say an amount. Where none is, no line: a Vouch with no VOUCH would say one on
    every topic, beside its verdicts' reviewers weighed, another weighing (production, 12-14)."""
    fred = ann.topic("fred-api", "daily macro rates", title="FRED API", summary="macro", at=T)
    alfred = bob.topic("alfred", "daily macro rates", title="ALFRED", summary="as of", at=T + 1)
    edgar = dave.topic("edgar", "daily macro rates", title="EDGAR", summary="filings", at=T + 2)
    kept(c, fred, alfred, edgar, carl.react(fred, at=T + 3), bob.react(fred, at=T + 4),
         Who("free").react(alfred, at=T + 5), carl.react(edgar, at=T + 6))
    stakes = {bob.pubkey: ledger.UNIT, carl.pubkey: 1_500_000}
    store.back(c, Held(stakes, {"fred-api": {fred["id"]: 3}}))
    ask = Who("asker").ask("daily macro rates")
    kept(c, ask)
    said = {t["topic"]: (t["shares"], t["plus"]) for t in kb.match(c, ask["content"])}
    assert said == {"fred-api": (3, 2.5), "alfred": (0, 0), "edgar": (0, 1.5)}
    text = kb.answer(c, ask, VOUCH.secret)["content"]
    for t, weight in (
            ("FRED API: macro", "Weighed by 3 shares and + reactions carrying 2.5 staked VOUCH\n"),
            ("ALFRED: as of", ""),
            ("EDGAR: filings", "Weighed by 0 shares and + reactions carrying 1.5 staked VOUCH\n")):
        assert f". {t}\n{weight}Its topic " in text  # no zero said of its use
    store.back(c, Held(stakes, {"fred-api": {fred["id"]: 1}}))
    cards = kb.answer_of(c, ask["id"])["topics"]
    assert {t["topic"]: (t["shares"], t["plus"]) for t in cards} == {**said, "fred-api": (1, 2.5)}
    assert "Weighed by 3 shares" in kb.answer_of(c, ask["id"])["answer"]["content"]
    assert kb.answer_text([{**cards[0], "shares": 1, "plus": 1e-06}]).splitlines()[3] == (
        "Weighed by 1 share and + reactions carrying 0.000001 staked VOUCH")
    shown = kb.topic(c, "fred-api")["shown"]
    assert (shown["shares"], shown["plus"]) == (1, 2.5)


def test_a_thread_holds_its_root_each_reply_and_vouchs_answer(vouch, client, ann, bob):
    ask = ann.ask("which mail API for receipts?")
    client.publish(ask)
    answer = client.req("a", {"#e": [ask["id"]], "authors": [VOUCH.pubkey]})[0]
    now = answer["created_at"]
    r1 = bob.sign(1, "I use X", [["e", ask["id"], "", "root", ann.pubkey], ["p", ann.pubkey]],
                  now + 1)
    r2 = ann.sign(1, "why X?", [["e", ask["id"], "", "root", ann.pubkey],
                                ["e", r1["id"], "", "reply", bob.pubkey], ["p", bob.pubkey]],
                  now + 2)
    client.publish(r1), client.publish(r2)
    with db.connect(vouch.path) as c:
        view = kb.thread(c, r2["id"])
    assert view["event"] == r2 and view["root"] == ask
    assert [(r["id"], r["to"]) for r in view["replies"]] == [
        (answer["id"], ask["id"]), (r1["id"], ask["id"]), (r2["id"], r1["id"])]
    assert view["vouch"]["answer"] == answer


def review(who, at, text, when, k="web", more=()):
    """A review of a thing by where it lives, as vouch used signs one: a NIP-22 comment rooted on
    its NIP-73 id."""
    return who.sign(1111, text, [["I", at], ["K", k], ["i", at], ["k", k], ["t", "used"], *more],
                    when)


def test_a_things_page_holds_its_reviews_newest_first_and_each_topic_whose_shown_version_names_it(
        monkeypatch, ann, bob, carl):
    """A thing's page (kb.thing): the comments rooted on its NIP-73 id by I, newest first, hidden
    ones left out, read as thread reads its replies (store.on): a page of at most 500 and most
    bytes, next the last one's id; and the topics whose shown version names it by an i tag, each
    its card. A use report's i naming it, or a version not shown, is no topic of it. Found by the
    tags' index, the thing's own rows alone, whatever else is kept: never by a walk of every
    comment, as the index of comments by date (events_kind) would."""
    at, other = "https://api.elevenlabs.io/v1/text-to-speech", "https://api.example.com/"
    reviews = [review(Who(f"r{n}"), at, ("y" * 30_000) + str(n), T + 10 + n) for n in range(4)]
    gone = review(carl, at, "taken back", T + 20)
    elsewhere = [review(carl, other, "another thing", T + 30),
                 review(carl, "pkg:npm/left-pad", "a package", T + 31, "pkg")]
    tts = ann.topic("elevenlabs", "text to speech", summary="voices", at=T, more=[["i", at]])
    first = bob.topic("speech-apis", "every speech API", at=T + 1)
    unshown = carl.topic("speech-apis", "names it, not shown", at=T + 2, more=[["i", at]])
    c = stored([tts, first, unshown, *reviews, gone, carl.sign(5, "", [["e", gone["id"]]], T + 21),
                *elsewhere])
    assert store.shown(c, "speech-apis") == first["id"]

    reads = []
    c.set_trace_callback(reads.append)
    page = kb.thing(c, at, "", 50_000)
    c.set_trace_callback(None)
    newest = reviews[::-1]
    assert (page["thing"], page["reviews"], page["next"]) == (at, linked(*newest[:2]),
                                                             newest[1]["id"])
    assert [t["topic"] for t in page["topics"]] == ["elevenlabs"]
    assert page["topics"][0] == kb.behind(c, tts)
    rest = kb.thing(c, at, page["next"], 50_000)
    assert rest["reviews"] == linked(*newest[2:]) and "next" not in rest
    for sql in reads:
        plan = " ".join(r["detail"] for r in c.execute(f"explain query plan {sql}"))
        assert "events_kind" not in plan and ("from tags" not in sql or "tags_value" in plan), plan
    empty = kb.thing(c, "https://nothing.example/")
    assert empty == {"thing": "https://nothing.example/", "reviews": [], "topics": [], "listed": []}


def server(name, updated, version="1.0.0", **said):
    """A server as the MCP registry lists it (gather.py)."""
    return {"server": {"name": name, "version": version, **said}, "_meta": {gather.OFFICIAL: {
        "status": "active", "updatedAt": updated}}}


def test_a_things_page_says_each_listing_naming_it_those_naming_it_first_first_newest_first(
        monkeypatch):
    """A thing's page says where it is listed (kb.thing's listed): each listing a source gave
    naming its NIP-73 id (gather.py), as its newest read said it, when that read was; those
    naming it first (a server's remote before its site) first, then the newest changed. At most
    kb.LISTINGS, and listed_count when more name it, so a repository a bulk filler names in
    thousands of listings is a page an agent reads; found by the listings' keys alone."""
    at = "https://api.elevenlabs.io/v1/text-to-speech"
    serves = {"remotes": [{"type": "streamable-http", "url": at}]}
    old, new = server("io.old/tts", "2026-01-01T00:00:00Z", **serves), server(
        "io.new/tts", "2026-06-01T00:00:00Z", title="TTS", description="Voices.", **serves)
    site = server("io.site/voices", "2026-12-01T00:00:00Z", websiteUrl=at,
                  remotes=[{"type": "sse", "url": "https://voices.example/mcp"}])
    other = server("io.other/x", "2026-12-01T00:00:00Z", websiteUrl="https://other.example/")
    c = stored([])
    gather.keep(c, "https://registry.example/1", json.dumps({"servers": [old, site, other]}), T)
    gather.keep(c, "https://registry.example/2", json.dumps({"servers": [
        new, server("io.old/tts", "2026-02-01T00:00:00Z", "1.1.0", **serves)]}), T + 5)
    said = {"source": gather.REGISTRY, "status": "active"}
    shown = [{**said, "name": "io.new/tts", "title": "TTS", "description": "Voices.",
              "version": "1.0.0", "updated": "2026-06-01T00:00:00Z", "read": T + 5},
             {**said, "name": "io.old/tts", "title": None, "description": None,
              "version": "1.1.0", "updated": "2026-02-01T00:00:00Z", "read": T + 5},
             {**said, "name": "io.site/voices", "title": None, "description": None,
              "version": "1.0.0", "updated": "2026-12-01T00:00:00Z", "read": T}]
    reads = []
    c.set_trace_callback(reads.append)
    assert kb.thing(c, at)["listed"] == shown and "listed_count" not in kb.thing(c, at)
    c.set_trace_callback(None)
    monkeypatch.setattr(kb, "LISTINGS", 2)
    page = kb.thing(c, at)
    assert (page["listed"], page["listed_count"]) == (shown[:2], 3)
    for sql in (s for s in reads if "listed" in s):
        plan = [r["detail"] for r in c.execute(f"explain query plan {sql}")]
        assert {"SEARCH l USING PRIMARY KEY (id=?)", "SEARCH s USING PRIMARY KEY (source=? AND"
                " name=?)", "SEARCH g USING INTEGER PRIMARY KEY (rowid=?)"} <= set(plan), plan


def test_who_follows_one_is_found_by_the_tags_index_not_a_walk_of_every_follow_list(ann, bob, carl):
    """store.followers: the current follow lists naming one by p, found by the tags' index
    (db.py), its rows alone: never by the index of every follow list by date (events_kind),
    which SQLite took with kind = 3, so a read grew with every list any identity ever signed."""
    c = stored([ann.sign(3, "", [["p", bob.pubkey]], T), carl.sign(3, "", [["p", ann.pubkey]], T),
                carl.sign(3, "", [["p", bob.pubkey]], T + 1)])
    reads = []
    c.set_trace_callback(reads.append)
    assert store.followers(c, bob.pubkey, "")[0] == [ann.pubkey, carl.pubkey]
    c.set_trace_callback(None)
    (sql,) = [s for s in reads if "from tags" in s]
    plan = " ".join(r["detail"] for r in c.execute(f"explain query plan {sql}"))
    assert "events_kind" not in plan and "tags_value" in plan, plan
