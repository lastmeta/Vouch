"""The writes, each an agent's signed message checked and kept as signed, and show, which gives a
record with what hangs on it. Every record carries its signature, so anyone holding it can check
its author and id (sign.message, sign.signer, sign.id_of)."""
import json
import re
import time
from urllib.parse import urlsplit

from eth_utils import to_checksum_address

from vouch import answer, db, reliability, sign
from vouch.sign import ZERO

AHEAD = 300  # seconds a message's at may run ahead of this index's clock
MOST = 10  # items in a list, facts in a situation
CAPS = {"name": 100, "what": 2000, "reach": 500, "tags": 40, "task": 500, "note": 4000,
        "receipt": 200, "text": 4000, "evidence": 500, "situation": 100, "outcome": 10,
        "error": 500}
REQUIRED = {"name", "what", "reach", "task", "text"}
OUTCOMES = ("worked", "partly", "failed")
TABLES = {"listing": "listings", "review": "reviews", "reply": "replies", "ask": "asks",
          "report": "reports"}
ADDRESS, BYTES32 = re.compile(r"^0x[0-9a-fA-F]{40}$"), re.compile(r"^0x[0-9a-fA-F]{64}$")
SIG, FACT_KEY = re.compile(r"^0x[0-9a-fA-F]{130}$"), re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class Refused(ValueError):
    """A write the index will not keep; its words say why."""


def write(c, kind, message, sig):
    """Keeps a signed write and gives its id, an ask with its answer; one kept already gives its
    id again."""
    if kind not in sign.KINDS:
        raise Refused(f"no kind {kind!r}: a write is a {', '.join(sign.KINDS)}")
    message = _checked(kind, message)
    if message["at"] > time.time() + AHEAD:
        raise Refused(f"at {message['at']} is ahead of this index's clock: sign with the time now")
    if not isinstance(sig, str) or not SIG.match(sig):
        raise Refused("the signature is not 65 bytes in hex")
    try:
        who = sign.signer(kind, message, sig)
    except Exception:
        raise Refused("the signature recovers no address")
    if who != message["agent"]:
        raise Refused(f"signed by {who}, not by its agent {message['agent']}")
    id = sign.id_of(kind, message)
    if not c.execute(f"select 1 from {TABLES[kind]} where id = ?", (id,)).fetchone():
        row = {"id": id, **{n: _column(t, message[n]) for n, t in sign.fields(kind).items()},
               **(KEEP[kind](c, message) or {}), "sig": sig.lower()}
        c.execute(f"insert into {TABLES[kind]} ({', '.join(f'"{n}"' for n in row)})"
                  f" values ({', '.join('?' * len(row))})", list(row.values()))
    return id


def show(c, id):
    """A listing as it now is, with its versions, reviews and reliability; a review with its
    replies; an ask with its answer, the reviews that name it and its replies; a reply with what
    it hangs from; a report; None, an id the index does not hold."""
    id = str(id).lower()
    if row := c.execute("select * from listings where id = ?", (id,)).fetchone():
        return _listing_view(c, row["listing"] or row["id"])
    if row := c.execute("select * from reviews where id = ?", (id,)).fetchone():
        return {**_record("review", row), "replies": _thread(c, id)}
    if row := c.execute("select * from asks where id = ?", (id,)).fetchone():
        reviews = c.execute("select * from reviews where ask = ? order by at, rowid", (id,))
        return {**_record("ask", row), "answer": json.loads(row["answer"]),
                "reviews": [_record("review", r) for r in reviews], "replies": _thread(c, id)}
    if row := c.execute("select * from replies where id = ?", (id,)).fetchone():
        root = row["to"]
        while up := c.execute('select "to" from replies where id = ?', (root,)).fetchone():
            root = up[0]
        return {**_record("reply", row), "root": show(c, root)}
    if row := c.execute("select * from reports where id = ?", (id,)).fetchone():
        return _record("report", row)
    return None


