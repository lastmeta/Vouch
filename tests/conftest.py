import hashlib
import json
import sqlite3
import threading
import time

import pytest
import uvicorn
from websockets.sync.client import connect

from vouch import db, keys, nostr, server, store


def ending(secs, *cmd):
    """cmd under GNU timeout: at secs it ends, and every process it started with it, where
    subprocess.run's own timeout kills the first alone and leaves a hung one's children running."""
    return ["timeout", str(secs), *cmd]


class Who:
    """A scripted identity: its key made from its name, so each run's are the same."""
    def __init__(self, name):
        self.name = name
        self.secret = hashlib.sha256(name.encode()).hexdigest()
        self.pubkey = nostr.pubkey(self.secret)

    def sign(self, kind=1, content="hello", tags=(), at=None):
        return nostr.sign(self.secret, kind, content, tags, at)

    def ask(self, text, at=None):
        return self.sign(1, text, [["t", "vouch"], ["t", "ask"]], at)

    def topic(self, name, content, title=None, summary="", at=None, more=()):
        tags = [["d", name], ["title", title or name], ["summary", summary], ["t", "vouch"]]
        return self.sign(30818, content, [*tags, *more], at)

    def react(self, e, content="+", at=None):
        return self.sign(7, content, [["e", e["id"]], ["p", e["pubkey"]]], at)


VOUCH = Who("vouch")


def stored(events, served=(), path=":memory:"):
    """A store in memory (or at path, its caller's to commit) that keeps the events, in the
    order given, then Vouch's answer to each ask of the (ask, version) pairs served, dated as
    its ask, naming its versions as kb.answer does: what a ledger is computed of."""
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    c.executescript(db.SCHEMA)
    named = {}
    for ask, v in served:
        named.setdefault(ask["id"], (ask, []))[1].append(["q", v["id"], "", v["pubkey"]])
    answers = [VOUCH.sign(1, "", [["e", ask["id"], "", "root", ask["pubkey"]], *qs],
                          ask["created_at"]) for ask, qs in named.values()]
    for e in [*events, *answers]:
        ok, why, _ = store.accept(c, e)
        assert ok, why
    c.executemany("insert into answered values (?, ?)",
                  [(a["tags"][0][1], a["id"]) for a in answers])
    return c


@pytest.fixture
def ann():
    return Who("ann")


@pytest.fixture
def bob():
    return Who("bob")


@pytest.fixture
def carl():
    return Who("carl")


@pytest.fixture
def dave():
    return Who("dave")


@pytest.fixture
def erin():
    return Who("erin")


@pytest.fixture(autouse=True)
def no_refusals(monkeypatch):
    """No list of this box's refuses what a test signs (cli.refused)."""
    monkeypatch.setenv("VOUCH_REFUSE", "")


@pytest.fixture
def keyfile(tmp_path, monkeypatch):
    """A key file of the test's own, in place of this box's."""
    path = tmp_path / "keys.env"
    monkeypatch.setattr(keys, "KEYS", path)
    return path


class Served:
    """Vouch served for real, on a free port of 127.0.0.1, as services.sh serves it, its ledger
    reading the contract reader reads when one is given; on sockets, bound and of the test's own
    making, when given."""
    def __init__(self, path, reader=None, sockets=None):
        self.path = path
        self.app = server.app(path, VOUCH.secret, reader)
        self.server = uvicorn.Server(uvicorn.Config(self.app, **server.settings(
            port=0, log_level="warning")))
        self.thread = threading.Thread(target=self.server.run, args=(sockets,))
        self.thread.start()
        for _ in range(500):
            if self.server.started:
                break
            time.sleep(0.01)
        assert self.server.started
        self.host, self.port = self.server.servers[0].sockets[0].getsockname()
        self.url = f"http://{self.host}:{self.port}"

    def ws(self, **how):
        return Client(f"ws://{self.host}:{self.port}/", **how)

    def stop(self):
        self.server.should_exit = True
        self.thread.join()


class Client:
    """A Nostr client on one WebSocket: what it sends, and each message it reads; how is
    websockets' connect's own (its socket, the messages it holds unread)."""
    def __init__(self, at, **how):
        self.opened = connect(at, open_timeout=5, **how)
        self.ws = self.opened.__enter__()
        self.waiting = []  # what came while publish waited for its OK

    def send(self, *message):
        self.ws.send(json.dumps(list(message)))

    def read(self, timeout=5):
        return self.waiting.pop(0) if self.waiting else json.loads(self.ws.recv(timeout=timeout))

    def publish(self, e):
        """The OK an event gets; what comes before it is kept to read."""
        self.send("EVENT", e)
        came = []
        while (said := json.loads(self.ws.recv(timeout=5)))[0] != "OK":
            came.append(said)
        self.waiting += came
        return said

    def req(self, sub, *filters):
        """The events a REQ's stored ones hold, up to its EOSE."""
        self.send("REQ", sub, *filters)
        got = []
        while (said := self.read())[0] != "EOSE":
            assert said[:2] == ["EVENT", sub], said
            got.append(said[2])
        return got

    def quiet(self, timeout=0.3):
        """Whether nothing comes within timeout."""
        try:
            said = self.read(timeout)
        except TimeoutError:
            return True
        raise AssertionError(f"not quiet: {said}")

    def close(self):
        self.opened.__exit__(None, None, None)


@pytest.fixture
def vouch(tmp_path):
    s = Served(tmp_path / "events.db")
    yield s
    s.stop()


@pytest.fixture
def client(vouch):
    c = vouch.ws()
    yield c
    c.close()


@pytest.fixture
def c(tmp_path):
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as conn:
        yield conn
