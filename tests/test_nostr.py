"""Nostr's core: BIP-340 against its official test vectors (bitcoin/bips, bip-0340/
test-vectors.csv), NIP-01's id and checks, NIP-19's names, and one key as both a Nostr identity
and a Base address."""
import csv
import hashlib
import json
import random
import stat
from pathlib import Path

import pytest
from coincurve import PrivateKey
from eth_account import Account

from vouch import keys, nostr

VECTORS = list(csv.DictReader(open(Path(__file__).parent / "data/bip340-vectors.csv")))


@pytest.mark.parametrize("v", VECTORS, ids=lambda v: v["index"])
def test_bip340_vectors_verify_as_the_bip_says(v):
    valid = nostr.schnorr_valid(bytes.fromhex(v["public key"]), bytes.fromhex(v["message"]),
                                bytes.fromhex(v["signature"]))
    assert valid == (v["verification result"] == "TRUE"), v["comment"]


@pytest.mark.parametrize("v", [v for v in VECTORS if v["secret key"]
                               and len(v["message"]) == 64], ids=lambda v: v["index"])
def test_bip340_vectors_sign_as_the_bip_says(v):
    """Each vector with a secret key and a 32-byte message (Nostr signs ids, 32 bytes)."""
    key = PrivateKey(bytes.fromhex(v["secret key"]))
    assert key.public_key_xonly.format().hex().upper() == v["public key"]
    assert key.sign_schnorr(bytes.fromhex(v["message"]), bytes.fromhex(v["aux_rand"])).hex() \
        .upper() == v["signature"]


def test_an_events_id_is_the_sha256_of_its_compact_serialization():
    e = {"pubkey": "ab" * 32, "created_at": 1700000000, "kind": 1, "tags": [["t", "vouch"]],
         "content": 'line\n"quoted" back\\slash tab\t é 日本'}
    text = ('[0,"' + "ab" * 32 + '",1700000000,1,[["t","vouch"]],'
            '"line\\n\\"quoted\\" back\\\\slash tab\\t é 日本"]')
    assert nostr.serialized(e) == text.encode()
    assert nostr.event_id(e) == hashlib.sha256(text.encode()).hexdigest()


def test_a_signed_event_checks_and_any_change_to_it_does_not():
    secret = "11" * 32
    e = nostr.sign(secret, 1, "hi", [["t", "ask"]], 1700000000)
    assert list(e) == list(nostr.FIELDS) and e["pubkey"] == nostr.pubkey(secret)
    assert nostr.problem(e, now=1700000000) is None
    assert nostr.problem({**e, "content": "hi!"}) == "id is not the hash of the event"
    other = nostr.sign("22" * 32, 1, "hi", [["t", "ask"]], 1700000000)
    assert nostr.problem({**e, "sig": other["sig"]}) \
        == "sig is not the pubkey's signature of the id"
    forged = {**e, "pubkey": other["pubkey"]}
    assert nostr.problem({**forged, "id": nostr.event_id(forged)}) \
        == "sig is not the pubkey's signature of the id"
    assert "64 lowercase hex" in nostr.problem({**e, "id": e["id"].upper()})
    assert "tags a list of lists" in nostr.problem({**e, "tags": [["t", 1]]})
    for at in (-1, -2**63 - 1, 1.0, True):
        assert "created_at and kind are whole numbers" in nostr.problem({**e, "created_at": at})
    assert "too far in the future" in nostr.problem(
        nostr.sign(secret, 1, "later", created_at=1700000000 + 3600), now=1700000000)
    assert "has id, pubkey" in nostr.problem({"id": e["id"]})


