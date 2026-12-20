"""What the sources listing things say of them, read in (OVERVIEW.md, "The knowledge base"), so a
thing is known before anyone reviews it: the MCP registry, the catalog agents' clients read and
its mirrors copy. Its servers are read as its API has a consumer read them
(registry.modelcontextprotocol.io/openapi.yaml): each one's latest version, by pages
(metadata.nextCursor), and after a whole read only those changed since it began (updated_since,
deleted ones with them). Each answer is kept whole as read (db.py, gathered), and each server's
listing derived from it: what it says, the NIP-73 ids it names (ids) and, while it is active, its
words in the listings' index an ask reads (index, kb.found). Then what npm and PyPI say of each
package version those name, and of each package reviewed that none names, each read once
(packages). And x402's Bazaar, Coinbase's list of the resources agents pay for by x402
(bazaar): read whole once a day, its API listing by offset alone, each resource kept whole where
more than the Bazaar's own stamps changed, its listing by its URL with its price and its calls and
payers of 30 days, its ways to pay read when a review of it names a payment (paid_at). Run by
`python -m vouch.admin gather`, never on an ask's path."""
import functools
import gzip
import http.client
import json
import re
import time
import urllib.request
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit

from packageurl import PackageURL
from publicsuffixlist import PublicSuffixList

from vouch import nostr, postings, store

REGISTRY = "registry.modelcontextprotocol.io"
SERVERS = f"https://{REGISTRY}/v0/servers"
OFFICIAL = "io.modelcontextprotocol.registry/official"  # the registry's own _meta of a server
PAGE = 100  # servers a page, the API's most
OVERLAP = 3600  # seconds a read asks since before the last whole one began: a server changed as
# that one read pages past it, by a clock not quite the registry's, is read again
TIMEOUT = 30  # seconds a page has to come, whole
PURL = {"npm": "npm", "pypi": "pypi", "nuget": "nuget"}  # a package's registryType -> its purl's
# type; an OCI image's purl names no image without its registry (pkg:oci/NAME?repository_url=),
# so an image is named by its server's other ids
TIME = "%Y-%m-%dT%H:%M:%SZ"  # RFC 3339, UTC
NPM, PYPI = "registry.npmjs.org", "pypi.org"
READS = {"npm": NPM, "pypi": PYPI}  # a purl's type -> the registry its versions are read from
NOT_FOUND = "not found"  # a package's status where its registry holds no such version (a 404)
FAILS = 10  # package reads failing in a row that end a pass: a registry down or refusing
BAZAAR = "api.cdp.coinbase.com"
RESOURCES = f"https://{BAZAAR}/platform/v2/x402/discovery/resources"  # its list (Coinbase's API
# reference, "List x402 resources": type, limit and offset its only parameters)
SHELF = 1000  # resources a page: the API states no most, and answers 1,000 in a second (12-14)
STAMPS = ("lastUpdated", "quality")  # what the Bazaar stamps on a resource as it is paid for,
# not its builder's word: a resource is kept again only when the rest changed
UNLISTED = "unlisted"  # a listing's status where the Bazaar's last whole read did not hold it
DAY = 86400  # seconds from a whole read of the Bazaar's start in which a gather reads it not: each
# ship starts gather again, and each read is 21 MB on a network with a monthly cap (12-14)
V1 = {"base": 8453, "base-sepolia": 84532, "avalanche": 43114, "avalanche-fuji": 43113,
      "polygon": 137, "polygon-amoy": 80002, "sei": 1329, "sei-testnet": 1328, "iotex": 4689,
      "peaq": 3338}  # x402 v1's EVM networks by name, each its chain id (x402's
# EvmNetworkToChainId); v2 names one as CAIP-2 does, eip155:<chain id>
HEX40 = re.compile(r"0x[0-9a-fA-F]{40}")  # an EVM address, as x402 writes a payTo and an asset


def fetch(url):
    """An answer's body as text, read whole, asked for as gzip: the Bazaar's list is 179 MB as
    JSON and 21 MB so (12-14), and the network here has a monthly cap. A body cut short is an
    OSError, a read that failed, as the connection's own failures are."""
    asked = urllib.request.Request(url, headers={"Accept": "application/json",
                                                 "Accept-Encoding": "gzip",
                                                 "User-Agent": "Vouch (vouchindex.dev)"})
    try:
        with urllib.request.urlopen(asked, timeout=TIMEOUT) as r:
            body = r.read()
            return (gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip"
                    else body).decode()
    except (http.client.HTTPException, EOFError) as e:
        raise OSError(f"{url}: {e!r}") from e


