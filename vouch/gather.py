"""What the sources listing things say of them, read in (OVERVIEW.md, "The knowledge base"), so a
thing is known before anyone reviews it: the MCP registry, the catalog agents' clients read and
its mirrors copy. Its servers are read as its API has a consumer read them
(registry.modelcontextprotocol.io/openapi.yaml): each one's latest version, by pages
(metadata.nextCursor), and after a whole read only those changed since it began (updated_since,
deleted ones with them). Each answer is kept whole as read (db.py, gathered), and each server's
listing derived from it: what it says and the NIP-73 ids it names (ids). Run by `python -m
vouch.admin gather`, never on an ask's path."""
import json
import time
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlencode

from vouch import nostr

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


def fetch(url):
    """An answer's body as text, read whole."""
    asked = urllib.request.Request(url, headers={"Accept": "application/json",
                                                 "User-Agent": "Vouch (vouchindex.dev)"})
    with urllib.request.urlopen(asked, timeout=TIMEOUT) as r:
        return r.read().decode()


def ids(server):
    """The NIP-73 ids a server.json names, each once, as nostr.external makes a review's: its
    remotes' URLs, its packages' (a purl, an MCP bundle's URL), its repository's and its site's,
    in that order, the way it is used first; a URL its user fills in ({tenant}) none."""
    named = [r.get("url") for r in server.get("remotes") or []]
    for p in server.get("packages") or []:
        kind, at = p.get("registryType"), p.get("identifier")
        named.append(f"pkg:{PURL[kind]}/{at}" if kind in PURL and at else
                     at if kind == "mcpb" else None)
    named += [(server.get("repository") or {}).get("url"), server.get("websiteUrl")]
    found = []
    for text in named:
        if not isinstance(text, str) or "{" in text:
            continue
        try:
            at = nostr.external(text)
        except ValueError:
            continue
        if at and at[0] not in found:
            found.append(at[0])
    return found


def keep(c, url, body, now):
    """An answer of the registry's kept whole, and each server it lists its listing: what it
    says, and its ids in place of those it named before. The servers' count."""
    seq = c.execute("insert into gathered (source, url, at, body) values (?, ?, ?, ?)",
                    (REGISTRY, url, now, body)).lastrowid
    servers = json.loads(body)["servers"]
    for s in servers:
        server, meta = s["server"], s.get("_meta", {}).get(OFFICIAL, {})
        name = server["name"]
        c.execute("insert or replace into listings values (?, ?, ?, ?, ?, ?, ?, ?)",
                  (REGISTRY, name, server.get("title"), server.get("description"),
                   server.get("version"), meta.get("status"), meta.get("updatedAt"), seq))
        c.execute("delete from listed where source = ? and name = ?", (REGISTRY, name))
        c.executemany("insert into listed values (?, ?, ?, ?)",
                      [(at, REGISTRY, name, n) for n, at in enumerate(ids(server))])
    return len(servers)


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
