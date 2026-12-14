"""What the sources listing things say of them, read in (gather.py): the MCP registry's servers,
each page kept whole as read, each server's listing derived from it with the NIP-73 ids it names,
the next read asking only what changed since the last one began."""
import json

import pytest

from vouch import admin, gather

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
                packages=[{"registryType": "npm", "identifier": "@ai.impractical/Motion"},
                          {"registryType": "pypi", "identifier": "Motion_Kit"},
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


def test_admin_gather_reads_the_registry_into_the_store(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOUCH_DB", str(tmp_path / "events.db"))
    monkeypatch.setattr(gather, "fetch", Source(page([SPEECH, MOTION])))
    assert admin.main(["gather"]) == 0
    assert capsys.readouterr().out == (
        "registry.modelcontextprotocol.io: 1 page read, 2 servers listed or changed\n")
