"""ERC-8004's agents read from the side of the things Vouch lists (erc8004.py): each listed https
host asked for its agent-registration.json, an agent it names in the canonical Identity Registry
its host's where the agent's own file names a listed endpoint there, each answer kept whole, and
the host asked again 30 days on; each such agent's feedback read whole each pass, its starred ones
ratings of 0 to 1."""
import base64
import json

from vouch import db, erc8004, gather

T = 1_800_000_000  # a now, fixed
BASE = f"eip155:8453:{erc8004.IDENTITY}"


def listing(c, name, *urls, status="active"):
    """A server the MCP registry lists, its remotes these URLs (gather.keep)."""
    body = json.dumps({"servers": [{"server": {"name": name, "version": "1.0.0", "remotes": [
        {"type": "streamable-http", "url": u} for u in urls]}, "_meta": {gather.OFFICIAL: {
            "status": status, "updatedAt": "2026-12-14T00:00:00Z"}}}], "metadata": {}})
    gather.keep(c, f"https://{gather.REGISTRY}/v0/servers?{name}", body, T)


def card(*endpoints):
    """An agent's registration file, as the ERC's example writes one."""
    return json.dumps({"type": "https://eips.ethereum.org/EIPS/eip-8004#registration-v1",
                       "name": "Agent", "services": [{"name": "MCP", "endpoint": e}
                                                     for e in endpoints]}).encode()


def registration(*named):
    return json.dumps({"registrations": [{"agentId": a, "agentRegistry": r}
                                         for r, a in named]}).encode()


class Web:
    """Hosts and an Identity Registry, served from dicts: what each was asked, in order."""
    def __init__(self, pages, uris):
        self.pages, self.uris, self.asked, self.read = pages, uris, [], []

    def ask(self, host, path, port=443):
        self.asked.append(f"{host}{path}")
        return self.pages.get(f"{host}{path}")

    def token_uri(self, chain_id, agent):
        self.read.append((chain_id, agent))
        found = self.uris.get((chain_id, agent))
        if isinstance(found, Exception):
            raise found
        return found


class Registry:
    """A Reputation Registry served from a dict, each agent's feedback as (client, index, value,
    decimals, tag1, tag2, revoked), a call answering more than most refused as an RPC's gas cap
    refuses one: what was called, in order."""
    def __init__(self, feedback, most=100):
        self.feedback, self.most, self.calls = feedback, most, []

    def call(self, chain_id, signature, agent, *args, returns):
        self.calls.append((signature[:signature.index("(")], agent, *args[:1]))
        had = self.feedback.get((chain_id, agent), [])
        if isinstance(had, Exception):
            raise had
        everyone = list(dict.fromkeys(f[0] for f in had))
        if signature.startswith("getClients("):
            return (everyone,)
        out = [f for who in args[0] or everyone for f in had if f[0] == who]
        if len(out) > self.most:
            raise RuntimeError("eth_call: execution reverted")
        return tuple(list(column) for column in zip(*out)) if out else ([],) * 7


def rows(c):
    return [tuple(r) for r in c.execute("select id, chain, agent, host from agents order by id")]


def ratings(c):
    return [tuple(r) for r in c.execute("select agent, client, n, value, tag1, revoked, rating"
                                        " from rated order by agent, client, n")]


def verified(c, *agents):
    """Each agent verified as weather.ai's, its things there."""
    listing(c, "ai.weather/forecast", "https://weather.ai/mcp")
    web = Web({f"weather.ai{erc8004.WELL_KNOWN}": registration(*((BASE, a) for a in agents)),
               "files.weather.ai/agent.json": card("https://weather.ai/mcp")},
              {(8453, a): "https://files.weather.ai/agent.json" for a in agents})
    assert erc8004.verify(c, T, web.ask, web.token_uri) == (1, len(agents))


