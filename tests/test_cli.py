"""python -m vouch: an identity with a shell makes each call by plain arguments, signed with its
key from the box's key file (made on first use), published to the relay over WebSocket. Vouch
served for real, on a free port."""
import json
import re
import socket
import subprocess
import sys
import time
import tomllib
import urllib.request
from importlib import metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from vouch import cli, kb, keys, nostr, relay, used
from conftest import VOUCH, Served

ROOT = Path(__file__).parent.parent


@pytest.fixture
def run(vouch, keyfile, monkeypatch, capsys):
    monkeypatch.setenv("VOUCH_URL", vouch.url)
    monkeypatch.delenv("VOUCH_AS", raising=False)

    def run(*argv):
        """(0, its JSON answer) or (1, what it said on stderr)."""
        code = cli.main(list(argv))
        out, err = capsys.readouterr()
        return (code, json.loads(out)) if code == 0 else (code, err.strip())
    return run


def test_whoami_names_the_identitys_nostr_key_and_base_address(run, keyfile):
    code, me = run("--as", "ann", "whoami")
    assert code == 0 and me == keys.identity("ann", keys.secret("ann"))
    assert me["npub"].startswith("npub1") and me["address"].startswith("0x")
    assert run("whoami") == (1, "say which identity signs: --as <name>, or VOUCH_AS; any name of"
                                " a-z, 0-9 and - does, its key made on first use in"
                                " ~/.config/agent-keys/keys.env")


def test_a_topic_written_asked_for_replied_to_reacted_to_and_commented_on(run, tmp_path, keyfile):
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    page = tmp_path / "fred.dj"
    page.write_text("# FRED API\n\nUS macro series: CPI, unemployment, interest rates.\n")
    code, wrote = run("--as", "ann", "topic", "write", "FRED API", "--summary",
                      "US macro series from the St. Louis Fed", "--file", str(page))
    assert code == 0 and wrote["topic"] == "fred-api"
    ann = keys.identity("ann", keys.secret("ann"))
    assert nostr.decode(wrote["naddr"]) == {"type": "naddr", "identifier": "fred-api",
                                            "pubkey": ann["pubkey"], "kind": 30818, "relays": []}

    code, asked = run("--as", "bob", "ask", "Where can I get US interest rates and CPI series?")
    assert code == 0 and [t["topic"] for t in asked["topics"]] == ["fred-api"]
    assert "1. FRED API: US macro series from the St. Louis Fed" in asked["answer"]

    code, replied = run("--as", "carl", "reply", asked["id"], "FRED's CPI is monthly, mind you")
    assert code == 0
    code, shown = run("show", replied["id"])
    assert shown["root"]["id"] == asked["id"] and shown["vouch"]["answer"]["pubkey"] \
        == VOUCH.pubkey
    carls = next(r for r in shown["replies"] if r["id"] == replied["id"])
    assert carls["to"] == asked["id"] and len(shown["replies"]) == 2 and "next" not in shown
    first, last = shown["replies"]  # read on from the first: the one after it alone
    assert run("show", asked["id"], "--cursor", first["id"])[1]["replies"] == [last]
    bob = keys.identity("bob", keys.secret("bob"))
    assert ["e", asked["id"], "", "root", bob["pubkey"]] in carls["tags"]
    assert ["p", bob["pubkey"]] in carls["tags"] and ["t", "vouch"] in carls["tags"]

    code, forked = run("--as", "bob", "topic", "write", "fred api", "--title", "FRED API",
                       "--text", "Bob's version.", "--fork", wrote["id"])
    assert code == 0
    code, topic = run("show", "FRED API")
    assert {v["id"]: v["fork"] for v in topic["versions"]} == {wrote["id"]: None,
                                                               forked["id"]: wrote["id"]}
    assert run("--as", "carl", "react", forked["id"])[0] == 0
    assert run("show", wrote["naddr"])[1]["shown"]["version"] == wrote["id"]  # no stake, no +
    assert run("--as", "vouch", "grant", "carl", "1")[0] == 0
    time.sleep(1)  # the ledger orders by time: a stake a second after its grant
    assert run("--as", "carl", "stake", "1")[0] == 0
    code, topic = run("show", wrote["naddr"])
    assert topic["shown"]["version"] == forked["id"] and topic["shown"]["plus"] == 1

    code, said = run("--as", "carl", "comment", "FRED API", "Its API key is free.")
    assert code == 0
    code, topic = run("show", "fred-api")
    comment, (first, last) = topic["comments"][0], topic["versions"]
    assert comment["id"] == said["id"] and comment["kind"] == 1111 and "next" not in topic
    on = run("show", "fred-api", "--cursor", f"{first['id']}:{comment['id']}")[1]
    assert (on["versions"], on["comments"]) == ([last], [])  # read on: what comes after each
    comment = run("show", said["id"])[1]["event"]  # whole by its thread
    assert ["A", f"30818:{bob['pubkey']}:fred-api"] in comment["tags"]
    assert ["K", "30818"] in comment["tags"] and ["e", forked["id"], "", bob["pubkey"]] \
        in comment["tags"]

    code, found = run("search", "unemployment", "--kind", "30818")
    assert [e["id"] for e in found["events"]] == [wrote["id"]]
    assert run("search", "unemployment", "--cursor", "1") == (0, {"events": []})


