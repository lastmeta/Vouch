"""Builders tagged (nip05.py): a profile naming a domain's root identifier, the domain asked over
https as NIP-05's client asks it, served here by a domain of the test's own (localhost, its
certificate made for it), and what an answer and a topic's read then say of a version."""
import asyncio
import http.server
import json
import socket
import ssl
import subprocess
import threading
import time

import pytest
from starlette.testclient import TestClient

from conftest import VOUCH
from vouch import db, kb, nip05, relay, server, store

EDGAR = ("SEC EDGAR's filings: [full-text search](https://efts.sec.gov/LATEST/search-index) and"
         " <https://www.sec.gov/search-filings/edgar-application-programming-interfaces>.")


class Domain:
    """localhost served over https on a free port, its certificate the test's own: what its
    /.well-known/nostr.json answers (status, headers, body, seconds before it does, and before
    each of a body's 5 pieces), as set, and each request it was sent, its path and Host."""
    def __init__(self, folder, tls=True):
        self.answer = (200, {}, b"{}", 0, 0)
        self.asked = []
        domain = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                domain.asked.append((self.path, self.headers["Host"]))
                status, headers, body, wait, drip = domain.answer
                time.sleep(wait)
                self.send_response(status)
                for k, v in {"Content-Length": str(len(body)), **headers}.items():
                    self.send_header(k, v)
                self.end_headers()
                piece = -(-len(body) // 5)
                for at in range(0, len(body), piece):
                    time.sleep(drip)
                    self.wfile.write(body[at:at + piece])
                    self.wfile.flush()

            def log_message(self, *args):
                pass
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        cert, key = folder / "cert.pem", folder / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                        "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", key, "-out", cert,
                        "-days", "1", "-subj", "/CN=localhost", "-addext",
                        "subjectAltName=DNS:localhost"], check=True, capture_output=True)
        if tls:
            served = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            served.load_cert_chain(cert, key)
            self.httpd.socket = served.wrap_socket(self.httpd.socket, server_side=True)
        self.context = ssl.create_default_context(cafile=cert)  # the client's, trusting it
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def names(self, names, status=200, headers=(), wait=0, drip=0, size=None):
        """Its nostr.json from now on, padded with spaces to size bytes when given."""
        body = json.dumps({"names": names}).encode()
        self.answer = (status, dict(headers), body.ljust(size or 0), wait, drip)

    def check(self, domain, pubkey, outside=False):
        """check as the relay asks it, of this domain in place of the one named."""
        return nip05.check("localhost", pubkey, port=self.port, context=self.context,
                           outside=outside)


@pytest.fixture
def domain(tmp_path):
    d = Domain(tmp_path)
    yield d
    d.httpd.shutdown()


def profile(who, nip05_, at=None, **more):
    return who.sign(0, json.dumps({"name": who.name, "nip05": nip05_, **more}),
                    [["t", "vouch"]], at)


def test_a_profile_names_a_domain_by_its_root_identifier_alone():
    """NIP-05's root identifier, _@domain, says the key is the domain's own; a name@domain is
    one the domain gave out, as its providers give theirs to anyone, so it names none. A
    domain is a host's name: no address, port or single label."""
    said = {"_@SEC.gov": "sec.gov", " _@efts.sec.gov ": "efts.sec.gov", "bob@sec.gov": None,
            "sec.gov": None, "_@localhost": None, "_@1.2.3.4": None, "_@sec.gov:8443": None,
            "_@-sec.gov": None, "_@sec.gov/x": None, "_@" + "a" * 64 + ".com": None,
            "_@xn--bcher-kva.example": "xn--bcher-kva.example"}
    for nip05_, domain in said.items():
        assert nip05.claimed(json.dumps({"nip05": nip05_})) == domain, nip05_
    for content in ("not json", "[" * 100_000, '["_@sec.gov"]', '{"nip05": 5}', "{}"):
        assert nip05.claimed(content) is None, content[:20]


