"""Nostr's core: an event's id (NIP-01), its BIP-340 Schnorr signature on secp256k1 (coincurve,
bindings to libsecp256k1, Bitcoin Core's own), filters (NIP-01) and bech32 names (NIP-19)."""
import contextlib
import hashlib
import json
import re
import time
import unicodedata
from functools import reduce
from operator import xor
from urllib.parse import urlsplit, urlunsplit

from coincurve import PrivateKey, PublicKeyXOnly
from packageurl import PackageURL

FIELDS = ("id", "pubkey", "created_at", "kind", "tags", "content", "sig")
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX128 = re.compile(r"[0-9a-f]{128}")
FUTURE_S = 900  # an event dated further ahead than this is refused, as most relays do
LONE = ("a lone surrogate (\\ud800 to \\udfff without its pair) is half a character, which UTF-8"
        " cannot write")


def loads(text):
    """json.loads for what a stranger sends: ValueError too for a lone surrogate, which JSON's
    escapes can write and UTF-8 cannot, so no id hashes it, the store cannot keep it and no answer
    says it back, and for nesting deeper than Python reads. The MCP SDK's parser refuses both."""
    try:
        value = json.loads(text)
        json.dumps(value, ensure_ascii=False).encode()  # as an id hashes it, an answer says it
    except UnicodeEncodeError:
        raise ValueError(LONE) from None
    except RecursionError:
        raise ValueError("nested too deep") from None
    return value


def serialized(e):
    """The bytes an event's id hashes: [0, pubkey, created_at, kind, tags, content] as compact
    UTF-8 JSON, escaping only what JSON must (NIP-01)."""
    return json.dumps([0, e["pubkey"], e["created_at"], e["kind"], e["tags"], e["content"]],
                      separators=(",", ":"), ensure_ascii=False).encode()


def event_id(e):
    return hashlib.sha256(serialized(e)).hexdigest()


def secret_bytes(secret):
    """A secret key as 32 bytes, from hex with or without 0x (as this box's key file holds it)."""
    return bytes.fromhex(secret.removeprefix("0x"))


def pubkey(secret):
    """The x-only public key (BIP-340) of a secret, as Nostr writes it: 64 hex characters."""
    return PrivateKey(secret_bytes(secret)).public_key_xonly.format().hex()


def sign(secret, kind, content, tags=(), created_at=None):
    """An event made and signed by secret's key, its time now when none is given."""
    key = PrivateKey(secret_bytes(secret))
    e = {"pubkey": key.public_key_xonly.format().hex(),
         "created_at": int(time.time()) if created_at is None else created_at,
         "kind": kind, "tags": [list(t) for t in tags], "content": content}
    e["id"] = event_id(e)
    e["sig"] = key.sign_schnorr(bytes.fromhex(e["id"])).hex()
    return {k: e[k] for k in FIELDS}


def schnorr_valid(pubkey_bytes, message, sig):
    """BIP-340 verification: False for a key not on the curve as for a wrong signature."""
    try:
        return PublicKeyXOnly(pubkey_bytes).verify(sig, message)
    except ValueError:
        return False


def problem(e, now=None):
    """Why an event is refused, as an OK message's reason after its `invalid:` prefix; None when
    it is well formed, its id its hash and its signature its pubkey's."""
    if not isinstance(e, dict) or not set(FIELDS) <= set(e):
        return "an event has id, pubkey, created_at, kind, tags, content and sig"
    if not all(isinstance(e[k], str) and HEX64.fullmatch(e[k]) for k in ("id", "pubkey")) \
            or not (isinstance(e["sig"], str) and HEX128.fullmatch(e["sig"])):
        return "id and pubkey are 64 lowercase hex characters, sig 128"
    if not all(type(e[k]) is int and e[k] >= 0 for k in ("created_at", "kind")) \
            or e["kind"] > 65535:
        return "created_at and kind are whole numbers, kind at most 65535"
    if not isinstance(e["content"], str) or not isinstance(e["tags"], list) or not all(
            isinstance(t, list) and t and all(isinstance(x, str) for x in t) for t in e["tags"]):
        return "content is a string and tags a list of lists of strings"
    if e["created_at"] > (time.time() if now is None else now) + FUTURE_S:
        return "created_at is too far in the future"
    if event_id(e) != e["id"]:
        return "id is not the hash of the event"
    if not schnorr_valid(bytes.fromhex(e["pubkey"]), bytes.fromhex(e["id"]),
                         bytes.fromhex(e["sig"])):
        return "sig is not the pubkey's signature of the id"
    return None


# Kinds (NIP-01): replaceable ones keep one current version a pubkey, addressable ones one a
# pubkey and d tag
def replaceable(kind):
    return kind in (0, 3) or 10000 <= kind < 20000


