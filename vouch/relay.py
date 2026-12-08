"""Vouch's relay (NIP-01 over WebSocket): EVENT answered by OK, REQ by the stored events that
match and EOSE, then each new match pushed live till CLOSE; an ask answered at once by Vouch's
own key (kb.answer); a money event refused when the ledger would refuse it (ledger.refusal), the
ledger with Vouch.sol's deposits when a chain.Reader is given, else of test VOUCH; an ask matched
by meaning when near (near.named) is given, else by words alone. One Relay serves every
connection, the WebSocket's and the JSON API's."""
import asyncio
import json
import threading

from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect

from vouch import db, kb, ledger, nostr, store

MAX_SUBS = 20  # subscriptions a connection holds at once
QUEUED = 1000  # messages waiting for a slow connection before it is dropped
MAX_MESSAGE = 512 * 1024  # bytes of one message from a client


class Relay:
    def __init__(self, path, secret, chain=None, near=None):
        self.path, self.secret, self.chain, self.near = path, secret, chain, near
        self.pubkey = nostr.pubkey(secret)
        self.listeners = set()
        self.lock = threading.Lock()  # one write at a time: a version's supersession is atomic
        db.init(path)

    def onchain(self):
        """The ledger's params and chain: the contract's, read up to date, or test VOUCH's."""
        return self.chain.read(self.path) if self.chain else (ledger.PARAMS, None)

    def held(self, c):
        """The ledger now: c's events, with the contract's deposits when a chain is read."""
        return ledger.state(c, self.pubkey, None, *self.onchain())

    def _accept(self, e):
        params, on = self.onchain()  # before the store is written: the reader keeps its deposits
        with self.lock, db.connect(self.path) as c:
            if isinstance(e, dict) and e.get("kind") in ledger.KINDS and not nostr.problem(e) \
                    and (why := ledger.refusal(c, e, self.pubkey, None, params, on)):
                return False, f"invalid: {why}", []
            ok, why, kept = store.accept(c, e)
            made = [{k: e[k] for k in nostr.FIELDS}] \
                if ok and (kept or nostr.ephemeral(e["kind"])) else []
            if kept and kb.is_ask(e) and store.get(c, e["id"]):
                made.append(kb.answer(c, e, self.secret, held=ledger.state(
                    c, self.pubkey, None, params, on), near=self.near))
        return ok, why, made

    async def publish(self, e):
        """(ok, message) for an event, as its OK says; a new one pushed to each subscription it
        matches, and an ask's answer after it."""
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
        """One client's WebSocket, till it closes."""
        await ws.accept()
        conn = Connection(self, ws)
        self.listeners.add(conn)
        sender = asyncio.create_task(conn.drain())
        try:
            while True:
                text = await ws.receive_text()
                await conn.handle(text)
        except WebSocketDisconnect:
            pass
        finally:
            self.listeners.discard(conn)
            sender.cancel()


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
        if kind == "EVENT" and len(args) == 1:
            e = args[0]
            ok, why = await self.relay.publish(e)
            return self.say("OK", e.get("id") if isinstance(e, dict) else None, ok, why)
        if kind in ("REQ", "CLOSE") and args and isinstance(sub := args[0], str) \
                and 0 < len(sub) <= 64:
            if kind == "CLOSE":
                self.subs.pop(sub, None)
                return
            filters = args[1:]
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
        return self.say("NOTICE", f"invalid: no such message {kind!r} or its arguments wrong")