def test_a_versions_sources_are_on_the_host_their_urls_end_with_in_common():
    assert nip05.site(EDGAR) == "sec.gov"
    assert nip05.site("[a](https://fred.stlouisfed.org/x) [b](HTTP://API.stlouisfed.org/y)") \
        == "stlouisfed.org"
    assert nip05.site("https://www.sec.gov/a and https://github.com/b") is None
    assert nip05.site("one https://efts.sec.gov/a.") == "efts.sec.gov"
    assert nip05.site("no link, a nostr:naddr1xyz") is None
    assert nip05.site("https://sec.gov@evil.example/") == "evil.example"  # its host, not its user
    assert [nip05.on("efts.sec.gov", "sec.gov"), nip05.on("sec.gov", "sec.gov"),
            nip05.on("notsec.gov", "sec.gov"), nip05.on("sec.gov", "efts.sec.gov"),
            nip05.on(None, "sec.gov")] == [True, True, False, False, False]


def test_a_domain_is_asked_over_https_as_a_nip05_client_asks_it(domain, tmp_path, monkeypatch,
                                                                   ann, bob):
    """The domain's root, _, is asked of its nostr.json over https, its certificate checked: the
    key it names is the identity's or not. Any other answer is none: a redirect, not followed
    (NIP-05: "Fetchers MUST ignore any HTTP redirects"), a status not 200, a body past MOST or
    not JSON, plain http, one slower than TIMEOUT, and a domain at an address not on the public
    internet, never asked."""
    domain.names({"_": ann.pubkey})
    assert domain.check("sec.gov", ann.pubkey) and not domain.check("sec.gov", bob.pubkey)
    assert domain.asked[-1] == ("/.well-known/nostr.json?name=_", f"localhost:{domain.port}")
    domain.names({"bob": ann.pubkey})
    assert not domain.check("sec.gov", ann.pubkey)  # a name it gave out
    domain.names({"_": ann.pubkey}, 301, {"Location": "/elsewhere"})
    asked = len(domain.asked)
    assert not domain.check("sec.gov", ann.pubkey) and len(domain.asked) == asked + 1
    domain.names({"_": ann.pubkey}, 404)
    assert not domain.check("sec.gov", ann.pubkey)
    domain.names({"_": ann.pubkey}, size=nip05.MOST)
    assert domain.check("sec.gov", ann.pubkey)
    domain.names({"_": ann.pubkey}, size=nip05.MOST + 1)
    assert not domain.check("sec.gov", ann.pubkey)
    domain.answer = (200, {}, b"<html>", 0, 0)
    assert not domain.check("sec.gov", ann.pubkey)
    domain.names({"_": ann.pubkey})
    assert not domain.check("sec.gov", ann.pubkey, outside=True)  # 127.0.0.1: not asked
    assert len(domain.asked) == asked + 5
    monkeypatch.setattr(nip05, "TIMEOUT", 0.5)
    for slow in ({"wait": 2}, {"drip": 0.4}):  # each read in time, the whole (2 s) too late
        domain.names({"_": ann.pubkey}, **slow)
        began = time.monotonic()  # cut at 0.5 s, a second's room for a busy box (12-16: 0.903)
        assert not domain.check("sec.gov", ann.pubkey) and time.monotonic() - began < 1.5, slow
    plain = Domain(tmp_path, tls=False)
    plain.names({"_": ann.pubkey})
    try:
        assert not plain.check("sec.gov", ann.pubkey)
    finally:
        plain.httpd.shutdown()
    assert [nip05.public(a) for a in ("8.8.8.8", "127.0.0.1", "10.1.2.3", "169.254.169.254",
                                      "::1", "::ffff:127.0.0.1", "2606:4700::1111")] == [
        True, False, False, False, False, False, True]



def test_a_domain_of_many_addresses_none_answering_is_given_timeout_for_them_all(monkeypatch):
    """Each of a name's addresses was given TIMEOUT to connect, so one naming ten that take a
    connection and never answer TLS held the relay's one checking thread ten TIMEOUTs, every
    other key's check waiting: TIMEOUT is for every address together now."""
    monkeypatch.setattr(nip05, "TIMEOUT", 0.3)
    mute = socket.create_server(("127.0.0.1", 0), backlog=50)
    port = mute.getsockname()[1]
    monkeypatch.setattr(nip05.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))] * 10)
    began = time.monotonic()
    try:
        assert nip05.get("localhost", "/x", port=port, outside=False) is None
    finally:
        mute.close()
    assert time.monotonic() - began < 1.5  # ten TIMEOUTs are 3 s

