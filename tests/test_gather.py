"""What the sources listing things say of them, read in (gather.py): the MCP registry's servers,
each page kept whole as read, each server's listing derived from it with the NIP-73 ids it names,
the next read asking only what changed since the last one began; and what npm and PyPI say of
each package version a listing names, or a review names unlisted, read once."""
import io
import json
import time
from urllib.error import HTTPError

import pytest

from conftest import VOUCH, Who
from vouch import admin, db, gather, kb, nostr, store

T = 1_800_000_000  # a now, fixed
API = "https://registry.modelcontextprotocol.io/v0/servers?version=latest&limit=100"
OFFICIAL = "io.modelcontextprotocol.registry/official"


def record(name, version="1.0.0", updated="2026-12-14T01:52:08.94227Z", status="active", **said):
    """A server as the registry's API lists it (its shape read 12-14)."""
    return {"server": {"$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/"
                       "server.schema.json", "name": name, "version": version, **said},
            "_meta": {OFFICIAL: {"status": status, "publishedAt": updated, "updatedAt": updated,
                                 "isLatest": True}}}


def page(servers, cursor=None):
    return json.dumps({"servers": servers, "metadata": {
        "count": len(servers), **({"nextCursor": cursor} if cursor else {})}})


SPEECH = record("ac.compare/air-conditioners", title="compare.ac", description="US air"
                " conditioners in stock, with dated store prices.", websiteUrl="https://compare.ac/ai",
                remotes=[{"type": "streamable-http", "url": "HTTPS://Compare.ac:443/api/mcp"}])
MOTION = record("ai.impractical/motion", "0.1.24", description="Motion graphics.",
                packages=[{"registryType": "npm", "identifier": "@ai.impractical/Motion",
                           "version": "0.1.24"},
                          {"registryType": "pypi", "identifier": "Motion_Kit", "version": "0.1.24"},
                          {"registryType": "oci", "identifier": "docker.io/impractical/motion:1"},
                          {"registryType": "mcpb", "identifier": "https://x.dev/motion.mcpb"}],
                repository={"url": "https://github.com/impractical/motion", "source": "github"},
                websiteUrl="https://github.com/impractical/motion")
PUBLISH = record("ai.agentpublish/agentpublish", "0.1.1", description="Publish.",
                 remotes=[{"type": "sse", "url": "https://{tenant}.agentpublish.ai/mcp"}])


class Source:
    """The registry's API as fetch reads it: each URL asked, and the bodies given in turn."""

    def __init__(self, *bodies):
        self.bodies, self.asked = list(bodies), []

    def __call__(self, url):
        self.asked.append(url)
        body = self.bodies.pop(0)
        if isinstance(body, Exception):
            raise body
        return body


def listings(c):
    return {r["name"]: dict(r) for r in c.execute("select * from listings")}


def ids(c, name):
    return [r["id"] for r in c.execute("select id from listed where name = ? order by n", (name,))]


def test_a_read_keeps_each_page_whole_and_each_server_its_listing(c):
    first, second = page([SPEECH, MOTION], "ai.impractical/motion:0.1.24"), page([PUBLISH])
    source = Source(first, second)
    assert gather.read(c, source, now=T) == (2, 3)
    assert source.asked == [API, API + "&cursor=ai.impractical%2Fmotion%3A0.1.24"]
    assert [(r["source"], r["url"], r["at"], r["body"]) for r in c.execute(
        "select * from gathered order by seq")] == [
        (gather.REGISTRY, source.asked[0], T, first), (gather.REGISTRY, source.asked[1], T, second)]
    kept = listings(c)
    assert {k: kept["ac.compare/air-conditioners"][k] for k in (
        "source", "title", "description", "version", "status", "updated")} == {
        "source": gather.REGISTRY, "title": "compare.ac",
        "description": "US air conditioners in stock, with dated store prices.",
        "version": "1.0.0", "status": "active", "updated": "2026-12-14T01:52:08.94227Z"}
    assert kept["ai.impractical/motion"]["title"] is None


