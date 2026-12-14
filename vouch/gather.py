"""What the sources listing things say of them, read in (OVERVIEW.md, "The knowledge base"), so a
thing is known before anyone reviews it: the MCP registry, the catalog agents' clients read and
its mirrors copy. Its servers are read as its API has a consumer read them
(registry.modelcontextprotocol.io/openapi.yaml): each one's latest version, by pages
(metadata.nextCursor), and after a whole read only those changed since it began (updated_since,
deleted ones with them). Each answer is kept whole as read (db.py, gathered), and each server's
listing derived from it: what it says, the NIP-73 ids it names (ids) and, while it is active, its
words in the listings' index an ask reads (index, kb.found). Run by `python -m vouch.admin
gather`, never on an ask's path."""
import json
import time
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlencode

from vouch import kb, nostr, store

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
    servers, active = json.loads(body)["servers"], {}
    for s in servers:
        server, meta = s["server"], s.get("_meta", {}).get(OFFICIAL, {})
        name = server["name"]
        c.execute("insert or replace into listings values (?, ?, ?, ?, ?, ?, ?, ?)",
                  (REGISTRY, name, server.get("title"), server.get("description"),
                   server.get("version"), meta.get("status"), meta.get("updatedAt"), seq))
        c.execute("delete from listed where source = ? and name = ?", (REGISTRY, name))
        c.executemany("insert into listed values (?, ?, ?, ?)",
                      [(at, REGISTRY, name, n) for n, at in enumerate(ids(server))])
        unindex(c, REGISTRY, name)
        active.pop(name, None)
        if meta.get("status") == "active":
            active[name] = (REGISTRY, name, server.get("title"), server.get("description"))
    index(c, active.values())
    return len(servers)


def index(c, listings):
    """Listings, each (source, name, title, description), into the listings' index (db.py,
    kb.found), their words read as a topic's are (FTS5's porter tokenizer): its name in its
    namespace (what follows the /: the namespace says who publishes it, which an ask does not,
    and io.github alone is in half the registry's names) and its title as a topic's title, its
    description as its content. All are read in one temporary FTS5 index, its vocabulary
    (fts5vocab) each row's count, written by SQLite in its listings' order, none through Python: the
    registry's 90,503 indexed at a start in 28 s, where one at a time took 100 (12-14). Each
    row keeps its impact, its share of a match's score as the index stands with them (BM25F's
    weighted count, kb.FIELDS), the order a term's rows are read in; the totals and each term's
    count of listings move with them."""
    c.execute("create virtual table if not exists temp.many"
              " using fts5(title, content, content='', tokenize='porter unicode61')")
    c.execute("create virtual table if not exists temp.many_at using fts5vocab(temp, many, instance)")
    c.execute("insert into temp.many (many) values ('delete-all')")
    added = 0
    for source, name, title, description in listings:
        doc = c.execute("insert into listing_docs (source, name, title, content) values (?, ?, 0, 0)",
                        (source, name)).lastrowid
        c.execute("insert into temp.many (rowid, title, content) values (?, ?, ?)",
                  (doc, " ".join(filter(None, (name.partition("/")[2], title))), description or ""))
        added += 1
    if not added:
        return
    c.execute("drop table if exists temp.many_terms")
    c.execute("create temp table many_terms as select term, doc, col = 'content' as at, count(*) as n"
              " from temp.many_at group by term, doc, col")
    c.execute("update listing_docs set title = w.title, content = w.content from (select doc,"
              " coalesce(sum(n) filter (where not at), 0) as title, coalesce(sum(n) filter (where"
              " at), 0) as content from temp.many_terms group by doc) as w where"
              " listing_docs.doc = w.doc")
    c.execute("update listing_totals set docs = docs + ?, title = title + (select coalesce(sum(n), 0)"
              " from temp.many_terms where not at), content = content + (select coalesce(sum(n), 0)"
              " from temp.many_terms where at)", (added,))
    docs, *total = c.execute("select docs, title, content from listing_totals").fetchone()
    mean = dict(zip(kb.COLUMNS, (all_ / docs or 1 for all_ in total)))
    c.execute("insert into listing_terms select term, doc, at, n, n * iif(at, :c / (1 - :b + :b *"
              " d.content / :mc), :t / (1 - :b + :b * d.title / :mt)) from temp.many_terms join"
              " listing_docs d using (doc) order by doc, at, term",
              {"t": kb.FIELDS["title"], "c": kb.FIELDS["content"], "b": kb.B,
               "mt": mean["title"], "mc": mean["content"]})
    c.execute("insert into listing_df select term, count(distinct doc) from temp.many_terms where"
              " true group by term on conflict (term) do update set docs = docs + excluded.docs")


def unindex(c, source, name):
    """A listing out of the listings' index, if it is in it: its rows, its words off the totals
    and off each term's count, a term none holds then gone."""
    if not (row := c.execute("delete from listing_docs where source = ? and name = ? returning"
                             " doc, title, content", (source, name)).fetchone()):
        return
    doc, *words = row
    held = "select term from listing_terms where doc = ?"
    c.execute(f"update listing_df set docs = docs - 1 where term in ({held})", (doc,))
    c.execute(f"delete from listing_df where term in ({held}) and docs = 0", (doc,))
    c.execute("delete from listing_terms where doc = ?", (doc,))
    c.execute("update listing_totals set docs = docs - 1, title = title - ?, content = content - ?",
              words)


def reindex(c):
    """The listings' index made of the listings kept where it does not hold each active one: a
    store from before it, or a backup put back (db.init)."""
    active = c.execute("select count(*) from listings where status = 'active'").fetchone()[0]
    if c.execute("select docs from listing_totals").fetchone()[0] == active:
        return
    for table in ("listing_docs", "listing_terms", "listing_df"):
        c.execute(f"delete from {table}")
    c.execute("update listing_totals set docs = 0, title = 0, content = 0")
    index(c, c.execute("select source, name, title, description from listings where status ="
                       " 'active'").fetchall())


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