def test_a_listed_host_is_its_agents_where_each_names_the_other(c):
    listing(c, "ai.weather/forecast", "https://weather.ai/mcp", "https://weather.ai/sse")
    listing(c, "farm/one", "https://farm.example/mcp")
    listing(c, "gone/one", "https://gone.example/mcp", status="deleted")
    wk = erc8004.WELL_KNOWN
    web = Web({f"weather.ai{wk}": registration((BASE, 7), (f"eip155:1:{erc8004.IDENTITY}", "9"),
                                               ("eip155:8453:0x" + "1" * 40, 8),
                                               ("eip155:10:" + erc8004.IDENTITY, 3)),
               "files.weather.ai/agent.json": card("https://weather.ai/mcp",
                                                   "https://other.example/mcp"),
               f"farm.example{wk}": registration((BASE, 11)),
               "farm.example/a.json": card("https://google.com/")},
              {(8453, 7): "https://files.weather.ai/agent.json",
               (1, 9): "data:application/json;base64," + base64.b64encode(
                   card("https://weather.ai/sse", "https://weather.ai/unlisted")).decode(),
               (8453, 11): "https://farm.example/a.json"})
    assert erc8004.verify(c, T, web.ask, web.token_uri, workers=2) == (2, 2)
    assert sorted(a for a in web.asked if a.endswith(wk)) == [f"farm.example{wk}",
                                                              f"weather.ai{wk}"]  # not gone's
    assert web.read == [(8453, 11), (8453, 7), (1, 9)]  # canonical, on a chain read, alone
    assert rows(c) == [("https://weather.ai/mcp", 8453, 7, "weather.ai"),
                       ("https://weather.ai/sse", 1, 9, "weather.ai")]
    kept = {r["url"]: r["body"] for r in c.execute(
        "select url, body from gathered where url not like 'https://registry.%'")}
    assert kept[f"https://weather.ai{wk}"] == registration(
        (BASE, 7), (f"eip155:1:{erc8004.IDENTITY}", "9"), ("eip155:8453:0x" + "1" * 40, 8),
        ("eip155:10:" + erc8004.IDENTITY, 3)).decode()
    assert kept["https://files.weather.ai/agent.json"] == card(
        "https://weather.ai/mcp", "https://other.example/mcp").decode()
    assert "https://farm.example/a.json" not in kept  # naming another's endpoint: nothing kept
    web.asked.clear()
    assert erc8004.verify(c, T + erc8004.AGAIN - 1, web.ask, web.token_uri) == (0, 0)
    web.pages[f"weather.ai{wk}"] = b"<html>not found</html>"
    assert erc8004.verify(c, T + erc8004.AGAIN, web.ask, web.token_uri) == (2, 0)
    assert rows(c) == []  # its registration gone, its agents with it
    assert c.execute("select page from registered where host = 'weather.ai'").fetchone()[0] \
        is None
    assert c.execute("select count(*) from gathered where url = ?",
                     (f"https://farm.example{wk}",)).fetchone()[0] == 1  # the same, kept once


def test_a_host_whose_agents_chain_is_not_read_is_asked_again_the_next_pass(c):
    listing(c, "ai.weather/forecast", "https://weather.ai/mcp")
    web = Web({f"weather.ai{erc8004.WELL_KNOWN}": registration((BASE, 7))},
              {(8453, 7): OSError("429 Too Many Requests")})
    assert erc8004.verify(c, T, web.ask, web.token_uri) == (0, 0)
    assert c.execute("select count(*) from registered").fetchone()[0] == 0
    web.uris[(8453, 7)] = None  # the registry reverts: no such agent
    assert erc8004.verify(c, T + 60, web.ask, web.token_uri) == (1, 0)


def test_an_agent_naming_its_hosts_root_is_each_thing_it_serves_there(c):
    listing(c, "memory/api", "https://memory.example/mcp", "https://memory.example/x402/translate",
            "https://memory.examples.com/mcp")
    web = Web({f"memory.example{erc8004.WELL_KNOWN}": registration((BASE, 5)),
               "gateway.pinata.cloud/ipfs/QmCard": card("https://memory.example/")},
              {(8453, 5): "ipfs://QmCard"})
    assert erc8004.verify(c, T, web.ask, web.token_uri) == (2, 1)
    assert rows(c) == [("https://memory.example/mcp", 8453, 5, "memory.example"),
                       ("https://memory.example/x402/translate", 8453, 5, "memory.example")]
    assert "ipfs.io/ipfs/QmCard" in web.asked and "dweb.link/ipfs/QmCard" not in web.asked


def test_a_host_whose_agents_file_is_not_read_is_asked_again_the_next_pass(c):
    listing(c, "ai.weather/forecast", "https://weather.ai/mcp")
    web = Web({f"weather.ai{erc8004.WELL_KNOWN}": registration((BASE, 7))},
              {(8453, 7): "https://files.weather.ai/agent.json"})
    assert erc8004.verify(c, T, web.ask, web.token_uri) == (0, 0)
    web.pages["files.weather.ai/agent.json"] = card("https://weather.ai/mcp")
    assert erc8004.verify(c, T + 60, web.ask, web.token_uri) == (1, 1)


def test_an_agent_uri_is_read_from_data_https_or_ipfs():
    asked = []
    ask = lambda host, path, port=443: asked.append((host, path, port)) or b"{}"  # noqa: E731
    assert erc8004.card("data:application/json," + "%7B%22a%22%3A1%7D", ask) == b'{"a":1}'
    assert erc8004.card("data:application/json;base64,!!", ask) is None
    assert erc8004.card("https://a.example:8443/x/agent.json?v=2", ask) == b"{}"
    assert asked == [("a.example", "/x/agent.json?v=2", 8443)]
    assert erc8004.card("ipfs://ipfs/bafy/agent.json", ask) == b"{}"
    assert asked[-1] == ("ipfs.io", "/ipfs/bafy/agent.json", 443)
    assert erc8004.card("http://a.example/", ask) is erc8004.card("ar://x", ask) is None