def test_a_listing_names_the_ids_it_is_used_by_as_a_review_names_them(c):
    """Its remotes' URLs, its packages' purls (an image none: an OCI purl names no image without
    its registry), its repository and its site, each as nostr.external makes a review's, in that
    order, each once; a URL its user fills in none."""
    gather.read(c, Source(page([SPEECH, MOTION, PUBLISH])), now=T)
    assert ids(c, "ac.compare/air-conditioners") == ["https://compare.ac/api/mcp",
                                                     "https://compare.ac/ai"]
    assert ids(c, "ai.impractical/motion") == [
        "pkg:npm/%40ai.impractical/motion", "pkg:pypi/motion-kit", "https://x.dev/motion.mcpb",
        "https://github.com/impractical/motion"]
    assert ids(c, "ai.agentpublish/agentpublish") == []


def test_the_next_read_asks_what_changed_since_the_last_one_began(c):
    gather.read(c, Source(page([SPEECH])), now=T)
    changed = record("ac.compare/air-conditioners", "1.1.0", updated="2027-01-15T08:00:00Z",
                     remotes=[{"type": "streamable-http", "url": "https://compare.ac/mcp"}])
    source = Source(page([changed]))
    assert gather.read(c, source, now=T + 86400) == (1, 1)
    assert source.asked == [API + "&updated_since=2027-01-15T07%3A00%3A00Z"]  # T, an hour back
    assert listings(c)["ac.compare/air-conditioners"]["version"] == "1.1.0"
    assert ids(c, "ac.compare/air-conditioners") == ["https://compare.ac/mcp"]
    assert c.execute("select count(*) from gathered").fetchone()[0] == 2


def test_a_read_cut_short_keeps_its_pages_and_is_asked_again_whole(c):
    """The API lists by name, not by when each changed, so a read cut short is no read since:
    the next one asks again from where the last whole one began."""
    with pytest.raises(OSError):
        gather.read(c, Source(page([SPEECH], "x"), OSError("reset")), now=T)
    c.rollback()  # as db.connect's block ends on the error
    assert list(listings(c)) == ["ac.compare/air-conditioners"]
    source = Source(page([SPEECH]))
    gather.read(c, source, now=T + 60)
    assert source.asked == [API]


def test_a_deleted_server_is_kept_said_deleted(c):
    gather.read(c, Source(page([SPEECH])), now=T)
    gone = record("ac.compare/air-conditioners", status="deleted", updated="2027-01-15T09:00:00Z")
    gather.read(c, Source(page([gone])), now=T + 86400)
    assert listings(c)["ac.compare/air-conditioners"]["status"] == "deleted"


NPM_AT = "https://registry.npmjs.org/@ai.impractical%2Fmotion/0.1.24"
PYPI_AT = "https://pypi.org/pypi/motion-kit/0.1.24/json"
NPM_DOC = json.dumps({"name": "@ai.impractical/motion", "version": "0.1.24",
                      "description": "Motion graphics for agents.",
                      "dist": {"tarball": "https://registry.npmjs.org/@ai.impractical/motion/-/"
                                          "motion-0.1.24.tgz"}})  # npm's version document
PYPI_DOC = json.dumps({"info": {"name": "Motion-Kit", "version": "0.1.24", "summary": "Motion kit.",
                                "description": "# Motion kit\n\nLong.", "yanked": False},
                       "urls": [{"filename": "motion_kit-0.1.24.tar.gz",
                                 "upload_time_iso_8601": "2026-11-02T10:05:00.000000Z"},
                                {"filename": "motion_kit-0.1.24-py3-none-any.whl",
                                 "upload_time_iso_8601": "2026-11-02T10:04:00.000000Z"}],
                       "vulnerabilities": []})  # PyPI's JSON of a release


class Registries:
    """npm's and PyPI's APIs as fetch reads them: each URL asked, the body each gives, one not
    held a 404 as theirs (urllib's HTTPError), one given as an error raised."""

    def __init__(self, bodies):
        self.bodies, self.asked = bodies, []

    def __call__(self, url):
        self.asked.append(url)
        if url not in self.bodies:
            raise HTTPError(url, 404, "Not Found", {}, io.BytesIO(b'{"error":"Not found"}'))
        if isinstance(body := self.bodies[url], Exception):
            raise body
        return body


def said(c, name):
    row = c.execute("select * from listings where name = ?", (name,)).fetchone()
    return {k: row[k] for k in ("source", "title", "description", "version", "status", "updated")}