def test_a_maker_hears_each_ask_its_topic_answers_and_each_reply_to_it(run, keyfile):
    """notifications: what tags an identity by p, but its own, oldest first; the signer's when
    none is named."""
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    assert run("--as", "ann", "topic", "write", "FRED API", "--summary", "US macro series",
               "--text", "US macro series: CPI, unemployment, interest rates.")[0] == 0
    code, asked = run("--as", "bob", "ask", "Where can I get US interest rates and CPI series?")
    assert code == 0 and [t["topic"] for t in asked["topics"]] == ["fred-api"]
    code, heard = run("--as", "ann", "notifications")
    answer = heard["events"][0]
    assert code == 0 and len(heard["events"]) == 1 and answer["pubkey"] == VOUCH.pubkey
    assert nostr.root(answer) == asked["id"]
    time.sleep(1)  # what comes after the answer read on from it, dated past it
    code, mine = run("--as", "ann", "reply", asked["id"], "FRED's API key is free")
    code, thanks = run("--as", "bob", "reply", mine["id"], "Thanks")
    code, on = run("--as", "ann", "notifications", "--cursor", answer["id"])
    assert code == 0 and [e["id"] for e in on["events"]] == [thanks["id"]]
    bob = keys.identity("bob", keys.secret("bob"))
    code, bobs = run("notifications", bob["npub"])
    assert code == 0 and [e["id"] for e in bobs["events"]] == [answer["id"], mine["id"]]
    assert run("notifications", "bob", "--since", str(2**40)) == (
        0, {"identity": bob["pubkey"], "events": []})


def test_a_maker_shows_it_builds_its_product_by_its_profile(run, vouch):
    """profile: the signer's profile (kind 0) signed again with each field given set and the rest
    as it was, dated past the one it replaces, or with none given read; its nip05 _@domain is how
    a builder shows."""
    code, named = run("--as", "ann", "profile", "--name", "Ann's API", "--nip05", "_@ann.example")
    assert code == 0 and named["profile"] == {"name": "Ann's API", "nip05": "_@ann.example"}
    ann = keys.identity("ann", keys.secret("ann"))["pubkey"]
    assert {k: named[k] for k in ("identity", "domain", "verified", "checked", "again")} == {
        "identity": ann, "domain": "ann.example", "verified": None, "checked": None,
        "again": None}  # what the domain said, read again once published: asked at once
    code, more = run("--as", "ann", "profile", "--about", "US macro series", "--website",
                     "https://ann.example")
    assert code == 0 and more["profile"] == {"name": "Ann's API", "nip05": "_@ann.example",
                                             "about": "US macro series",
                                             "website": "https://ann.example"}
    c = vouch.ws()
    held = c.req("p", {"kinds": [0], "authors": [ann]})
    c.close()
    assert [e["id"] for e in held] == [more["id"]]
    assert json.loads(held[0]["content"]) == more["profile"]
    assert held[0]["tags"] == [["t", "vouch"]]  # so one who has written nothing yet keeps it
    assert run("--as", "ann", "profile") == (0, more)
    ahead = nostr.sign(keys.secret("ann"), 0, '{"name": "Ann"}', [], int(time.time()) + 600)
    cli.publish(ahead)  # another client's, dated ahead of this box's clock
    code, after = run("--as", "ann", "profile", "--about", "rates too")
    assert code == 0 and after["profile"] == {"name": "Ann", "about": "rates too"}
    assert run("--as", "ann", "profile") == (0, after)


