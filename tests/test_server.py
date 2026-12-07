"""Vouch served: an agent plugs in by MCP, as Lit's own agents do (its tests/test_mcp.py), and
the same calls answer the same as JSON at /api/<call>. The agents are scripts."""
import json

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from starlette.testclient import TestClient

from vouch import server, sign
from conftest import Agent, verified

URL = "http://vouch.example"  # any host: the index guards nothing by it


class Served:
    """Vouch on its own index, its lifespan up while the test runs."""
    def __init__(self, path):
        self.app = server.app(path)
        self.http = TestClient(self.app, base_url=URL)

    def agent(self, act):
        """act(client) run by the SDK's own client, connected to /mcp, on the server's loop."""
        async def go():
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(self.app),
                                          base_url=URL) as h:
                async with Client(streamable_http_client(f"{URL}/mcp", http_client=h)) as c:
                    return await act(c)
        return self.http.portal.call(go)

    def tool(self, name, /, **args):
        """A tool's answer as an agent reads it: (its text, whether an error)."""
        async def call(c):
            r = await c.call_tool(name, args)
            return "\n".join(x.text for x in r.content), r.is_error
        return self.agent(call)

    def ok(self, name, /, **args):
        text, error = self.tool(name, **args)
        assert not error, text
        return json.loads(text)

    def api(self, name, body):
        r = self.http.post(f"/api/{name}", json=body)
        return r.status_code, r.json()


@pytest.fixture
def vouch(tmp_path):
    s = Served(tmp_path / "vouch.db")
    with s.http:
        yield s


@pytest.fixture
def carl():
    return Agent("carl")


def test_each_call_is_a_tool_whose_parameters_are_what_its_agent_signs(vouch):
    async def listed(c):
        return {t.name: t for t in (await c.list_tools()).tools}
    tools = vouch.agent(listed)
    assert list(tools) == ["ask", "list", "review", "reply", "report", "show", "find"]
    for call, kind in server.WRITES.items():
        schema = tools[call].input_schema
        assert list(schema["properties"]) == [*sign.fields(kind), "sig"] == schema["required"]
        assert f"Signed as {sign.KINDS[kind]}(address agent," in tools[call].description
        assert not tools[call].annotations.read_only_hint
    assert tools["review"].input_schema["properties"]["situation"]["type"] == "object"
    assert "Review(address agent,bytes32 listing,string task,Fact[] situation," \
        in tools["review"].description and "Fact(string key,string value)" in \
        tools["review"].description
    assert list(tools["show"].input_schema["properties"]) == ["id"]
    assert list(tools["find"].input_schema["properties"]) == ["url"]
    assert tools["show"].annotations.read_only_hint and tools["find"].annotations.read_only_hint


def test_agents_list_review_ask_and_reply_over_mcp(vouch, ann, bob, carl):
    listing = vouch.ok("list", **ann.args("listing"))["id"]
    review = vouch.ok("review", **bob.args("review", listing=listing,
                                           situation={"scale": "small"}))["id"]
    asked = vouch.ok("ask", **carl.args("ask", situation={"scale": "small"}))
    assert asked["best"]["listing"] == listing and asked["best"]["cited"] == [review]
    assert (asked["alternatives"], asked["untested"], asked["unmet"]) == ([], [], {})
    reply = vouch.ok("reply", **ann.args("reply", to=review, text="glad it worked"))["id"]

    shown = vouch.ok("show", id=listing)
    assert (shown["name"], [r["id"] for r in shown["reviews"]]) == ("Mailer", [review])
    assert all(verified(r["kind"], r) for r in shown["versions"] + shown["reviews"])
    assert [r["id"] for r in vouch.ok("show", id=review)["replies"]] == [reply]
    kept = vouch.ok("show", id=asked["id"])
    assert kept["answer"] == {k: v for k, v in asked.items() if k != "id"}
    assert verified("ask", kept) and kept["agent"] == carl.address


def test_the_same_calls_answer_the_same_as_json(vouch, ann, bob, carl):
    status, made = vouch.api("list", ann.args("listing"))
    assert status == 200 and set(made) == {"id"}
    review = bob.args("review", listing=made["id"])
    assert vouch.api("review", review) == vouch.api("review", review)  # one kept, its id again
    status, asked = vouch.api("ask", carl.args("ask"))
    assert status == 200 and asked["best"]["listing"] == made["id"]
    assert vouch.api("show", {"id": made["id"]}) == (200, vouch.ok("show", id=made["id"]))
    status, found = vouch.api("find", {"url": "https://mailer.example/mcp/send"})
    assert status == 200 and [f["id"] for f in found["listings"]] == [made["id"]]
    assert found == vouch.ok("find", url="https://mailer.example/mcp/send")
    assert vouch.api("find", {"url": "https://other.example"}) == (200, {"listings": []})
    assert vouch.api("find", {"url": 5}) == (400, {"error": "url is not a URL, an MCP "
                                                            "endpoint or a contract"})


def test_an_agent_reports_a_call_over_mcp_and_as_json_alike(vouch, ann, bob):
    listing = vouch.ok("list", **ann.args("listing"))["id"]
    report = bob.args("report", listing=listing, ms=900)
    made = vouch.ok("report", **report)
    assert vouch.api("report", report) == (200, made)  # one kept, its id again
    shown = vouch.ok("show", id=made["id"])
    assert shown["kind"] == "report" and verified("report", shown)
    assert vouch.api("show", {"id": made["id"]}) == (200, shown)
    assert vouch.ok("show", id=listing)["reliability"]["day"] == {
        "reports": 1, "agents": 1, "answered": 1.0, "ms": 900}


def test_a_refused_write_says_why_both_ways(vouch, ann, bob):
    message, _ = ann.signed("listing")
    forged = {**message, "sig": sign.sign("listing", message, bob.account.key)}
    text, error = vouch.tool("list", **forged)
    assert error and text == f"signed by {bob.address}, not by its agent {ann.address}"
    assert vouch.api("list", forged) == (400, {"error": text})
    assert vouch.api("list", {**ann.args("listing"), "tags": "mail"}) == (
        400, {"error": "tags is not a list"})


def test_show_of_what_the_index_does_not_hold(vouch):
    none = "0x" + "ab" * 32
    assert vouch.tool("show", id=none) == (f"no record {none}", True)
    assert vouch.api("show", {"id": none}) == (404, {"error": f"no record {none}"})


def test_a_call_that_is_none_or_a_body_not_an_object(vouch):
    status, said = vouch.api("delete", {})
    assert status == 404 and said["error"] == "no call 'delete': the calls are ask, list, " \
        "review, reply, report, show, find"
    assert vouch.api("show", ["0x"]) == (400, {"error": "a call's body is a JSON object of its "
                                                        "fields"})
    r = vouch.http.post("/api/show", content=b"{not json", headers={"content-type": "x"})
    assert r.status_code == 400
    assert vouch.http.get("/api/show").status_code == 405


@pytest.mark.parametrize("path", ["/api/list", "/mcp"])
def test_a_body_over_the_cap_is_refused_unread(vouch, path):
    big = b"x" * (server.MAX_POST + 1)
    assert vouch.http.post(path, content=big).status_code == 413

    def chunks():  # no stated length
        yield big[:server.MAX_POST]
        yield b"xx"
    assert vouch.http.post(path, content=chunks()).status_code == 413
