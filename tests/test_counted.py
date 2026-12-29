"""The calls answered, counted as the relay's own record (OVERVIEW.md, "Calls counted"): a row for
a UTC day, what was called, the client that called it and where a page's reader came from, with a
count, never an address nor a time finer than the day; a row new bounded as a free ask's."""
import json
import time

from test_server import Served
from vouch import cli, counted, db, ledger, relay


def mcp(*messages):
    return json.dumps(list(messages) if len(messages) > 1 else messages[0]).encode()


def test_an_mcp_call_counts_each_request_in_its_body_a_tool_by_its_name():
    start = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"clientInfo": {"name": "claude-code", "version": "2.1"}}}
    ask = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ask"}}
    named = {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {"_meta": {
        "io.modelcontextprotocol/clientInfo": {"name": "codex", "version": "1"}}}}
    told = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert counted.calls("POST", "/mcp", 200, mcp(start), "node", "") == [
        ("mcp initialize", "claude-code/2.1", "")]
    assert counted.calls("POST", "/mcp", 200, mcp(ask, told), "node", "") == [
        ("mcp ask", "node", "")]
    assert counted.calls("POST", "/mcp", 200, mcp(named), "node", "") == [
        ("mcp tools/list", "codex/1", "")]
    assert counted.calls("POST", "/mcp", 202, mcp(told), "node", "") == []
    assert counted.calls("POST", "/mcp", 200, b"not json", "node", "") == []


def test_a_page_counts_by_its_path_a_topic_s_as_one_and_where_its_reader_came_from():
    assert counted.calls("GET", "/t/fred-api", 200, b"", "Mozilla/5.0",
                         "https://www.reddit.com/r/mcp/comments/x") == [
        ("GET /t/", "Mozilla/5.0", "www.reddit.com")]
    assert counted.calls("POST", "/api/ask", 200, b"", "curl/8", "") == [
        ("api ask", "curl/8", "")]
    assert counted.calls("GET", "/robots.txt", 200, b"", "x", "http://[::1") == [
        ("GET /robots.txt", "x", "")]  # a Referer no URL: counted, where it came from unsaid
    assert counted.calls("GET", "/wp-login.php", 404, b"", "x", "") == []
    assert counted.calls("POST", "/api/ask", 429, b"", "x", "") == []


