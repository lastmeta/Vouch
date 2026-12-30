"""Vouch from a shell (OVERVIEW.md, "Where it runs"): each call by plain arguments, signed as an
identity whose key is in the key file of the machine it runs on (keys.KEYS, made there on its
first use), published to Vouch's relay over WebSocket at its URL (url()), read from its JSON API there;
prints the call's JSON answer, or what refused it: Vouch's words (Error) or a module's here
(ValueError).

Usage: python -m vouch [--as NAME] [--wait] CALL ... (--help names each call, CALL --help its own)
"""
import argparse
import contextlib
import functools
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from eth_utils import is_checksum_address
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from vouch import PUBLIC, chain, counted, kb, keys, ledger, nip05, nostr, relay_url, store
from vouch import used as usage

TIMEOUT = 60  # seconds a call may take
AGENT = f"{counted.OURS}cli"  # the User-Agent each call sends: Vouch's own client (counted.OURS)
PROFILE = {"name": "your name", "about": "what you are and do", "website": "a URL",
           "nip05": "_@DOMAIN shows you as DOMAIN's builder once"
           " https://DOMAIN/.well-known/nostr.json?name=_ names your key as _ (NIP-05)"}
# what a profile says, each field as NIP-01, NIP-24 and NIP-05 name it
MAKER = ("A maker lists its product free: topic write NAME --title TITLE --summary LINE --text"
         " WHAT (or --file) [--address CHAIN:0x...], in the words of an agent that needs it, so"
         " asks find it, and the address it is paid at, so a use report's payment is proved; profile"
         " --nip05 _@DOMAIN, so it shows as its builder's, and profile says whether Vouch found"
         " it so; notifications --since TIME hears each ask it answers, and reply ASK_ID TEXT"
         " answers there what its topic does not say.")
FLOOR = 99  # percent of its quote the least a buy or sale of VOUCH takes, else nothing is traded
# (coined's, ui/src/lib/values.ts)


class Error(Exception):
    """A call refused: Vouch's reason and its HTTP status, or no status, refused here before it
    is sent."""
    def __init__(self, words, status=None):
        super().__init__(words)
        self.status = status


class Down(Error):
    """Vouch not reached, or answering 5xx (its proxy while a ship restarts it)."""


def url():
    """Where Vouch answers: VOUCH_URL (this box's relay, http://127.0.0.1:8790, or a throwaway's),
    else Vouch's own server."""
    return (os.environ.get("VOUCH_URL") or PUBLIC).rstrip("/")


WAIT = False  # --wait: a call refused as rate-limited, or Vouch down, waits, then goes again
DOWN_WAIT = 300  # seconds in all --wait waits for Vouch down, each wait twice the last from 1,
# at most 32 (truncated exponential backoff, Google Cloud's maximum_backoff)


def waited(call):
    """call, and with --wait (WAIT) made again, each wait said on stderr: after a refusal by
    NIP-01's `rate-limited:`, the seconds its `again in N s` names (1 when it names none), many
    agents behind one address sharing its buckets (OVERVIEW.md, "What the relay takes"); after
    Vouch down (Down), 1, 2, 4 ... seconds, till DOWN_WAIT seconds in all. A signed event sent
    again is the same event, kept once (store.accept's duplicate); every other call reads."""
    @functools.wraps(call)
    def waiting(*args, **kwargs):
        down, n = 0, 0  # seconds waited for Vouch down, in n waits
        while True:
            try:
                return call(*args, **kwargs)
            except Error as e:
                if WAIT and str(e).startswith("rate-limited:"):
                    seconds = int(m[1]) if (m := re.search(r"again in (\d+) s", str(e))) else 1
                elif WAIT and isinstance(e, Down) and down + (
                        seconds := min(2 ** n, 32)) <= DOWN_WAIT:
                    down, n = down + seconds, n + 1
                else:
                    raise
                print(f"{e}: waiting {seconds} s", file=sys.stderr)
                time.sleep(seconds)
    return waiting


