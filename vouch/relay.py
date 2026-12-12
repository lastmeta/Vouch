"""Vouch's relay (NIP-01 over WebSocket): EVENT answered by OK, REQ by the stored events that
match and EOSE, then each new match pushed live till CLOSE; an ask answered at once by Vouch's
own key (kb.answer); a money event refused when the ledger would refuse it (ledger.refusal), the
ledger with Vouch.sol's deposits when a chain.Reader is given, else of test VOUCH, each one
carried on from the last day fixed (Relay.carried), and the shares it leaves behind each version
kept for what a topic shows (store.back); an ask matched by meaning when near (the module,
vouch.near) is given, each version a topic comes to show then given its vector in a line of the
relay's own (Relay.weigh), else by words alone. One Relay serves every connection, the
WebSocket's and the JSON API's, and bounds what one address takes of it, and the asks and the
WebSockets it holds, the HTTP calls it has answered at once and what its store's file grows by,
every address's together, a WebSocket held giving way to one that comes (Relay.give_way)
(OVERVIEW.md, "What the relay takes")."""
import asyncio
import collections
import contextlib
import contextvars
import functools
import ipaddress
import json
import math
import sqlite3
import threading
import time

import anyio
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.websockets import WebSocketDisconnect

from vouch import asked, chain, db, kb, ledger, nip05, nostr, store, used

MAX_SUBS = 20  # subscriptions a connection holds at once
MAX_FILTERS = 10  # filters a REQ holds
UNSENT = 1024 * 1024  # bytes of new events kept for a connection that is behind in reading,
# and of a REQ's stored events read for it at once
MAX_MESSAGE = 128 * 1024  # bytes of one message from a client, so of an event: strfry's default
MAX_VALUES = 2000  # values a connection's subscriptions hold together, each of a filter's lists
# once and each word of a search: what a message holds of ids (1,950), where each of the 20 held
# what its message's 128 KB named, 25,000 values of two characters, a Python object each
REQS = MAX_MESSAGE  # and the bytes of the REQs they came in, one message's, so no more of text
KINDS = {0, 1, store.FOLLOWS, 5, 7, kb.COMMENT, kb.WIKI, *ledger.KINDS}  # all it keeps
WRITES = (30, 60)  # an address's bucket of events: how many it holds, the seconds till one is back
EVENT = 4096  # bytes of an event that take one of them, as its id hashes it (nostr.serialized): a
# bigger one takes one for each, at most all the bucket holds. What a money event holds at most
# (ledger.MAX_EVENT), so each event of the conversation takes one but a long note or a page
GROWTH = (12_000_000, 60 / 400_000)  # the relay's own bucket, every address's events together:
# the bytes of its store's file's growth it holds, the seconds till one is back, 400 KB a minute,
# 576 MB a day. Ten addresses' most: an address's 30 events of 4 KB of different words grow the
# file 1.2 MB, its 1,440 a day 56 MB, about ten bytes for each of theirs, so one has a tenth of
# it, as of the 100 calls answered at once (nginx's limit_conn example)
RESERVE = 1_200_000  # the last of them, kept for identities with a stake: what one address has
# kept at once, as PostgreSQL keeps 3 of its 100 connections for its superusers; each identity
# its stake's share of them, wherever it sends from (Relay.shares)
ALL = "all"  # whose that bucket is
CALLS = (60, 1)  # and of requests: each WebSocket message, each HTTP call
CONNECTIONS = 10  # WebSockets an address holds at once, and HTTP calls it has answered at once
ANSWERED = 100  # HTTP calls the relay has answered at once, every address's together, as nginx's
# example bounds a server beside an address's 10 (limit_conn perserver 100): an answer waits in
# the relay whole till its reader has taken it, 1.9 MB of its memory each a page of 1 MiB here
OPEN = 100  # WebSockets the relay holds at once, every address's together, a count apart from the
# calls', which wait on none of them: read by no one, each waits with a page of stored events,
# 173 MB of the relay's memory the 100 here, and each is a kept event's time, looked up in its
# filters on the event loop, 55 to 66 ms the 100 at their 200
TRY_AGAIN = 1013  # the close code of a WebSocket that gave its place up: RFC 6455's registry,
# "Try Again Later"
ASKS = 12  # asks the relay holds at once, every address's together, one in its turn and the rest
# waiting for it, each in its address's line (Turn), and a version waiting for its vector in the
# relay's own (OWN): an address's first is answered within 12 turns, 11 asks', at most one
# version's, whose 512 tokens the model reads in about ten times an ask's 128 (near.ASK), and
# one more for each line an identity with a stake waits in (Turn.weight); the 10 calls one
# address has answered at once, each an ask, fit while no other address asks
OWN = object()  # whose line that is
client = contextvars.ContextVar("client", default=None)  # the address being served (address()),
# set as its WebSocket or HTTP call comes in; None is this process's own caller, not bounded


