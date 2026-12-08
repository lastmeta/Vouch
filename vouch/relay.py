"""Vouch's relay (NIP-01 over WebSocket): EVENT answered by OK, REQ by the stored events that
match and EOSE, then each new match pushed live till CLOSE; an ask answered at once by Vouch's
own key (kb.answer); a money event refused when the ledger would refuse it (ledger.refusal), the
ledger with Vouch.sol's deposits when a chain.Reader is given, else of test VOUCH; an ask matched
by meaning when near (near.named) is given, else by words alone. One Relay serves every
connection, the WebSocket's and the JSON API's, and bounds what one address takes of it
(OVERVIEW.md, "What the relay takes")."""
import asyncio
import collections
import contextvars
import ipaddress
import json
import math
import threading
import time

from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect

from vouch import db, kb, ledger, nostr, store

MAX_SUBS = 20  # subscriptions a connection holds at once
MAX_FILTERS = 10  # filters a REQ holds
QUEUED = 1000  # messages waiting for a slow connection before it is dropped
MAX_MESSAGE = 128 * 1024  # bytes of one message from a client, so of an event: strfry's default
KINDS = {0, 1, 5, 7, kb.COMMENT, kb.WIKI, *ledger.KINDS}  # Vouch's conversation: all it keeps
WRITES = (30, 60)  # an address's bucket of events: how many it holds, the seconds till one is back
CALLS = (60, 1)  # and of requests: each WebSocket message, each HTTP call
CONNECTIONS = 10  # WebSockets an address holds at once
client = contextvars.ContextVar("client", default=None)  # the address being served (address()),
# set as its WebSocket or HTTP call comes in; None is this process's own caller, not bounded


def address(host):
    """Whose bucket a client's is: its IP, an IPv6 one's /64, what one subscriber is given."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else host


class Buckets:
    """A token bucket an address, the textbook rate limit: each holds size takes of what (events,
    requests) and gets one back every `every` seconds. Kept as when each address's is full again,
    so one not taken from since then is forgotten."""
    def __init__(self, what, size, every):
        self.what, self.size, self.every = what, size, every
        self.full, self.swept = {}, 0.0

    def take(self, address, now=None):
        """One taken for the address: 0 when it had one, or address is None; else the seconds
        till it has, none taken."""
        if address is None:
            return 0
        now = time.monotonic() if now is None else now
        if now - self.swept > self.size * self.every:  # each bucket left alone that long is full
            self.full = {a: t for a, t in self.full.items() if t > now}
            self.swept = now
        full = max(self.full.get(address, now), now) + self.every
        if (wait := full - now - self.size * self.every) > 0:
            return wait
        self.full[address] = full
        return 0

    def why(self, wait):
        """A refusal's reason, by NIP-01's prefix."""
        return (f"rate-limited: an address's {self.size} {self.what} are taken, one comes back"
                f" each {self.every} s: again in {math.ceil(wait)} s")


class Relay:
    def __init__(self, path, secret, chain=None, near=None):
        self.path, self.secret, self.chain, self.near = path, secret, chain, near
        self.pubkey = nostr.pubkey(secret)
        self.listeners = set()
        self.writes, self.calls = Buckets("events", *WRITES), Buckets("requests", *CALLS)
        self.open = collections.Counter()  # each address's WebSockets now
        self.lock = threading.Lock()  # one write at a time: a version's supersession is atomic
        db.init(path)

    def onchain(self):
        """The ledger's params and chain: the contract's, read up to date, or test VOUCH's."""
        return self.chain.read(self.path) if self.chain else (ledger.PARAMS, None)

    def held(self, c):
        """The ledger now: c's events, with the contract's deposits when a chain is read."""
        return ledger.state(c, self.pubkey, None, *self.onchain())

    def _accept(self, e):
        if isinstance(e, dict) and type(kind := e.get("kind")) is int and kind not in KINDS:
            return False, ("blocked: Vouch keeps its own conversation's kinds alone:"
                           f" {', '.join(map(str, sorted(KINDS)))}"), []
        params, on = self.onchain()  # before the store is written: the reader keeps its deposits
        with self.lock, db.connect(self.path) as c:
            if isinstance(e, dict) and e.get("kind") in ledger.KINDS and not nostr.problem(e) \
                    and (why := ledger.refusal(c, e, self.pubkey, None, params, on)):
                return False, f"invalid: {why}", []
            ok, why, kept = store.accept(c, e)
            made = [{k: e[k] for k in nostr.FIELDS}] if kept else []
            if kept and kb.is_ask(e) and store.get(c, e["id"]):
                made.append(kb.answer(c, e, self.secret, held=ledger.state(
                    c, self.pubkey, None, params, on), near=self.near))
        return ok, why, made

    async def publish(self, e):
        """(ok, message) for an event, as its OK says; a new one pushed to each subscription it
        matches, and an ask's answer after it. Each takes one of its address's events."""
        if wait := self.writes.take(client.get()):
            return False, self.writes.why(wait)
        ok, why, made = await run_in_threadpool(self._accept, e)
        for m in made:
            for listener in list(self.listeners):
                listener.offer(m)
        return ok, why

    async def read(self, fn, *args):
        """fn(connection, *args) on the store, off the event loop."""
        def go():
            with db.connect(self.path) as c:
                return fn(c, *args)
        return await run_in_threadpool(go)

    async def serve(self, ws):
        """One client's WebSocket, till it closes; refused (HTTP 403) past its address's
        CONNECTIONS."""
        who = ws.client and address(ws.client.host)
        if who and self.open[who] >= CONNECTIONS:
            return await ws.close(1008)
        client.set(who)
        self.open[who] += 1
        conn = Connection(self, ws)
        sender = asyncio.create_task(conn.drain())
        try:
            await ws.accept()
            self.listeners.add(conn)
            while True:
                text = await ws.receive_text()
                await conn.handle(text)
        except WebSocketDisconnect:
            pass
        finally:
            self.listeners.discard(conn)
            sender.cancel()
            self.open[who] -= 1
            if not self.open[who]:
                del self.open[who]  # an address with none open is forgotten