def space(name):
    """(its namespace, the rest) of a listing's name: a registry's server's, before and after
    its /; a URL's, its host and the URL past its scheme. The namespace says who publishes it."""
    if "://" in name:
        return urlsplit(name).hostname or "", name.partition("://")[2]
    return name.partition("/")[::2]


@functools.cache
def suffixes():
    """The public suffix list (publicsuffixlist's copy), its private part too: where a domain
    another holds is registered under (github.io, workers.dev, supabase.co), as a browser reads
    who holds a site. Read once, when first asked."""
    return PublicSuffixList()


def maker(source, name):
    """(its namespace, its maker's word) of a listing whose source proves who publishes under its
    namespace (space), else None: the MCP registry's a GitHub login (io.github.<login>, by
    GitHub's sign-in) or a reverse domain (by its DNS or a file it serves), npm's a scope (@tavily,
    by its account), the Bazaar's the host serving it. Its maker's word, the first word of its
    registrable domain's own label (suffixes: tavily-ai of tavily-ai.github.io, pomlabs of
    pom-data-api.pomlabs.workers.dev) or of its scope: a maker's name leads its own (tavily-ai's
    tavily, scaff-search's scaff). A package's name alone proves no one (lodash.merge)."""
    at = space(name)[0]
    if source == NPM:
        held = at[1:] if at.startswith("@") and "/" in name else None
    elif source in (REGISTRY, BAZAAR):
        domain = at if source == BAZAAR else ".".join(reversed(at.split(".")))
        held = (suffixes().privatesuffix(domain, accept_unknown=False) or "").partition(".")[0]
    else:
        held = None
    return (at, words[0]) if held and (words := store.words(held)) else None


def ids(server):
    """(id, version) of each NIP-73 id a server.json names, each once, as nostr.external makes a
    review's: its remotes' URLs, its packages' (a purl, an MCP bundle's URL) with the version each
    names, its repository's and its site's, in that order, the way it is used first; a URL its
    user fills in ({tenant}) none."""
    named = [(r.get("url"), None) for r in server.get("remotes") or []]
    for p in server.get("packages") or []:
        kind, at = p.get("registryType"), p.get("identifier")
        named.append((f"pkg:{PURL[kind]}/{at}" if kind in PURL and at else
                      at if kind == "mcpb" else None, p.get("version")))
    named += [((server.get("repository") or {}).get("url"), None), (server.get("websiteUrl"), None)]
    found = {}
    for text, version in named:
        if not isinstance(text, str) or "{" in text:
            continue
        try:
            at = nostr.external(text)
        except ValueError:
            continue
        if at and at[0] not in found:
            found[at[0]] = version if isinstance(version, str) else None
    return list(found.items())


def lists(c, name, server):
    """The ids a server's listing names (listed), in place of those it named before."""
    c.execute("delete from listed where source = ? and name = ?", (REGISTRY, name))
    c.executemany("insert into listed (id, source, name, n, version) values (?, ?, ?, ?, ?)",
                  [(at, REGISTRY, name, n, version) for n, (at, version) in enumerate(ids(server))])


def keep(c, url, body, now):
    """An answer of the registry's kept whole, and each server it lists its listing: what it
    says, and its ids in place of those it named before. The servers' count."""
    seq = c.execute("insert into gathered (source, url, at, body) values (?, ?, ?, ?)",
                    (REGISTRY, url, now, body)).lastrowid
    servers, active = json.loads(body)["servers"], {}
    for s in servers:
        server, meta = s["server"], s.get("_meta", {}).get(OFFICIAL, {})
        name = server["name"]
        c.execute("insert or replace into listings (source, name, title, description, version,"
                  " status, updated, page) values (?, ?, ?, ?, ?, ?, ?, ?)",
                  (REGISTRY, name, server.get("title"), server.get("description"),
                   server.get("version"), meta.get("status"), meta.get("updatedAt"), seq))
        lists(c, name, server)
        unindex(c, REGISTRY, name)
        active.pop(name, None)
        if meta.get("status") == "active":
            active[name] = (REGISTRY, name, server.get("title"), server.get("description"))
    index(c, active.values())
    return len(servers)


def index(c, listings):
    """Listings, each (source, name, title, description), into the listings' index (db.py,
    kb.found), their words read as a topic's are (FTS5's porter tokenizer): its name past its
    namespace (space: the namespace says who publishes it, which an ask does not, and io.github
    alone is in half the registry's names; a URL's host is in its words) and its title as a
    topic's title, its description as its content. Written as the reviews' index is, by postings.write (which says
    how it is fast and what each row keeps)."""
    def docs():
        for source, name, title, description in listings:
            doc = c.execute("insert into listing_docs (source, name, title, content) values"
                            " (?, ?, 0, 0)", (source, name)).lastrowid
            yield (doc, " ".join(filter(None, (space(name)[1], title))), description or "")
    postings.write(c, "listing", docs())