def addressable(kind):
    return 30000 <= kind < 40000


def tag(e, name):
    """The first value of e's first tag named name, None when it has none."""
    return next((t[1] for t in e["tags"] if t[0] == name and len(t) > 1), None)


def tags(e, name):
    return [t for t in e["tags"] if t[0] == name and len(t) > 1]


PORTS = {"http": 80, "https": 443}  # a web URL's schemes, each one's default port


def external(text):
    """(its NIP-73 id, k) of a thing named by where it lives, None when text names none (a topic's
    name): an http or https URL normalized as RFC 3986 says (6.2.2 and 6.2.3: scheme and host
    lowercased, the scheme's default port and the fragment dropped, an empty path /), k web; a
    Package URL (ECMA-427: pkg:TYPE/NAME), k pkg, a kind of id NIP-73's table lacks named on its
    pattern: the package alone, canonical as the spec has its type made (packageurl-python, its
    reference implementation: npm's name lowercased and its scope's @ as %40, PyPI's lowercased
    with _ as -), its version, subpath and qualifiers dropped but repository_url, the registry it
    is in, so a review and a listing (gather.py) of one package meet at one id. ValueError for a
    URL naming a user, which would publish it, a port that is none, or a purl with no type or
    name."""
    if text[:4].lower() == "pkg:":
        try:
            p = PackageURL.from_string(text)
        except ValueError as e:
            raise ValueError(f"{text!r} is not a Package URL: pkg:TYPE/NAME, as pkg:npm/left-pad"
                             ) from e
        kept = {k: v for k, v in (p.qualifiers or {}).items() if k == "repository_url"}
        return PackageURL(p.type, p.namespace, p.name, qualifiers=kept).to_string(), "pkg"
    u = urlsplit(text)
    scheme = u.scheme.lower()
    if scheme not in PORTS or not u.hostname:
        return None
    if u.username is not None:
        raise ValueError("a URL naming a user or a password would publish it: name it without")
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    port = "" if u.port in (None, PORTS[scheme]) else f":{u.port}"
    return urlunsplit((scheme, host + port, u.path or "/", u.query, "")), "web"


def external_or_none(text):
    """external's (id, k) of text, None where it is no string, names no thing, or names one
    external refuses: for a reader of what another wrote, which keeps what it can name."""
    try:
        return external(text) if isinstance(text, str) else None
    except ValueError:
        return None


def whole(text, digits):
    """The whole number a tag's value writes in at most so many ASCII digits; None when it is
    not one. str.isdigit passes superscripts, which int refuses, and both, as \\d, read every
    script's digits: a number to no other reader of the event."""
    return int(text) if isinstance(text, str) and re.fullmatch(f"[0-9]{{1,{digits}}}", text) \
        else None


def normalize(name):
    """A topic's d tag from its name, as NIP-54 says: lowercase, whitespace to -, punctuation
    and symbols removed, repeated - collapsed, none leading or trailing; letters of any script
    and numbers kept."""
    out = []
    for ch in name.lower():
        if ch.isspace() or ch == "-":
            out.append("-")
        elif unicodedata.category(ch)[0] in "LNM":
            out.append(ch)
    return "-".join(p for p in "".join(out).split("-") if p)


def address(e):
    """An addressable event's coordinate, kind:pubkey:d, as an `a` tag names it."""
    return f"{e['kind']}:{e['pubkey']}:{tag(e, 'd') or ''}"


def marked(e, marker):
    """The id e names by an e tag with a marker (NIP-54's fork and defer, the ledger's bounty and
    award), if any."""
    return next((t[1] for t in tags(e, "e") if len(t) > 3 and t[3] == marker), None)


def threaded(e):
    """A note's e tags but those marked mention, which quote and answer nothing (NIP-10)."""
    return [t for t in tags(e, "e") if not (len(t) > 3 and t[3] == "mention")]


def root(e):
    """The id of the thread a kind 1 note replies in (NIP-10): its e tag marked root, else (the
    older positional form) its first e tag; None for a note that starts one."""
    es = threaded(e)
    return next((t[1] for t in es if len(t) > 3 and t[3] == "root"), es[0][1] if es else None)


def parent(e):
    """The event a kind 1 note answers directly (NIP-10): its e tag marked reply, else its last,
    the positional form's, or its root alone."""
    es = threaded(e)
    return next((t[1] for t in es if len(t) > 3 and t[3] == "reply"), es[-1][1] if es else None)


# Filters (NIP-01)
LISTS = {"ids": str, "authors": str, "kinds": int}


def letter(k):
    """The tag a filter's key asks for, the x of #x: one letter, a to z or A to Z (NIP-01's
    #<single-letter (a-zA-Z)>); None for any other key."""
    return k[1] if re.fullmatch("#[a-zA-Z]", k) else None