class Connection:
    def __init__(self, relay, ws):
        self.relay, self.ws = relay, ws
        self.subs = {}
        self.queue = asyncio.Queue(QUEUED)

    def say(self, *message):
        try:
            self.queue.put_nowait(list(message))
        except asyncio.QueueFull:  # a client that does not read is let go
            self.subs.clear()
            self.relay.listeners.discard(self)

    async def drain(self):
        while True:
            await self.ws.send_text(json.dumps(await self.queue.get(), ensure_ascii=False))

    def offer(self, e):
        """A new event, to each of this connection's subscriptions it matches."""
        for sub, filters in list(self.subs.items()):
            if any(nostr.matches(e, f) and ("search" not in f or store.found(e, f["search"]))
                   for f in filters):
                self.say("EVENT", sub, e)

    async def handle(self, text):
        if len(text.encode()) > MAX_MESSAGE:
            return self.say("NOTICE", f"invalid: a message is at most {MAX_MESSAGE} bytes")
        try:
            message = json.loads(text)
        except ValueError:
            message = None
        if not isinstance(message, list) or not message or not isinstance(message[0], str):
            return self.say("NOTICE", "invalid: a message is a JSON array, its type first")
        kind, args = message[0], message[1:]
        calls = self.relay.calls
        limited = calls.why(wait) if (wait := calls.take(client.get())) else None
        if kind == "EVENT" and len(args) == 1:
            e = args[0]
            ok, why = (False, limited) if limited else await self.relay.publish(e)
            return self.say("OK", e.get("id") if isinstance(e, dict) else None, ok, why)
        if kind in ("REQ", "CLOSE") and args and isinstance(sub := args[0], str) \
                and 0 < len(sub) <= 64:
            if kind == "CLOSE":
                self.subs.pop(sub, None)
                return
            filters = args[1:]
            if limited:
                return self.say("CLOSED", sub, limited)
            if len(filters) > MAX_FILTERS:
                return self.say("CLOSED", sub, f"invalid: a REQ holds at most {MAX_FILTERS}"
                                               " filters")
            if why := next(filter(None, map(nostr.filter_problem, filters)), None):
                return self.say("CLOSED", sub, f"invalid: {why}")
            if sub not in self.subs and len(self.subs) >= MAX_SUBS:
                return self.say("CLOSED", sub, f"error: at most {MAX_SUBS} subscriptions open")
            self.subs[sub] = filters  # first, so nothing new is missed while stored ones load
            sent = set()
            for f in filters:
                for e in await self.relay.read(store.query, f):
                    if e["id"] not in sent:
                        sent.add(e["id"])
                        self.say("EVENT", sub, e)
            return self.say("EOSE", sub)
        return self.say("NOTICE", limited
                        or f"invalid: no such message {kind!r} or its arguments wrong")