def test_each_package_a_listing_names_is_read_at_its_version_once_its_answer_kept_whole(c):
    """npm's version document and PyPI's JSON of the release a listing names, asked by the
    package's purl (its name as the purl makes it canonical), each kept whole beside the
    registry's pages and its listing derived: its description (PyPI's summary), version,
    status (deprecated, yanked) and when PyPI took its files. A thing's page says it beside the
    listing naming it. Read again it is not."""
    gather.read(c, Source(page([MOTION])), now=T)
    source = Registries({NPM_AT: NPM_DOC, PYPI_AT: PYPI_DOC})
    assert gather.packages(c, source, now=T + 60) == (2, 0)
    assert source.asked == [NPM_AT, PYPI_AT]
    assert [tuple(r) for r in c.execute("select source, url, at, body from gathered where source"
                                        " != ? order by seq", (gather.REGISTRY,))] == [
        (gather.NPM, NPM_AT, T + 60, NPM_DOC), (gather.PYPI, PYPI_AT, T + 60, PYPI_DOC)]
    assert said(c, "@ai.impractical/motion") == {
        "source": gather.NPM, "title": None, "description": "Motion graphics for agents.",
        "version": "0.1.24", "status": None, "updated": None}
    assert said(c, "motion-kit") == {
        "source": gather.PYPI, "title": None, "description": "Motion kit.", "version": "0.1.24",
        "status": None, "updated": "2026-11-02T10:04:00.000000Z"}
    page_ = kb.thing(c, "pkg:npm/%40ai.impractical/motion")["listed"]
    assert [(l["source"], l["name"], l["read"]) for l in page_] == [
        (gather.REGISTRY, "ai.impractical/motion", T), (gather.NPM, "@ai.impractical/motion", T + 60)]
    again = Registries({})
    assert gather.packages(c, again, now=T + 86400) == (0, 0) and again.asked == []


def test_a_package_is_read_again_only_at_a_version_not_yet_read(c):
    gather.read(c, Source(page([MOTION])), now=T)
    gather.packages(c, Registries({NPM_AT: NPM_DOC, PYPI_AT: PYPI_DOC}), now=T + 60)
    moved = json.loads(json.dumps(MOTION))
    moved["server"]["packages"][0]["version"] = "0.2.0"
    moved["_meta"][OFFICIAL]["updatedAt"] = "2027-01-15T08:00:00Z"
    gather.read(c, Source(page([moved])), now=T + 86400)
    deprecated = json.dumps({"name": "@ai.impractical/motion", "version": "0.2.0",
                             "description": "Motion.", "deprecated": "Use motion-next."})
    at = NPM_AT.replace("0.1.24", "0.2.0")
    source = Registries({at: deprecated})
    assert gather.packages(c, source, now=T + 86400 + 60) == (1, 0) and source.asked == [at]
    assert said(c, "@ai.impractical/motion")["version"] == "0.2.0"
    assert said(c, "@ai.impractical/motion")["status"] == "deprecated"


def test_a_version_its_registry_does_not_hold_is_kept_said_not_found_and_not_asked_again(c):
    gather.read(c, Source(page([MOTION])), now=T)
    assert gather.packages(c, Registries({}), now=T + 60) == (2, 2)
    assert said(c, "motion-kit") == {"source": gather.PYPI, "title": None, "description": None,
                                     "version": "0.1.24", "status": "not found", "updated": None}
    assert c.execute("select body from gathered where url = ?", (PYPI_AT,)).fetchone()[0] == (
        '{"error":"Not found"}')
    again = Registries({})
    assert gather.packages(c, again, now=T + 86400) == (0, 0) and again.asked == []