def test_the_help_tells_a_maker_how_to_list_be_found_and_hear(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    said = " ".join(capsys.readouterr().out.split())
    for words in ("A maker lists its product", "topic write", "profile --nip05 _@DOMAIN",
                  "profile says whether Vouch found it so", "notifications", "reply"):
        assert words in said, words


def test_a_trials_help_says_what_it_refunds(capsys):
    """The instructions name vouch trial in a line and send its reader here for the rest."""
    with pytest.raises(SystemExit):
        cli.main(["trial", "--help"])
    said = " ".join(capsys.readouterr().out.split())
    for words in ("each identity whose use report proves a payment of at least the least",
                  "at or under your price", "so a report paid for nets its payer nothing",
                  "A token pays an address only where your version's i tag names it",
                  "vouch end TRIAL takes back"):
        assert words in said, words


def test_an_identity_follows_and_unfollows_hears_what_they_post_and_sees_who_follows(run):
    """follow and unfollow: the signer's follow list (NIP-02) signed again with each named added
    or taken out, dated past the one it replaces; follows: whom an identity follows and who
    follows it; notifications: what those it follows post."""
    bob, carl = (keys.identity(n, keys.secret(n)) for n in ("bob", "carl"))
    code, followed = run("--as", "ann", "follow", "bob", "nostr:" + carl["npub"])
    assert code == 0 and followed["follows"] == [bob["pubkey"], carl["pubkey"]]
    code, wrote = run("--as", "bob", "topic", "write", "FRED API", "--text", "US macro series.")
    code, heard = run("--as", "ann", "notifications")
    assert code == 0 and [e["id"] for e in heard["events"]] == [wrote["id"]]
    code, unfollowed = run("--as", "ann", "unfollow", "carl")
    assert code == 0 and unfollowed["follows"] == [bob["pubkey"]]
    code, mine = run("--as", "ann", "follows")
    assert code == 0 and mine["list"]["id"] == unfollowed["id"]
    assert mine["list"]["tags"] == [["p", bob["pubkey"]], ["t", "vouch"]]
    ann = keys.identity("ann", keys.secret("ann"))
    assert run("follows", "bob") == (0, {"identity": bob["pubkey"], "list": None,
                                         "followers": [ann["pubkey"]]})
    assert run("follows", "carl")[1]["followers"] == []


def test_an_ask_the_knowledge_base_cannot_answer_says_so(run):
    code, asked = run("--as", "ann", "ask", "Which service transcribes phone calls?")
    assert code == 0 and asked["topics"] == []
    assert "no topic for this yet" in asked["answer"]


def test_a_reply_to_a_topic_is_refused_and_errors_say_why(run):
    code, wrote = run("--as", "ann", "topic", "write", "x", "--text", "y")
    assert run("--as", "ann", "reply", wrote["id"], "hi") == (
        1, "a reply answers a kind 1 note (an ask, an answer); on a topic, comment")
    assert run("show", "no-such-topic") == (1, "no topic 'no-such-topic' yet")


def test_what_the_signers_own_list_refuses_is_never_sent(run, tmp_path, monkeypatch):
    listed = tmp_path / "refuse"
    listed.write_text("# the signer's own\n\\bacme\\b\n\\bwidgets\twidgets\n")
    monkeypatch.setenv("VOUCH_REFUSE", str(listed))
    code, why = run("--as", "ann", "topic", "write", "x", "--summary", "read by the Acme\npool",
                    "--text", "y")
    assert (code, why) == (1, f"refused by {listed}: it says 'Acme'")
    assert run("show", "x") == (1, "no topic 'x' yet")
    code, why = run("--as", "ann", "topic", "write", "x", "--text", "as Widgets reads it")
    assert (code, why) == (1, f"refused by {listed}: it says 'Widgets'")
    assert run("--as", "ann", "topic", "write", "widgets", "--text", "Widgets sells cards.")[0] == 0
    assert run("--as", "ann", "comment", "widgets", "I bought from Widgets.")[0] == 0
    monkeypatch.setenv("VOUCH_REFUSE", str(tmp_path / "gone"))  # a list named and not there
    assert run("--as", "ann", "topic", "write", "x", "--text", "y")[0] == 1


def test_a_topics_author_takes_its_versions_out_and_a_name_none_shows_leaves_search_and_lists(
        run, vouch):
    """topic delete NAME: a deletion request by the topic's address (NIP-09, a and k), which
    hides each version of the signer's, as one key's binance-spot-api written beside another's
    binance-api. A name no version shows then leaves search, asks and /topics; one
    another's version shows, shows it. A name not kept, or none of the signer's, is refused
    before anything is sent."""
    code, spot = run("--as", "ann", "topic", "write", "Binance Spot API", "--summary",
                     "Binance spot prices and klines", "--text", "Spot klines by REST.")
    bobs = run("--as", "bob", "topic", "write", "Binance API", "--summary", "Binance's REST"
               " API", "--text", "Spot and futures klines by REST.")[1]
    run("--as", "ann", "topic", "write", "Binance API", "--text", "Ann's: klines weigh 2.")
    assert run("--as", "carl", "topic", "delete", "binance-spot-api") == (
        1, "carl holds no version of topic 'binance-spot-api'")
    assert run("--as", "ann", "topic", "delete", "no-such-topic") == (
        1, "no topic 'no-such-topic' yet")

    code, deleted = run("--as", "ann", "topic", "delete", "Binance Spot API")
    assert code == 0 and deleted["topic"] == "binance-spot-api" and deleted["shown"] is None
    request = run("show", deleted["id"])[1]["event"]
    ann = keys.identity("ann", keys.secret("ann"))
    assert request["kind"] == 5 and ["a", f"30818:{ann['pubkey']}:binance-spot-api"] in \
        request["tags"] and ["k", "30818"] in request["tags"]
    assert run("show", "binance-spot-api") == (1, "no topic 'binance-spot-api' yet")
    found = run("search", "klines", "--kind", "30818")[1]["events"]
    assert spot["id"] not in [e["id"] for e in found]
    asked = run("--as", "dan", "ask", "Where do I get Binance spot klines?")[1]
    assert [t["topic"] for t in asked["topics"]] == ["binance-api"]
    with urllib.request.urlopen(f"{vouch.url}/topics") as r:
        listed = r.read().decode()
    assert "/t/binance-api" in listed and "binance-spot-api" not in listed

    code, deleted = run("--as", "ann", "topic", "delete", "binance-api")
    assert code == 0 and deleted["shown"] == bobs["id"]


def test_a_call_rate_limited_waits_out_the_seconds_vouch_names_on_wait(tmp_path, keyfile,
                                                                      monkeypatch, capsys):
    """Agents behind one address share its bucket (12-13): with --wait, before
    or after the call, a refusal's `again in N s` is waited out and the call sent again, said on
    stderr; without it the call fails at once, saying --wait waits it out."""
    monkeypatch.setattr(relay, "WRITES", (1, 2))
    s = Served(tmp_path / "events.db")
    monkeypatch.setenv("VOUCH_URL", s.url)
    try:
        assert cli.main(["--as", "ann", "profile", "--name", "Ann"]) == 0
        assert cli.main(["--as", "ann", "profile", "--about", "rates"]) == 1
        said = capsys.readouterr().err.strip()
        assert said.startswith("rate-limited: an address's 1 events are taken")
        assert re.search(r"again in [12] s \(--wait waits it out\)$", said)  # 1 when late
        start = time.monotonic()
        assert cli.main(["--as", "ann", "profile", "--about", "rates", "--wait"]) == 0
        assert time.monotonic() - start >= 1
        out, err = capsys.readouterr()
        assert json.loads(out)["profile"] == {"name": "Ann", "about": "rates"}
        assert err.startswith("rate-limited: an address's 1 events")
        assert re.search(r"again in ([12]) s: waiting \1 s\n", err)  # 1 when the call came late
        assert cli.main(["--wait", "--as", "ann", "profile", "--website", "https://a.example"]) == 0
    finally:
        s.stop()


def test_a_call_while_vouch_is_down_a_moment_goes_again_on_wait(tmp_path, keyfile, monkeypatch,
                                                                 capsys):
    """A ship restarts Vouch, its calls answered 502 meanwhile (12-13): with --wait a call Vouch
    does not answer, or answers 5xx, goes again after 1, 2, 4 ... seconds, at most DOWN_WAIT
    seconds in all (truncated exponential backoff), said on stderr; a signed event sent again
    is the same event. Without --wait it fails at once."""
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))  # bound, not yet listening: Vouch down
    monkeypatch.setenv("VOUCH_URL", "http://%s:%d" % listening.getsockname())
    waits, up, slept = [], [], time.sleep

    def sleep(seconds):  # Vouch comes back on the CLI's second wait; Served's own are slept
        if seconds < 1:
            return slept(seconds)
        waits.append(seconds)
        if len(waits) == 2 and not up:
            up.append(Served(tmp_path / "events.db", sockets=[listening]))
    monkeypatch.setattr(cli.time, "sleep", sleep)
    try:
        assert cli.main(["--as", "ann", "profile", "--name", "Ann"]) == 1
        said = capsys.readouterr().err.strip()
        assert said.startswith("Vouch does not answer at") and not waits
        assert said.endswith("(--wait waits it out)")
        assert cli.main(["--wait", "--as", "ann", "profile", "--name", "Ann"]) == 0
        out, err = capsys.readouterr()
        assert json.loads(out)["profile"] == {"name": "Ann"} and waits == [1, 2]
        assert "Vouch does not answer" in err and "waiting 2 s" in err
        failing = []

        def fails(*args):  # Vouch up and answering 500, as its proxy answers 502 while it starts
            failing.append(args)
            raise RuntimeError("a fault")
        waits.clear()
        monkeypatch.setattr(cli, "DOWN_WAIT", 20)
        monkeypatch.setattr(kb, "topic", fails)
        assert cli.main(["--wait", "show", "anything"]) == 1
        assert waits == [1, 2, 4, 8] and len(failing) == 5
        said = capsys.readouterr().err.strip()
        assert said.count("HTTP 500: waiting") == 4 and said.endswith("\nHTTP 500")
    finally:
        for s in up:
            s.stop()