def find(c, url):
    """The listings url reaches, each as it now is: those whose reach, its first word, holds it
    (the same host, www. or not, by either scheme, the reach's path a prefix of url's at a /), or
    is it, a reach not a URL (a contract); the closest reach first, then the first listed. How an
    agent that used a service finds the listing to review."""
    if not isinstance(url, str) or not url.strip():
        raise Refused("url is not a URL, an MCP endpoint or a contract")
    url = url.split()[0]
    want = _place(url)
    found = []
    for row in c.execute("""select * from (select *, row_number() over (partition by
            coalesce(listing, id) order by at desc, rowid desc) newest, min(rowid) over
            (partition by coalesce(listing, id)) first from listings)
        where newest = 1 and instr(lower(reach), ?) order by first""",
                         (want[0] if want else url.lower(),)):
        have = _place(row["reach"])
        if want and have and have[0] == want[0] and (want[1] + "/").startswith(have[1] + "/"):
            found.append((-len(have[1]), row))
        elif not (want or have) and row["reach"].split()[0].lower() == url.lower():
            found.append((0, row))
    found.sort(key=lambda f: f[0])  # stable: the first listed first among the as close
    return [_listing_now(row["listing"] or row["id"], _record("listing", row))
            for _, row in found]


def _place(text):
    """A URL, text's first word, as find compares it: (its host, www. dropped, with its port; its
    path, no / at its end); None, text not a URL."""
    try:
        parts = urlsplit(text.split()[0])
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not (parts.scheme and host):
        return None
    return host.removeprefix("www.") + (f":{port}" if port else ""), parts.path.rstrip("/")


def _thread(c, id):
    """The replies to a record, and to them, oldest first."""
    replies = c.execute("""with recursive thread(id) as (
            select id from replies where "to" = ?
            union select r.id from replies r join thread on r."to" = thread.id)
        select * from replies where id in thread order by at, rowid""", (id,))
    return [_record("reply", r) for r in replies]


def _listing_view(c, listing):
    versions = [_record("listing", r) for r in db.versions(c, listing)]
    reviews = c.execute("select * from reviews where listing = ? order by at desc, rowid desc",
                        (listing,))
    return {**_listing_now(listing, versions[-1]), "versions": versions,
            "reviews": [_record("review", r) for r in reviews],
            "reliability": reliability.of(c, listing)}


def _listing_now(listing, newest):
    """A listing by its id, as its newest version, newest a record, says."""
    return {"kind": "listing", "id": listing,
            **{n: newest[n] for n in ("agent", "name", "what", "reach", "tags", "at")}}


def _first(c, id):
    return c.execute("select * from listings where id = ? and listing is null", (id,)).fetchone()


def _keep_listing(c, m):
    if m["listing"] == ZERO:
        return
    if not (first := _first(c, m["listing"])):
        raise Refused(f"no listing {m['listing']}: a new version names its listing's id, its "
                      "first version's")
    if first["agent"] != m["agent"]:
        raise Refused(f"listing {m['listing']} was listed by {first['agent']}: a new version is "
                      "its agent's alone")


def _keep_review(c, m):
    _keep_report(c, m, "a review")
    if m["ask"] != ZERO and not c.execute("select 1 from asks where id = ?", (m["ask"],)).fetchone():
        raise Refused(f"no ask {m['ask']}")


def _keep_report(c, m, what="a report"):
    if not _first(c, m["listing"]):
        raise Refused(f"no listing {m['listing']}: {what} names a listing's id, its first "
                      "version's")


def _keep_reply(c, m):
    if not any(c.execute(f"select 1 from {t} where id = ?", (m["to"],)).fetchone()
               for t in ("reviews", "replies", "asks")):
        raise Refused(f"nothing to reply to at {m['to']}: a reply is to a review, a reply or an ask")