def test_npub_and_note_are_bech32_as_nip19s_examples():
    for hexkey, name in [
            ("7e7e9c42a91bfef19fa929e5fda1b72e0ebc1a4c1141673e2794234d86addf4e",
             "npub10elfcs4fr0l0r8af98jlmgdh9c8tcxjvz9qkw038js35mp4dma8qzvjptg"),
            ("3bf0c63fcb93463407af97a5e5ee64fa883d107ef9e558472c4eb9aaaefa459d",
             "npub180cvv07tjdrrgpa0j7j7tmnyl2yr6yr7l8j4s3evf6u64th6gkwsyjh6w6")]:
        assert nostr.npub(hexkey) == name
        assert nostr.decode(name) == {"type": "npub", "pubkey": hexkey}
    assert nostr.decode("nostr:" + nostr.note("cd" * 32)) == {"type": "note", "id": "cd" * 32}
    with pytest.raises(ValueError, match="bad checksum"):
        nostr.decode("npub10elfcs4fr0l0r8af98jlmgdh9c8tcxjvz9qkw038js35mp4dma8qzvjptq")



def test_a_name_whose_key_or_id_is_not_32_bytes_is_refused():
    """NIP-19's npub and note, and an nevent's id and an author's key, are 32 bytes, its kind 4:
    decode took any length, so an npub of one byte named the identity "01" to the server."""
    for name in (nostr.bech32("npub", b"\x01"), nostr.bech32("note", b"\xab" * 33),
                 nostr.bech32("nevent", b"\x00\x01\xab"),
                 nostr.bech32("nevent", b"\x00\x20" + b"\xab" * 32 + b"\x02\x01\xcd"),
                 nostr.bech32("naddr", b"\x00\x01d\x03\x02\x75\x30")):
        with pytest.raises(ValueError, match="bytes"):
            nostr.decode(name)
    assert nostr.decode(nostr.bech32("naddr", b"\x00\x01d\x02\x20" + b"\xcd" * 32
                                     + b"\x03\x04\x00\x00\x75\x92")) == {
        "type": "naddr", "relays": [], "identifier": "d", "pubkey": "cd" * 32, "kind": 30098}

def test_a_name_bip173_or_nostr_tools_refuses_is_refused_before_it_is_decoded():
    """Mixed case (BIP-173: MUST NOT), and over nostr-tools' 5,000 characters (Bech32MaxSize), so
    no call holds the relay decoding a name a body's 128 KB can carry."""
    name = nostr.npub("ab" * 32)
    assert nostr.decode(name.upper()) == nostr.decode(name)
    with pytest.raises(ValueError, match="mixed case"):
        nostr.decode(name[:10] + name[10:].upper())
    long = nostr.bech32("nevent", b"\x00\x20" + b"\xab" * 32 + b"\x09\x01\x00" * 2000)
    assert len(long) > nostr.BECH32_MOST
    with pytest.raises(ValueError, match="longer than"):
        nostr.unbech32(long)


def test_a_notes_thread_and_the_note_it_answers_are_nip10s():
    r, p, m = "aa" * 32, "bb" * 32, "cc" * 32
    for es, thread in [([[r, "", "root"], [p, "", "reply"]], (r, p)), ([[r, "", "root"]], (r, r)),
                       ([[p, "", "reply"], [r, "", "root"]], (r, p)),  # marked, in any order
                       ([[r], [m], [p]], (r, p)),  # positional: the first and the last
                       ([[m, "", "mention"]], (None, None)),
                       ([[m, "", "mention"], [r, "", "root"]], (r, r))]:
        note = {"kind": 1, "tags": [["e", *t] for t in es]}
        assert (nostr.root(note), nostr.parent(note)) == thread, es


def test_bech32s_checksum_is_bip173s_generator_loop():
    def loop(values):  # BIP-173's reference polymod, a generator a bit of each symbol's top
        chk = 1
        for v in values:
            top = chk >> 25
            chk = (chk & 0x1FFFFFF) << 5 ^ v
            for i, g in enumerate((0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)):
                chk ^= g if (top >> i) & 1 else 0
        return chk
    rng = random.Random(173)
    for _ in range(300):
        values = [rng.randrange(32) for _ in range(rng.randrange(120))]
        assert nostr._polymod(values) == loop(values)
    name = nostr.npub("ab" * 32)
    for at in range(5, len(name)):
        wrong = name[:at] + nostr.CHARSET[(nostr.CHARSET.index(name[at]) + 1) % 32] + name[at + 1:]
        with pytest.raises(ValueError, match="bad checksum"):
            nostr.decode(wrong)