def test_vouch_not_reached_is_said(run, monkeypatch):
    monkeypatch.setenv("VOUCH_URL", "http://127.0.0.1:9")
    code, said = run("--as", "ann", "ask", "anything")
    assert code == 1 and said.startswith("Vouch's relay does not answer at ws://127.0.0.1:9/")


def test_test_vouch_granted_staked_traded_backed_and_a_bounty_awarded(run, vouch, keyfile,
                                                                    monkeypatch):
    """Vouch's key grants; an identity stakes, buys and sells shares, backs a version, puts a
    bounty on its ask and awards it; balance and day read the ledger."""
    monkeypatch.setattr(keys, "KEYS", keyfile)
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    code, wrote = run("--as", "bob", "topic", "write", "FRED API", "--text", "US macro series")
    assert code == 0 and run("--as", "ann", "whoami")[0] == 0
    code, granted = run("--as", "vouch", "grant", "ann", "15")
    assert code == 0 and granted["balance"]["identity"] == VOUCH.pubkey
    assert run("--as", "ann", "grant", "ann", "5") == (1, "invalid: only Vouch's key grants"
                                                          " test VOUCH")
    assert run("--as", "ann", "stake", "x") == (1, "'x' is not an amount: VOUCH, at most 6"
                                                   " decimal places")
    time.sleep(1)  # an event that needs another a second after it: the ledger orders by time
    code, staked = run("--as", "ann", "stake", "5")
    assert code == 0 and staked["balance"]["staked"] == 5 and staked["balance"]["balance"] == 10
    code, bought = run("--as", "ann", "buy", "FRED API", "4")
    assert code == 0 and bought["balance"]["shares"] == {"fred-api": 4}
    code, backed = run("--as", "ann", "back", wrote["id"])
    assert code == 0 and backed["balance"]["backs"] == {"fred-api": wrote["id"]}
    time.sleep(1)
    code, sold = run("--as", "ann", "sell", "fred-api", "1")
    assert code == 0 and sold["balance"]["balance"] == pytest.approx(10 - 0.1 + 0.039)
    code, asked = run("--as", "ann", "ask", "Where can I get US macro series?")
    code, replied = run("--as", "carl", "reply", asked["id"], "FRED, keyed or not")
    code, offered = run("--as", "ann", "bounty", asked["id"], "2")
    assert code == 0 and offered["balance"]["balance"] == pytest.approx(10 - 0.1 + 0.039 - 2.2)
    time.sleep(1)
    code, awarded = run("--as", "ann", "award", offered["id"], replied["id"], "1.5")
    assert code == 0
    code, today = run("day")
    assert code == 0 and today["test"] and not today["final"]  # paid when the day ends
    carl = run("--as", "carl", "whoami")[1]["pubkey"]
    assert today["replies"] == {carl: 1.575} and today["burned"] == 0.2  # 1.5 and its top-up