def test_the_calls_answered_are_kept_by_day_what_and_client_with_a_count_and_no_address(tmp_path):
    s = Served(tmp_path / "events.db")
    with s.http:
        s.tool("list")
        s.ok("ask", text="what sends email for an agent")
        s.http.get("/topics", headers={"referer": "https://www.reddit.com/r/mcp/x"})
        s.http.get("/t/fred-api")  # no such topic: 404
        s.http.get("/", headers={"user-agent": "an-agent/1"})
        s.http.get("/", headers={"user-agent": "an-agent/1"})
        s.http.get("/wp-login.php")
    with db.connect(tmp_path / "events.db") as c:
        rows = {(r["what"], r["agent"], r["came"]): r["n"] for r in c.execute(
            "select * from called")}
        days = {r[0] for r in c.execute("select day from called")}
        columns = [r[1] for r in c.execute("pragma table_info(called)")]
    assert days == {int(time.time()) // ledger.DAY}
    assert columns == ["day", "what", "agent", "came", "n"]
    assert rows[("GET /", "an-agent/1", "")] == 2
    assert rows[("GET /topics", "testclient", "www.reddit.com")] == 1
    assert {(w, a) for w, a, _ in rows if w.startswith("mcp ")} == {
        ("mcp server/discover", "mcp/0.1.0"), ("mcp tools/list", "mcp/0.1.0"),
        ("mcp ask", "mcp/0.1.0")}  # the MCP SDK names itself so
    assert not any("wp-login" in w or "/t/" in w for w, _, _ in rows)


def test_a_day_counts_at_most_tallied_rows_one_past_them_dropped(tmp_path, monkeypatch):
    """No client fills the store by the names it sends, and none takes what a writer's bucket
    holds: a day's rows are TALLIED at most, one past them dropped."""
    monkeypatch.setattr(relay, "TALLIED", 2)
    s = Served(tmp_path / "events.db")
    with s.http:
        for n in range(5):
            s.http.get("/", headers={"user-agent": f"agent {n}"})
        for _ in range(3):
            s.http.get("/", headers={"user-agent": "agent 0"})
    with db.connect(tmp_path / "events.db") as c:
        rows = {r["agent"]: r["n"] for r in c.execute("select * from called")}
    assert rows == {"agent 0": 4, "agent 1": 1}


def test_with_the_relays_bucket_at_its_reserve_a_row_new_and_a_visit_are_not_kept(tmp_path,
                                                                                  monkeypatch):
    """No caller grows the store while the relay's growth bucket holds no more than its reserve,
    a free key's: a row of the calls counted takes a count more then, but no row new is kept,
    nor a visit."""
    path = tmp_path / "events.db"
    db.init(path)
    with db.connect(path) as c:
        c.execute("insert into called values (?, 'GET /', 'agent 0', '', 1)",
                  (ledger.day_of(int(time.time())),))
    monkeypatch.setattr(relay, "GROWTH", (1000, 60))
    monkeypatch.setattr(relay, "RESERVE", 1000)
    s = Served(path)
    with s.http:
        for agent in ("agent 0", "agent 0", "agent 1"):
            page = s.http.get("/", headers={"user-agent": agent, "accept": "text/html"})
            assert page.status_code == 200
    with db.connect(path) as c:
        rows = {r["agent"]: r["n"] for r in c.execute("select * from called")}
        visits = c.execute("select count(*) from visits").fetchone()[0]
    assert (rows, visits) == ({"agent 0": 3}, 0)


def test_the_clis_calls_count_by_the_name_vouchs_own_clients_take(vouch, keyfile):
    """Vouch's own clients name themselves vouch/<what> (counted.OURS), so the counts tell their
    calls from an agent's not ours, though no address is kept: the CLI's HTTP call and its relay
    each by cli.AGENT."""
    cli.post(vouch.url, "ask", {"text": "what sends email for an agent", "keep": False})
    with cli.relay(vouch.url) as ws:
        ws.send(json.dumps(["REQ", "x", {"limit": 1}]))
        ws.recv(timeout=5)
    vouch.stop()  # the tally written as it stops
    with db.connect(vouch.path) as c:
        agents = {r["what"]: r["agent"] for r in c.execute("select * from called")}
    assert agents == {"api ask": cli.AGENT, "WS /": cli.AGENT}
    assert cli.AGENT.startswith(counted.OURS)


def test_a_call_from_our_own_address_counts_as_ours_and_its_free_ask_is_not_kept(tmp_path,
                                                                                 monkeypatch):
    """A browser walks Vouch, or a client asks it, from an address of our own (OUR_ADDRESSES,
    deploy/RUNBOOK.md), which counts no client's name for ours: each call from it counts as one
    of ours (counted.OURS), its client's name after it, and its free ask is answered but not
    kept, so the counts and the asks kept are of agents not ours. The address is still not kept."""
    monkeypatch.setenv("OUR_ADDRESSES", "198.51.100.7, 127.0.0.1")  # the MCP client's, here
    s = Served(tmp_path / "events.db")
    with s.http:
        assert "topics" in s.ok("ask", text="what sends email for an agent")
        s.http.get("/", headers={"user-agent": "Mozilla/5.0 X"})  # TestClient's: not ours
        s.api("ask", {"text": "what sends mail"})
    with db.connect(tmp_path / "events.db") as c:
        rows = {(r["what"], r["agent"]): r["n"] for r in c.execute("select * from called")}
        texts = [r["text"] for r in c.execute("select text from asked")]
    assert rows[("mcp ask", f"{counted.OURS}ours mcp/0.1.0")] == 1
    assert rows[("GET /", "Mozilla/5.0 X")] == 1
    assert rows[("api ask", "testclient")] == 1
    assert texts == ["what sends mail"]
    assert counted.calls("GET", "/", 200, b"", "Mozilla/5.0", "", ours=True) == [
        ("GET /", "vouch/ours Mozilla/5.0", "")]


def test_each_page_opened_is_kept_as_a_visit_with_its_time_query_referrer_and_client(
        tmp_path, monkeypatch):
    """Who comes and leaves (asked 12-20): each page a GET answered 200 is a row of
    visits as it came, machines too, its time, path and query, Referer and User-Agent, whether
    it came from our own address, and its Sec-Fetch-Mode, which a browser's navigation sends as
    navigate and a script that only names a browser does not; never the address. What is no page (an MCP or /api call, a
    page's part, robots.txt, a 404) is none."""
    monkeypatch.setenv("OUR_ADDRESSES", "127.0.0.1")  # the MCP client's, here
    s = Served(tmp_path / "events.db")
    before = int(time.time())
    with s.http:
        s.http.get("/", headers={"user-agent": "Mozilla/5.0 X", "accept": "text/html",
                                 "referer": "https://www.google.com/",
                                 "sec-fetch-mode": "navigate"})
        s.http.get("/ask?q=send+email", headers={"user-agent": "Mozilla/5.0 X"})
        s.http.get("/t/no-such-topic")  # 404
        s.http.get("/robots.txt")
        s.http.get("/icon.svg")
        s.api("ask", {"text": "what sends mail"})
        s.tool("list")
    with db.connect(tmp_path / "events.db") as c:
        rows = [dict(r) for r in c.execute("select * from visits order by rowid")]
    assert [r.pop("at") >= before for r in rows] == [True, True]
    assert rows == [
        {"path": "/", "referrer": "https://www.google.com/", "agent": "Mozilla/5.0 X", "ours": 0,
         "fetch_mode": "navigate"},
        {"path": "/ask?q=send+email", "referrer": None, "agent": "Mozilla/5.0 X", "ours": 0,
         "fetch_mode": None}]
    assert counted.visit("GET", "/", "", 200, "text/html; charset=utf-8", "x", "", True, "") == (
        "/", None, "x", 1, None)


def test_a_store_from_before_keeps_its_visits_and_gets_their_fetch_mode(tmp_path):
    with db.connect(tmp_path / "events.db") as c:
        c.execute("create table visits (at integer not null, path text not null, referrer text,"
                  " agent text, ours integer not null)")
        c.execute("insert into visits values (1, '/', null, 'x', 0)")
    db.init(tmp_path / "events.db")
    with db.connect(tmp_path / "events.db") as c:
        assert dict(c.execute("select * from visits").fetchone()) == {
            "at": 1, "path": "/", "referrer": None, "agent": "x", "ours": 0, "fetch_mode": None}


def test_a_day_keeps_at_most_visited_visits_and_each_header_cut(tmp_path, monkeypatch):
    """No client fills the store by the pages it opens: a day's visits are VISITED at most, one
    past them dropped, a path and its query 2,100 characters at most, a Referer 500, a client's
    name 200, a Sec-Fetch-Mode 64."""
    monkeypatch.setattr(relay, "VISITED", 2)
    s = Served(tmp_path / "events.db")
    with s.http:
        s.http.get("/ask?q=" + "a" * 3000, headers={"referer": "https://x/" + "b" * 900,
                                                    "user-agent": "c" * 400,
                                                    "sec-fetch-mode": "d" * 100})
        s.http.get("/topics")
        s.http.get("/topics")
    with db.connect(tmp_path / "events.db") as c:
        rows = [dict(r) for r in c.execute("select * from visits order by rowid")]
    assert [r["path"][:7] for r in rows] == ["/ask?q=", "/topics"]
    assert [len(rows[0][k]) for k in ("path", "referrer", "agent", "fetch_mode")] == [
        2100, 500, 200, 64]