def test_a_read_that_fails_keeps_nothing_and_is_asked_the_next_time(c, monkeypatch):
    """A registry down or refusing (429) is asked again by the next pass; one failing
    gather.FAILS reads in a row ends this one."""
    gather.read(c, Source(page([MOTION])), now=T)
    monkeypatch.setattr(gather, "FAILS", 1)
    source = Registries({NPM_AT: OSError("reset"), PYPI_AT: PYPI_DOC})
    assert gather.packages(c, source, now=T + 30) == (0, 0) and source.asked == [NPM_AT]
    monkeypatch.setattr(gather, "FAILS", 2)
    source = Registries({NPM_AT: HTTPError(NPM_AT, 503, "Unavailable", {}, io.BytesIO(b"")),
                         PYPI_AT: PYPI_DOC})
    assert gather.packages(c, source, now=T + 60) == (1, 0) and source.asked == [NPM_AT, PYPI_AT]
    assert c.execute("select count(*) from gathered where url = ?", (NPM_AT,)).fetchone()[0] == 0
    source = Registries({NPM_AT: NPM_DOC})
    assert gather.packages(c, source, now=T + 120) == (1, 0) and source.asked == [NPM_AT]


def review(at, created_at):
    """A review of a thing by its NIP-73 id, as vouch used makes one."""
    return nostr.sign("11" * 32, 1111, "Ran it.", [["I", at], ["K", "pkg"], ["i", at],
                                                   ["k", "pkg"], ["t", "used"]], created_at)


def test_a_reviewed_package_no_listing_names_is_read_at_its_latest_when_reviewed_since(c):
    """A review names a package, not its version (nostr.external): one no listing names is read
    as its registry has it when the first review of it comes, and again on a review since; one
    a listing names is read at the version that names, not its latest."""
    t = int(time.time()) - 3600  # the relay takes no review dated ahead of its clock
    gather.read(c, Source(page([MOTION])), now=t)
    gather.packages(c, Registries({NPM_AT: NPM_DOC, PYPI_AT: PYPI_DOC}), now=t + 1)
    latest = "https://pypi.org/pypi/requests/json"
    doc = json.dumps({"info": {"name": "requests", "version": "2.32.5", "summary": "HTTP for"
                               " Humans.", "yanked": False}, "urls": [], "releases": {}})
    for at in ("pkg:pypi/requests", "pkg:npm/%40ai.impractical/motion", "pkg:cargo/serde",
               "https://compare.ac/api/mcp"):
        assert store.accept(c, review(at, t + 30))[0]
    source = Registries({latest: doc})
    assert gather.packages(c, source, now=t + 60) == (1, 0) and source.asked == [latest]
    assert said(c, "requests") == {"source": gather.PYPI, "title": None, "description": "HTTP for"
                                   " Humans.", "version": "2.32.5", "status": None, "updated": None}
    assert [l["source"] for l in kb.thing(c, "pkg:pypi/requests")["listed"]] == [gather.PYPI]
    source = Registries({latest: doc})
    assert gather.packages(c, source, now=t + 120) == (0, 0) and source.asked == []
    assert store.accept(c, review("pkg:pypi/requests", t + 150))[0]
    assert gather.packages(c, source, now=t + 180) == (1, 0) and source.asked == [latest]
    npm = Registries({"https://registry.npmjs.org/left-pad/latest": json.dumps(
        {"name": "left-pad", "version": "1.3.0", "deprecated": "use String.prototype.padStart()"})})
    assert store.accept(c, review("pkg:npm/left-pad", t + 200))[0]
    assert gather.packages(c, npm, now=t + 240) == (1, 0)
    assert said(c, "left-pad")["status"] == "deprecated"


def test_admin_gather_reads_the_registry_and_its_packages_into_the_store(tmp_path, monkeypatch,
                                                                         capsys):
    monkeypatch.setenv("VOUCH_DB", str(tmp_path / "events.db"))
    registry, registries = Source(page([SPEECH, MOTION])), Registries({NPM_AT: NPM_DOC})
    monkeypatch.setattr(gather, "fetch", lambda url: (
        registry if url.startswith(f"https://{gather.REGISTRY}/") else registries)(url))
    assert admin.main(["gather"]) == 0
    assert capsys.readouterr().out == (
        "registry.modelcontextprotocol.io: 1 page read, 2 servers listed or changed\n"
        "npm and PyPI: 2 package versions read, 1 not found\n")


def test_a_store_from_before_listed_kept_versions_has_them_read_from_its_pages(tmp_path):
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        gather.read(c, Source(page([SPEECH, MOTION])), now=T)
        c.execute("alter table listed drop column version")
    db.init(path)
    with db.connect(path) as c:
        assert [tuple(r) for r in c.execute("select id, version from listed where name = ? order by"
                                            " n", ("ai.impractical/motion",))] == [
            ("pkg:npm/%40ai.impractical/motion", "0.1.24"), ("pkg:pypi/motion-kit", "0.1.24"),
            ("https://x.dev/motion.mcpb", None), ("https://github.com/impractical/motion", None)]
        assert gather.packages(c, Registries({}), now=T + 60) == (2, 2)