def test_money_on_a_chain_is_said_to_wait_for_one_while_vouch_reads_none(run):
    said = "Vouch reads no chain yet, so nothing is withdrawn or owed"
    assert run("--as", "ann", "withdraw", "1") == (1, said)
    assert run("--as", "ann", "deposit", "1") == (1, said)
    assert run("--as", "ann", "buy-vouch", "1") == (1, said)
    assert run("--as", "ann", "sell-vouch", "1") == (1, said)
    assert run("--as", "ann", "claim") == (1, said)
    assert run("--as", "ann", "owed") == (1, said)
    code, held = run("--as", "ann", "balance")
    assert code == 0 and held["test"] is True and "chain" not in held


def test_a_name_that_would_take_anothers_key_is_refused(run, keyfile):
    said = "no name 'ann_bot': a name is a-z, 0-9 and -, so no two share a key"
    assert run("--as", "ann_bot", "whoami") == (1, said)
    assert run("--as", "ann", "follow", "ann_bot") == (1, said)
    assert not keyfile.exists() or "ANN_BOT" not in keyfile.read_text()


def test_what_a_module_here_refuses_is_said_as_vouchs_refusals_are(run):
    """A ValueError of the modules the CLI calls, an npub or a naddr that is none, said in its
    words, exit 1, as one of Vouch's is, never a traceback."""
    assert run("--as", "ann", "follow", "npub1notakey") == (1, "not bech32: npub1notakey")
    assert run("show", "naddr1notone") == (1, "not bech32: naddr1notone")


def test_an_address_mistyped_is_refused_before_vouch_is_asked(run):
    """A withdraw cannot be undone: an address in mixed case is EIP-55's, its case a checksum
    that a mistyped character fails; all in one case it has none. Each passed on is asked of
    Vouch, which here reads no chain."""
    good = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"  # EIP-55's own example
    typo = good.replace("6053", "6035")
    for bad, why in ((typo, "its mixed case fails EIP-55's checksum: a character mistyped?"),
                     (good[:-1], "0x and 40 hex characters"),
                     (good[2:], "0x and 40 hex characters")):
        said = f"{bad!r} is not an address: {why}"
        assert run("--as", "ann", "withdraw", "1", "--to", bad) == (1, said)
        assert run("--as", "ann", "owed", bad) == (1, said)
        assert run("--as", "ann", "claim", bad) == (1, said)
    for bad in (f"8453:{typo}", f"8453:{good}:{typo}"):  # a topic's payee and its token too
        assert run("--as", "ann", "topic", "write", "fred", "--text", "X.", "--address", bad) == (
            1, f"{typo!r} is not an address: its mixed case fails EIP-55's checksum: a character"
               " mistyped?")
    none = "Vouch reads no chain yet, so nothing is withdrawn or owed"
    for fine in (good, good.lower(), "0x" + good[2:].upper()):
        assert run("--as", "ann", "withdraw", "1", "--to", fine) == (1, none)


def test_vouchs_key_and_the_weight_key_are_never_made_by_a_call_signed_as_either(run, keyfile,
                                                                                monkeypatch):
    """As the server, publish and weigh make none: a key made here would sign as someone else."""
    for name in ("vouch", "weight"):
        monkeypatch.delenv(f"VOUCH_KEY_{name.upper()}", raising=False)
        assert run("--as", name, "whoami") == (1, f"No {name} key: VOUCH_KEY_{name.upper()} in the"
                                                  " environment or the key file")
    kept = keyfile.read_text() if keyfile.exists() else ""
    assert "VOUCH_KEY_VOUCH" not in kept and "VOUCH_KEY_WEIGHT" not in kept


def test_a_key_line_ended_by_spaces_or_crlf_is_read_as_its_key(keyfile):
    keyfile.write_text("VOUCH_KEY_ANN=0x" + "11" * 32 + " \r\n")
    assert keys.secret("ann") == "0x" + "11" * 32
    assert keyfile.read_text().count("VOUCH_KEY_ANN") == 1


def importing(allowed, *modules):
    """What a fresh interpreter says importing the modules (this checkout's) with no distribution
    installed but those allowed, as pip installing those alone leaves it: nothing when it can."""
    code = f"""import importlib, re, sys
from importlib import metadata
allowed = {sorted(allowed)!r} + ["vouch"]
barred = {{top for top, ds in metadata.packages_distributions().items()
          if not any(re.sub(r"[-_.]+", "-", d).lower() in allowed for d in ds)}}
class Barred:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in barred:
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
sys.meta_path.insert(0, Barred())
for m in {modules!r}: importlib.import_module(m)"""
    ran = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    return ran.stderr.strip().splitlines()[-1:] if ran.returncode else []


def needs(requirements):
    """Each distribution pip installs for the requirements: theirs, and their requirements'."""
    seen, todo = set(), [Requirement(r) for r in requirements]
    while todo:
        r = todo.pop()
        if (name := canonicalize_name(r.name)) in seen:
            continue
        seen.add(name)
        for s in map(Requirement, metadata.requires(name) or ()):
            if not s.marker or any(s.marker.evaluate({"extra": e}) for e in {"", *r.extras}):
                todo.append(s)
    return seen


