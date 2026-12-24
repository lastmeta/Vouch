"""Builders (OVERVIEW.md, "Identities"): an identity whose profile (kind 0) names a domain's root
identifier, _@domain, is that domain's once the domain's /.well-known/nostr.json names its key
as _, as NIP-05 has a client check it and Google verifies a site by a file it serves. Only the
root says the key is the domain's own: a name@domain is one the domain gave out, as NIP-05's
providers give theirs to anyone. A version whose sources, its URLs, are all on its author's
domain is the builder's (kb.by). The relay asks a domain as a profile comes to name it and
again AGAIN after, one at a time on a thread of its own, never on an ask's path
(relay.Relay.checks), and keeps what it found with its time (db.py, nip05)."""
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

TIMEOUT = 5  # seconds a domain has to connect, and then to answer whole: NIP-05's clients wait
# about as long for a nostr.json (nostr-tools' queryProfile, 5 s on its fetch)
MOST = 64 * 1024  # bytes of a nostr.json read: one name is asked for (?name=_), its answer a few
# hundred, and a domain that gives out names to all answers each ask with that one alone
AGAIN = 24 * 3600  # seconds till a domain is asked again: it can drop the key at any time
PORT = 443
DOMAIN = re.compile(r"(?:(?!-)[a-z0-9-]{1,63}(?<!-)\.)+(?!-)(?=[a-z0-9-]*[a-z])[a-z0-9-]{1,63}"
                    r"(?<!-)")  # a host's name of two labels or more, its last no number, so
# no address (RFC 1123, as browsers read one)
URL = re.compile(r"https?://[^\s<>\"'()\[\]{}`]+", re.I)  # a link's target in Djot, its own or
# written out, ended where a link's ) or > ends it


def claimed(content):
    """The domain a profile's content names by its root identifier (NIP-05: "nip05":
    "_@domain"), lowercase; None when it names none, or a name the domain gave out."""
    nip05 = (json_object(content) or {}).get("nip05")
    if not isinstance(nip05, str):
        return None
    local, _, domain = nip05.strip().lower().rpartition("@")
    return domain if local == "_" and len(domain) <= 253 and DOMAIN.fullmatch(domain) else None


def site(content):
    """The host a version's sources, its URLs, are all on: the labels their hosts end with in
    common (efts.sec.gov and www.sec.gov are on sec.gov); None with no URL or none in common."""
    hosts = set()
    for url in URL.findall(content):
        try:
            host = urlsplit(url).hostname
        except ValueError:
            continue
        if host and (host := host.rstrip(".")):
            hosts.add(host)
    common = []
    for labels in zip(*(h.split(".")[::-1] for h in hosts)):
        if len(set(labels)) > 1:
            break
        common.append(labels[0])
    return ".".join(reversed(common)) or None


def on(site, domain):
    """Whether a version's sources, all on site, are on a domain: the domain or one under it."""
    return bool(site) and (site == domain or site.endswith("." + domain))


def claim(c, pubkey):
    """An identity's row (db.py, nip05) set again as its profile changes (store.accept,
    store.hide): the domain its current profile in view names, to be asked at once, what was
    found of it before kept till then; none named, no row."""
    row = c.execute("select content from events indexed by events_current where kind = 0 and"
                    " pubkey = ? and d = '' and superseded_by is null and hidden_by is null",
                    (pubkey,)).fetchone()
    if not (domain := row and claimed(row["content"])):
        c.execute("delete from nip05 where pubkey = ?", (pubkey,))
        return
    c.execute("insert into nip05 (pubkey, domain) values (?, ?) on conflict (pubkey) do update"
              " set verified = case when domain = excluded.domain then verified end, checked ="
              " null, domain = excluded.domain", (pubkey, domain))


def reclaim(c):
    """Each identity's row made of its profile, a store's from before them (db.init)."""
    for (pubkey,) in c.execute("select pubkey from events where kind = 0 and superseded_by is"
                               " null and hidden_by is null").fetchall():
        claim(c, pubkey)


def due(c, now):
    """(the identity due a check longest, its domain), those never checked first; or the
    seconds till one is, None when no domain is named."""
    row = c.execute("select pubkey, domain, checked from nip05 order by checked, pubkey"
                    " limit 1").fetchone()
    if row is None or row["checked"] is None or row["checked"] + AGAIN <= now:
        return row and (row["pubkey"], row["domain"])
    return row["checked"] + AGAIN - now