def remote(name, said, title=None):
    """A server serving at a URL of its own, said of in words."""
    return record(name, title=title, description=said, remotes=[
        {"type": "streamable-http", "url": f"https://{name.replace('/', '.')}.example/mcp"}])


def names(found):
    return [f["name"] for f in found]


def test_an_ask_finds_a_listed_thing_by_what_its_listing_says(c):
    """An ask's listings (kb.found): a listing's words read as a topic's are (BM25F), its name in
    its namespace and its title as a topic's title, its description as its content, each named
    with the first id it names, to review it by, and its reviews; one naming none is not."""
    gather.read(c, Source(page([SPEECH, MOTION, PUBLISH])), now=T)
    assert kb.found(c, "air conditioner prices") == [{
        "source": gather.REGISTRY, "name": "ac.compare/air-conditioners", "title": "compare.ac",
        "description": "US air conditioners in stock, with dated store prices.",
        "id": "https://compare.ac/api/mcp", "reviews": 0, "verdicts": [],
        "merged": pytest.approx(3.832, abs=1e-3)}]  # its BM25F by the three indexes as one
    assert names(kb.found(c, "motion graphics")) == ["ai.impractical/motion"]
    assert kb.found(c, "publish") == [] and kb.found(c, "the") == []
    assert kb.found(c, "air motion") == []  # each holds one of two words (kb.fits)
    at, k = nostr.external("https://compare.ac/api/mcp")
    review = nostr.sign("11" * 32, 1111, "Ran it for a heat pump: the prices held.",
                        [["I", at], ["K", k], ["i", at], ["k", k], ["t", "used"]])
    assert store.accept(c, review)[0]
    assert kb.found(c, "air conditioner prices")[0]["reviews"] == 1


def test_a_listing_is_found_by_what_its_newest_read_says_while_it_is_active(c):
    gather.read(c, Source(page([SPEECH])), now=T)
    assert names(kb.found(c, "dated stock")) == ["ac.compare/air-conditioners"]
    changed = record("ac.compare/air-conditioners", "1.1.0", updated="2027-01-15T08:00:00Z",
                     description="Heat pump prices by store.", remotes=SPEECH["server"]["remotes"])
    gather.read(c, Source(page([changed])), now=T + 86400)
    assert kb.found(c, "dated stock") == []
    assert names(kb.found(c, "heat pump")) == ["ac.compare/air-conditioners"]
    gone = record("ac.compare/air-conditioners", "1.1.0", status="deprecated",
                  updated="2027-01-16T08:00:00Z", description="Heat pump prices by store.")
    gather.read(c, Source(page([gone])), now=T + 2 * 86400)
    assert kb.found(c, "heat pump") == []
    assert tuple(c.execute("select * from listing_totals").fetchone()) == (0, 0, 0)
    assert c.execute("select count(*) from listing_terms").fetchone()[0] == 0
    assert c.execute("select count(*) from listing_df").fetchone()[0] == 0


def test_an_asks_listings_are_one_a_namespace_and_the_best_few(c):
    """A namespace's many near-same listings fill no answer (io.github.mrfentmen's 4,383 of the
    registry's 91,842, 12-14): its best alone is named, as a search engine collapses a site's
    results, and kb.FOUND at most."""
    filler = [remote(f"io.github.filler/weather-{n}", "Weather forecast by city.",
                     "Weather forecast") for n in range(3)]
    others = [remote(f"dev.other{n}/weather", f"Weather forecast for farms, {n}.")
              for n in range(kb.FOUND + 1)]
    gather.read(c, Source(page(filler + others)), now=T)
    found = names(kb.found(c, "weather forecast"))
    assert len(found) == kb.FOUND and found[0].startswith("io.github.filler/")
    assert sum(n.startswith("io.github.filler/") for n in found) == 1