def filter_problem(f):
    """Why a REQ's filter is refused, as a CLOSED message's reason after `invalid:`; None if
    it is one."""
    if not isinstance(f, dict):
        return "a filter is a JSON object"
    for k, v in f.items():
        if k in LISTS or letter(k):
            want = LISTS.get(k, str)
            if not isinstance(v, list) or not all(type(x) is want for x in v):
                return f"{k} is a list of {'integers' if want is int else 'strings'}"
            if k in ("ids", "authors", "#e", "#p") and not all(HEX64.fullmatch(x) for x in v):
                return f"{k} holds 64 lowercase hex characters each"
            if k == "kinds" and not all(0 <= x <= 65535 for x in v):
                return "kinds holds 0 to 65535 each"
        elif k.startswith("#"):
            return "a tag is asked for by # and one letter, a to z or A to Z"
        elif k in ("since", "until", "limit"):
            if type(v) is not int or v < 0:
                return f"{k} is a whole number"
        elif k == "search":
            if not isinstance(v, str):
                return "search is a string"
    return None


def subscribed(f):
    """A filter as a subscription holds it, for matches: each list a set, a value it names
    twice held once, its tags' by the letter each asks for, and nothing a live match does not
    read (limit; search, which the relay reads)."""
    return {**{k: frozenset(v) if k in LISTS else v for k, v in f.items()
               if k in LISTS or k in ("since", "until")},
            "tags": {name: frozenset(v) for k, v in f.items() if (name := letter(k))}}


def values(f):
    """How many values a filter holds in its lists, as subscribed holds it."""
    return sum(len(f[k]) for k in LISTS if k in f) + sum(map(len, f["tags"].values()))


def tagged(e):
    """An event's tags as a filter asks for them: each name's first values (NIP-01)."""
    found = {}
    for t in e["tags"]:
        if len(t) > 1:
            found.setdefault(t[0], set()).add(t[1])
    return found


def matches(e, f, tags=None):
    """Whether e passes f, a filter as subscribed holds it, all its conditions, each a lookup;
    search is the relay's to judge. tags: e's (tagged), read once by one who matches it
    against many."""
    if "ids" in f and e["id"] not in f["ids"]:
        return False
    if "authors" in f and e["pubkey"] not in f["authors"]:
        return False
    if "kinds" in f and e["kind"] not in f["kinds"]:
        return False
    if "since" in f and e["created_at"] < f["since"]:
        return False
    if "until" in f and e["created_at"] > f["until"]:
        return False
    tags = tagged(e) if tags is None else tags
    return not any(asked.isdisjoint(tags.get(name, ())) for name, asked in f["tags"].items())


# bech32 (BIP-173) and NIP-19's names: npub, note, and naddr, nevent with TLV
CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


_GEN = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
# the generators' XOR for each value of the checksum's top five bits: one lookup a symbol
_TOP = [reduce(xor, (g for i, g in enumerate(_GEN) if t >> i & 1), 0) for t in range(32)]


def _polymod(values):
    chk = 1
    for v in values:
        chk = (chk & 0x1FFFFFF) << 5 ^ v ^ _TOP[chk >> 25]
    return chk


def _expand(hrp):
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _bits(data, frm, to, pad):
    """BIP-173's convertbits, its accumulator held to the bits it still needs."""
    acc = bits = 0
    out = []
    held = (1 << (frm + to - 1)) - 1
    for v in data:
        acc = ((acc << frm) | v) & held
        bits += frm
        while bits >= to:
            bits -= to
            out.append((acc >> bits) & ((1 << to) - 1))
    if pad and bits:
        out.append((acc << (to - bits)) & ((1 << to) - 1))
    elif not pad and (bits >= frm or (acc << (to - bits)) & ((1 << to) - 1)):
        raise ValueError("bad padding")
    return out


def bech32(hrp, data):
    words = _bits(data, 8, 5, True)
    chk = _polymod(_expand(hrp) + words + [0] * 6) ^ 1
    return hrp + "1" + "".join(CHARSET[w] for w in words + [(chk >> 5 * (5 - i)) & 31
                                                            for i in range(6)])


BECH32_MOST = 5000  # characters of a name, nostr-tools' Bech32MaxSize


def unbech32(text):
    """(hrp, bytes) of a bech32 string; ValueError when it is not one: BIP-173's, but as long as
    BECH32_MOST, as NIP-19's names are."""
    if len(text) > BECH32_MOST:
        raise ValueError(f"not bech32: longer than {BECH32_MOST} characters")
    if text != text.lower() and text != text.upper():
        raise ValueError(f"not bech32: mixed case: {text[:20]}")
    text = text.lower()
    hrp, _, rest = text.rpartition("1")
    if not hrp or len(rest) < 6 or any(c not in CHARSET for c in rest):
        raise ValueError(f"not bech32: {text[:20]}")
    words = [CHARSET.index(c) for c in rest]
    if _polymod(_expand(hrp) + words) != 1:
        raise ValueError(f"bad checksum: {text[:20]}")
    return hrp, bytes(_bits(words[:-6], 5, 8, False))