def test_an_address_that_hangs_leaves_the_next_its_time(domain, monkeypatch):
    """The first of a domain's addresses, taking a connection and answering no TLS, held all of
    TIMEOUT, so the next was never tried and its builder read as not its domain's: each address
    but the last holds half of what is left at most."""
    monkeypatch.setattr(nip05, "TIMEOUT", 4)
    mute = socket.create_server(("127.0.0.2", domain.port))
    looked_up = socket.getaddrinfo  # each connect's own lookup, of an address, stays real
    monkeypatch.setattr(nip05.socket, "getaddrinfo", lambda host, *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (at, domain.port))
        for at in ("127.0.0.2", "127.0.0.1")] if host == "localhost" else looked_up(host, *a, **k))
    try:
        assert nip05.get("localhost", "/x", port=domain.port, context=domain.context,
                         outside=False) == b"{}"
    finally:
        mute.close()


def test_the_relay_asks_a_domain_as_a_profile_names_it_and_again_a_day_after(
        domain, tmp_path, ann, bob):
    """A profile kept naming a domain's root waits to be asked; the relay asks it one at a time
    (Relay._check), keeps what it said with its time, and asks it again AGAIN after, what it
    found kept meanwhile. A newer profile naming the same domain has it asked at once, one
    naming another forgets what was found, and one naming none, or the profile hidden
    (NIP-09), takes the identity's row away."""
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret, check=domain.check)
    now = int(time.time())
    domain.names({"_": ann.pubkey})
    for e in (profile(ann, "_@sec.gov", now - 5), profile(bob, "bob@sec.gov", now - 5)):
        assert asyncio.run(served.publish(e)) == (True, "")

    def rows():
        with db.connect(served.path) as c:
            return [tuple(r) for r in c.execute("select * from nip05")]
    assert rows() == [(ann.pubkey, "sec.gov", None, None)]
    assert served._check(now) == 0 and rows() == [(ann.pubkey, "sec.gov", 1, now)]
    assert served._check(now + 10) == nip05.AGAIN - 10 and len(domain.asked) == 1
    domain.names({})
    assert served._check(now + nip05.AGAIN) == 0 and rows() == [
        (ann.pubkey, "sec.gov", 0, now + nip05.AGAIN)]
    domain.names({"_": ann.pubkey})
    newer = profile(ann, "_@SEC.gov", now - 4, about="now with its file")
    assert asyncio.run(served.publish(newer)) == (True, "")
    assert rows() == [(ann.pubkey, "sec.gov", 0, None)]
    assert served._check(now + nip05.AGAIN) == 0 and rows()[0][2:] == (1, now + nip05.AGAIN)
    assert asyncio.run(served.publish(profile(ann, "_@stlouisfed.org", now - 3))) == (True, "")
    assert rows() == [(ann.pubkey, "stlouisfed.org", None, None)]
    hide = ann.sign(5, "", [["e", newer["id"]]], now - 2)  # an older one: nothing changes
    assert asyncio.run(served.publish(hide)) == (True, "") and len(rows()) == 1
    assert asyncio.run(served.publish(profile(ann, "", now - 1))) == (True, "") and rows() == []
    last = profile(ann, "_@sec.gov", now)
    assert asyncio.run(served.publish(last)) == (True, "") and len(rows()) == 1
    hide = ann.sign(5, "", [["e", last["id"]]], now)
    assert asyncio.run(served.publish(hide)) == (True, "") and rows() == []
    assert served._check(now) is None