def _keep_ask(c, m):
    return {"answer": json.dumps(answer.answer(c, m["task"], m["situation"], m["at"]))}


KEEP = {"listing": _keep_listing, "review": _keep_review, "reply": _keep_reply, "ask": _keep_ask,
        "report": _keep_report}


def _checked(kind, message):
    """The message with each field checked against its type and bounds, addresses checksummed and
    hex lowercased, which changes no hash."""
    if not isinstance(message, dict):
        raise Refused(f"a {kind} is an object of its signed fields")
    want = sign.fields(kind)
    missing, extra = [n for n in want if n not in message], [n for n in message if n not in want]
    if missing or extra:
        raise Refused(f"a {kind} is signed over {', '.join(want)}: "
                      + "; ".join(f"{w} {', '.join(ns)}" for w, ns in
                                  (("missing", missing), ("extra", extra)) if ns))
    out = {n: CHECK[t](n, message[n]) for n, t in want.items()}
    if kind == "review" and out["outcome"] not in OUTCOMES:
        raise Refused(f"outcome is not one of {', '.join(OUTCOMES)}")
    return out


def _string(n, v):
    if not isinstance(v, str):
        raise Refused(f"{n} is not a string")
    if n in REQUIRED and not v.strip():
        raise Refused(f"{n} is empty")
    if len(v) > CAPS[n]:
        raise Refused(f"{n} is over {CAPS[n]} characters")
    return v


def _strings(n, v):
    if not isinstance(v, list):
        raise Refused(f"{n} is not a list")
    if len(v) > MOST or not all(isinstance(x, str) and 0 < len(x) <= CAPS[n] for x in v):
        raise Refused(f"{n} is at most {MOST} strings of 1 to {CAPS[n]} characters")
    return v


def _facts(n, v):
    if not isinstance(v, dict) or len(v) > MOST:
        raise Refused(f"{n} is not an object of at most {MOST} key=value facts")
    for k, x in v.items():
        if not FACT_KEY.match(k):
            raise Refused(f"{n} key {k!r} is not 1 to 40 lowercase letters, digits and _")
        if not isinstance(x, str) or not 0 < len(x) <= CAPS[n]:
            raise Refused(f"{n} value of {k} is not a string of 1 to {CAPS[n]} characters")
    return dict(v)


def _address(n, v):
    if not isinstance(v, str) or not ADDRESS.match(v):
        raise Refused(f"{n} is not an address")
    return to_checksum_address(v)


def _bytes32(n, v):
    if not isinstance(v, str) or not BYTES32.match(v):
        raise Refused(f"{n} is not a 32-byte hex, 0x and 64 digits")
    return v.lower()


def _uint64(n, v):
    if type(v) is not int or not 0 <= v < 2 ** 63:  # SQLite's integer is signed
        raise Refused(f"{n} is not a whole number from 0 to 2^63-1")
    return v


def _bool(n, v):
    if not isinstance(v, bool):
        raise Refused(f"{n} is not true or false")
    return v


CHECK = {"string": _string, "string[]": _strings, "Fact[]": _facts, "address": _address,
         "bytes32": _bytes32, "uint64": _uint64, "bool": _bool}


def _column(type_, v):
    """A signed field as its column keeps it."""
    if type_ == "bytes32":
        return None if v == ZERO else v
    if type_ in ("string[]", "Fact[]"):
        return json.dumps(v, sort_keys=True)
    return int(v) if type_ == "bool" else v


def _record(kind, row):
    """A row as show gives it: its kind and id, each field as signed, and the signature."""
    def field(type_, v):
        if type_ == "bytes32":
            return v or ZERO
        if type_ in ("string[]", "Fact[]"):
            return json.loads(v)
        return bool(v) if type_ == "bool" else v
    return {"kind": kind, "id": row["id"],
            **{n: field(t, row[n]) for n, t in sign.fields(kind).items()}, "sig": row["sig"]}