def test_an_naddr_holds_the_topic_its_author_and_kind():
    name = nostr.naddr(30818, "ab" * 32, "fred-api")
    assert name.startswith("naddr1")
    assert nostr.decode(name) == {"type": "naddr", "identifier": "fred-api", "pubkey": "ab" * 32,
                                  "kind": 30818, "relays": []}


def test_an_nevent_holds_the_event_its_author_kind_and_relays_and_a_text_its_links_in_order():
    """nevent names an event by its id as NIP-19 does, and decode reads one another wrote, its
    relays, author and kind too; cited reads a text's nostr: links to events (NIP-21: note1 and
    nevent1), each as written, with the id it names, or None where it names none (a checksum
    that fails, no id), in order."""
    name = nostr.nevent("ab" * 32)
    assert name.startswith("nevent1")
    assert nostr.decode(name) == {"type": "nevent", "id": "ab" * 32, "relays": []}
    relay = b"wss://relay.example"
    bare = nostr.bech32("nevent", b"\x00\x20" + b"\xab" * 32 + bytes([1, len(relay)]) + relay
                        + b"\x02\x20" + b"\xcd" * 32 + b"\x03\x04" + (1111).to_bytes(4, "big"))
    assert nostr.decode(bare) == {"type": "nevent", "id": "ab" * 32, "pubkey": "cd" * 32,
                                  "kind": 1111, "relays": ["wss://relay.example"]}
    note = nostr.note("ef" * 32)
    broken = bare[:-1] + ("p" if bare[-1] == "q" else "q")
    idless = nostr.bech32("nevent", bytes([2, 32]) + bytes.fromhex("cd" * 32))
    short = nostr.bech32("note", bytes(31))
    text = (f"Held (nostr:{bare}). Again nostr:{bare}, nostr:{note}\nnostr:{broken} nostr:{idless}"
            f" nostr:{short} nostr:{nostr.naddr(30818, 'cd' * 32, 'x')} nostr:{nostr.npub('cd' * 32)}")
    assert nostr.cited(text) == [(bare, "ab" * 32), (bare, "ab" * 32), (note, "ef" * 32),
                                 (broken, None), (idless, None), (short, None)]


def test_filters_match_as_nip01_says():
    e = nostr.sign("11" * 32, 1, "x", [["t", "vouch"], ["e", "aa" * 32]], 100)
    held = nostr.subscribed
    assert nostr.matches(e, held({}))
    assert nostr.matches(e, held({"kinds": [1, 7], "authors": [e["pubkey"]], "#t": ["vouch", "x"],
                                  "#e": ["aa" * 32], "since": 100, "until": 100}))
    for no in [{"kinds": [7]}, {"authors": ["bb" * 32]}, {"#t": ["ask"]}, {"since": 101},
               {"until": 99}, {"ids": []}, {"#p": ["aa" * 32]}, {"#t": []}]:
        assert not nostr.matches(e, held(no)), no
    assert nostr.filter_problem({"kinds": ["1"]}) == "kinds is a list of integers"
    assert nostr.filter_problem({"kinds": [65536]}) == "kinds holds 0 to 65535 each"
    assert nostr.filter_problem({"#e": ["short"]}) == "#e holds 64 lowercase hex characters each"
    assert nostr.filter_problem({"limit": -1}) == "limit is a whole number"
    assert nostr.filter_problem({"search": "x", "#t": ["a"], "until": 5}) is None
    assert nostr.filter_problem({"since": 10**30, "kinds": [0, 65535], "#Z": []}) is None
    assert not nostr.matches(e, held({"since": 10**30}))
    assert nostr.matches(e, held({"until": 10**30}))