def address(host):
    """Whose bucket a client's is: its IP, an IPv6 one's /64, what one subscriber is given."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if ip.version == 6 and ip.ipv4_mapped:  # an IPv4 client of a dual-stack server
        return str(ip.ipv4_mapped)
    return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else host


def events(e):
    """How many of its address's events an event takes: one for each EVENT bytes of it, and one
    when it is no event, which is refused as it is read."""
    try:
        return max(1, math.ceil(len(nostr.serialized(e)) / EVENT))
    except (KeyError, TypeError):
        return 1


class Buckets:
    """A token bucket an address, the textbook rate limit: each holds size takes of what (events,
    requests) and gets one back every `every` seconds. Kept as when each address's is full again,
    so one not taken from since then is forgotten as another is taken from."""
    def __init__(self, what, size, every):
        self.what, self.size, self.every = what, size, every
        self.full, self.swept = {}, 0.0

    def take(self, address, now=None, n=1):
        """n taken for the address, all it holds when n is more: 0 when it had them, or address
        is None; else the seconds till it has, none taken."""
        if address is None:
            return 0
        now = time.monotonic() if now is None else now
        if wait := self.lacks(address, n := min(n, self.size), now):
            return wait
        self.owe(address, n, now)
        return 0

    def lacks(self, address, n=1, now=None):
        """The seconds till the address's holds n, none taken: 0 when it does."""
        now = time.monotonic() if now is None else now
        full = max(self.full.get(address, now), now) + n * self.every
        return max(full - now - self.size * self.every, 0)

    def owe(self, address, n, now=None):
        """n taken of the address's, whatever it holds: what it does not hold it owes, and it
        holds nothing till that is back."""
        now = time.monotonic() if now is None else now
        if now - self.swept > self.size * self.every:  # each bucket left alone that long is full
            self.full = {a: t for a, t in self.full.items() if t > now}
            self.swept = now
        self.full[address] = max(self.full.get(address, now), now) + n * self.every

    def why(self, wait, n=1, each=None):
        """A refusal's reason, by NIP-01's prefix: of what takes n, one for each `each` of it."""
        short = (f"an address's {self.size} {self.what} are taken" if n == 1 else
                 f"this takes {min(n, self.size)} of an address's {self.size} {self.what}, one"
                 f" for each {each} of it, and fewer are left")
        return (f"rate-limited: {short}, one comes back each {self.every} s: again in"
                f" {math.ceil(wait)} s")


class Held:
    """How many of what (WebSockets, HTTP calls being answered) each address holds at once,
    CONNECTIONS at most, and every address's together, most. An address holding none is
    forgotten."""
    def __init__(self, what, most):
        self.what, self.most, self.now = what, most, collections.Counter()

    def take(self, address, room=None):
        """One more held for the address from now, till give: None. Past its CONNECTIONS, or
        the most of every address's with none of them giving its place up (room, when given,
        has one do so and says whether one did), none is taken: why, a refusal's reason by
        NIP-01's prefix."""
        if address and self.now[address] >= CONNECTIONS:
            why = f"an address has {CONNECTIONS} {self.what} at once"
        elif address and self.now.total() >= self.most and not (room and room()):
            why = f"Vouch has {self.most} {self.what} at once, every address's together"
        else:
            self.now[address] += 1
            return None
        return f"rate-limited: {why}: again once one ends"

    def give(self, address):
        self.now[address] -= 1
        if not self.now[address]:
            del self.now[address]


class Line(collections.deque):
    """Those waiting in one line of the turn, the first to come first, each (its future, the
    identity that signed it and its stake's share, or None and 0), and its credit: the turns
    left of its weight this round (Turn.give)."""
    credit = 0