def npub(pubkey_hex):
    return bech32("npub", bytes.fromhex(pubkey_hex))


def note(id_hex):
    return bech32("note", bytes.fromhex(id_hex))


def nsec(secret_hex):
    return bech32("nsec", bytes.fromhex(secret_hex))


def secret(given=""):
    """A secret key's hex: given's, an nsec1 (NIP-19) or 64 hex characters, or one made when
    given is empty. ValueError when given is neither or no key, its words never quoting it, as
    a log might keep them."""
    if not given:
        return PrivateKey().secret.hex()
    with contextlib.suppress(ValueError):
        hrp, raw = ("nsec", bytes.fromhex(given)) if HEX64.fullmatch(given.lower()) \
            else unbech32(given)
        if hrp == "nsec" and len(raw) == 32:
            return PrivateKey(raw).secret.hex()  # ValueError: 0, or not under the curve's order
    raise ValueError("an nsec is a secret key, nsec1 or 64 hex characters (NIP-19)")


def named(text):
    """Whether text names an event by its id: 64 hex characters, a note1 or an nevent1, a nostr:
    link too."""
    return bool(HEX64.fullmatch(text)) or text.startswith(
        ("note1", "nevent1", "nostr:note1", "nostr:nevent1"))


NAMED = 255  # bytes of a d tag a naddr holds: it writes each part's length in one byte


def naddr(kind, pubkey_hex, d, relays=()):
    """The NIP-19 name of an addressable event's coordinate: d, any relays, its author, its kind."""
    tlv = bytes([0, len(d.encode())]) + d.encode()
    for r in relays:
        tlv += bytes([1, len(r.encode())]) + r.encode()
    tlv += bytes([2, 32]) + bytes.fromhex(pubkey_hex) + bytes([3, 4]) + kind.to_bytes(4, "big")
    return bech32("naddr", tlv)


def nevent(id_hex, author=None, kind=None, relays=()):
    """The NIP-19 name of an event: its id, any relays, its author and its kind where given."""
    tlv = bytes([0, 32]) + bytes.fromhex(id_hex)
    for r in relays:
        tlv += bytes([1, len(r.encode())]) + r.encode()
    tlv += bytes([2, 32]) + bytes.fromhex(author) if author else b""
    tlv += bytes([3, 4]) + kind.to_bytes(4, "big") if kind is not None else b""
    return bech32("nevent", tlv)


LINKED = re.compile(r"nostr:((?:note|nevent)1[02-9ac-hj-np-z]+)")  # a text's link to an event
# (NIP-21), as a topic's version cites one: what a version's talkers earn by (ledger.cited)


def cited(text):
    """[(link, id)]: each nostr: link a text makes to an event (LINKED), as written and in order,
    with the id it names, None where it names none (it does not decode, or holds no id)."""
    out = []
    for name in LINKED.findall(text):
        try:
            id = decode(name).get("id")
        except ValueError:
            id = None
        out.append((name, id if id and HEX64.fullmatch(id) else None))
    return out


def decode(text):
    """A NIP-19 name (npub, note, naddr, nevent; a nostr: link too) as a dict of its parts."""
    hrp, data = unbech32(text.removeprefix("nostr:"))

    def sized(v, n=32):
        if len(v) != n:
            raise ValueError(f"a name's key, id or kind of {len(v)} bytes, not {n}: {text[:20]}")
        return v
    if hrp in ("npub", "note"):
        return {"type": hrp, {"npub": "pubkey", "note": "id"}[hrp]: sized(data).hex()}
    if hrp not in ("naddr", "nevent"):
        raise ValueError(f"not a name Vouch reads: {hrp}")
    found = {"type": hrp, "relays": []}
    while data:
        if len(data) < 2 or len(data) < 2 + data[1]:
            raise ValueError(f"a name cut short: {text[:20]}")
        t, v, data = data[0], data[2:2 + data[1]], data[2 + data[1]:]
        if t == 0:
            found["identifier" if hrp == "naddr" else "id"] = \
                v.decode() if hrp == "naddr" else sized(v).hex()
        elif t == 1:
            found["relays"].append(v.decode())
        elif t == 2:
            found["pubkey"] = sized(v).hex()
        elif t == 3:
            found["kind"] = int.from_bytes(sized(v, 4), "big")
    return found