def test_an_answer_leads_with_what_holds_the_asks_own_words_whatever_its_index(c):
    """Ranked as one (kb.answer_text): a topic holding only an ask's words every listing holds
    (mcp, server, agent) is its index's best, and a listing holding the ask's own (postgres, sql)
    is its; the answer leads with the block whose best scores higher by the three indexes'
    statistics as one (merged), not with the topics because they are topics."""
    common = [remote(f"dev.filler{n}/agent", f"An MCP server an agent runs, number {n}.")
              for n in range(40)]
    pg = remote("dev.pg/postgres", "Read-only SQL queries against a Postgres database.", "Postgres")
    gather.read(c, Source(page([*common, pg])), now=T)
    body = " ".join(["An agent runs this MCP server and reads what it says."] * 20)
    runtime = Who("ann").topic("agent-runtime", body, "Agent runtime", "Where an agent runs a server")
    assert store.accept(c, runtime)[0]
    ask = "an MCP server that lets my agent run read-only SQL queries against a Postgres database"
    topics, listed = kb.match(c, ask), kb.found(c, ask)
    assert [t["topic"] for t in topics] == ["agent-runtime"] and names(listed)[0] == "dev.pg/postgres"
    assert listed[0]["merged"] > topics[0]["merged"]
    text = kb.answer_text(topics, listed, kb.by_reviews(c, ask, topics, listed))
    assert text.index("dev.pg/postgres") < text.index("Agent runtime")
    assert kb.answer_text([], listed).startswith(f"{len(listed)} thing")  # no topic: what is found leads


def test_an_answer_names_only_what_scores_half_its_best_whatever_its_index(c):
    """Only what answers (kb.cut), production's "a read-only Postgres MCP server" of 12-14: a
    topic whose body holds every word of it but postgres (Claude Code's, Lit's) is the topics'
    index's best, so cut against its own index alone it was named beside the listing holding them
    all; the answer is cut once, at kb.RELEVANT of its best by the merged score, so it names the
    listing alone."""
    common = [remote(f"dev.filler{n}/agent", f"An MCP server an agent reads, number {n}.")
              for n in range(40)]
    pg = remote("dev.pg/postgres", "A read-only Postgres MCP server.", "Postgres")
    gather.read(c, Source(page([*common, pg])), now=T)
    body = " ".join(["An agent reads each MCP server it runs."] * 20)
    runtime = Who("ann").topic("agent-runtime", body, "Agent runtime", "Where an agent runs")
    assert store.accept(c, runtime)[0]
    ask = "a read-only Postgres MCP server"
    assert [t["topic"] for t in kb.match(c, ask)] == ["agent-runtime"]
    topics, listed, reviewed = kb.answering(c, ask)
    assert topics == [] and names(listed) == ["dev.pg/postgres"] and reviewed == []
    assert store.accept(c, asking := Who("bob").ask(ask))[0]
    text = kb.answer(c, asking, VOUCH.secret)["content"]
    assert "dev.pg/postgres" in text and "Agent runtime" not in text


def test_a_common_word_reads_its_best_rows_alone(c, monkeypatch):
    """Each of the ask's words reads at most its share of kb.CANDIDATES of the index's rows, its
    best first (champion lists): so an ask costs the same whatever the registry's size."""
    gather.read(c, Source(page([remote("dev.best/weather-forecast", "Forecasts.", "Weather"),
                                remote("dev.plain/x", "Forecasts.",
                                       "A weather forecast for farms, ranches and orchards")])),
                now=T)
    assert names(kb.found(c, "weather forecast")) == ["dev.best/weather-forecast", "dev.plain/x"]
    monkeypatch.setattr(kb, "CANDIDATES", 2)
    assert names(kb.found(c, "weather forecast")) == ["dev.best/weather-forecast"]


def test_a_store_from_before_the_listings_index_has_it_made_at_its_start(tmp_path):
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        gather.read(c, Source(page([SPEECH, MOTION])), now=T)
        for table in ("listing_terms", "listing_docs", "listing_df", "listing_totals"):
            c.execute(f"drop table {table}")
    db.init(path)
    with db.connect(path) as c:
        assert names(kb.found(c, "air conditioner prices")) == ["ac.compare/air-conditioners"]
        assert c.execute("select docs from listing_totals").fetchone()[0] == 2