class Turn:
    """One turn, shared by weighted fair queuing (Nagle, RFC 970, as Linux's sfq, weighted by
    deficit round robin, Shreedhar and Varghese's, as Linux's drr): whoever waits for it waits
    in its address's line, and the turn goes round the lines, to the first of each, a new line
    last, each taking as many turns a round as it weighs (weight): one, and an identity with a
    stake waiting in it its stake's share of all staked. The turn and the lines hold most at
    once: one more, and the newest of the line with the most waiting for its weight is refused,
    "the one that would be transmitted last"; of lines as much, the one whose turn comes last.
    The relay's own line (OWN) is one of them, its version waiting for its vector one of the
    most held, and never the one refused."""
    def __init__(self, most):
        self.most, self.taken = most, False
        self.lines = collections.OrderedDict()  # whose to its Line, in the order the turn goes
        # round them

    def weight(self, whose):
        """A line's: one, and each identity with a stake its share, spread over its asks
        waiting: so the stakes together weigh one line more, as the reserve is one address's
        (RESERVE), and a stake split over many keys or addresses weighs what it does whole."""
        staked = [(who, share) for _, who, share in self.lines[whose] if share]
        waiting = staked and collections.Counter(
            who for line in self.lines.values() for _, who, _ in line)
        return 1 + sum(share / waiting[who] for who, share in staked)

    async def take(self, whose, staker=(None, 0)):
        """Waits for the turn in whose line, signed by staker, an identity and its stake's
        share, till give hands it on; Refused when it gives way to one more."""
        if not self.taken:
            self.taken = True
            return
        mine = (asyncio.get_running_loop().create_future(), *staker)
        self.lines.setdefault(whose, Line()).append(mine)
        if 1 + sum(map(len, self.lines.values())) > self.most and (most := max(
                (k for k in reversed(self.lines) if k is not OWN), default=OWN,
                key=lambda k: len(self.lines[k]) / self.weight(k))) is not OWN:
            self.leave(most, self.lines[most][-1])[0].set_exception(Refused(
                f"rate-limited: Vouch holds {self.most} asks at once, answered one at a time,"
                " and whoever has the most waiting gives up its newest: again once one is"
                " answered"))
        try:
            await asyncio.shield(mine[0])  # so one ended as it waits is still in its line, or out
        except asyncio.CancelledError:
            if not mine[0].done():
                self.leave(whose, mine)
            elif not mine[0].exception():  # given the turn meanwhile
                self.give()
            raise

    def leave(self, whose, waiter):
        """A waiter out of its line, an empty line gone: the waiter."""
        self.lines[whose].remove(waiter)
        if not self.lines[whose]:
            del self.lines[whose]
        return waiter

    def give(self):
        """The turn given on, to the first of the line whose it is next, which keeps it while
        its credit holds a turn, a round beginning with its weight more, and then goes behind
        the others; free when none waits."""
        if not self.lines:
            self.taken = False
            return
        whose, line = next(iter(self.lines.items()))
        if line.credit < 1:
            line.credit += self.weight(whose)
        line.credit -= 1
        line.popleft()[0].set_result(None)
        if not line:
            del self.lines[whose]
        elif line.credit < 1:
            self.lines.move_to_end(whose)


def again(why, wait=1):
    """The answer to one too many, an HTTP call or a WebSocket's upgrade: HTTP 429, why, and
    Retry-After, the seconds till it may come again."""
    return JSONResponse({"error": why}, 429, {"retry-after": str(math.ceil(wait))})


class Refused(Exception):
    """A call refused, and why."""