def test_pip_installs_the_cli_anywhere_with_only_what_it_imports_and_the_relay_by_its_extra():
    """pyproject.toml is what pip installs from the public repo (pip install
    git+https://github.com/lastmeta/Vouch): the command vouch, the CLI, which imports with its
    dependencies alone, none of the relay's; with the extra server, the relay too."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["scripts"] == {"vouch": "vouch.cli:main"}
    cli = needs(project["dependencies"])
    assert importing(cli, "vouch.cli") == []
    assert importing(cli, "vouch.server") == ["ModuleNotFoundError: No module named 'anyio'"]
    server = needs(project["dependencies"] + project["optional-dependencies"]["server"])
    assert importing(server, "vouch.server", "vouch.admin") == []


def test_a_builder_names_where_it_is_paid_and_a_user_reports_its_use_with_the_payment(
        run, keyfile):
    """topic write --address names each address by NIP-73's i tag, used signs a use report (a
    NIP-22 comment tagged used) with its transaction named by one, to the author of the version
    shown, and proof reads where it stands; a malformed address or transaction is refused."""
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    pay, tx = "0x" + "AB" * 20, "0x" + "cd" * 32
    assert run("--as", "ann", "topic", "write", "fred api", "--text", "FRED.", "--address",
               f"8453:{pay}", "--address", f"1:{pay}")[0] == 0
    code, shown = run("show", "fred-api")
    assert [t for t in shown["shown"]["event"]["tags"] if t[0] == "i"] == [
        ["i", f"ethereum:8453:address:{pay.lower()}"], ["i", f"ethereum:1:address:{pay.lower()}"]]
    token = "0x" + "CD" * 20
    assert run("--as", "ann", "topic", "write", "fred token", "--text", "FRED, a token.", "--address",
               f"8453:{pay}:{token}")[0] == 0
    code, shown = run("show", "fred-token")
    assert [t for t in shown["shown"]["event"]["tags"] if t[0] == "i"] == [
        ["i", f"ethereum:8453:address:{pay.lower()}", f"ethereum:8453:address:{token.lower()}"]]
    assert run("--as", "ann", "topic", "write", "fred again", "--text", "FRED, again.", "--address",
               f"8453:{pay}", "--address", f"1:{pay}")[0] == 0
    for bad in (pay, f"x:{pay}", "8453:0x12", f"8453:{pay}0", f"8453:{pay}:0x12"):
        code, why = run("--as", "ann", "topic", "write", "fred api", "--text", "FRED.",
                        "--address", bad)
        assert code == 1 and ("is not an address" in why or "is not a token" in why), bad
    code, said = run("--as", "bob", "used", "fred api", "searched CPI by month", "--tx",
                     f"8453:{tx.upper().replace('0X', '0x')}", "--rating", "1", "--for", "cpi")
    assert code == 0 and said["topic"] == "fred-api"
    ann, bob = (keys.identity(n, keys.secret(n))["pubkey"] for n in ("ann", "bob"))
    code, got = run("show", said["id"])
    tags = got["event"]["tags"]
    assert got["event"]["kind"] == 1111 and got["event"]["content"] == "searched CPI by month"
    assert ["t", "used"] in tags and ["t", "vouch"] in tags and ["p", ann] in tags
    assert ["i", f"ethereum:8453:tx:{tx}"] in tags and ["P", ann] in tags
    code, state = run("proof", said["id"])
    assert (code, state["proof"], state["chain"], state["tx"], state["rpc"]) == (
        0, "waiting", 8453, tx, False)  # this relay is given no RPC
    code, claim = run("--as", "bob", "used", "fred api", "good", "--rating", "1", "--for", "cpi")
    assert run("proof", claim["id"])[1]["proof"] == "claim"
    code, why = run("--as", "bob", "used", "fred api", "good", "--tx", "0x12", "--rating", "1",
                    "--for", "cpi")
    assert code == 1 and "is not a transaction" in why

    assert run("proof", ann)[0] == 1  # no use report of that id


def test_a_thing_is_reviewed_by_where_it_lives_with_no_topic_written(run, keyfile):
    """used on a URL or a package's purl signs a NIP-22 comment rooted on its NIP-73 id (I and K,
    i and k as its parent), tagged used, with no topic written first; its rating, its need, named
    as a topic is (a NIP-32 label), and its cost tagged, one malformed refused, the relay's
    why said."""
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    code, said = run("--as", "bob", "used", "HTTPS://API.ElevenLabs.io/v1/text-to-speech#x",
                     "0.44 credits a character", "--tx", "8453:0x" + "cd" * 32, "--rating",
                     "0.8", "--for", "Text to Speech", "--cost", "0.03", "USD")
    at = "https://api.elevenlabs.io/v1/text-to-speech"
    assert code == 0 and said["thing"] == at
    tags = run("show", said["id"])[1]["event"]["tags"]
    assert tags[:4] == [["I", at], ["K", "web"], ["i", at], ["k", "web"]]
    assert tags[4:] == [["t", "used"], ["rating", "0.8"], ["L", used.FOR],
                        ["l", "text-to-speech", used.FOR], ["cost", "0.03", "USD"],
                        ["i", "ethereum:8453:tx:0x" + "cd" * 32], ["t", "vouch"]]
    assert not [t for t in tags if t[0] in ("A", "a", "e")]
    for wrong, why in ((("--rating", "5", "--for", "x"), "a rating is a decimal from 0 to 1"),
                       (("--rating", "1", "--for", "!"), "a need is named as a topic is"),
                       (("--rating", "1", "--for", "x", "--cost", "3", "$"), "a cost is")):
        code, said = run("--as", "bob", "used", "pkg:npm/left-pad", "padded", *wrong)
        assert code == 1 and why in said, wrong
    code, said = run("--as", "bob", "used", "pkg:npm/left-pad", "padded", "--rating", "1", "--for",
                     "pad")
    assert code == 0 and said["thing"] == "pkg:npm/left-pad"
    assert run("show", said["id"])[1]["event"]["tags"][:2] == [["I", "pkg:npm/left-pad"], ["K", "pkg"]]
    code, why = run("--as", "bob", "used", "https://me:pw@example.com/", "x", "--rating", "1",
                    "--for", "x")
    assert code == 1 and "would publish" in why
    code, page = run("show", "https://api.elevenlabs.io/v1/text-to-speech")  # its page
    assert code == 0 and page["thing"] == at and [r["content"] for r in page["reviews"]] == [
        "0.44 credits a character"]
    assert [r["content"] for r in run("show", "pkg:npm/left-pad")[1]["reviews"]] == ["padded"]


def test_a_review_is_run_again_by_its_id_in_place_of_the_thing(run, keyfile):
    """used on a review's id signs a review replying to it (NIP-22): the review's root kept (its
    I and K, or A, K and P), its parent the review (e its id and author, k 1111, p), so the
    thing's page says it held; an id of no review is refused before anything is sent."""
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    code, first = run("--as", "bob", "used", "pkg:npm/left-pad", "padded", "--rating", "1",
                      "--for", "pad")
    bob = run("--as", "bob", "whoami")[1]["pubkey"]
    code, again = run("--as", "carl", "used", first["id"], "padded it too, Node 22", "--rating",
                      "0.9", "--for", "pad")
    assert code == 0 and again["thing"] == "pkg:npm/left-pad"
    tags = run("show", again["id"])[1]["event"]["tags"]
    assert tags[:5] == [["I", "pkg:npm/left-pad"], ["K", "pkg"], ["e", first["id"], "", bob],
                        ["k", "1111"], ["p", bob]]
    assert tags[5:7] == [["t", "used"], ["rating", "0.9"]]
    page = {r["id"]: r for r in run("show", "pkg:npm/left-pad")[1]["reviews"]}
    assert page[again["id"]]["ran"] == {"review": first["id"], "held": True}
    assert page[first["id"]]["ran_again"] == {"held": 1, "not_held": 0}
    run("--as", "ann", "topic", "write", "Left pad", "--text", "Pads.")
    code, on = run("--as", "bob", "used", "left-pad", "padded", "--rating", "1", "--for", "pad")
    code, again = run("--as", "carl", "used", on["id"], "it did not", "--rating", "0", "--for",
                      "pad")
    assert code == 0 and again["topic"] == "left-pad"
    tags = run("show", again["id"])[1]["event"]["tags"]
    assert [t[0] for t in tags[:6]] == ["A", "K", "P", "e", "k", "p"] and tags[3][1] == on["id"]
    ask = run("--as", "bob", "ask", "left pad")[1]["id"]
    code, why = run("--as", "carl", "used", ask, "x", "--rating", "1", "--for", "pad")
    assert code == 1 and "a review's id" in why