def unindex(c, source, name):
    """A listing out of the listings' index, if it is in it (postings.remove)."""
    if row := c.execute("delete from listing_docs where source = ? and name = ? returning"
                        " doc, title, content", (source, name)).fetchone():
        postings.remove(c, "listing", *row)


def reindex(c):
    """The listings' index made of the listings kept where it does not hold each active one: a
    store from before it, or a backup put back (db.init)."""
    active = c.execute("select count(*) from listings where status = 'active'").fetchone()[0]
    if c.execute("select docs from listing_totals").fetchone()[0] == active:
        return
    postings.clear(c, "listing")
    index(c, c.execute("select source, name, title, description from listings where status ="
                       " 'active'").fetchall())


def relist(c):
    """Each listing's ids made again of the page it is read from, as keep makes them: a store
    from before listed kept the version a package is named at (db.init)."""
    pages = dict(c.execute("select name, page from listings where source = ?", (REGISTRY,)))
    for seq in sorted(set(pages.values())):
        for s in json.loads(c.execute("select body from gathered where seq = ?",
                                      (seq,)).fetchone()[0])["servers"]:
            if pages.get(name := s["server"]["name"]) == seq:
                lists(c, name, s["server"])


def read(c, fetch=fetch, now=None):
    """(pages, servers): the registry read into the store, its pages each committed as kept, so
    one cut short is not read again. The registry lists by name, not by when each changed, so
    only a whole read moves the next one's since: to when it began, OVERLAP back."""
    now = int(time.time()) if now is None else now
    row = c.execute("select since from gather_read where source = ?", (REGISTRY,)).fetchone()
    asked = {"version": "latest", "limit": PAGE, **({"updated_since": row[0]} if row else {})}
    pages = servers = 0
    cursor = None
    while True:
        url = f"{SERVERS}?{urlencode({**asked, **({'cursor': cursor} if cursor else {})})}"
        body = fetch(url)
        servers += keep(c, url, body, now)
        pages += 1
        c.commit()
        if not (cursor := json.loads(body)["metadata"].get("nextCursor")):
            break
    since = datetime.fromtimestamp(now - OVERLAP, timezone.utc).strftime(TIME)
    c.execute("insert or replace into gather_read values (?, ?)", (REGISTRY, since))
    c.commit()
    return pages, servers


def package(at, version=None):
    """(its registry, its name there, the URL its registry answers of the version named, or of
    its latest when none) of a package by its purl; None for one Vouch does not read, of another
    type or in a registry of its own (repository_url). npm's document of a version or dist-tag,
    a scope's / escaped; PyPI's JSON of a release, or of the project, which says its latest."""
    p = PackageURL.from_string(at)
    if p.type not in READS or p.qualifiers:
        return None
    name = f"{p.namespace}/{p.name}" if p.namespace else p.name
    if p.type == "npm":
        return NPM, name, f"https://{NPM}/{quote(name, safe='@')}/{quote(version or 'latest', safe='')}"
    release = f"{quote(version, safe='')}/" if version else ""
    return PYPI, name, f"https://{PYPI}/pypi/{quote(name, safe='')}/{release}json"


def said(source, body):
    """(description, version, status, updated) of a package as its registry's answer says it:
    npm's document of a version, whether it is deprecated; PyPI's JSON of a release, its summary,
    whether it is yanked and when it took the release's first file. ValueError for an answer that
    is none of these."""
    doc = json.loads(body)
    info = doc.get("info") if isinstance(doc, dict) and source == PYPI else doc
    if not isinstance(info, dict):
        raise ValueError(f"{source} said no package: {body[:80]!r}")
    text = lambda v: v if isinstance(v, str) else None  # noqa: E731
    if source == NPM:
        return text(info.get("description")), text(info.get("version")), \
            "deprecated" if info.get("deprecated") else None, None
    took = [t for f in doc.get("urls") or [] if isinstance(f, dict)
            and (t := text(f.get("upload_time_iso_8601")))]
    return text(info.get("summary")), text(info.get("version")), \
        "yanked" if info.get("yanked") else None, min(took, default=None)


