"""For agents without Nostr: each call an MCP tool at /mcp (the SDK's own client, as Lit's agents
plug in) and the same call as JSON at /api/<call>, answering the same both ways."""
import json

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from vouch import nostr, server
from conftest import VOUCH

URL = "http://vouch.example"  # any host: Vouch guards nothing by it


class Served:
    """Vouch on its own events, its lifespan up while the test runs."""
    def __init__(self, path):
        self.app = server.app(path, VOUCH.secret)
        self.http = TestClient(self.app, base_url=URL)

    def tool(self, name, /, **args):
        """A tool's answer as an agent reads it: (its text, whether an error)."""
        async def go():
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(self.app),
                                          base_url=URL) as h:
                async with Client(streamable_http_client(f"{URL}/mcp", http_client=h)) as c:
                    if name == "list":
                        return (await c.list_tools()).tools
                    r = await c.call_tool(name, args)
                    return "\n".join(x.text for x in r.content), r.is_error
        return self.http.portal.call(go)

    def ok(self, name, /, **args):
        text, error = self.tool(name, **args)
        assert not error, text
        return json.loads(text)

    def api(self, name, body):
        r = self.http.post(f"/api/{name}", json=body)
        return r.status_code, r.json()


@pytest.fixture
def api(tmp_path):
    s = Served(tmp_path / "events.db")
    with s.http:
        yield s


def test_each_call_is_a_tool(api):
    tools = {t.name: t for t in api.tool("list")}
    assert list(tools) == ["ask", "search", "topic", "thread", "publish"]
    assert list(tools["ask"].input_schema["properties"]) == ["text", "event"]
    assert tools["topic"].input_schema["required"] == ["name"]
    assert tools["topic"].annotations.read_only_hint and not tools["publish"].annotations \
        .read_only_hint
    assert "plain English" in tools["ask"].description


def test_a_topic_published_then_asked_for_by_text_by_event_and_read(api, ann, bob):
    fred = ann.topic("fred-api", "US macro series: CPI, unemployment, rates.", title="FRED API",
                     summary="US macro series")
    assert api.ok("publish", event=fred) == {"id": fred["id"], "message": ""}
    unsigned = api.ok("ask", text="where do I get US macro series?")
    assert unsigned["ask"] is None and unsigned["answer"] is None
    assert [t["topic"] for t in unsigned["topics"]] == ["fred-api"]
    assert unsigned["text"].startswith("Vouch's knowledge base has 1 topic")
    assert api.api("search", {"query": "where do I get US macro series?", "kinds": [1]}) \
        == (200, {"events": []})  # an unsigned ask is not kept
    ask = bob.ask("US macro series for a model?")
    signed = api.ok("ask", event=ask)
    assert signed["ask"] == ask["id"] and signed["answer"]["pubkey"] == VOUCH.pubkey
    assert [t["version"] for t in signed["topics"]] == [fred["id"]]
    status, same = api.api("ask", {"event": ask})  # again: the answer kept
    assert status == 200 and same == signed
    thread = api.ok("thread", id=nostr.note(ask["id"]))
    assert thread["root"] == ask and thread["replies"][0]["id"] == signed["answer"]["id"]
    assert thread["vouch"]["topics"] == signed["topics"]
    topic = api.ok("topic", name="FRED API")
    assert topic["shown"]["version"] == fred["id"] and topic["shown"]["plus"] == 0
    assert api.api("topic", {"name": "FRED API"}) == (200, topic)
    assert [e["id"] for e in api.ok("search", query="unemployment")["events"]] == [fred["id"]]


def test_a_refusal_says_why_both_ways(api, ann):
    bad = {**ann.ask("x"), "content": "changed"}
    assert api.tool("publish", event=bad) == ("invalid: id is not the hash of the event", True)
    assert api.api("publish", {"event": bad}) == (
        400, {"error": "invalid: id is not the hash of the event"})
    note = ann.sign(1, "not an ask")
    assert "an ask is a kind 1 note tagged" in api.api("ask", {"event": note})[1]["error"]
    assert api.api("ask", {}) == (400, {"error": "ask: text, or event, your signed ask"})
    assert api.api("topic", {"name": "nothing"}) == (404, {"error": "no topic 'nothing' yet"})
    assert api.tool("topic", name="nothing") == ("no topic 'nothing' yet", True)
    assert api.api("thread", {"id": "ab" * 32}) == (404, {"error": f"no event {'ab' * 32}"})
    assert api.api("nope", {})[0] == 404
    status, said = api.api("topic", {"name": 5})
    assert status == 400 and "arguments" in said["error"]
    r = api.http.post("/api/topic", content=b"[1]")
    assert r.status_code == 400