def test_a_subscription_holds_a_filters_values_once_each_and_an_event_is_looked_up_in_them():
    """A subscription held its filter as its REQ's JSON gave it, a list a list: a value named
    25,000 times was held 25,000 times, and a new event sought along each list, each of its
    tags against each value. Held as nostr.subscribed reads it, a list is a set, as strfry
    holds a filter's values (sorted, duplicates removed, found by binary search) and
    nostr-rs-relay a tag's (a HashSet): a value named twice is held once, what a live match
    does not read (limit, search, which the relay reads) is not held, and matches looks the
    event's id, author, kind and each tag's first value up, its tags read once (tagged) for
    every filter they are matched against."""
    f = nostr.subscribed({"ids": ["aa" * 32] * 3, "kinds": [1, 1, 7], "#t": ["x", "x", "y"],
                          "#e": [], "since": 5, "limit": 3, "search": "words"})
    assert f == {"ids": frozenset({"aa" * 32}), "kinds": frozenset({1, 7}), "since": 5,
                 "tags": {"t": frozenset({"x", "y"}), "e": frozenset()}}
    assert nostr.values(f) == 5 and nostr.values(nostr.subscribed({"until": 9})) == 0
    e = nostr.sign("11" * 32, 1, "x", [["t", "x"], ["t", "z", "y"], ["t"], ["p", "bb" * 32]], 100)
    tags = nostr.tagged(e)
    assert tags == {"t": {"x", "z"}, "p": {"bb" * 32}}
    assert nostr.matches(e, nostr.subscribed({"#t": ["y", "z"], "#p": ["bb" * 32]}), tags)
    assert not nostr.matches(e, nostr.subscribed({"#t": ["y"]}), tags)
    assert not nostr.matches(e, nostr.subscribed({"#t": ["x"], "#e": ["bb" * 32]}), tags)


def test_a_filter_asks_for_a_tag_by_one_letter_alone():
    """NIP-01's #<single-letter (a-zA-Z)>: any other key that opens with # is refused, where
    the store and a live match read one the filter's check had passed over unread."""
    assert [nostr.letter(k) for k in ("#t", "#Z", "#1", "#\u00e9", "#", "#ab", "t", "kinds")] \
        == ["t", "Z", None, None, None, None, None, None]
    for k in ("#1", "#\u00e9", "#", "#ab", "#_"):
        assert nostr.filter_problem({k: ["x"]}) == "a tag is asked for by # and one letter, a" \
            " to z or A to Z", k
    e = nostr.sign("11" * 32, 1, "x", [["1", "x"]], 100)
    assert nostr.matches(e, nostr.subscribed({"#1": 5}))  # a key no filter gets past its
    # check with: not held


def test_a_tags_number_is_ascii_digits_alone():
    """str.isdigit passes superscripts, which int refuses, and both read every script's digits:
    a number to no other reader of the event."""
    assert [nostr.whole(text, 5) for text in ("0", "007", "30818", "99999")] == [0, 7, 30818,
                                                                                99999]
    for text in ("", "100000", "\u00b2", "\u2460", "\u0663", "\uff11", "-1", "+1", "1\n", " 1",
                 "1_0", "1.0", "1e3", None, 5):
        assert nostr.whole(text, 5) is None, text


def test_a_name_cut_short_is_not_one():
    """A NIP-19 name's TLV that ends before its length, or before what its length says."""
    for cut in (b"\x00", b"\x00\x20" + b"x" * 31, b"\x00\x20" + b"x" * 32 + b"\x02"):
        for hrp in ("nevent", "naddr"):
            with pytest.raises(ValueError, match="cut short"):
                nostr.decode(nostr.bech32(hrp, cut))
    assert nostr.decode(nostr.bech32("nevent", b"\x00\x20" + b"\xab" * 32)) == {
        "type": "nevent", "relays": [], "id": "ab" * 32}


def test_one_key_is_both_a_nostr_identity_and_a_base_address(keyfile):
    """The key file's VOUCH_KEY_<NAME>, made on first use (mode 600), is a secp256k1 secret: its
    x-only pubkey is the Nostr identity, the same key's Ethereum address its Base one."""
    secret = keys.secret("ann")
    assert keys.secret("ann") == secret and keys.secret("bob") != secret
    assert stat.S_IMODE(keyfile.stat().st_mode) == 0o600
    assert keyfile.read_text().splitlines()[0] == f"VOUCH_KEY_ANN={secret}"
    me = keys.identity("ann", secret)
    account = Account.from_key(secret)
    assert me["address"] == account.address
    assert me["pubkey"] == account._key_obj.public_key.to_bytes()[:32].hex()  # its x
    assert me["npub"] == nostr.npub(me["pubkey"])
    assert keys.secret("carl", make=False) is None and "CARL" not in keyfile.read_text()
    json.dumps(me)