def answer(fetch, source, url, version):
    """(body, said) of a package's registry asked of it, NOT_FOUND said by a 404, which is its
    word; None for a read that failed: the registry down or refusing (429), or no package said."""
    try:
        body = fetch(url)
        return body, said(source, body)
    except HTTPError as e:
        return (e.read().decode(errors="replace"), (None, version, NOT_FOUND, None)) \
            if e.code == 404 else None
    except (OSError, ValueError):
        return None


def packages(c, fetch=fetch, now=None):
    """(read, not found): what npm and PyPI say of each package version named and not yet read,
    each answer kept whole (gathered) and its listing derived, the package's purl naming it
    (listed): each version an active listing names, and the latest of each package reviewed that
    no listing names, when a review of it came since its last read (a review names no version,
    nostr.external). A read that fails keeps nothing and is asked again the next pass; FAILS in
    a row end this one. Each read is committed as kept."""
    wanted = c.execute(
        "select distinct l.id, l.version from listed l join listings s using (source, name) where"
        " l.id >= 'pkg:' and l.id < 'pkg;' and l.version is not null and s.source = ? and"
        " s.status = 'active' order by l.id, l.version", (REGISTRY,)).fetchall()
    for at, last in c.execute(
            "select t.value, max(e.created_at) from tags t join events e on e.id = t.event where"
            " t.name = 'I' and t.value >= 'pkg:' and t.value < 'pkg;' and e.kind = ? and"
            " e.hidden_by is null group by t.value order by t.value", (store.COMMENT,)).fetchall():
        if c.execute("select 1 from listed where id = ? and source = ?", (at, REGISTRY)
                     ).fetchone() or not (p := package(at)):
            continue
        read = c.execute("select g.at from listings s join gathered g on g.seq = s.page where"
                         " s.source = ? and s.name = ?", p[:2]).fetchone()
        if not read or read[0] < last:
            wanted.append((at, None))
    done = missing = failed = 0
    for at, version in wanted:
        if not (p := package(at, version)) or version and c.execute(
                "select 1 from gathered where url = ?", (p[2],)).fetchone():
            continue
        source, name, url = p
        if not (got := answer(fetch, source, url, version)):
            if (failed := failed + 1) >= FAILS:
                break
            continue
        body, (description, named, status, updated) = got
        failed, done, missing = 0, done + 1, missing + (status == NOT_FOUND)
        when = int(time.time()) if now is None else now
        seq = c.execute("insert into gathered (source, url, at, body) values (?, ?, ?, ?)",
                        (source, url, when, body)).lastrowid
        c.execute("insert or replace into listings (source, name, title, description, version,"
                  " status, updated, page) values (?, ?, null, ?, ?, ?, ?, ?)",
                  (source, name, description, named or version, status, updated, seq))
        c.execute("delete from listed where source = ? and name = ?", (source, name))
        c.execute("insert into listed (id, source, name, n, version) values (?, ?, ?, 0, ?)",
                  (at, source, name, named or version))
        c.commit()
    return done, missing


def price(accepts):
    """What a call costs as an x402 resource's first way to pay says it (its builder's first):
    its amount in its asset's smallest unit as x402 writes it, up to it where its scheme is upto,
    which charges by use, its asset by its name or else its address, on its network (CAIP-2),
    and how many other ways it takes; None for none."""
    ways = [a for a in accepts if isinstance(a, dict)] if isinstance(accepts, list) else []
    if not ways:
        return None
    a, extra = ways[0], ways[0].get("extra")
    asset = extra["name"] if isinstance(extra, dict) and isinstance(extra.get("name"), str) \
        else a.get("asset")
    others = len(ways) - 1
    return (f"{'up to ' if a.get('scheme') == 'upto' else ''}"
            f"{a.get('amount', a.get('maxAmountRequired'))} of {asset}'s smallest unit on"
            f" {a.get('network')}" + (f", or {others} other way{'s' * (others > 1)}" if others
                                      else ""))


def chain_of(network):
    """The chain id of the EVM network an x402 way to pay names: CAIP-2's eip155:<id> or x402
    v1's name (V1); None for one of no EVM chain."""
    if not isinstance(network, str):
        return None
    space, _, ref = network.partition(":")
    return V1.get(network) or (int(ref) if space == "eip155" and ref.isascii() and ref.isdigit()
                               and len(ref) <= 18 else None)