class Relay:
    def __init__(self, path, secret, chain=None, near=None, check=None, rpcs=None):
        self.path, self.secret, self.chain, self.near = path, secret, chain, near
        self.rpcs = rpcs  # each chain's RPC by its id, asked as a use report is proved on it
        # (proofs), a function of nothing, when the relay proves them
        self.check = check  # whether a domain's root identifier is a key (nip05.check), when
        # the relay asks domains (checks)
        self.pubkey = nostr.pubkey(secret)
        self.listeners = set()  # each WebSocket held (Connection), once accepted
        self.writes, self.calls = Buckets("events", *WRITES), Buckets("requests", *CALLS)
        self.growth = Buckets("bytes", *GROWTH)  # ALL's alone: the relay's own
        self.shares = Buckets("bytes", RESERVE, GROWTH[1])  # each staked identity's of RESERVE,
        # each byte of it weighed all staked over its stake: with s of the stake, a bucket of s
        # times RESERVE getting s of GROWTH's bytes back, as stake-weighted QoS gives a share
        self.drawn = None  # (its identity, its weight) when the write being made draws on one
        self.open, self.answered = Held("WebSockets", OPEN), Held("calls answered", ANSWERED)
        self.lock = threading.Lock()  # one write at a time: a version's supersession is atomic
        self.asks = Turn(ASKS)  # one ask matched at a time, the rest waiting their turn on no
        # thread: the model takes near.THREADS CPUs and one call's memory however many come at
        # once (ONNX runs each call on its caller's thread beside its own), and what is not an
        # ask waits on none
        self.thread = anyio.CapacityLimiter(1)  # the turn's own, none of those the reads share
        self.ends = (None, None)  # the ledgers at the ends of the last day fixed, which each is
        # carried on from, and the day before (carried)
        self.loop, self.unweighed = None, asyncio.Event()  # weighs' loop while it runs, and set
        # there as a write leaves a version waiting for its vector (write)
        self.checker, self.unchecked = None, asyncio.Event()  # checks', and set there as a write
        # leaves a domain a profile names waiting to be asked
        self.asking = anyio.CapacityLimiter(1)  # checks' thread, the one domain asked at once
        self.prover, self.unproved = None, asyncio.Event()  # proofs', and set there as a write
        # leaves a report waiting to be asked its chain
        self.proving = anyio.CapacityLimiter(1)  # proofs' thread, the one report asked at once
        db.init(path)
        on = self.onchain()
        with db.connect(path) as c:  # a store from before its shares were kept, or a backup's:
            since = self.carried(on, c)  # the ledger of every event kept, as ledger.refusal's
            store.back(c, ledger.state(
                c, self.pubkey, int(time.time()) + ledger.TIMELY_S, *on, since))
            if near:
                near.waits(c)

    def onchain(self):
        """The ledger's params and chain: the contract's, read up to date, or test VOUCH's."""
        return self.chain.read(self.path) if self.chain else (ledger.PARAMS, None)

    def carried(self, on, c=None):
        """What each ledger the relay computes goes on from (ledger.compute's since): the
        ledger at the last second of the last day fixed (ledger.day_end), held in memory with
        the one at the end of the day before (ends), the ledgers the root Vouch.sol holds is
        of, published daily (fixed), so a start makes them from the first event; None while it
        holds no day. A day more fixed, the first ledger call or money event new to the store
        carries them on to that day's end and the one before, each money event read once, and
        they are made from the first event again when a deposit dated in their days was read
        after them, the chain's RPC down past a day's end (Ledger.carries). They are made
        under the write lock, the clock read there, its caller's own with its connection c,
        or taken here for a read and a connection opened in it: a write that checked its
        event's date before has committed, and one after keeps no event of the day
        (ledger.late). The one held is read before the clock, which then says its day is
        fixed."""
        since = self.ends[0]
        until = ledger.day_end(now := time.time())
        carries = since and since.carries(self.pubkey, *on, now)
        if not since or since.until < until or since.days and not carries:
            if c is None:
                with self.lock, db.connect(self.path) as c:
                    return self.carried(on, c)
            before = since if carries else None
            w = ledger.World(c, before)  # each money event read once, for both
            if not before or before.until < until - ledger.DAY:
                before = ledger.compute(w, self.pubkey, until - ledger.DAY, *on, before)
            since = ledger.compute(w, self.pubkey, until, *on, before if before.days else None)
            self.ends = (since, before)
        return since if since.days else None

    def fixed(self):
        """The ledgers at the ends of the last day fixed and the day before, carried on with
        the contract's deposits read up to date: those the root Vouch.sol holds is of (the
        owed call's)."""
        self.carried(self.onchain())
        return self.ends

    def held(self, c):
        """The ledger now: c's events, with the contract's deposits when a chain is read."""
        on = self.onchain()
        return ledger.state(c, self.pubkey, None, *on, self.carried(on))

    @contextlib.contextmanager
    def write(self):
        """The store, to write to, one write at a time, committed as the block ends; what its
        file grew by is then taken of the relay's bucket, whatever that holds: pages say what
        a write grew the file by only once it is kept (FTS5 merges its index as some event
        commits), so the bucket may owe, one write's growth at most. One that leaves a version
        waiting for its vector wakes weighs."""
        with self.lock, db.connect(self.path) as c:
            was, self.drawn = db.size(c), None
            yield c
            c.commit()
            self.growth.owe(ALL, grew := db.size(c) - was)
            if self.drawn:
                self.shares.owe(self.drawn[0], grew * self.drawn[1])
            if self.loop and c.execute("select 1 from unweighed limit 1").fetchone():
                self.loop.call_soon_threadsafe(self.unweighed.set)
            if self.checker and nip05.unchecked(c):
                self.checker.call_soon_threadsafe(self.unchecked.set)
            if self.prover and used.waiting(c, self.chains()):
                self.prover.call_soon_threadsafe(self.unproved.set)

    def refuse(self, c, e):
        """Why an event new to the store is not kept, None when it is (store.accept's refuse):
        one dated over 15 minutes back (ledger.late), and while the relay's bucket holds no
        more than RESERVE, a free key's, and an identity with a stake's but while the bucket
        holds anything and its share (shares) the event's bytes, which the write then charges
        what it grew the file by (drawn): so its share is its whole stake's, however many keys
        and addresses that is split over."""
        if why := ledger.late(e):
            return f"invalid: {why}"
        if not (wait := self.growth.lacks(ALL, RESERVE + 1)):
            return None
        last = f"the last {RESERVE} are kept for identities with a stake"
        if share := store.share(c, e["pubkey"]):
            empty = self.growth.lacks(ALL, 1)
            short = self.shares.lacks(e["pubkey"], len(nostr.serialized(e)) / share)
            if not empty and not short:
                self.drawn = (e["pubkey"], 1 / share)
                return None
            wait = min(wait, max(empty, short))
            last = "none are left" if empty >= short else (
                f"{last}, each its stake's share of them, {int(RESERVE * share)} this one's")
        return (f"rate-limited: Vouch's store grows by {self.growth.size} bytes at once, every"
                f" address's events together, {round(60 / self.growth.every)} back each"
                f" minute, and {last}: again in {math.ceil(wait)} s")

    async def turn(self, line, fn, *args, staker=(None, 0)):
        """fn(*args) on a thread in the asks' turn, waited for in the line of the address
        served, or of line, the relay's own (OWN), when given, signed by staker, an identity
        and its stake's share (Turn.weight); Refused when it gives way to one more."""
        await self.asks.take(line or client.get(), staker)
        try:
            return await anyio.to_thread.run_sync(fn, *args, limiter=self.thread)
        finally:
            self.asks.give()

    async def match(self, text):
        """The topics that answer an ask's text, in its turn."""
        return await self.turn(None, self._match, text)

    def _match(self, text):
        """The topics that answer an ask's text, as the store stands (kb.match), by meaning
        when the relay was given near: on a read of its own under no lock, so the model's time
        holds no write."""
        with db.connect(self.path) as c:
            return kb.match(c, text, self.near and self.near.named)

    async def keep(self, text, topics):
        """An ask by text alone kept as the relay's own record (asked.keep), without who asked,
        on a thread: whether it was. One that cannot be kept is answered all the same, so
        nothing here raises."""
        try:
            return bool(await anyio.to_thread.run_sync(
                self._keep, client.get(), text, [t["topic"] for t in topics], time.time()))
        except (sqlite3.Error, OSError):  # a full disk or a store held past its timeout
            return False

    def _keep(self, who, text, names, now):
        """Whether the ask was kept, a row new to the relay taking one of who's events and being
        kept only while the relay's growth bucket holds more than RESERVE, a free key's (refuse)."""
        def room():
            return not self.growth.lacks(ALL, RESERVE + 1) and not self.writes.take(who)
        with self.write() as c:
            return asked.keep(c, text, names, now, room) is not None

    @contextlib.asynccontextmanager
    async def weighing(self):
        """Each version a topic shows given its vector (weighs) while the block runs, when the
        relay was given near: the app's lifespan (server.app)."""
        if not self.near:
            yield
            return
        self.loop = asyncio.get_running_loop()
        task = asyncio.create_task(self.weighs())
        try:
            yield
        finally:
            self.loop = None
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def weighs(self):
        """Each version waiting for its vector given it (weigh), at once and then each time a
        write leaves one waiting (write), as it comes to be shown: woken, never polling."""
        while True:
            self.unweighed.clear()
            await self.weigh()
            await self.unweighed.wait()

    async def weigh(self):
        """Each version waiting for its vector given it, the longest waiting first, a turn
        each in the relay's own line in the asks' turn, till none waits: fair queuing gives it
        one turn a round, whatever waits, and each ask keeps its own."""
        while await self.turn(OWN, self._weigh):
            pass

    def _weigh(self):
        """Whether a version waited for its vector: the one waiting longest given it (near.py),
        made on a read of its own, so the model's time holds no write, and kept in a write of
        its own: SQLite refuses a read's write once an event was kept since the read began."""
        with db.connect(self.path) as c:
            if not (waits := self.near.waiting(c)):
                return False
        id, version = waits
        made = None if version is None else self.near.vector(version)
        with self.write() as c:
            self.near.keep(c, id, made)
        return True

    @contextlib.asynccontextmanager
    async def checking(self):
        """Each domain a profile names asked of it (checks) while the block runs, when the
        relay was given check: the app's lifespan (server.app)."""
        if not self.check:
            yield
            return
        self.checker = asyncio.get_running_loop()
        task = asyncio.create_task(self.checks())
        try:
            yield
        finally:
            self.checker = None
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def checks(self):
        """Each domain a profile names asked whether it is the identity's (_check), at once
        and AGAIN after, one at a time on a thread of its own, never in an ask's turn: woken
        by the write that leaves one waiting, or at the time the next is due, never polling."""
        while True:
            self.unchecked.clear()
            while (wait := await anyio.to_thread.run_sync(
                    self._check, limiter=self.asking)) == 0:
                pass
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.unchecked.wait(), wait)

    def _check(self, now=None):
        """0 when the identity due a check longest was checked, its domain asked (check) with
        no write held and what it said kept in a write of its own (nip05.keep); else the
        seconds till one is due, None when no profile names a domain."""
        now = time.time() if now is None else now
        with db.connect(self.path) as c:
            due = nip05.due(c, now)
        if not isinstance(due, tuple):
            return due
        verified = self.check(*due[::-1])
        with self.write() as c:
            nip05.keep(c, *due, verified, now)
        return 0

    def chains(self):
        """Each chain a use report can be proved on, its RPC by its id: those rpcs names, and the
        chain the ledger reads, its own RPC; none when the relay proves none."""
        if self.rpcs is None:
            return {}
        return {**self.rpcs(), **({self.chain.id: self.chain.url}
                                  if self.chain and self.chain.id else {})}

    @contextlib.asynccontextmanager
    async def proving_reports(self):
        """Each use report's payment proved (proofs) while the block runs, when the relay was
        given rpcs: the app's lifespan (server.app)."""
        if self.rpcs is None:
            yield
            return
        self.prover = asyncio.get_running_loop()
        task = asyncio.create_task(self.proofs())
        try:
            yield
        finally:
            self.prover = None
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def proofs(self):
        """Each use report that names a transaction asked its chain (_prove), at once and as a
        write leaves one waiting, and again RETRY after an RPC failed, one at a time on a thread
        of its own, as checks asks a domain: woken, never polling."""
        while True:
            self.unproved.clear()
            while (wait := await anyio.to_thread.run_sync(
                    self._prove, limiter=self.proving)) == 0:
                pass
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.unproved.wait(), wait)

    def _prove(self, now=None):
        """0 when the report kept longest that is due was asked its chain (used.prove), with no
        write held, and what it said kept in a write of its own (used.keep), an RPC that did
        not answer taken as none yet; else the seconds till one is due, None when none waits."""
        now = time.time() if now is None else now
        chains = self.chains()
        with db.connect(self.path) as c:
            due = used.due(c, now, list(chains))
            if not isinstance(due, dict):
                return due
            payees = used.payees(c, due["topic"], due["chain"])
            trials = bool(c.execute("select 1 from trialled where d = ?",
                                    (due["topic"],)).fetchone())
        proof = builder = None
        paid = (None, 0)
        if payees:
            try:
                found = used.prove(chains[due["chain"]], due["chain"], due["tx"],
                                   due["pubkey"], payees, chain.depth(due["chain"]))
                builder, paid = found or (None, paid)
                proof = int(found is not None)
            except (OSError, ValueError, RuntimeError, KeyError):
                pass
        else:
            proof = 0  # no builder's version names an address: a claim
        on = self.onchain() if proof and trials else None  # read before the store is written
        with self.write() as c:
            used.keep(c, due["report"], proof, builder, now, paid)
            if on is not None:  # the proof may refund: the ledger's open trials, kept again
                store.back(c, ledger.state(c, self.pubkey, int(time.time()) + ledger.TIMELY_S,
                                           *on, self.carried(on, c)))
        return 0

    def _accept(self, e, ask=False):
        """(ok, message, the events it made) for an event; ask as publish found it."""
        kind = e.get("kind") if isinstance(e, dict) else None
        if type(kind) is int and kind not in KINDS:
            return False, ("blocked: Vouch keeps its own conversation's kinds alone:"
                           f" {', '.join(map(str, sorted(KINDS)))}"), []
        if ask and (why := store.too_many(e["content"], "an ask")):
            return False, f"invalid: {why}", []
        topics = self._match(e["content"]) if ask else None  # before the lock
        money = type(kind) is int and kind in ledger.KINDS and not nostr.problem(e)
        # its ledger's chain, read before the store is written: the reader keeps its deposits
        on = self.onchain() if money else ()
        with self.write() as c:
            led = None
            if money and not store.has(c, e["id"]):  # one kept is a duplicate, as any event
                why, led = ledger.refusal(c, e, self.pubkey, None, *on, self.carried(on, c))
                if why:
                    return False, f"invalid: {why}", []
            ok, why, kept = store.accept(c, e, self.refuse)
            if kept and led:
                store.back(c, led)
            shown = kept and store.in_view(c, e["id"])  # sent live as a REQ would give it
            made = [{k: e[k] for k in nostr.FIELDS}] if shown else []
            if shown and ask:
                made.append(kb.answer(c, e, self.secret, topics=topics))
        return ok, why, made

    async def publish(self, e):
        """(ok, message) for an event, as its OK says; a new one pushed to each subscription it
        matches, and an ask's answer after it. Each takes of its address's events by its
        size (events). An ask is matched, then kept with its answer, in its turn, waited for
        in its address's line, which its identity's stake weighs more; one the store keeps
        already is a duplicate, as any event, and waits for none, whoever sends it again."""
        n = events(e)
        if wait := self.writes.take(client.get(), n=n):
            return False, self.writes.why(wait, n, f"{EVENT} bytes")
        ask = isinstance(e, dict) and e.get("kind") == 1 and not nostr.problem(e) and kb.is_ask(e)
        kept, share = await self.read(lambda c: (
            store.has(c, e["id"]), store.share(c, e["pubkey"]))) if ask else (False, 0)
        try:
            ok, why, made = await (
                self.turn(None, self._accept, e, True, staker=(e["pubkey"], share))
                if ask and not kept
                else anyio.to_thread.run_sync(self._accept, e))
        except Refused as refused:
            return False, str(refused)
        for new in map(New, made):
            for listener in list(self.listeners):
                listener.offer(new)
        return ok, why

    async def read(self, fn, *args):
        """fn(connection, *args) on the store, off the event loop."""
        def go():
            with db.connect(self.path) as c:
                return fn(c, *args)
        return await run_in_threadpool(go)

    async def serve(self, ws):
        """One client's WebSocket, till it closes or gives its place up (give_way); one past
        its address's CONNECTIONS, or the relay's OPEN with none held giving way, is refused as
        its upgrade comes (again)."""
        who = ws.client and address(ws.client.host)
        if why := self.open.take(who, functools.partial(self.give_way, who)):
            return await ws.send_denial_response(again(why))
        client.set(who)
        conn = Connection(self, ws, who, asyncio.current_task())
        sender = asyncio.create_task(conn.drain())
        try:
            await ws.accept()
            self.listeners.add(conn)
            while (message := await conn.wait(ws.receive))["type"] != "websocket.disconnect":
                conn.heard = time.monotonic()
                await conn.handle(message.get("text"))
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            if not conn.gave:  # ended by its server, not for its place
                raise
            asyncio.current_task().uncancel()
            sender.cancel()
            await conn.leave(f"rate-limited: Vouch has {self.open.most} WebSockets at once, every"
                             " address's together, and this one gave its place to one that"
                             " came: its address held the most and it had gone longest without"
                             " a message: again once one ends")
        finally:
            self.listeners.discard(conn)
            sender.cancel()
            if not conn.gave:
                self.open.give(who)

    def give_way(self, who):
        """With the OPEN held, one gives its place to a WebSocket of the address who, as the
        asks' turn has the newest of the longest line refused (Turn): of the addresses holding
        the most, while that is two more than who holds, so who would still hold fewer, the
        one whose client has gone longest without a message, of those waiting on their client
        (Connection.wait): whether one did. Its task is cancelled where it waits (serve). One
        the relay is making something for, on a thread or in the asks' turn, is never ended,
        as a call's place is never taken while it is made (server.Bounded.give_way)."""
        now = self.open.now
        most = max((n for a, n in now.items() if a not in (who, None)), default=0)
        if most < now[who] + 2:
            return False
        if not (waiting := [c for c in self.listeners
                            if c.waits and c.who is not None and now[c.who] == most]):
            return False
        conn = min(waiting, key=lambda c: c.heard)
        conn.gave = True
        self.listeners.discard(conn)
        self.open.give(conn.who)
        conn.task.cancel()
        return True


