"""The calls answered, counted as the relay's own record (OVERVIEW.md, "Calls counted"), as free
asks are kept (asked.py): a row for a UTC day, what was called and the client that called it,
with where a page's reader came from, and a count, never an address nor a time finer than the day.
So an agent that connects, lists the tools and leaves is seen, as the asks kept never show it."""
import json
from urllib.parse import urlsplit

OURS = "vouch/"  # how Vouch's own clients name themselves, vouch/<what> (cli.AGENT,
# deploy/check-live.sh, the operator's scripts), so a client not ours is any other; a call from
# our own address (Relay.ours) counts as vouch/ours <the client it names>
LONG = 200  # characters of a client's name kept
SHORT = 64  # of an MCP method or tool's name, and of the host a reader came from
PATH = 2100  # characters of a visit's path and query kept: an /ask's 2,048 and its own
CAME = 500  # of its Referer
CLIENT = "io.modelcontextprotocol/clientInfo"  # where MCP's 2026-07-28 has each request name its
# client, as its older initialize did once (clientInfo)


def calls(method, path, status, body, agent, came, ours=False):
    """Each (what, agent, came) an answered call counts: none for one refused or not found (HTTP
    400 or more), so a scanner's probes count nothing. A POST to /mcp counts each JSON-RPC
    request in its body, `mcp <method>` or a tool's call `mcp <tool>`, notifications aside, its
    agent the client it names (clientInfo) where it names one; /api's `api <call>`; any other
    `<method> <path>`, a topic's page /t/, then came, the host of the page that sent its reader,
    when one is named. agent: the call's User-Agent. ours: whether it came from our own address,
    so its client counts as ours."""
    if status >= 400:
        return []
    if ours:
        return [(what, f"{OURS}ours {who}"[:LONG], at)
                for what, who, at in calls(method, path, status, body, agent, came)]
    agent = agent[:LONG]
    if path == "/mcp" and method == "POST":
        try:
            sent = json.loads(body)
        except ValueError:
            return []
        out = []
        for m in sent if isinstance(sent, list) else [sent]:
            name = isinstance(m, dict) and "id" in m and m.get("method")
            if not isinstance(name, str):
                continue
            params = m.get("params") if isinstance(m.get("params"), dict) else {}
            if name == "tools/call" and isinstance(params.get("name"), str):
                name = params["name"]
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            info = params.get("clientInfo") or meta.get(CLIENT)
            who = (f"{info.get('name', '')}/{info.get('version', '')}"[:LONG]
                   if isinstance(info, dict) else agent)
            out.append((f"mcp {name[:SHORT]}", who, ""))
        return out
    if path.startswith("/api/"):
        return [(f"api {path[5:][:SHORT]}", agent, "")]
    if path.startswith("/t/"):
        path = "/t/"
    try:
        came = (urlsplit(came).hostname or "")[:SHORT]
    except ValueError:  # a Referer no URL, as http://[::1 is: where it came from unsaid
        came = ""
    return [(f"{method} {path[:SHORT]}", agent, came)]


def visit(method, path, query, status, kind, agent, came, ours, mode):
    """A page opened (a GET answered 200 with HTML) as a visit keeps it (path, referrer, agent,
    ours, fetch_mode), each cut, a header not sent None; None for any other call. kind: its
    answer's Content-Type; ours: whether it came from our own address; mode: its Sec-Fetch-Mode
    (W3C Fetch Metadata)."""
    if method != "GET" or status != 200 or not kind.startswith("text/html"):
        return None
    return ((path + f"?{query}" * bool(query))[:PATH], came[:CAME] or None, agent[:LONG] or None,
            int(ours), mode[:SHORT] or None)


def keep(c, tally, seen, room):
    """The calls counted (Relay.count's tally: n by (day, what, agent, came)) added to their
    rows and the pages opened (Relay.visit's seen, visit's rows with their second) kept, while
    room: the relay's bucket holds more than its reserve, else a row's count more alone."""
    for (day, what, agent, came), n in tally.items():
        if not c.execute("update called set n = n + ? where day = ? and what = ? and agent = ?"
                         " and came = ?", (n, day, what, agent, came)).rowcount and room:
            c.execute("insert into called values (?, ?, ?, ?, ?)", (day, what, agent, came, n))
    if room:
        c.executemany("insert into visits values (?, ?, ?, ?, ?, ?)", seen)