def test_two_names_never_share_one_key(keyfile):
    """A name is spelled one way, a-z, 0-9 and -, so its key's variable (the name in capitals, -
    as _) is its alone: a name that would take another's key is refused, ann_bot or Ann-Bot
    ann-bot's, or one in another script, whose letters were each _."""
    mine = keys.secret("ann-bot")
    assert keyfile.read_text() == f"VOUCH_KEY_ANN_BOT={mine}\n"
    for other in ("ann_bot", "Ann-Bot", "ann.bot", "ann bot", "", "éve", "_ve", "Ken"):
        for make in (True, False):
            with pytest.raises(ValueError, match="a-z, 0-9 and -"):
                keys.secret(other, make)
    assert keys.secret("ann-bot") == mine and keyfile.read_text().count("VOUCH_KEY") == 1


def test_the_environments_key_comes_before_the_key_files_and_none_is_made_for_it(
        keyfile, monkeypatch):
    """VOUCH_KEY_<NAME> in the environment, as a server's .env gives Vouch's, is the identity's
    key before the key file's, and the file is neither made nor written for it."""
    file_key, env_key = "0x" + "11" * 32, "0x" + "22" * 32
    monkeypatch.setenv("VOUCH_KEY_VOUCH", env_key)
    assert keys.secret("vouch") == keys.secret("vouch", make=False) == env_key
    assert not keyfile.exists()
    keyfile.write_text(f"VOUCH_KEY_VOUCH={file_key}\n")
    assert keys.secret("vouch") == env_key
    monkeypatch.delenv("VOUCH_KEY_VOUCH")
    assert keys.secret("vouch") == file_key and keyfile.read_text().count("VOUCH_KEY") == 1


def test_a_thing_is_named_by_its_nip73_id_where_it_lives():
    """An http(s) URL normalized as RFC 3986 says (scheme and host lowercased, the scheme's default
    port and the fragment dropped, an empty path /), k web; a Package URL canonical as ECMA-427
    has its type made, the package alone (its version, subpath and qualifiers but the registry it
    is in dropped), k pkg; a topic's name none; a URL naming a user refused, as it would publish
    it."""
    assert nostr.external("HTTPS://API.Example.com:443/v1/Speech?x=1#frag") == (
        "https://api.example.com/v1/Speech?x=1", "web")
    assert nostr.external("http://example.com") == ("http://example.com/", "web")
    assert nostr.external("https://example.com:8443/") == ("https://example.com:8443/", "web")
    assert nostr.external("http://[::1]:80/a") == ("http://[::1]/a", "web")
    assert nostr.external("pkg:NPM/Left-Pad@1.3.0#lib") == ("pkg:npm/left-pad", "pkg")
    assert nostr.external("pkg:npm/@scope/x") == ("pkg:npm/%40scope/x", "pkg")
    assert nostr.external("pkg:pypi/Foo_Bar?repository_url=https://x.org/simple&checksum=1") == (
        "pkg:pypi/foo-bar?repository_url=https://x.org/simple", "pkg")
    for name in ("fred-api", "elevenlabs", "ftp://example.com/x", "https://"):
        assert nostr.external(name) is None, name
    for bad in ("https://me:secret@example.com/", "pkg:npm", "pkg:/left-pad", "pkg:npm/@scope/",
                "https://example.com:x/"):
        with pytest.raises(ValueError):
            nostr.external(bad)
        assert nostr.external_or_none(bad) is None, bad  # a reader of another's keeps what it can
    assert nostr.external_or_none("http://example.com") == ("http://example.com/", "web")
    for none in (None, 5, ["https://example.com/"], "fred-api"):
        assert nostr.external_or_none(none) is None, none
    # a reader of another's tag counts a thing by its one id, as external writes it
    assert nostr.written("http://example.com/") == ("http://example.com/", "web")
    for other in ("http://example.com", "HTTPS://example.com/", "pkg:NPM/left-pad",
                  "ethereum:8453:address:0x" + "ab" * 20, None, "https://me:x@example.com/"):
        assert nostr.written(other) is None, other