class New:
    """A new event as each subscription is offered it: data its JSON, one copy whoever waits to
    read it, and its tags and its words, each read once, by the first filter it is matched
    against and the first live search it is weighed against."""
    def __init__(self, e):
        self.e, self.data = e, json.dumps(e, ensure_ascii=False).encode()

    @functools.cached_property
    def tags(self):
        return nostr.tagged(self.e)

    @functools.cached_property
    def words(self):
        return store.heard(self.e)


class Subscription(collections.namedtuple("Subscription", "filters bytes")):
    """What a connection holds for a REQ: its filters, each as nostr.subscribed holds it with
    its search's words, None with none, and the bytes of its message."""
    @property
    def values(self):
        return sum(nostr.values(f) + len(said or ()) for f, said in self.filters)


class Connection:
    def __init__(self, relay, ws, who=None, task=None):
        self.relay, self.ws, self.who, self.task = relay, ws, who, task  # its address, its task
        self.subs = {}  # each subscription's Subscription
        self.queue = asyncio.Queue()  # what cannot wait on its reader, each message in parts,
        self.unsent = 0  # and their bytes
        self.heard = time.monotonic()  # when its client's last message came, or it opened
        self.waits = False  # whether its task waits on its client now (wait)
        self.gave = False  # whether it gave its place up (Relay.give_way)

    async def wait(self, what, *args):
        """what(*args), awaited as its task's wait on its client: for a message, or for room
        to send one."""
        self.waits = True
        try:
            return await what(*args)
        finally:
            self.waits = False

    async def closed(self, sub, why):
        """A REQ refused: CLOSED, its id's subscription ended, as a REQ replaces it (NIP-01)."""
        self.subs.pop(sub, None)
        return await self.say("CLOSED", sub, why)

    async def say(self, *message):
        """An answer to what it sent, as fast as it reads: a REQ's stored events reach a slow
        reader whole, and one that does not read is heard no further."""
        await self.wait(self.ws.send_text, json.dumps(list(message), ensure_ascii=False))

    async def leave(self, why):
        """A NOTICE of why and a close, TRY_AGAIN, sent as it gives its place up, if its socket
        takes them at once: asyncio.timeout(0) ends only what waits, so one that does not read
        is not waited for, and uvicorn closes it as the relay is done with it."""
        with contextlib.suppress(TimeoutError, WebSocketDisconnect):
            async with asyncio.timeout(0):
                await self.ws.send_text(json.dumps(["NOTICE", why]))
                await self.ws.close(TRY_AGAIN, "rate-limited: gave its place to one that came")

    def queue_up(self, *parts):
        """A message that cannot wait on its reader, its JSON in parts: sent by drain, counted in
        unsent till then."""
        self.queue.put_nowait(parts)
        self.unsent += sum(map(len, parts))

    async def drain(self):
        while True:
            parts = await self.queue.get()
            self.unsent -= sum(map(len, parts))
            await self.ws.send_text(b"".join(parts).decode())

    def offer(self, new):
        """A new event queued for each of this connection's subscriptions it matches: whoever
        published it does not wait on its readers, and every queue it waits in holds the one
        copy. A connection UNSENT bytes behind is let go: what waits is dropped and its
        subscriptions ended, as it is told when it reads on."""
        for sub, held in list(self.subs.items()):
            if any(nostr.matches(new.e, f, new.tags) and (
                    said is None or not said.isdisjoint(new.words)) for f, said in held.filters):
                self.queue_up(f'["EVENT",{json.dumps(sub)},'.encode(), new.data, b"]")
        if self.unsent > UNSENT:
            while not self.queue.empty():
                self.queue.get_nowait()
            self.unsent = 0
            for sub in self.subs:
                self.queue_up(json.dumps(["CLOSED", sub, (
                    f"error: over {UNSENT} bytes of new events waited unread on this connection:"
                    " its subscriptions are ended, REQ again")]).encode())
            self.subs.clear()

    async def handle(self, text):
        if text is None:  # a binary frame
            return await self.say("NOTICE", "invalid: a message is a text frame")
        if (size := len(text.encode())) > MAX_MESSAGE:
            return await self.say("NOTICE",
                                  f"invalid: a message is at most {MAX_MESSAGE} bytes")
        try:
            message = nostr.loads(text)
        except ValueError as e:
            return await self.say("NOTICE", f"invalid: not JSON the relay reads: {e}")
        if not isinstance(message, list) or not message or not isinstance(message[0], str):
            return await self.say("NOTICE",
                                  "invalid: a message is a JSON array, its type first")
        kind, args = message[0], message[1:]
        calls = self.relay.calls
        limited = calls.why(wait) if (wait := calls.take(client.get())) else None
        if kind == "EVENT" and len(args) == 1:
            e = args[0]
            ok, why = (False, limited) if limited else await self.relay.publish(e)
            return await self.say("OK", e.get("id") if isinstance(e, dict) else None, ok, why)
        if kind in ("REQ", "CLOSE") and args and isinstance(sub := args[0], str) \
                and 0 < len(sub) <= 64:
            if kind == "CLOSE":
                self.subs.pop(sub, None)
                return
            filters = args[1:]
            if limited:
                return await self.closed(sub, limited)
            if len(filters) > MAX_FILTERS:
                return await self.closed(sub,
                                         f"invalid: a REQ holds at most {MAX_FILTERS} filters")
            if why := next(filter(None, map(store.refusal, filters)), None):
                return await self.closed(sub, f"invalid: {why}")
            if sub not in self.subs and len(self.subs) >= MAX_SUBS:
                return await self.closed(sub,
                                         f"error: at most {MAX_SUBS} subscriptions open")
            new = Subscription([(nostr.subscribed(f), set(store.words(f["search"]))
                                 if "search" in f else None) for f in filters], size)
            held = [new, *(s for name, s in self.subs.items() if name != sub)]
            if sum(s.values for s in held) > MAX_VALUES or sum(s.bytes for s in held) > REQS:
                return await self.closed(sub, (
                    f"error: a connection's subscriptions hold at most {MAX_VALUES} values"
                    " together, each of a filter's lists and each word of a search, in"
                    f" {REQS} bytes of REQs"))
            self.subs[sub] = new  # first, so nothing new is missed while stored ones load
            sent = set()
            for f in filters:
                left = [i for i in await self.relay.read(store.ids, f) if i not in sent]
                sent.update(left)
                while left:  # a page of them, read once its reader has taken the one before
                    page, left = await self.relay.read(store.page, left, UNSENT)
                    for e in page:
                        await self.say("EVENT", sub, e)
            return await self.say("EOSE", sub)
        return await self.say("NOTICE", limited
                              or f"invalid: no such message {kind!r} or its arguments wrong")