def test_the_app_asks_each_domain_waiting_from_its_start_and_as_a_profile_names_one(
        domain, tmp_path, monkeypatch, ann, bob):
    """As the app starts, the relay asks each domain a profile names that no one asked yet, a
    store's from before the relay asked any, and then each a profile comes to name, woken by
    the write that kept it, and each again AGAIN after it was asked: what its start and its
    writes run (server.app's lifespan, Relay.checking)."""
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        assert store.accept(c, profile(ann, "_@sec.gov"))[0]
        c.execute("drop table nip05")  # as a store from before it
    db.init(path)
    domain.names({"_": ann.pubkey, "x": bob.pubkey})

    def checked(n, pubkey):
        """Whether pubkey's domain was asked n times within 5 s, its row saying so."""
        for _ in range(500):
            with db.connect(path) as c:
                row = c.execute("select checked from nip05 where pubkey = ?",
                                (pubkey,)).fetchone()
            if row and row[0] and len(domain.asked) >= n:
                return True
            time.sleep(0.01)
    with TestClient(server.app(path, VOUCH.secret, check=domain.check)) as http:
        assert checked(1, ann.pubkey)
        assert http.post("/api/publish", json={"event": profile(bob, "_@bob.example")}).json()[
            "message"] == ""
        assert checked(2, bob.pubkey)
    monkeypatch.setattr(nip05, "AGAIN", 0.3)
    asked = len(domain.asked)
    with TestClient(server.app(path, VOUCH.secret, check=domain.check)):
        for _ in range(1000):  # 10 s at most: each ask a TLS handshake, slow at load
            if len(domain.asked) >= asked + 4:
                break
            time.sleep(0.01)
    assert len(domain.asked) >= asked + 4  # each again as its time comes, not once alone


def test_an_answer_and_a_topics_read_say_a_version_is_by_a_domain_and_by_its_builder(
        tmp_path, ann, bob, carl, dave):
    """A version whose author is a domain's root identifier, as last checked, says that domain,
    and builder where its URLs are all on it: in an answer, its topics and its text ("By its
    builder, sec.gov"), and in a topic's read, the version shown and each line. A version by
    an identity no domain names says neither, nor one whose domain dropped it since."""
    served = relay.Relay(tmp_path / "events.db", VOUCH.secret, check=lambda d, p: p != carl.pubkey)
    now = int(time.time())
    builders = ann.topic("sec-edgar", EDGAR, title="SEC EDGAR", summary="US filings", at=now - 9)
    others = bob.topic("sec-edgar", EDGAR + " Mirrored at https://github.com/x/edgar.",
                       title="SEC EDGAR", summary="US filings", at=now - 8)
    unnamed = carl.topic("sec-edgar", EDGAR, title="SEC EDGAR", at=now - 7)
    for e in (profile(ann, "_@sec.gov", now - 10), profile(bob, "_@sec.gov", now - 10),
              profile(carl, "_@sec.gov", now - 10), builders, others, unnamed):
        assert asyncio.run(served.publish(e)) == (True, "")
    while served._check(now) == 0:
        pass
    ask = dave.ask("SEC EDGAR filings full-text search", now)
    assert asyncio.run(served.publish(ask)) == (True, "")
    with db.connect(served.path) as c:
        got = kb.answer_of(c, ask["id"])
        (shown,) = got["topics"]
        assert (shown["version"], shown["domain"], shown["builder"]) == (
            builders["id"], "sec.gov", True)
        assert got["answer"]["content"].splitlines()[3] == "By its builder, sec.gov"
        read = kb.topic(c, "sec-edgar")
        assert (read["shown"]["domain"], read["shown"]["builder"]) == ("sec.gov", True)
        assert [{k: v.get(k) for k in ("id", "domain", "builder")} for v in read["versions"]] == [
            {"id": builders["id"], "domain": "sec.gov", "builder": True},
            {"id": others["id"], "domain": "sec.gov", "builder": False},
            {"id": unnamed["id"], "domain": None, "builder": None}]
        assert kb.answer_text([{**shown, "builder": False}]).splitlines()[3] == "By sec.gov"
        nip05.keep(c, ann.pubkey, "sec.gov", False, now)  # its domain dropped it
        assert "domain" not in kb.topic(c, "sec-edgar")["shown"]
        assert "By " not in kb.answer_text(kb.match(c, "SEC EDGAR filings full-text search"))