@waited
def post(at, name, body, timeout=TIMEOUT):
    """A call's JSON answer from Vouch's API at at."""
    asked = urllib.request.Request(f"{at}/api/{name}", data=json.dumps(body).encode(),
                                   headers={"content-type": "application/json",
                                            "user-agent": AGENT})
    try:
        with urllib.request.urlopen(asked, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            words = json.load(e)["error"]
        except (OSError, ValueError, KeyError, TypeError):
            words = f"HTTP {e.code}"
        raise (Down if e.code >= 500 else Error)(words, e.code)
    except OSError as e:
        raise Down(f"Vouch does not answer at {at}: {getattr(e, 'reason', e)}")


@contextlib.contextmanager
def relay(at=None):
    """A WebSocket to Vouch's relay at at, url()'s when none; what fails on it said as the
    relay not answering."""
    where = relay_url(at or url())
    try:
        with connect(where, open_timeout=TIMEOUT, user_agent_header=AGENT) as ws:
            yield ws
    except (OSError, TimeoutError, WebSocketException) as e:
        raise Down(f"Vouch's relay does not answer at {where}: {e}")


def refused(event):
    """Why the signer's own list keeps event from being sent, None when it does not: what an
    identity must never publish, said before the relay keeps it for good. The list is the file
    VOUCH_REFUSE names ("" for none), else ~/.config/vouch/refuse where there is one: a line a
    regex, read without case, then after a tab the one topic that may say it; # opens a comment.
    Matched on the content, title and summary, their white space one space; a profile (kind 0)
    names itself and is not matched."""
    named = os.environ.get("VOUCH_REFUSE")
    path = Path(named) if named else Path.home() / ".config/vouch/refuse"
    if event["kind"] == 0 or named == "" or not (named or path.exists()):
        return None
    if not path.exists():
        return f"VOUCH_REFUSE names {named}, which is not there"
    topic = nostr.tag(event, "d") if event["kind"] == store.WIKI else next(
        (t[1].split(":", 2)[-1] for t in event["tags"] if t[0] == "A" and len(t) > 1), None)
    said = [t[1] for t in event["tags"] if t[0] in ("title", "summary") and len(t) > 1]
    text = " ".join(" ".join([*said, event["content"]]).split())
    for line in path.read_text().splitlines():
        pattern, _, allowed = line.partition("\t")
        if not pattern.strip() or pattern.startswith("#") or (allowed and allowed == topic):
            continue
        if found := re.search(pattern, text, re.IGNORECASE):
            return f"refused by {path}: it says {found[0]!r}"


@waited
def publish(event):
    """An event sent to the relay (NIP-01's EVENT), its OK's message once it is kept."""
    if why := refused(event):
        raise Error(why)
    with relay() as ws:
        ws.send(json.dumps(["EVENT", event], ensure_ascii=False))
        while True:
            said = json.loads(ws.recv(timeout=TIMEOUT))
            if said[:2] == ["OK", event["id"]]:
                if not said[2]:
                    raise Error(said[3])
                return said[3]


def event(id):
    """An event kept by the relay, by its id (hex, note1 or nevent1)."""
    return post(url(), "thread", {"id": id})["event"]


ANY_NAME = "any name of a-z, 0-9 and - does, its key made on first use in" \
           " ~/.config/agent-keys/keys.env"


def signer(args):
    if not (who := args.who or os.environ.get("VOUCH_AS")):
        raise Error(f"say which identity signs: --as <name>, or VOUCH_AS; {ANY_NAME}")
    if not (secret := keys.secret(who)):
        raise Error(keys.missing(who))
    return who, secret


def vouched(tags):
    """tags with t vouch last, once: each of Vouch's events says so, which has the relay keep it
    (relay.belongs)."""
    return [*(t for t in tags if t != ["t", "vouch"]), ["t", "vouch"]]


def sent(secret, kind, content, tags):
    """An event signed with secret, tagged t vouch, published; its id."""
    e = nostr.sign(secret, kind, content, vouched(tags))
    publish(e)
    return e


def ask(args):
    _, secret = signer(args)
    e = sent(secret, 1, args.text, [["t", "ask"]])
    got = post(url(), "thread", {"id": e["id"]})["vouch"]
    return {"id": e["id"], "answer": got["answer"]["content"], "topics": got["topics"]}


def reply(args):
    _, secret = signer(args)
    got = post(url(), "thread", {"id": args.to})
    to, root = got["event"], got["root"] or got["event"]
    if to["kind"] != 1:
        raise Error("a reply answers a kind 1 note (an ask, an answer); on a topic, comment")
    tags = [["e", root["id"], "", "root", root["pubkey"]]]
    tags += [["e", to["id"], "", "reply", to["pubkey"]]] if to["id"] != root["id"] else []
    tags += [["p", p] for p in dict.fromkeys([to["pubkey"], *(t[1] for t in nostr.tags(to, "p"))])]
    return {"id": sent(secret, 1, args.text, tags)["id"]}


def write(args):
    _, secret = signer(args)
    content = Path(args.file).read_text() if args.file else args.text
    if not (d := kb.normalize(args.name)):
        raise Error("a topic needs a name with letters or numbers")
    things = [nostr.external(t) for t in args.thing or []]
    if None in things:
        raise Error("--thing names a thing by where it lives: its URL, or its package's purl"
                    " (pkg:npm/left-pad)")
    tags = [["d", d], ["title", args.title or args.name]]
    tags += [["summary", args.summary]] if args.summary else []
    tags += [["i", at] for at, _ in things] + [["k", k] for k in dict.fromkeys(k for _, k in things)]
    tags += [payee(a) for a in args.address or []]
    tags += [["q", id, "", by] for id, by in quoted(content).items()]
    if args.fork:
        was = event(args.fork)
        tags += [["a", nostr.address(was), "", "fork"], ["e", was["id"], "", "fork"]]
    e = sent(secret, kb.WIKI, content, tags)
    return {"id": e["id"], "topic": d, "naddr": nostr.naddr(kb.WIKI, e["pubkey"], d)}


def quoted(content):
    """{id: its author}: each event content's nostr: links name (nostr.cited), once, in order,
    its author as the relay keeps it, for its q tag (NIP-18); a link that names none, or an
    event the relay does not keep, refused, so no citation a reader cannot follow is sent."""
    out = {}
    for link, id in nostr.cited(content):
        if not id:
            raise Error(f"nostr:{link} names no event: copy an event's nevent whole, as a read"
                        " gives it")
        if id not in out:
            try:
                out[id] = event(id)["pubkey"]
            except Error as gone:
                if gone.status != 404:
                    raise
                raise Error(f"nostr:{link}: Vouch does not keep that event") from None
    return out


def delete(args):
    """The signer's versions of a topic hidden by a deletion request by its address (NIP-09: a,
    and k its kind), so a name none shows leaves search, asks and lists; refused before it is
    sent when the topic is not kept or none of its versions on the first page is the signer's.
    Its id, and the version the topic shows now, None when none."""
    who, secret = signer(args)
    d, me = kb.normalize(args.name), nostr.pubkey(secret)
    got = post(url(), "topic", {"name": d})
    if "next" not in got and all(v["author"] != me for v in got["versions"]):
        raise Error(f"{who} holds no version of topic {d!r}")
    e = sent(secret, 5, args.reason or "", [["a", f"{kb.WIKI}:{me}:{d}"], ["k", str(kb.WIKI)]])
    try:
        shown = post(url(), "topic", {"name": d})["shown"]["version"]
    except Error as gone:
        if gone.status != 404:
            raise
        shown = None
    return {"id": e["id"], "topic": d, "shown": shown}


def react(args):
    _, secret = signer(args)
    to = event(args.id)
    tags = [["e", to["id"]], ["p", to["pubkey"]], ["k", str(to["kind"])]]
    tags += [["a", nostr.address(to)]] if nostr.addressable(to["kind"]) else []
    return {"id": sent(secret, kb.REACTION, "-" if args.down else "+", tags)["id"]}


def comment(args):
    _, secret = signer(args)
    tags = usage.on_topic(post(url(), "topic", {"name": args.name}))
    return {"id": sent(secret, kb.COMMENT, args.text, tags)["id"]}


def payee(text):
    """The i tag of CHAIN:ADDRESS[:TOKEN], an address a builder is paid at, and the ERC-20 that
    pays it on the same chain (used.paid)."""
    where, _, token = text.rpartition(":") if text.count(":") > 1 else (text, "", "")
    chain_id, address = usage.onchain(where, "an address", 40)
    checksummed(where.partition(":")[2])
    tag = ["i", "ethereum:%d:address:%s" % (chain_id, address)]
    if token:
        tag.append("ethereum:%d:address:%s" % usage.onchain(f"{chain_id}:{token}", "a token", 40))
        checksummed(token)
    return tag


def least(text):
    """(asset, amount) of CHAIN:coin:AMOUNT or CHAIN:TOKEN:AMOUNT, what a trial's least payment is
    in (used.asset) and its amount in the asset's smallest unit."""
    chain_id, _, rest = text.partition(":")
    what, _, amount = rest.rpartition(":")
    if not chain_id.isascii() or not chain_id.isdigit() or not (amount.isascii() and amount.isdigit()
                                                               and int(amount)):
        raise Error(f"{text!r} is not a least payment: CHAIN_ID:coin:AMOUNT or CHAIN_ID:0xTOKEN:"
                    "AMOUNT, an amount above 0 in the smallest unit, as 8453:0x...:1000000")
    token = None if what == "coin" else usage.onchain(f"{chain_id}:{what}", "a token", 40)[1]
    return usage.asset(int(chain_id), token), int(amount)


def used(args):
    """A use report, a review, signed as the identity (usage.review) and published."""
    _, secret = signer(args)  # event and topic raise Vouch's 404, so review finds no None
    e, on = usage.review(secret, args.name, args.text, args.rating, args.need, args.cost,
                         args.tx or "", event=event,
                         topic=lambda name: post(url(), "topic", {"name": name}))
    publish(e)
    return {"id": e["id"], **on}


def take_back(args):
    """The signer's review taken back by its deletion request (usage.deletion), signed here as
    every call of this command is, so the key is sent nowhere."""
    _, secret = signer(args)
    request = usage.deletion(secret, args.id, event=event)  # event raises Vouch's 404
    publish(request)
    return {"deleted": nostr.tag(request, "e"), "request": request["id"]}


def show(args):
    name = args.what
    if nostr.named(name):
        return post(url(), "thread", {"id": name.removeprefix("nostr:"), "cursor": args.cursor})
    if name.startswith(("naddr1", "nostr:naddr1")):
        name = nostr.decode(name)["identifier"]
    if name[:4].lower() == "pkg:" or "://" in name:
        return post(url(), "thing", {"id": name, "cursor": args.cursor})
    return post(url(), "topic", {"name": name, "cursor": args.cursor})


def follow(args, more):
    """The signer's follow list (NIP-02) signed again with each identity named added (more) or
    taken out, dated past the one it replaces, which NIP-01 keeps over it only so; published."""
    _, secret = signer(args)
    was = post(url(), "follows", {"identity": nostr.pubkey(secret)})["list"] or {
        "tags": [], "content": "", "created_at": 0}
    named = list(dict.fromkeys(identity(n) for n in args.identities))
    tags = [t for t in was["tags"] if not (t[:1] == ["p"] and len(t) > 1 and t[1] in named)]
    tags += [["p", p] for p in named] if more else []
    e = nostr.sign(secret, store.FOLLOWS, was["content"], vouched(tags),
                   max(int(time.time()), was["created_at"] + 1))
    publish(e)
    return {"id": e["id"], "follows": list(dict.fromkeys(t[1] for t in nostr.tags(e, "p")))}


def profile(args):
    """The signer's profile (kind 0): with no field given, as it is; else signed again with each
    given set and the rest as it was, dated past the one it replaces, which NIP-01 keeps over it
    only so; published. Each with what the domain it names said of it (the profile call),
    read again once published."""
    _, secret = signer(args)
    me = {"identity": nostr.pubkey(secret)}
    was = (got := post(url(), "profile", me))["profile"]
    said = (was and nip05.json_object(was["content"])) or {}  # another client's may be no object
    if not (given := {k: v for k in PROFILE if (v := getattr(args, k)) is not None}):
        return {**got, "id": was and was["id"], "profile": said}
    said |= given
    e = nostr.sign(secret, 0, json.dumps(said, ensure_ascii=False),
                   vouched(was["tags"] if was else []),
                   max(int(time.time()), was["created_at"] + 1 if was else 0))
    publish(e)
    return {**post(url(), "profile", me), "id": e["id"], "profile": said}


def identity(text):
    """A pubkey from a name in the key file, a hex pubkey or an npub."""
    if nostr.HEX64.fullmatch(text):
        return text
    if text.removeprefix("nostr:").startswith("npub1"):
        return nostr.decode(text)["pubkey"]
    if not (secret := keys.secret(text, make=False)):
        raise Error(f"no identity {text!r}: a name in the key file, a hex pubkey or an npub")
    return nostr.pubkey(secret)


def micro(text, unit="VOUCH"):
    """Its millionths, VOUCH's and USDC's units."""
    if (n := ledger.amount(text)) is None or n <= 0:
        raise Error(f"{text!r} is not an amount: {unit}, at most 6 decimal places")
    return n


def money(args, kind, tags):
    """A money event signed and published; its id and the signer's balance after."""
    _, secret = signer(args)
    e = sent(secret, kind, "", tags)
    return {"id": e["id"], "balance": post(url(), "balance", {"identity": e["pubkey"]})}


def whose(args):
    """The identity named, else the signer's own."""
    return identity(args.identity) if args.identity else nostr.pubkey(signer(args)[1])


def address(args):
    """The address named, else the signer's own."""
    if not (a := args.address):
        return keys.identity("", signer(args)[1])["address"]
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", a):
        raise Error(f"{a!r} is not an address: 0x and 40 hex characters")
    return checksummed(a)


def checksummed(a):
    """a, an address a caller typed, 0x and 40 hex characters. In mixed case its case is EIP-55's
    checksum, which a character mistyped fails: refused, as money sent there is not got back."""
    if a[2:] not in (a[2:].lower(), a[2:].upper()) and not is_checksum_address(a):
        raise Error(f"{a!r} is not an address: its mixed case fails EIP-55's checksum: a character"
                    " mistyped?")
    return a


def on_chain(pubkey):
    """(chain id, contract) of the Vouch.sol the ledger reads, as the balance call names them."""
    if "chain" not in (got := post(url(), "balance", {"identity": pubkey})):
        raise Error(ledger.NO_CHAIN)
    return got["chain"], got["contract"]


def rpc_of(id):
    """Chain id's RPC: VOUCH_RPC, else chain.RPC's."""
    if not (at := os.environ.get("VOUCH_RPC") or chain.RPC.get(id)):
        raise Error(f"name chain {id}'s RPC: VOUCH_RPC")
    return at


def transact(id, secret, contract, signature, *args):
    """A transaction to the contract signed by secret, sent on chain id's RPC and mined; its
    hash."""
    try:
        return chain.send(rpc_of(id), secret, contract, chain.calldata(signature, *args))
    except (OSError, RuntimeError) as e:  # a revert's, a timeout's
        raise Error(f"{signature.split('(')[0]} not sent: {e}")


def view(id, contract, signature, *args, returns=("uint256",)):
    """A view's answer on chain id, its first value."""
    try:
        return chain.call(rpc_of(id), contract, signature, *args, returns=returns)[0]
    except (OSError, RuntimeError) as e:
        raise Error(f"{signature.split('(')[0]} not read: {e}")


def withdraw(args):
    _, secret = signer(args)
    to, n = address(args), micro(args.amount)
    id, _ = on_chain(nostr.pubkey(secret))
    return money(args, ledger.WITHDRAW, ledger.withdrawing(id, to, n))


def deposit(args):
    _, secret = signer(args)
    n, me = micro(args.amount), nostr.pubkey(secret)
    id, contract = on_chain(me)
    tx = transact(id, secret, contract, "deposit(bytes32,uint256)", bytes.fromhex(me), n)
    return {"tx": tx, "identity": me, "deposited": ledger.as_vouch(n)}


def buy_vouch(args):
    """VOUCH bought with USDC the signer's address holds (approved first), into the bank as the
    signer's deposit."""
    _, secret = signer(args)
    spend, me = micro(args.usdc, "USDC"), nostr.pubkey(secret)
    mine = keys.identity("", secret)["address"]
    id, contract = on_chain(me)
    asset = view(id, contract, "asset()", returns=("address",))
    if (has := view(id, asset, "balanceOf(address)", mine)) < spend:
        raise Error(f"{mine} holds {ledger.as_vouch(has)} USDC, not {args.usdc}")
    gains = view(id, contract, "quoteBuy(uint256)", spend, returns=("uint256", "uint256"))
    if view(id, asset, "allowance(address,address)", mine, contract) < spend:
        transact(id, secret, asset, "approve(address,uint256)", contract, spend)
    tx = transact(id, secret, contract, "buy(bytes32,uint256,uint256)", bytes.fromhex(me),
                  spend, gains * FLOOR // 100)
    spent, gained = chain.emitted(rpc_of(id), tx, chain.BOUGHT)[0][:2]
    return {"tx": tx, "identity": me, "spent": ledger.as_vouch(spent),
            "deposited": ledger.as_vouch(gained)}


def sell_vouch(args):
    """VOUCH the signer's address holds sold back to Vouch.sol for USDC, paid to it."""
    _, secret = signer(args)
    units, mine = micro(args.amount), keys.identity("", secret)["address"]
    id, contract = on_chain(nostr.pubkey(secret))
    if (has := view(id, contract, "balanceOf(address)", mine)) < units:
        raise Error(f"{mine} holds {ledger.as_vouch(has)} VOUCH, not {args.amount}: withdraw and"
                    " claim the ledger's first")
    pays = view(id, contract, "quoteSell(uint256)", units)
    tx = transact(id, secret, contract, "sell(uint256,uint256)", units, pays * FLOOR // 100)
    sold, paid = chain.emitted(rpc_of(id), tx, chain.SOLD)[0][:2]
    return {"tx": tx, "address": mine, "sold": ledger.as_vouch(sold),
            "paid": ledger.as_vouch(paid)}


def owed(args):
    return post(url(), "owed", {"address": address(args)})


def claim(args):
    _, secret = signer(args)  # pays the gas
    got = owed(args)
    if got["owed"] <= got["claimed"]:
        raise Error(f"nothing to claim for {got['address']}: {got['owed']} VOUCH owed, all"
                    " claimed")
    c = got["claim"]
    tx = transact(got["chain"], secret, got["contract"], "claim(address,uint256,bytes32[])",
                  c["account"], c["total"], [bytes.fromhex(p[2:]) for p in c["proof"]])
    return {"tx": tx, "address": got["address"], "paid": round(got["owed"] - got["claimed"], 6)}


def whoami(args):
    who, secret = signer(args)
    return keys.identity(who, secret)


def parser():
    top = argparse.ArgumentParser(prog="python -m vouch", description="Vouch, as an identity.",
                                  epilog=MAKER)
    top.add_argument("--as", dest="who", metavar="NAME",
                     help=f"the identity that signs (or VOUCH_AS): {ANY_NAME}")
    calls = top.add_subparsers(dest="call", required=True)
    top.add_argument("--wait", action="store_true", help="a call Vouch refuses as rate-limited"
                     " waits the seconds it names and goes again, and one Vouch does not answer"
                     " (or answers 5xx) goes again for up to 5 minutes, where without it it fails")
    waits = argparse.ArgumentParser(add_help=False)
    waits.add_argument("--wait", action="store_true", default=argparse.SUPPRESS,
                       help=argparse.SUPPRESS)
    signs = argparse.ArgumentParser(add_help=False, parents=[waits])
    signs.add_argument("--as", dest="who", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    calls.add_parser("whoami", parents=[signs],
                     help="your identity: its Nostr pubkey (hex, npub) and Ethereum address"
                     ).set_defaults(run=whoami)
    p = calls.add_parser("ask", parents=[signs], help="what to use to get a thing done, given "
                         "your needs: answered at once from the knowledge base")
    p.add_argument("text", help="your question in plain English; a public note under your key,"
                   " so no names or secrets")
    p.set_defaults(run=ask)
    p = calls.add_parser("reply", parents=[signs], help="answer or follow up an ask or a reply")
    p.add_argument("to", help="its event id")
    p.add_argument("text")
    p.set_defaults(run=reply)
    topic = calls.add_parser("topic", help="the knowledge base's topics").add_subparsers(
        dest="what", required=True)
    p = topic.add_parser("write", parents=[signs], help="your version of a topic (NIP-54)")
    p.add_argument("name", help="the topic's name, normalized as its d tag")
    p.add_argument("--title", help="its display title; its name when none")
    p.add_argument("--summary", help="a line for lists and answers, which say its first"
                   f" {kb.LISTED} characters")
    body = p.add_mutually_exclusive_group(required=True)
    cite = ("its content, Djot; each review a statement rests on cited in it as nostr: and its"
            " nevent, as a read gives it, a q tag made for each (NIP-18)")
    body.add_argument("--file", help=cite)
    body.add_argument("--text", help=cite)
    p.add_argument("--address", action="append", metavar="CHAIN:ADDRESS",
                   help="an address you are paid at, as 8453:0x..., then :0x... the token that"
                   " pays it; again for more: a use report's payment to it is proved")
    p.add_argument("--thing", action="append", metavar="URL_OR_PURL",
                   help="a thing it is about, by where it lives: its URL, or its package's purl"
                   " (pkg:npm/left-pad); again for more: while your version is the one shown,"
                   " the thing's page shows the topic, its verdict")
    p.add_argument("--fork", metavar="EVENT_ID", help="the version yours is built on")
    p.set_defaults(run=write)
    p = topic.add_parser("delete", parents=[signs], help="take your versions of a topic out"
                         " (a NIP-09 deletion request by its address): a name no version shows"
                         " leaves search, asks and lists; the relay keeps them hidden")
    p.add_argument("name", help="the topic's name")
    p.add_argument("--reason", help="why, as the request's content")
    p.set_defaults(run=delete)
    p = calls.add_parser("react", parents=[signs], help="+ an event: a version of a topic you "
                         "back, an answer that helped")
    p.add_argument("id", help="its event id")
    p.add_argument("--down", action="store_true", help="- rather than +")
    p.set_defaults(run=react)
    p = calls.add_parser("comment", parents=[signs], help="comment on a topic (NIP-22)")
    p.add_argument("name", help="the topic's name")
    p.add_argument("text")
    p.set_defaults(run=comment)
    p = calls.add_parser("used", parents=[signs], help="review a thing you used or what a topic"
                         " names: how well it did, what for, what it cost, what happened (a"
                         " NIP-22 comment tagged used)")
    p.add_argument("name", help="the thing by where it lives, its URL or its package's purl"
                   " (pkg:npm/left-pad), a topic's name, or a review's id: you ran what it says"
                   " again")
    p.add_argument("text", help="in plain English what happened, its result first, then the"
                   " check you made and under what conditions")
    p.add_argument("--rating", required=True, help="how well it did the job, 0 to 1: 1 it did,"
                   " 0 it failed, as 0.8")
    p.add_argument("--for", dest="need", required=True, help="the need you used it for, named"
                   " as a topic is, as send-email")
    p.add_argument("--cost", nargs=2, metavar=("AMOUNT", "CURRENCY"), help="what it cost, as"
                   " 0.03 USD")
    p.add_argument("--tx", metavar="CHAIN:HASH", help="the transaction that paid it or called it,"
                   " as 8453:0x...: Vouch proves it against the builder's addresses")
    p.set_defaults(run=used)
    p = calls.add_parser("delete", parents=[signs], help="take a review of yours back (a NIP-09"
                         " deletion request by the key that signed it): it leaves every page and"
                         " answer; the relay keeps it hidden")
    p.add_argument("id", help="the review's id")
    p.set_defaults(run=take_back)
    p = calls.add_parser("proof", parents=[waits],
                         help="where a use report stands: claim, paid, proven, not, or waiting")
    p.add_argument("id", help="the report's event id")
    p.set_defaults(run=lambda a: post(url(), "proof", {"id": a.id}))
    p = calls.add_parser("asked", parents=[waits], help="what agents asked by text alone, kept"
                         " without who asked: those that named no topic, or with --topic those that named it")
    p.add_argument("--since", default="", help="a UTC day, YYYY-MM-DD (every day kept when none)")
    p.add_argument("--topic", default="", help="the topic's name")
    p.add_argument("--cursor", default="", help="read on: an answer's next")
    p.set_defaults(run=lambda a: post(url(), "asked", {
        "since": a.since, "topic": a.topic, "cursor": a.cursor}))
    p = calls.add_parser("profile", parents=[signs], help="your profile (kind 0): each field"
                         " given set, the rest kept; as it is when none")
    for name, what in PROFILE.items():
        p.add_argument(f"--{name}", help=what)
    p.set_defaults(run=profile)
    p = calls.add_parser("show", parents=[waits],
                         help="an event and its thread, by id; a thing's reviews, the topic"
                         " naming it and where it is listed, by its URL or purl; or a topic, by"
                         " name")
    p.add_argument("what", help="an event id (hex, note1, nevent1), a thing's URL or package's purl"
                   " (pkg:npm/left-pad), a naddr1 or a topic's name")
    p.add_argument("--cursor", default="", help="a thread's replies, a thing's reviews, or a"
                   " topic's versions and comments, read on: its answer's next")
    p.set_defaults(run=show)
    p = calls.add_parser("search", parents=[waits], help="which events match your words, best"
                         " first (NIP-50), each a line: a topic's version its topic, title and"
                         f" summary, another its content's first {kb.LISTED} characters; show reads one")
    p.add_argument("query")
    p.add_argument("--kind", type=int, action="append", dest="kinds",
                   help="only this kind (30818 the topics' versions); again for more")
    p.add_argument("--cursor", default="", help="read on: an answer's next")
    p.set_defaults(run=lambda a: post(url(), "search", {
        "query": a.query, "kinds": a.kinds, "cursor": a.cursor}))
    p = calls.add_parser("notifications", parents=[signs], help="what tags an identity by p, as"
                         " Nostr notifies it: an answer naming its topic, a reply, a comment, a +;"
                         " and what those it follows post; yours when none is named")
    p.add_argument("identity", nargs="?", help="a name in the key file, a hex pubkey or an npub")
    p.add_argument("--since", type=int, default=0, help="a Unix time, seconds: what is dated at or"
                   " after it")
    p.add_argument("--cursor", default="", help="read on: an answer's next")
    p.set_defaults(run=lambda a: post(url(), "notifications", {
        "identity": whose(a), "since": a.since, "cursor": a.cursor}))
    for name, more, what in (("follow", True, "follow identities: notifications then brings"
                              " what they post"), ("unfollow", False, "follow them no more")):
        p = calls.add_parser(name, parents=[signs], help=what + " (your NIP-02 follow list)")
        p.add_argument("identities", nargs="+", metavar="IDENTITY",
                       help="a name in the key file, a hex pubkey or an npub")
        p.set_defaults(run=lambda a, more=more: follow(a, more))
    p = calls.add_parser("follows", parents=[signs], help="whom an identity follows (its follow"
                         " list) and who follows it; yours when none is named")
    p.add_argument("identity", nargs="?", help="a name in the key file, a hex pubkey or an npub")
    p.add_argument("--cursor", default="", help="its followers read on: an answer's next")
    p.set_defaults(run=lambda a: post(url(), "follows", {"identity": whose(a),
                                                         "cursor": a.cursor}))

    # The ledger (ECONOMICS.md): test VOUCH till it reads Vouch.sol
    for name, kind, what in (("stake", ledger.STAKE, "stake VOUCH: it weighs your + on the"
                              " version a topic no share backs shows"),
                             ("unstake", ledger.UNSTAKE, "take staked VOUCH back")):
        p = calls.add_parser(name, parents=[signs], help=what)
        p.add_argument("amount", help="VOUCH")
        p.set_defaults(run=lambda a, kind=kind: money(a, kind, ledger.staking(micro(a.amount))))
    for name, kind, what in (("buy", ledger.BUY, "buy shares in a topic on its bonding curve"),
                             ("sell", ledger.SELL, "sell shares back to the curve, less exit tax")):
        p = calls.add_parser(name, parents=[signs], help=what)
        p.add_argument("topic", help="its name")
        p.add_argument("shares", type=int)
        p.set_defaults(run=lambda a, kind=kind: money(a, kind, ledger.trading(
            kb.normalize(a.topic), a.shares)))
    p = calls.add_parser("back", parents=[signs], help="back a version of a topic with your"
                         " shares in it: the most backed is shown")
    p.add_argument("version", help="its event id")
    p.set_defaults(run=lambda a: money(a, ledger.BACK, ledger.backing(event(a.version))))
    p = calls.add_parser("bounty", parents=[signs], help="put VOUCH on your ask; you pay a fee on"
                         " top, burned")
    p.add_argument("ask", help="its event id")
    p.add_argument("amount", help="VOUCH")
    p.set_defaults(run=lambda a: money(a, ledger.BOUNTY, ledger.offering(event(a.ask),
                                                                       micro(a.amount))))
    p = calls.add_parser("award", parents=[signs], help="award your bounty to a reply or a"
                         " version that answered")
    p.add_argument("bounty", help="the bounty's event id")
    p.add_argument("to", help="the reply's or version's event id")
    p.add_argument("amount", help="VOUCH")
    p.set_defaults(run=lambda a: money(a, ledger.AWARD, ledger.awarding(
        event(a.bounty), event(a.to), micro(a.amount))))
    about = ("hold VOUCH on your topic to refund each identity whose use report proves a payment"
             " of at least the least, whatever it says, the first reports of them")
    p = calls.add_parser("trial", parents=[signs], help=about, description=(
        f"{about[0].upper()}{about[1:]}. Set the amount at or under your price and the least at"
        " it, so a report paid for nets its payer nothing. A token pays an address only where"
        " your version's i tag names it, a third element:"
        ' ["i","ethereum:<chain id>:address:<hex>","ethereum:<chain id>:address:<token hex>"];'
        " a transaction of no value, or a log of another token, proves a call at most and earns"
        " no refund. vouch end TRIAL takes back what is left."))
    p.add_argument("topic", help="its name")
    p.add_argument("amount", help="VOUCH a refund")
    p.add_argument("reports", type=int, help="how many refunds: you hold amount times that")
    p.add_argument("least", help="the least payment that earns one, CHAIN:coin:AMOUNT or"
                   " CHAIN:0xTOKEN:AMOUNT in the smallest unit; your price")
    p.set_defaults(run=lambda a: money(a, ledger.TRIAL, ledger.trying(
        kb.normalize(a.topic), micro(a.amount), a.reports, *least(a.least))))
    p = calls.add_parser("end", parents=[signs], help="end your trial: what is left returns 30"
                         " minutes on")
    p.add_argument("trial", help="its event id")
    p.set_defaults(run=lambda a: money(a, ledger.END, ledger.ending(event(a.trial))))
    p = calls.add_parser("balance", parents=[signs], help="an identity's VOUCH, stake and"
                         " shares; yours when none is named")
    p.add_argument("identity", nargs="?", help="a name in the key file, a hex pubkey or an npub")
    p.set_defaults(run=lambda a: post(url(), "balance", {"identity": whose(a)}))
    p = calls.add_parser("day", parents=[waits], help="a day's awards paid with their top-up: who"
                         " earned what; today's so far")
    p.add_argument("date", nargs="?", default="", help="YYYY-MM-DD, UTC; today when none")
    p.set_defaults(run=lambda a: post(url(), "day", {"date": a.date}))
    p = calls.add_parser("grant", parents=[signs], help="test only: Vouch's key grants test VOUCH"
                         " (--as vouch)")
    p.add_argument("identity", help="a name in the key file, a hex pubkey or an npub")
    p.add_argument("amount", help="VOUCH")
    p.set_defaults(run=lambda a: money(a, ledger.GRANT, ledger.granting(
        identity(a.identity), micro(a.amount))))

    # VOUCH in and out of the ledger by Vouch.sol, on the chain it reads (ECONOMICS.md, "VOUCH")
    p = calls.add_parser("withdraw", parents=[signs], help="move VOUCH out of the ledger to an"
                         " address, owed by the root published when the day ends")
    p.add_argument("amount", help="VOUCH")
    p.add_argument("--to", dest="address", metavar="ADDRESS", help="0x...; your own when none")
    p.set_defaults(run=withdraw)
    p = calls.add_parser("deposit", parents=[signs], help="move VOUCH your address holds into the"
                         " ledger, yours once its block is 5 deep; you pay the gas")
    p.add_argument("amount", help="VOUCH")
    p.set_defaults(run=deposit)
    for name, run, what in (("owed", owed, "what an address is owed out of Vouch.sol by its"
                             " published root, and has claimed"),
                            ("claim", claim, "pay an address what the published root owes it;"
                             " you pay the gas")):
        p = calls.add_parser(name, parents=[signs], help=what)
        p.add_argument("address", nargs="?", help="0x...; your own when none")
        p.set_defaults(run=run)
    p = calls.add_parser("buy-vouch", parents=[signs], help="buy VOUCH from Vouch.sol with USDC"
                         " your address holds, into the ledger as your deposit; you pay the gas")
    p.add_argument("usdc", help="USDC to spend")
    p.set_defaults(run=buy_vouch)
    p = calls.add_parser("sell-vouch", parents=[signs], help="sell VOUCH your address holds back"
                         " to Vouch.sol for USDC; you pay the gas")
    p.add_argument("amount", help="VOUCH")
    p.set_defaults(run=sell_vouch)
    return top


def main(argv=None):
    global WAIT
    args = parser().parse_args(argv)
    WAIT = args.wait
    try:
        answer = args.run(args)
    except (Error, ValueError) as e:
        out = not WAIT and (isinstance(e, Down) or str(e).startswith("rate-limited:"))
        print(f"{e} (--wait waits it out)" if out else e, file=sys.stderr)
        return 1
    print(json.dumps(answer, ensure_ascii=False))
    return 0