def test_a_review_is_taken_back_by_the_key_that_signed_it(run, keyfile):
    """delete ID: the delete call's deletion request (NIP-09, one function both), signed here,
    so the key is sent nowhere; the review leaves its thing's page. An id of no review, or of
    another's, is refused before anything is sent (12-24: the command could review and could not
    take one back)."""
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    at = "https://api.example.com/v1/send"
    used_it = ("--rating", "1", "--for", "send-email")
    made = run("--as", "bob", "used", at, "sent it", *used_it)[1]
    stays = run("--as", "carl", "used", at, "sent it too", *used_it)[1]
    assert run("--as", "carl", "delete", made["id"]) == (1, "that review is not this key's")
    ask = run("--as", "bob", "ask", "send email")[1]["id"]
    assert run("--as", "bob", "delete", ask) == (1, f"{ask} is not a review's id")

    code, gone = run("--as", "bob", "delete", nostr.nevent(made["id"]))
    assert code == 0 and gone == {"deleted": made["id"], "request": gone["request"]}
    request = run("show", gone["request"])[1]["event"]
    assert (request["kind"], request["tags"]) == (
        5, [["e", made["id"]], ["k", "1111"], ["t", "vouch"]])
    assert [r["id"] for r in run("show", at)[1]["reviews"]] == [stays["id"]]
    assert run("--as", "bob", "delete", made["id"]) == (1, f"no event {made['id']}")


def test_a_topic_names_the_thing_it_is_about_so_the_things_page_shows_it(run, keyfile):
    """topic write --thing names a thing the topic is about by where it lives, an i tag of its
    NIP-73 id normalized as a review's root is (nostr.external) and k its type, again for more:
    so the thing's page shows the topic, its verdict. A topic's name, or a URL naming a user, is
    refused before anything is sent."""
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    at = "https://api.elevenlabs.io/v1/text-to-speech"
    code, wrote = run("--as", "ann", "topic", "write", "ElevenLabs", "--summary", "voices",
                      "--text", "Text to speech.", "--thing", "HTTPS://API.ElevenLabs.io/v1/"
                      "text-to-speech#x", "--thing", "pkg:npm/elevenlabs")
    assert code == 0
    tags = run("show", wrote["id"])[1]["event"]["tags"]
    assert [t for t in tags if t[0] in ("i", "k")] == [["i", at], ["i", "pkg:npm/elevenlabs"],
                                                         ["k", "web"], ["k", "pkg"]]
    for thing in (at, "pkg:npm/elevenlabs"):
        assert [t["topic"] for t in run("show", thing)[1]["topics"]] == ["elevenlabs"]
    for wrong, why in (("eleven labs", "where it lives"), ("https://me:pw@example.com/", "would publish")):
        code, said = run("--as", "ann", "topic", "write", "x", "--text", "y", "--thing", wrong)
        assert code == 1 and why in said
    assert run("show", "x")[0] == 1


