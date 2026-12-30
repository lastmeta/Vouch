"""What the sources listing things say of them, read in (gather.py): the MCP registry's servers,
each page kept whole as read, each server's listing derived from it with the NIP-73 ids it names,
the next read asking only what changed since the last one began; and what npm and PyPI say of
each package version a listing names, or a review names unlisted, read once."""
import io
import json
import time
import zlib
from urllib.error import HTTPError

import pytest

from conftest import VOUCH, Who
from vouch import admin, db, erc8004, gather, kb, nostr, store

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
    assert [(r["source"], r["url"], r["at"], gather.unpack(r["body"])) for r in c.execute(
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
    assert [(*r[:3], gather.unpack(r[3])) for r in c.execute(
        "select source, url, at, body from gathered where source != ? order by seq",
        (gather.REGISTRY,))] == [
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
    assert gather.unpack(c.execute("select body from gathered where url = ?",
                                   (PYPI_AT,)).fetchone()[0]) == '{"error":"Not found"}'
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
    bazaar = Source(shelf([WEATHER, QUOTE]))
    monkeypatch.setattr(gather, "fetch", lambda url: (
        registry if url.startswith(f"https://{gather.REGISTRY}/") else bazaar
        if url.startswith(f"https://{gather.BAZAAR}/") else registries)(url))
    hosts = []
    monkeypatch.setattr(erc8004, "ask", lambda host, path: hosts.append(host))
    assert admin.main(["gather"]) == 0
    assert capsys.readouterr().out == (
        "registry.modelcontextprotocol.io: 1 page read, 2 servers listed or changed\n"
        "npm and PyPI: 2 package versions read, 1 not found\n"
        "api.cdp.coinbase.com: 1 page read, 2 resources listed\n"
        f"ERC-8004: {len(hosts)} listed hosts asked, 0 agents verified as one's\n"
        "ERC-8004 feedback: 0 agents read, 0 feedbacks, 0 ratings\n")
    assert "compare.ac" in hosts
    registry = Source(page([]))
    with db.connect(tmp_path / "events.db") as c:  # an agent verified as compare.ac's
        c.execute("insert into agents select 'https://compare.ac/mcp', 8453, 7, 'compare.ac',"
                  " max(seq) from gathered")
    monkeypatch.setattr(erc8004, "reputation", lambda *a, returns: (
        ["0x" + "a" * 40], [1], [90], [0], ["starred"], [""], [False]))
    assert admin.main(["gather"]) == 0
    assert capsys.readouterr().out.endswith(
        "api.cdp.coinbase.com: read whole within a day, not read again\n"
        "ERC-8004: 0 listed hosts asked, 0 agents verified as one's\n"
        "ERC-8004 feedback: 1 agent read, 1 feedback, 1 rating\n")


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
        "id": "https://compare.ac/api/mcp", "reviews": 0, "verdicts": [], "missing": [],
        "missed": 0, "merged": pytest.approx(3.832, abs=1e-3)}]  # its BM25F by the three indexes as one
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


def test_an_asks_listings_are_one_a_namespace_and_the_best_few(c, monkeypatch):
    """A namespace's many near-same listings fill no answer (io.github.mrfentmen's 4,383 of the
    registry's 91,842, 12-14): its best alone is named, as a search engine collapses a site's
    results, and kb.FOUND at most."""
    filler = [remote(f"io.github.filler/weather-{n}", "Weather forecast by city.",
                     "Weather forecast") for n in range(3)]
    others = [remote(f"dev.other{n}/weather", f"Weather forecast for farms, {n}.")
              for n in range(kb.FOUND + 1)]
    gather.read(c, Source(page(filler + others)), now=T)
    assert len(kb.found(c, "weather forecast")) == kb.FOUND + 2  # one a namespace: answering cuts
    found = names(kb.answering(c, "weather forecast")[1])
    assert len(found) == kb.FOUND and found[0].startswith("io.github.filler/")
    assert sum(n.startswith("io.github.filler/") for n in found) == 1
    monkeypatch.setattr(kb, "RERANK", 3)
    assert len(kb.found(c, "weather forecast")) == 3  # its best by words alone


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


def test_a_thing_lacking_a_word_of_the_ask_goes_under_a_page_holding_them_all(c):
    """Of what an answer names (kb.whole), a thing lacking a word of the ask goes when WHOLE
    things holding every word come above it, in any block, as a search relaxes a query to the
    words held only when too few hold them all: production's "web search API for my agent" of
    12-20 named web search APIs holding it all, then six topics lacking search or web, each by
    its writer's domain, read as a search broken and the site's friends pushed. Fewer than
    WHOLE, all stay: a topic's article may hold every word by chance, as
    WalletConnect's held "Which RPC provider should I use for Base?" above the three RPCs (its
    labeled asks), as all do where none holds them all (an agent's situation said); one ranked
    above by its weighed reviews stays, and each card says what it lacks."""
    common = [remote(f"dev.filler{n}/agent", f"An API an agent calls, number {n}.")
              for n in range(30)]
    apis = [remote(f"dev.ws{n}/web-search", "A web search API for AI agents: ranked results,"
                   f" snippets and page text as JSON, number {n}.") for n in range(kb.WHOLE)]
    gather.read(c, Source(page([*common, *apis])), now=T)
    for d, body, title in (
            ("farcaster", "An agent casts by its web API, an agent reads by its web API.",
             "Farcaster web API for agents"),
            ("edgar", "Filings by the SEC's web API and its full-text search; declare a"
             " User-Agent.", "SEC EDGAR")):
        assert store.accept(c, Who("ann").topic(d, body, title))[0]
    ask = "web search API for my agent"
    assert [(t["topic"], t["missing"]) for t in kb.match(c, ask)] == [
        ("edgar", []), ("farcaster", ["search"])]
    assert {t["missed"] for t in kb.found(c, ask)} == {0}
    fit = kb.cut(kb.match(c, ask), kb.found(c, ask))[0]
    assert [t["topic"] for t in fit] == ["edgar", "farcaster"]  # it scores half the best's
    topics, listed, _ = kb.answering(c, ask)
    assert [t["topic"] for t in topics] == ["edgar"] and len(listed) == kb.FOUND
    held = [{"name": f"held{n}", "missed": 0, "merged": 9} for n in range(kb.WHOLE)]
    under = {"name": "under", "missed": 1, "merged": 8}
    rated = {"topic": "rated", "missed": 1, "expected": 0.9, "merged": 1}
    assert kb.whole([rated], held, [under]) == ([rated], held, [])
    assert kb.whole([rated], held[1:], [under]) == ([rated], held[1:], [under])


def test_a_listing_asked_by_its_makers_name_leads_its_tie_and_says_so(c):
    """Asked by a name, the maker's own listing leads those its weighed reviews tie it with, and
    says so: production's "tavily" of 12-20 named pipeworx-io's "Tavily (Unofficial)" and
    Seey215's before io.github.tavily-ai/tavily-mcp, as "brave search" named two before
    io.github.brave's. Its maker's (gather.maker): the namespace its source proves its publisher
    holds (the MCP registry a GitHub login or a reverse domain, npm a scope, the Bazaar the host
    serving it) is named by its registrable domain's own label (the public suffix list: a tenant
    of workers.dev or github.io is its own maker, not the platform), every word of it one of the
    ask's but those a maker adds to its name (tavily-ai's ai), the listing holding every word of
    the ask (kb.found): one word of a longer label (scaff-search's search, email-finder-pro's
    email, mcp-x402-production's mcp) names no maker, nor does a listing lacking a word."""
    assert gather.maker(gather.REGISTRY, "io.github.tavily-ai/tavily-mcp") == (
        "io.github.tavily-ai", ["tavily"])
    assert gather.maker(gather.REGISTRY, "com.namecheap.mcp/namecheap")[1] == ["namecheap"]
    assert gather.maker(gather.REGISTRY, "dev.workers.pomlabs.pom-data-api/x")[1] == ["pomlabs"]
    assert gather.maker(gather.REGISTRY, "com.email-finder-pro/mcp")[1] == ["email", "finder", "pro"]
    assert gather.maker(gather.REGISTRY, "ai.mcp/x") is None  # its label is no one's name
    assert gather.maker(gather.BAZAAR, "https://mcp-x402.onrender.com/a")[1] == ["mcp", "x402"]
    assert gather.maker(gather.NPM, "@tavily/core") == ("@tavily", ["tavily"])
    assert gather.maker(gather.BAZAAR, "https://api.exa.ai/search") == ("api.exa.ai", ["exa"])
    assert gather.maker(gather.BAZAAR, "https://ab12.supabase.co/functions/v1/q")[1] == ["ab12"]
    assert gather.maker(gather.NPM, "lodash.merge") is None  # a package's name proves no one
    assert gather.maker(gather.PYPI, "tavily-python") is None
    filler = [remote(f"dev.filler{n}/agent", f"An API an agent calls, number {n}.")
              for n in range(20)]
    gather.read(c, Source(page([*filler, *(remote(name, said, title) for name, said, title in (
        ("io.github.pipeworx-io/tavily", "Tavily web search and Tavily extract by Tavily's API.",
         "Tavily (Unofficial)"),
        ("io.github.seey215/tavily-mcp", "Tavily search as an MCP server.", "Tavily MCP Server"),
        ("io.github.tavily-ai/tavily-mcp", "Search, extract and crawl the web for agents.", None),
        ("io.github.scaff-search/web", "Search the web from an agent.", None),
        ("com.search-finder-pro/mcp", "Search the web and find people.", None)))])), now=T)
    own = "io.github.tavily-ai/tavily-mcp"
    assert names(kb.found(c, "tavily"))[-1] == own  # last by words alone
    topics, listed, _ = kb.answering(c, "tavily")
    assert names(listed)[0] == own and listed[0]["maker"] == "io.github.tavily-ai"
    assert ["maker" in t for t in listed] == [True, False, False]
    assert ("\nBy its maker: io.github.tavily-ai, named in your ask, is its publisher's, as the"
            " MCP registry proved\n") in kb.answer_text(topics, listed)
    assert all("maker" not in t for t in kb.found(c, "search the web"))
    assert all("maker" not in t for t in kb.found(c, "search"))  # one word of a longer label
    assert all("maker" not in t for t in kb.found(c, "tavily crawl pricing"))  # it lacks pricing
    rated = {"expected": 0.6, "merged": 0}
    assert kb.ranked(rated) > kb.ranked(listed[0]) > kb.ranked({**listed[1], "expected": 0.5})


def test_a_makers_listing_asked_by_name_names_its_others(c):
    """An answer names one listing a publisher, so a maker asking for its own name saw one and no
    way to the rest (walked on a phone). The listing whose maker is named says how many more its
    namespace lists, and the first few's ids, to read them by; none where it lists no other."""
    many = [remote(f"io.github.tavily-ai/{n}", f"Other thing number {n}.") for n in range(7)]
    gather.read(c, Source(page([remote("io.github.tavily-ai/tavily-mcp", "Search the web."),
                                remote("io.github.other/tavily", "Tavily wrapper."), *many])),
                now=T)
    topics, listed, _ = kb.answering(c, "tavily")
    [own] = [t for t in listed if "maker" in t]
    assert own["name"] == "io.github.tavily-ai/tavily-mcp"
    assert (own["others"], len(own["some"])) == (7, 5)
    text = kb.answer_text(topics, listed)
    assert (f"\n7 more by io.github.tavily-ai: {', '.join(own['some'])}, and 2 more\n") in text
    assert own["some"][0] == "https://io.github.tavily-ai.0.example/mcp"
    assert all("others" not in t for t in listed if "maker" not in t)
    gather.read(c, Source(page([remote("com.solo/solo", "Solo.")])), now=T + 1)
    [solo] = [t for t in kb.answering(c, "solo")[1] if "maker" in t]
    assert "others" not in solo and "more by" not in kb.answer_text([], [solo])


def test_a_listed_thing_is_named_once_however_many_names_give_its_id(c):
    """Listings of several namespaces naming one id (two registry names of one npm package,
    production 12-23) are one thing to review: named once, by the best of them by words, or by its
    maker's where the maker is asked by name (kb.found)."""
    def scanner(name, said):
        return record(name, description=said, packages=[
            {"registryType": "npm", "identifier": "@guard/scanner", "version": "1.0.0"}])

    def search(name, said):
        return record(name, description=said, remotes=[
            {"type": "streamable-http", "url": "https://mcp.tavily.com/mcp"}])

    own = "io.github.tavily-ai/tavily-mcp"
    gather.read(c, Source(page([
        scanner("io.github.hmet/scanner", "Vector store scanner."),
        scanner("io.github.guard/scanner", "Scans a vector store for secrets."),
        search("io.github.pipeworx-io/tavily", "Tavily search, by Tavily's API."),
        search(own, "Search, extract and crawl the web for agents, by Tavily.")])), now=T)
    assert names(kb.found(c, "vector store scanner")) == ["io.github.hmet/scanner"]
    assert names(kb.found(c, "tavily")) == [own]  # second by words


def test_an_asks_topics_go_best_first_by_the_three_indexes_as_one(c):
    """The topics an ask names (kb.match) go best first by their merged score, the score their
    block is placed by: a word one topic of two holds is rare in the topics' own index, so a topic
    holding it in its title is that index's best, though every listing holds it (api); the topic
    holding the ask's word no listing holds (weather) leads (production's 12-17: walletconnect
    named first for an Ethereum RPC, drpc scoring higher merged)."""
    gather.read(c, Source(page([remote(f"dev.filler{n}/api", f"A JSON API, number {n}.")
                                for n in range(40)])), now=T)
    for d, body, title in (("api-gateway", "A gateway for forecast calls.", "API gateway"),
                           ("forecasts", "Weather forecast data by city.", "Forecasts")):
        assert store.accept(c, Who("ann").topic(d, body, title))[0]
    topics = kb.match(c, "a weather forecast API")
    assert [t["topic"] for t in topics] == ["forecasts", "api-gateway"]
    assert topics[0]["merged"] > topics[1]["merged"]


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


BAZAAR = "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources?limit=1000"
USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"  # Base's
PAYEE = "0x17cd53C04D707eF0Dd615EF56c633f02915a7905"


def offered(resource, said, title=None, calls=12, payers=10, updated="2026-12-14T13:10:43.259Z",
            accepts=None, **more):
    """A resource as x402's Bazaar lists it (its shape read 12-14)."""
    return {"accepts": accepts or [{
        "amount": "50000", "asset": USDC, "extra": {"name": "USD Coin", "version": "2"},
        "maxTimeoutSeconds": 300, "network": "eip155:8453", "payTo": PAYEE, "scheme": "exact"}],
        "description": said, "extensions": {"bazaar": {"info": {"input": {
            "method": "GET", "type": "http"}}}},
        "lastUpdated": updated, "quality": {"l30DaysTotalCalls": calls,
                                            "l30DaysUniquePayers": payers,
                                            "lastCalledAt": "2026-12-14T12:03:05.116Z"},
        "resource": resource, **({"serviceName": title} if title else {}), "type": "http",
        "x402Version": 2, **more}


def shelf(items, offset=0, total=None):
    """A page of the Bazaar's list: its items and where it stands in the whole."""
    return json.dumps({"items": items, "pagination": {
        "limit": 1000, "offset": offset, "total": offset + len(items) if total is None else total},
        "x402Version": 2})


WEATHER = offered("https://X402.weather.example/current?units=metric", "Current weather for a"
                  " city, as JSON.", title="Weather Now")
QUOTE = offered("https://api.pay.example/x402/quote", "A price quote for a token swap.")
TIME = offered("https://api.pay.example/x402/time", "The time now, for a price quote.")


def test_the_bazaar_is_read_whole_each_resource_kept_whole_and_listed_by_its_url(c):
    """Read as its API has a consumer read it (Coinbase's list of x402 resources): by pages, a
    page's offset what the last one ended at; each resource's answer kept whole as read, its
    listing by its URL derived from it, what it costs a call and its calls and payers of 30 days
    as Coinbase counts them."""
    first, second = shelf([WEATHER, QUOTE], total=3), shelf([TIME], offset=2)
    source = Source(first, second)
    assert gather.bazaar(c, source, now=T) == (2, 3)
    assert source.asked == [BAZAAR + "&offset=0", BAZAAR + "&offset=2"]
    assert [(r["source"], r["url"], r["at"], json.loads(gather.unpack(r["body"]))) for r in c.execute(
        "select * from gathered order by seq")] == [
        (gather.BAZAAR, source.asked[0], T, WEATHER), (gather.BAZAAR, source.asked[0], T, QUOTE),
        (gather.BAZAAR, source.asked[1], T, TIME)]
    weather = listings(c)[WEATHER["resource"]]
    assert {k: weather[k] for k in ("source", "title", "description", "version", "status",
                                    "updated", "price", "calls", "payers")} == {
        "source": gather.BAZAAR, "title": "Weather Now",
        "description": "Current weather for a city, as JSON.", "version": None,
        "status": "active", "updated": "2026-12-14T13:10:43.259Z",
        "price": "$0.05 in USDC on Base", "calls": 12, "payers": 10}
    assert ids(c, WEATHER["resource"]) == ["https://x402.weather.example/current?units=metric"]


def test_a_resource_is_kept_again_only_when_more_than_the_bazaars_stamps_changed(c):
    """When it was last called and its counts change with each call: the listing says the newest
    read's, and the resource is kept whole again only when what its builder says changed. Its price
    is said again at each read, so a change to how one is said reaches a resource unchanged."""
    gather.bazaar(c, Source(shelf([WEATHER])), now=T)
    c.execute("update listings set price = '50000 of USD Coin''s smallest unit on eip155:8453'")
    called = {**WEATHER, "lastUpdated": "2026-12-15T09:00:00Z", "quality": {
        "l30DaysTotalCalls": 40, "l30DaysUniquePayers": 31, "lastCalledAt": "2026-12-15T09:00:00Z"}}
    gather.bazaar(c, Source(shelf([called])), now=T + 86400)
    assert c.execute("select count(*) from gathered").fetchone()[0] == 1
    weather = listings(c)[WEATHER["resource"]]
    assert (weather["updated"], weather["calls"], weather["payers"], weather["price"]) == (
        "2026-12-15T09:00:00Z", 40, 31, "$0.05 in USDC on Base")
    cheaper = {**called, "accepts": [{**WEATHER["accepts"][0], "amount": "20000"}]}
    gather.bazaar(c, Source(shelf([cheaper])), now=T + 2 * 86400)
    assert [json.loads(gather.unpack(r[0])) for r in c.execute(
        "select body from gathered order by seq")] == [
        WEATHER, cheaper]
    assert listings(c)[WEATHER["resource"]]["price"] == "$0.02 in USDC on Base"


def test_each_answer_is_kept_packed_by_zlib(c):
    """Raw input is kept whole, in about a third of the room: the listing sources' answers were
    most of the store (936 MB of 1,535 on 12-28)."""
    first = page([SPEECH])
    gather.read(c, Source(first), now=T)
    gather.bazaar(c, Source(shelf([WEATHER])), now=T)
    assert [zlib.decompress(r[0]).decode() for r in c.execute(
        "select body from gathered order by seq")] == [
        first, json.dumps(WEATHER, ensure_ascii=False, separators=(",", ":"))]


def test_a_store_from_before_answers_were_packed_has_them_packed_at_its_start(tmp_path):
    """Each packed where it lies, its row and what reads it as they were, and the space given
    back, so the store and its backups are smaller."""
    path = tmp_path / "events.db"
    db.init(path)
    bodies = [page([record(f"a.b/s{i}", description="says the same words " * 50)])
              for i in range(200)]
    with db.connect(path) as c:
        c.executemany("insert into gathered (source, url, at, body) values (?, ?, ?, ?)",
                      [(gather.REGISTRY, f"{API}&cursor={i}", T, b) for i, b in enumerate(bodies)])
        was, said = db.size(c), sum(map(len, bodies))
    db.init(path)
    with db.connect(path) as c:
        kept = c.execute("select seq, body from gathered order by seq").fetchall()
        assert [(r["seq"], gather.unpack(r["body"])) for r in kept] == list(enumerate(bodies, 1))
        assert all(isinstance(r["body"], bytes) for r in kept)
        assert was - db.size(c) > said / 2 and not c.execute("pragma freelist_count").fetchone()[0]


def test_a_price_says_its_first_way_to_pay_and_how_many_others(c):
    """As the resource lists them, its builder's first; up to, where x402's upto scheme charges
    by use. USDC, known by its contract on its network, is said in dollars, as a builder reads it
    ("100000 of USD Coin's smallest unit" read as 100,000 dollars); any other asset, one only
    named so too, in its smallest unit, by its name or else its address."""
    solana = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
    usdc = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    ways = [{**WEATHER["accepts"][0], "scheme": "upto", "amount": "1000"},
            {"scheme": "exact", "amount": "1000", "network": solana, "asset": usdc, "payTo": "4syng"},
            {**WEATHER["accepts"][0], "network": "eip155:137"}]
    assert gather.price(ways) == "up to $0.001 in USDC on Base, or 2 other ways"
    assert gather.price(ways[1:2]) == "$0.001 in USDC on Solana"

    def one(amount, network, asset, name=None):
        return gather.price([{"scheme": "exact", "maxAmountRequired": amount, "network": network,
                              "asset": asset, "payTo": PAYEE,
                              **({"extra": {"name": name}} if name else {})}])
    assert one("100000", "base", USDC) == "$0.10 in USDC on Base"
    assert one("5000000", "eip155:8453", USDC.lower()) == "$5.00 in USDC on Base"
    assert one("1", "eip155:8453", USDC) == "$0.000001 in USDC on Base"
    assert one("10000", "base-sepolia", "0x036CbD53842c5426634e7929541eC2318f3dCF7e") == \
        "$0.01 in test USDC on Base Sepolia, a testnet"
    assert one("10", "base", PAYEE, "USD Coin") == "10 of USD Coin's smallest unit on base"
    assert one("10", "eip155:196", PAYEE) == f"10 of {PAYEE}'s smallest unit on eip155:196"
    assert one("ten", "base", USDC, "USD Coin") == "ten of USD Coin's smallest unit on base"
    assert gather.price([]) is None and gather.price("none") is None


def test_a_resource_the_bazaar_lists_no_more_is_said_unlisted_and_found_no_more(c):
    """The Bazaar lists what was paid through Coinbase in 30 days: one a whole read no longer
    holds is unlisted, out of the listings' index, and listed again when a read holds it again."""
    gather.bazaar(c, Source(shelf([WEATHER, QUOTE])), now=T)
    assert names(kb.found(c, "weather for a city")) == [WEATHER["resource"]]
    gather.bazaar(c, Source(shelf([QUOTE])), now=T + 86400)
    assert listings(c)[WEATHER["resource"]]["status"] == "unlisted"
    assert kb.found(c, "weather for a city") == []
    gather.bazaar(c, Source(shelf([WEATHER, QUOTE])), now=T + 2 * 86400)
    assert listings(c)[WEATHER["resource"]]["status"] == "active"
    assert names(kb.found(c, "weather for a city")) == [WEATHER["resource"]]
    assert c.execute("select count(*) from gathered").fetchone()[0] == 2


def test_a_bazaar_read_cut_short_unlists_nothing_and_is_read_again_at_the_next_gather(c):
    gather.bazaar(c, Source(shelf([WEATHER, QUOTE])), now=T)
    with pytest.raises(OSError):
        gather.bazaar(c, Source(shelf([QUOTE], total=2), OSError("reset")), now=T + 86400)
    c.rollback()
    assert {r["status"] for r in listings(c).values()} == {"active"}
    assert gather.bazaar(c, Source(shelf([WEATHER, QUOTE])), now=T + 86400 + 60) == (1, 2)


def test_a_gather_within_a_day_of_the_bazaars_last_whole_read_reads_it_not(c):
    """Each read is 21 MB on a network with a monthly cap, and each ship starts gather again:
    the Bazaar is read whole once a day, a day on from when the last whole read began."""
    gather.bazaar(c, Source(shelf([WEATHER])), now=T)
    source = Source(shelf([WEATHER, QUOTE]))
    assert gather.bazaar(c, source, now=T + 86400 - 1) is None
    assert source.asked == [] and QUOTE["resource"] not in listings(c)
    assert gather.bazaar(c, source, now=T + 86400) == (1, 2)


def test_an_ask_names_a_paid_listing_by_its_price_and_payers_one_a_host(c):
    """Of one host's resources the best alone, as of one namespace's servers, another host's
    beside it; its price and Coinbase's count of its calls and payers said, which no server the
    registry lists has."""
    stock = offered("https://quotes.example/x402/stock", "A price quote for a stock.")
    gather.read(c, Source(page([SPEECH])), now=T)
    gather.bazaar(c, Source(shelf([WEATHER, QUOTE, TIME, stock])), now=T)
    found = {f["name"]: f for f in kb.found(c, "a price quote")}
    assert found.keys() == {QUOTE["resource"], stock["resource"]}
    assert {k: found[QUOTE["resource"]][k] for k in ("source", "title", "id", "price", "calls",
                                                     "payers")} == {
        "source": gather.BAZAAR, "title": None, "id": QUOTE["resource"],
        "price": "$0.05 in USDC on Base", "calls": 12, "payers": 10}
    text = kb.answer_text([], kb.found(c, "weather for a city"))
    assert ("1 thing listed shares your words, with no topic yet, best first by weighed reviews"
            " of your need, then by its maker named, then by match, one a publisher: judge by"
            " what each says of itself; ask in English.") in text
    assert ("\n1. Weather Now: Current weather for a city, as JSON.\nPaid by x402, a call: $0.05"
            " in USDC on Base; 10 payers made 12 calls in 30 days, by"
            " Coinbase's count\nNot yet reviewed: its id"
            " https://x402.weather.example/current?units=metric") in text
    assert "price" not in kb.found(c, "air conditioner prices")[0]


def test_a_paid_listing_says_one_payer_and_one_call_so_and_no_count_it_lacks():
    """Coinbase's counts said as many as they are, and of a resource whose quality lacks one,
    what it has (gather.counted's None), never "None payers"."""
    t = {"name": QUOTE["resource"], "title": None, "description": "A quote.", "reviews": 0,
         "id": QUOTE["resource"], "price": "$0.000001 in USDC on Base"}
    said = lambda **counts: "".join(kb.listed_lines([{**t, **counts}]))  # noqa: E731
    assert "\nPaid by x402, a call: $0.000001 in USDC on Base; 1 payer made 1" \
        " call in 30 days, by Coinbase's count\n" in said(payers=1, calls=1)
    assert "; 4 calls in 30 days, by Coinbase's count\n" in said(calls=4)
    assert "\nPaid by x402, a call: $0.000001 in USDC on Base\n" in said()


def test_a_store_from_before_listings_said_a_price_has_the_columns_at_its_start(tmp_path):
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        for column in ("price", "calls", "payers"):
            c.execute(f"alter table listings drop column {column}")
    db.init(path)
    with db.connect(path) as c:
        gather.bazaar(c, Source(shelf([WEATHER])), now=T)
        assert listings(c)[WEATHER["resource"]]["payers"] == 10



def test_a_body_cut_short_is_a_read_that_failed(monkeypatch):
    """fetch let out what http.client and gzip raise of a body cut short, IncompleteRead and
    EOFError, which no caller takes as a read that failed: one npm or PyPI cut short ended
    gather's whole pass. Each is an OSError now, as the connection's own failures are."""
    import gzip
    import http.client

    class Cut(io.BytesIO):
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            raise http.client.IncompleteRead(b'{"it', 10)

    class Zipped(Cut):
        headers = {"Content-Encoding": "gzip"}

        def read(self, *a):
            return gzip.compress(b'{"items": []}')[:-8]

    for answer in (Cut, Zipped):
        monkeypatch.setattr(gather.urllib.request, "urlopen", lambda r, timeout: answer())
        with pytest.raises(OSError):
            gather.fetch("https://x.example/")

def test_fetch_asks_for_gzip_and_reads_it(monkeypatch):
    """The Bazaar's whole list is 179 MB as JSON and 21 MB as gzip (12-14)."""
    import gzip

    class Answer(io.BytesIO):
        headers = {"Content-Encoding": "gzip"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    asked = []
    monkeypatch.setattr(gather.urllib.request, "urlopen", lambda r, timeout: (
        asked.append(r), Answer(gzip.compress(b'{"items": []}')))[1])
    assert gather.fetch("https://x.example/") == '{"items": []}'
    assert asked[0].get_header("Accept-encoding") == "gzip"
