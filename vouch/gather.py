"""What the sources listing things say of them, read in (OVERVIEW.md, "The knowledge base"), so a
thing is known before anyone reviews it: the MCP registry, the catalog agents' clients read and
its mirrors copy. Its servers are read as its API has a consumer read them
(registry.modelcontextprotocol.io/openapi.yaml): each one's latest version, by pages
(metadata.nextCursor), and after a whole read only those changed since it began (updated_since,
deleted ones with them). Each answer is kept whole as read (db.py, gathered), and each server's
listing derived from it: what it says, the NIP-73 ids it names (ids) and, while it is active, its
words in the listings' index an ask reads (index, kb.found). Then what npm and PyPI say of each
package version those name, and of each package reviewed that none names, each read once
(packages). Run by `python -m vouch.admin gather`, never on an ask's path."""
import json
import time
import urllib.request
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

from packageurl import PackageURL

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
NPM, PYPI = "registry.npmjs.org", "pypi.org"
READS = {"npm": NPM, "pypi": PYPI}  # a purl's type -> the registry its versions are read from
NOT_FOUND = "not found"  # a package's status where its registry holds no such version (a 404)
FAILS = 10  # package reads failing in a row that end a pass: a registry down or refusing


def fetch(url):
    """An answer's body as text, read whole."""
    asked = urllib.request.Request(url, headers={"Accept": "application/json",
                                                 "User-Agent": "Vouch (vouchindex.dev)"})
    with urllib.request.urlopen(asked, timeout=TIMEOUT) as r:
        return r.read().decode()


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
        c.execute("insert or replace into listings values (?, ?, ?, ?, ?, ?, ?, ?)",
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