def test_a_registrations_canonical_agents_on_a_chain_read_each_once():
    assert erc8004.registrations({"registrations": [
        {"agentId": 7, "agentRegistry": BASE.upper().replace("EIP155", "eip155")},
        {"agentId": "7", "agentRegistry": BASE}, {"agentId": True, "agentRegistry": BASE},
        {"agentId": -1, "agentRegistry": BASE}, {"agentId": 2**63, "agentRegistry": BASE},
        {"agentId": "eip155:8453:0x" + "e" * 40, "agentRegistry": BASE}, "x"]}) == [(8453, 7)]
    assert erc8004.registrations(None) == erc8004.registrations([]) == []


A, B = "0x" + "Ab" * 20, "0x" + "b" * 40  # two clients' addresses, one checksummed


def test_each_verified_agents_feedback_is_kept_whole_each_starred_one_a_rating(c):
    verified(c, 7)
    history = [(A, 1, 87, 0, "starred", "", False), (A, 2, 9950, 2, "starred", "", False),
               (A, 3, 150, 0, "starred", "", False), (B, 1, 60, 0, "starred", "", True),
               (B, 2, 99, 0, "uptime", "", False)]
    registry = Registry({(8453, 7): history, (8453, 11): [(A, 1, 1, 0, "starred", "", False)]})
    assert erc8004.rate(c, T, registry.call) == (1, 5, 2, 0)
    assert registry.calls == [("readAllFeedback", 7, [])]  # its whole history in one call
    a, b = A.lower(), B
    assert ratings(c) == [(7, a, 1, 87.0, "starred", 0, 0.87), (7, a, 2, 99.5, "starred", 0, 0.995),
                          (7, a, 3, 150.0, "starred", 0, None),  # outside 0 to 100
                          (7, b, 1, 60.0, "starred", 1, None),  # revoked
                          (7, b, 2, 99.0, "uptime", 0, None)]  # a measure, not a rating
    url = f"eip155:8453:{erc8004.REPUTATION}:readAllFeedback(7)"
    body = json.loads(c.execute("select body from gathered where url = ?", (url,)).fetchone()[0])
    assert body == {**dict(zip(erc8004.NAMES, map(list, zip(*history)))), "unread": []}
    assert erc8004.rate(c, T + 86400, registry.call) == (1, 5, 2, 0)
    assert c.execute("select count(*) from gathered where url = ?", (url,)).fetchone()[0] == 1
    c.execute("delete from agents")  # no longer verified: its ratings go
    assert erc8004.rate(c, T + 2 * 86400, registry.call) == (0, 0, 0, 0)
    assert ratings(c) == []


def test_a_history_too_long_for_one_call_is_read_by_its_clients_in_halves(c):
    verified(c, 7)
    C = "0x" + "c" * 40
    registry = Registry({(8453, 7): [(A, 1, 90, 0, "starred", "", False),
                                     (B, 1, 80, 0, "starred", "", False),
                                     *((C, n, 100, 0, "starred", "", False) for n in (1, 2, 3))]},
                        most=2)
    assert erc8004.rate(c, T, registry.call) == (1, 2, 2, 1)  # C's three, alone too long, unread
    assert registry.calls == [("readAllFeedback", 7, []), ("getClients", 7),
                              ("readAllFeedback", 7, [A]), ("readAllFeedback", 7, [B, C]),
                              ("readAllFeedback", 7, [B]), ("readAllFeedback", 7, [C])]
    assert [r[1:3] for r in ratings(c)] == [(A.lower(), 1), (B, 1)]
    body = c.execute("select body from gathered where url like '%readAllFeedback(7)'").fetchone()[0]
    assert json.loads(body)["unread"] == [C]


def test_an_agent_whose_chain_is_not_read_keeps_its_ratings_till_the_next_pass(c):
    verified(c, 7, 8)
    registry = Registry({(8453, 7): [(A, 1, 90, 0, "starred", "", False)],
                         (8453, 8): [(B, 1, 50, 0, "starred", "", False)]})
    assert erc8004.rate(c, T, registry.call) == (2, 2, 2, 0)
    registry.feedback[(8453, 7)] = OSError("429 Too Many Requests")
    registry.feedback[(8453, 8)] = []
    assert erc8004.rate(c, T + 86400, registry.call) == (1, 0, 0, 0)
    assert [r[:2] for r in ratings(c)] == [(7, A.lower())]


def test_a_store_from_before_has_the_tables_at_its_start(tmp_path):
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as conn:
        conn.execute("drop table rated")
        conn.execute("drop table agents")
        conn.execute("drop table registered")
    db.init(path)
    with db.connect(path) as conn:
        assert rows(conn) == []