def keep(c, pubkey, domain, verified, now):
    """What a domain said of an identity, at now: kept while its profile still names it."""
    c.execute("update nip05 set verified = ?, checked = ? where pubkey = ? and domain = ?",
              (int(verified), int(now), pubkey, domain))


def asked(c, pubkey):
    """What an identity's profile says of a domain and the domain of it (profile, the call):
    the domain its root identifier names; verified, whether its nostr.json named the key as _
    when last asked, checked, when, and again, when it is asked next, each None till it is first
    asked, at once; nothing when it names none."""
    row = c.execute("select domain, verified, checked from nip05 where pubkey = ?",
                    (pubkey,)).fetchone()
    if row is None:
        return {}
    checked = row["checked"]
    return {"domain": row["domain"],
            "verified": None if row["verified"] is None else bool(row["verified"]),
            "checked": checked, "again": None if checked is None else checked + AGAIN}


def domain(c, pubkey):
    """The domain an identity is, its root identifier, as last checked; None if none is."""
    row = c.execute("select domain from nip05 where pubkey = ? and verified", (pubkey,)).fetchone()
    return row and row["domain"]


class Pinned(http.client.HTTPSConnection):
    """https to a domain at an address already checked, so a second lookup of its name cannot
    send the request elsewhere (DNS rebinding); its certificate checked for the domain."""
    def __init__(self, domain, address, port, context, timeout):
        super().__init__(domain, port, timeout=timeout, context=context)
        self.address = address

    def connect(self):
        self.sock = self._context.wrap_socket(
            socket.create_connection((self.address, self.port), self.timeout),
            server_hostname=self.host)


def public(address):
    """Whether an address is on the public internet: none of this box's, its network's or
    any range kept for another use (IPv4 in IPv6 read as IPv4)."""
    ip = ipaddress.ip_address(address.split("%")[0])
    return (getattr(ip, "ipv4_mapped", None) or ip).is_global


def get(domain, path, port=PORT, context=None, outside=True, most=MOST,
        agent="Vouch (NIP-05)"):
    """A domain's answer to a GET of path, as NIP-05's client asks for its nostr.json: over
    https alone, its certificate checked, from an address of the domain's on the public internet
    (outside; a test serves its own here), connected within TIMEOUT and answered whole within
    TIMEOUT more, its connection cut then however it trickles, in most bytes, a redirect not
    followed (NIP-05: "Fetchers MUST ignore any HTTP redirects"): its body, where its status is
    200; None for any other answer or none."""
    try:
        found = [a[4][0] for a in socket.getaddrinfo(domain, port, type=socket.SOCK_STREAM)]
        if not found or outside and not all(map(public, found)):
            return None
        context = context or ssl.create_default_context()
        until = time.monotonic() + TIMEOUT  # every address's together
        for n, address in enumerate(found, 1):
            if (left := until - time.monotonic()) <= 0:
                return None
            # half of what is left but to the last, so one that hangs leaves the next its time
            asked = Pinned(domain, address, port, context, left if n == len(found) else left / 2)
            try:
                asked.connect()
                asked.sock.settimeout(TIMEOUT)  # its answer's, as a lone address's
                break
            except OSError:
                asked.close()
        else:
            return None
        status, body = answered(asked, TIMEOUT, most, "GET", path, None, {
            "Accept": "application/json", "User-Agent": agent})
    except (OSError, http.client.HTTPException, ValueError):
        return None
    return body if status == 200 else None


def answered(asked, timeout, most, *request):
    """(status, body) of a request (http.client's request's arguments) on a connection made,
    answered whole within timeout, its connection cut then however it trickles; body None past
    most bytes. The connection is closed after."""
    late = threading.Timer(timeout, cut, (asked.sock,))  # the answer reads it even once the
    # connection lets go of it, at its Connection: close
    late.start()
    try:
        asked.request(*request)
        got = asked.getresponse()
        return got.status, None if len(body := got.read(most + 1)) > most else body
    finally:
        late.cancel()
        asked.close()


def cut(sock):
    """A connection ended where its answer is late: a read waiting on it returns at once."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def json_object(text):
    """The JSON object a stranger wrote (a profile's content, an answer get read); None for any
    other or none."""
    try:
        said = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return None
    return said if isinstance(said, dict) else None


def check(domain, pubkey, **how):
    """Whether a domain's /.well-known/nostr.json names the identity's key as its root, _, as
    NIP-05's client asks it (get, how its own)."""
    names = (json_object(get(domain, "/.well-known/nostr.json?name=_", **how)) or {}).get("names")
    return isinstance(names, dict) and names.get("_") == pubkey
