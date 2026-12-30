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
import zlib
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
TEST = "test USDC on Base Sepolia, a testnet"
# USDC's contract on each network (Circle's list, developers.circle.com/stablecoins), as
# (chain id, address in lower case) or (CAIP-2 namespace, mint), each as a price says it
USDC = {(8453, "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"): "USDC on Base",
        (84532, "0x036cbd53842c5426634e7929541ec2318f3dcf7e"): TEST,
        (42161, "0xaf88d065e77c8cc2239327c5edb3a432268e5831"): "USDC on Arbitrum",
        (137, "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359"): "USDC on Polygon",
        (10, "0x0b2c639c533813f4aa9d7837caf62653d097ff85"): "USDC on Optimism",
        (43114, "0xb97ef9ef8734c71904d8002f8b6bc66dd9c48a6e"): "USDC on Avalanche",
        ("solana", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"): "USDC on Solana"}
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


def text(v):
    """v where it is a string, else None: a field of a source's JSON, which may hold anything."""
    return v if isinstance(v, str) else None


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


# words a maker adds after its name (tavily-ai, exa-labs): an ask need not say them
ADDED = {"ai", "app", "co", "dev", "hq", "inc", "io", "lab", "labs", "mcp", "org", "tech"}


def maker(source, name):
    """(its namespace, its maker's words) of a listing whose source proves who publishes under its
    namespace (space), else None: the MCP registry's a GitHub login (io.github.<login>, by
    GitHub's sign-in) or a reverse domain (by its DNS or a file it serves), npm's a scope (@tavily,
    by its account), the Bazaar's the host serving it. Its maker's words, those of its
    registrable domain's own label (suffixes: tavily-ai of tavily-ai.github.io, pomlabs of
    pom-data-api.pomlabs.workers.dev) or of its scope, all but those a maker adds after its name
    (ADDED): one word of a longer label is often a common one (email-finder-pro's,
    mcp-x402's). A label that is one of those words alone names no one, as a package's name
    alone proves no one (lodash.merge)."""
    at = space(name)[0]
    if source == NPM:
        held = at[1:] if at.startswith("@") and "/" in name else None
    elif source in (REGISTRY, BAZAAR):
        domain = at if source == BAZAAR else ".".join(reversed(at.split(".")))
        held = (suffixes().privatesuffix(domain, accept_unknown=False) or "").partition(".")[0]
    else:
        held = None
    words = store.words(held or "")
    words = words[:1] + [w for w in words[1:] if w not in ADDED]
    return (at, words) if words and (len(words) > 1 or words[0] not in ADDED) else None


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
    for url, version in named:
        if (at := "{" not in str(url) and nostr.external_or_none(url)) and at[0] not in found:
            found[at[0]] = text(version)
    return list(found.items())


def pack(body):
    """An answer's text as gathered keeps it (db.py): packed by zlib, about a third of it."""
    return zlib.compress(body.encode())


def unpack(body):
    """An answer's text as gathered keeps it (db.py): packed (pack), or the text itself."""
    return zlib.decompress(body).decode() if isinstance(body, bytes) else body


def gathered(c, source, url, now, body):
    """The seq of an answer kept whole as read (db.py, gathered)."""
    return c.execute("insert into gathered (source, url, at, body) values (?, ?, ?, ?)",
                     (source, url, now, pack(body))).lastrowid


def listing(c, source, name, page, ids, **said):
    """A listing as its newest read (page, a seq of gathered) says it, said its other columns by
    name (db.py, listings), and the NIP-73 ids it names (listed), each (id, version), in place of
    those it named before."""
    c.execute(f"insert or replace into listings (source, name, page, {', '.join(said)}) values"
              f" (?, ?, ?{', ?' * len(said)})", (source, name, page, *said.values()))
    c.execute("delete from listed where source = ? and name = ?", (source, name))
    c.executemany("insert into listed (id, source, name, n, version) values (?, ?, ?, ?, ?)",
                  [(at, source, name, n, version) for n, (at, version) in enumerate(ids)])


def entry(c, page, s):
    """A server of a page of the registry's (page, its seq) its listing: what it says, and the
    ids it names (ids). Its (source, name, title, description) to index while it is active, else
    None."""
    server, meta = s["server"], s.get("_meta", {}).get(OFFICIAL, {})
    said = (REGISTRY, server["name"], server.get("title"), server.get("description"))
    listing(c, REGISTRY, said[1], page, ids(server), title=said[2], description=said[3],
            version=server.get("version"), status=meta.get("status"),
            updated=meta.get("updatedAt"))
    return said if meta.get("status") == "active" else None


def keep(c, url, body, now):
    """An answer of the registry's kept whole, and each server it lists its listing (entry), the
    last of a name the one it keeps. The servers' count."""
    page, servers, active = gathered(c, REGISTRY, url, now, body), json.loads(body)["servers"], {}
    for s in servers:
        active[name := s["server"]["name"]] = entry(c, page, s)
        unindex(c, REGISTRY, name)
    index(c, filter(None, active.values()))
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
    if row := c.execute("select doc from listing_docs where source = ? and name = ?",
                        (source, name)).fetchone():
        postings.remove(c, "listing", row[0])


def repack(c):
    """Each answer of a store from before they were kept packed (pack), packed, all at once, so
    its first row says whether it was done; then the file written again (vacuum), which alone
    gives the space back (db.init)."""
    first = c.execute("select typeof(body) from gathered order by seq limit 1").fetchone()
    if first and first[0] == "text":
        c.create_function("pack", 1, pack, deterministic=True)
        c.execute("update gathered set body = pack(body) where typeof(body) = 'text'")
        c.commit()
        c.execute("vacuum")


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
    """Each listing of the registry's made again of the page it is read from (entry): a store
    from before listed kept the version a package is named at (db.init)."""
    pages = dict(c.execute("select name, page from listings where source = ?", (REGISTRY,)))
    for seq in sorted(set(pages.values())):
        body = c.execute("select body from gathered where seq = ?", (seq,)).fetchone()[0]
        for s in json.loads(unpack(body))["servers"]:
            if pages.get(s["server"]["name"]) == seq:
                entry(c, seq, s)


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
        page = gathered(c, source, url, int(time.time()) if now is None else now, body)
        listing(c, source, name, page, [(at, named or version)], description=description,
                version=named or version, status=status, updated=updated)
        c.commit()
    return done, missing


def price(accepts):
    """What a call costs as an x402 resource's first way to pay says it (its builder's first):
    in dollars where its asset is USDC, known by its contract (USDC), else its amount in its
    asset's smallest unit as x402 writes it, its asset by its name or else its address, on its
    network (CAIP-2); up to it where its scheme is upto, which charges by use; and how many
    other ways it takes; None for none."""
    if not (taken := ways(accepts)):
        return None
    a = taken[0]
    others = len(taken) - 1
    return (f"{'up to ' if a.get('scheme') == 'upto' else ''}{cost(a)}"
            + (f", or {others} other way{'s' * (others > 1)}" if others else ""))


def cost(way):
    """One way to pay's amount as price says it. A listing names its own asset, so only the
    contract says it is USDC: one only named "USD Coin" keeps its units."""
    amount = way.get("amount", way.get("maxAmountRequired"))
    network, asset, extra = way.get("network"), way.get("asset"), way.get("extra")
    where = chain_of(network) or (network if isinstance(network, str) else "").split(":")[0]
    known = isinstance(asset, str) and USDC.get((where, asset.lower() if isinstance(where, int)
                                                 else asset))
    if known and (units := nostr.whole(str(amount), 30)) is not None:
        whole, part = divmod(units, 10 ** 6)  # USDC has 6 decimals
        return f"${whole}.{f'{part:06d}'.rstrip('0').ljust(2, '0')} in {known}"
    name = extra["name"] if isinstance(extra, dict) and isinstance(extra.get("name"), str) \
        else asset
    return f"{amount} of {name}'s smallest unit on {network}"


def ways(accepts):
    """The ways to pay an x402 resource's accepts lists, each an object, its builder's first."""
    return [a for a in accepts if isinstance(a, dict)] if isinstance(accepts, list) else []


def chain_of(network):
    """The chain id of the EVM network an x402 way to pay names: CAIP-2's eip155:<id> or x402
    v1's name (V1); None for one of no EVM chain."""
    if not isinstance(network, str):
        return None
    caip, _, ref = network.partition(":")
    return V1.get(network) or (nostr.whole(ref, 18) if caip == "eip155" else None)


def paid_at(c, at, chain):
    """{payTo: {the tokens that pay it}} of each way to pay on a chain that the Bazaar's resources
    naming a thing by its NIP-73 id say, as last kept (resource): x402's payTo and asset, each
    an address, lowercase, its network that chain (chain_of)."""
    out = {}
    for (body,) in c.execute("select g.body from listed l join listings s using (source, name)"
                             " join gathered g on g.seq = s.page where l.id = ? and l.source = ?",
                             (at, BAZAAR)):
        for a in ways(json.loads(unpack(body)).get("accepts")):
            payee, token = a.get("payTo"), a.get("asset")
            if chain_of(a.get("network")) == chain and all(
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
    read's, and its price said again (price). Its listing's (source, name, title, description) to
    index, None where it is."""
    name, quality = item["resource"], item.get("quality")
    builders = lambda r: {k: v for k, v in r.items() if k not in STAMPS}  # noqa: E731
    updated, calls, payers = (text(item.get("lastUpdated")), counted(quality, "l30DaysTotalCalls"),
                              counted(quality, "l30DaysUniquePayers"))
    said = (BAZAAR, name, text(item.get("serviceName")), text(item.get("description")))
    row = c.execute("select s.status, g.body from listings s join gathered g on g.seq = s.page"
                    " where s.source = ? and s.name = ?", (BAZAAR, name)).fetchone()
    if row and builders(json.loads(unpack(row["body"]))) == builders(item):
        c.execute("update listings set status = 'active', updated = ?, calls = ?, payers = ?,"
                  " price = ? where source = ? and name = ?",
                  (updated, calls, payers, price(item.get("accepts")), BAZAAR, name))
        return None if row["status"] == "active" else said
    page = gathered(c, BAZAAR, url, now, json.dumps(item, ensure_ascii=False,
                                                     separators=(",", ":")))
    at = nostr.external_or_none(name)
    listing(c, BAZAAR, name, page, [(at[0], None)] if at else [], title=said[2],
            description=said[3], status="active", updated=updated,
            price=price(item.get("accepts")), calls=calls, payers=payers)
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