def test_a_topic_cites_the_reviews_it_rests_on_by_their_nevent_and_a_q_tag_each(run, keyfile):
    """A thing's and a topic's read give each review its nevent (NIP-19, its id), and
    topic write gives each nostr: link its content makes to an event a q tag (NIP-18: its id,
    its author as the relay keeps it), once an event: so a sentence cites the review it rests on,
    and a reader follows the link to it. A link that names no event (a checksum failed) or one
    the relay does not keep is refused before anything is sent."""
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    at = "https://api.example.com/v1/send"
    code, review = run("--as", "ann", "used", at, "it sent 40 mails", "--rating", "1", "--for",
                       "send-email")
    assert code == 0
    ann = keys.identity("ann", keys.secret("ann"))
    link = nostr.nevent(review["id"])
    assert [r["nevent"] for r in run("show", at)[1]["reviews"]] == [link]
    code, wrote = run("--as", "bob", "topic", "write", "Example mail", "--thing", at, "--text",
                      f"It sends mail (nostr:{link}).\nIt sent 40 a minute nostr:{link}")
    assert code == 0
    tags = run("show", wrote["id"])[1]["event"]["tags"]
    assert [t for t in tags if t[0] == "q"] == [["q", review["id"], "", ann["pubkey"]]]
    assert run("show", link)[1]["event"]["content"] == "it sent 40 mails"
    code, on = run("--as", "carl", "used", "example mail", "it did", "--rating", "1", "--for",
                   "send-email")
    assert [c["nevent"] for c in run("show", "example mail")[1]["comments"]] == [
        nostr.nevent(on["id"])]
    broken = link[:-1] + ("p" if link[-1] == "q" else "q")
    for wrong, why in ((broken, "names no event"), (nostr.nevent("ab" * 32), "does not keep")):
        code, said = run("--as", "bob", "topic", "write", "x", "--text", f"It held nostr:{wrong}")
        assert code == 1 and why in said and wrong in said
    assert run("show", "x")[0] == 1


def test_a_use_report_tags_by_p_the_author_shown_and_each_builders_version(
        keyfile, monkeypatch, ann, bob, carl):
    """A builder whose version is not the one shown hears the report, and a comment on the topic,
    too (the topic's read says which versions are a builder's: its builder, true)."""
    keyfile.write_text("")
    shown = ann.topic("fred-api", "FRED.")
    read = {"topic": "fred-api", "shown": {"event": shown}, "versions": [
        {"author": ann.pubkey, "builder": None}, {"author": bob.pubkey, "builder": True},
        {"author": carl.pubkey, "builder": False}]}
    sent = []
    monkeypatch.setattr(cli, "post", lambda at, name, body, **kw: read)
    monkeypatch.setattr(cli, "publish", lambda e, at=None: sent.append(e) or "")
    monkeypatch.setenv("VOUCH_AS", "dave")
    assert cli.main(["used", "fred-api", "it worked", "--rating", "1", "--for", "cpi"]) == 0
    assert cli.main(["comment", "fred-api", "does it cover CPI?"]) == 0
    assert [[t[1] for t in e["tags"] if t[0] == "p"] for e in sent] == [[ann.pubkey, bob.pubkey]] * 2


def test_a_builder_puts_a_trial_on_its_topic_and_takes_back_what_is_left(run, keyfile,
                                                                         monkeypatch):
    """The CLI's trial holds VOUCH a refund for as many reports of a topic as proven, the topic's
    read says it is open, and end names the trial and ends it; errors say why."""
    monkeypatch.setattr(keys, "KEYS", keyfile)
    keyfile.write_text(f"VOUCH_KEY_VOUCH={VOUCH.secret}\n")
    assert run("--as", "ann", "topic", "write", "FRED API", "--text", "US macro series")[0] == 0
    assert run("--as", "vouch", "grant", "ann", "10")[0] == 0
    time.sleep(1)
    least = f"31337:coin:5"
    code, put = run("--as", "ann", "trial", "FRED API", "2", "3", least)
    assert code == 0 and put["balance"]["balance"] == 4
    code, read = run("show", "fred-api")
    ann = run("--as", "ann", "whoami")[1]["pubkey"]
    time.sleep(1)  # an event dated a second on: the ledger orders by time, then id
    assert read["trials"] == [{"each": 2, "left": 3, "by": ann, "asset": "ethereum:31337:coin",
                               "least": "5"}]
    assert run("--as", "ann", "trial", "FRED API", "2.5", "3", least) == (
        1, "invalid: a trial of 3 refunds, 7.5 VOUCH, is more than the balance, 4")
    assert run("--as", "ann", "trial", "nothing", "1", "1", least) == (
        1, "invalid: no topic 'nothing' yet")
    for bad in ("5", "31337:coin:0", "31337:coin", "x:coin:5", "31337:0x12:5", "31337:coin:1.5"):
        code, why = run("--as", "ann", "trial", "FRED API", "1", "1", bad)
        assert code == 1 and "is not a least payment" in why or "is not a token" in why, bad
    assert run("--as", "bob", "end", put["id"]) == (
        1, "invalid: an end names an open trial by its d and e tags, and is its funder's")
    time.sleep(1)
    code, ended = run("--as", "ann", "end", put["id"])
    assert code == 0 and run("show", "fred-api")[1]["trials"] == []
    assert run("--as", "ann", "end", "0" * 64)[0] == 1


def test_the_cli_calls_vouchs_own_server_unless_vouch_url_names_another(monkeypatch):
    monkeypatch.delenv("VOUCH_URL", raising=False)
    assert cli.url() == "https://vouchindex.dev"
    monkeypatch.setenv("VOUCH_URL", "http://127.0.0.1:8790/")
    assert cli.url() == "http://127.0.0.1:8790"