def paid_at(c, at, chain):
    """{payTo: {the tokens that pay it}} of each way to pay on a chain that the Bazaar's resources
    naming a thing by its NIP-73 id say, as last kept (resource): x402's payTo and asset, each
    an address, lowercase, its network that chain (chain_of)."""
    out = {}
    for (body,) in c.execute("select g.body from listed l join listings s using (source, name)"
                             " join gathered g on g.seq = s.page where l.id = ? and l.source = ?",
                             (at, BAZAAR)):
        ways = json.loads(body).get("accepts")
        for a in ways if isinstance(ways, list) else ():
            payee, token = (a.get(k) if isinstance(a, dict) else None for k in ("payTo", "asset"))
            if isinstance(a, dict) and chain_of(a.get("network")) == chain and all(
                    isinstance(x, str) and HEX40.fullmatch(x) for x in (payee, token)):
                out.setdefault(payee.lower(), set()).add(token.lower())
    return out


def counted(quality, key):
    """A count the Bazaar's quality says, a whole number, else None."""
    n = quality.get(key) if isinstance(quality, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None


def resource(c, url, item, now):
    """A resource of the Bazaar's list read: kept whole, and its listing made again, where more
    than its STAMPS changed since the one kept; else its listing's stamps and counts the newest
    read's. Its listing's (source, name, title, description) to index, None where it is."""
    name, quality = item["resource"], item.get("quality")
    text = lambda v: v if isinstance(v, str) else None  # noqa: E731
    builders = lambda r: {k: v for k, v in r.items() if k not in STAMPS}  # noqa: E731
    stamps = (text(item.get("lastUpdated")), counted(quality, "l30DaysTotalCalls"),
              counted(quality, "l30DaysUniquePayers"))
    said = (BAZAAR, name, text(item.get("serviceName")), text(item.get("description")))
    row = c.execute("select s.status, g.body from listings s join gathered g on g.seq = s.page"
                    " where s.source = ? and s.name = ?", (BAZAAR, name)).fetchone()
    if row and builders(json.loads(row["body"])) == builders(item):
        c.execute("update listings set status = 'active', updated = ?, calls = ?, payers = ?"
                  " where source = ? and name = ?", (*stamps, BAZAAR, name))
        return None if row["status"] == "active" else said
    seq = c.execute("insert into gathered (source, url, at, body) values (?, ?, ?, ?)",
                    (BAZAAR, url, now, json.dumps(item, ensure_ascii=False,
                                                  separators=(",", ":")))).lastrowid
    c.execute("insert or replace into listings (source, name, title, description, version, status,"
              " updated, page, price, calls, payers) values (?, ?, ?, ?, null, 'active', ?, ?, ?,"
              " ?, ?)", (*said, stamps[0], seq, price(item.get("accepts")), *stamps[1:]))
    c.execute("delete from listed where source = ? and name = ?", (BAZAAR, name))
    try:
        at = nostr.external(name)
    except ValueError:
        at = None
    if at:
        c.execute("insert into listed (id, source, name, n) values (?, ?, ?, 0)",
                  (at[0], BAZAAR, name))
    unindex(c, BAZAAR, name)
    return said


def bazaar(c, fetch=fetch, now=None):
    """(pages, resources): x402's Bazaar read whole, by pages each at the offset the last ended
    at, each committed as read (resource). Its API lists by offset alone, by no time a resource
    changed, so each read is whole; after one, each listing it did not hold is UNLISTED, out of
    the listings' index: the Bazaar lists what was paid for through Coinbase in 30 days. None,
    read not, within a DAY of when the last whole read began."""
    now = int(time.time()) if now is None else now
    row = c.execute("select since from gather_read where source = ?", (BAZAAR,)).fetchone()
    if row and now - datetime.strptime(row[0], TIME).replace(tzinfo=timezone.utc).timestamp() \
            < DAY:
        return None
    seen, pages, offset = set(), 0, 0
    while True:
        url = f"{RESOURCES}?{urlencode({'limit': SHELF, 'offset': offset})}"
        body = json.loads(fetch(url))
        items = [i for i in body["items"] if isinstance(i, dict)
                 and isinstance(i.get("resource"), str)]
        index(c, {r[1]: r for i in items if (r := resource(c, url, i, now))}.values())
        seen.update(i["resource"] for i in items)
        pages += 1
        c.commit()
        at = body["pagination"]
        if not body["items"] or (offset := at["offset"] + len(body["items"])) >= at["total"]:
            break
    for (name,) in c.execute("select name from listings where source = ? and status = 'active'",
                             (BAZAAR,)).fetchall():
        if name not in seen:
            c.execute("update listings set status = ? where source = ? and name = ?",
                      (UNLISTED, BAZAAR, name))
            unindex(c, BAZAAR, name)
    c.execute("insert or replace into gather_read values (?, ?)",
              (BAZAAR, datetime.fromtimestamp(now, timezone.utc).strftime(TIME)))
    c.commit()
    return pages, len(seen)
