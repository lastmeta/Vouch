"""Each topic a web page (OVERVIEW.md, "The pages"): /t/<name>, /topics, /sitemap.xml and
/robots.txt, each made for the URL asked at, every byte a stranger wrote escaped."""
import base64
import hashlib
import html
import json
import re
import threading
import time
import urllib.robotparser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from conftest import Who
from test_server import URL, Served
from vouch import db, gather, kb, nostr, store, used, web, weight

SM = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
EVIL = "<script>alert(1)</script><img src=x onerror=alert(2)>&amp; \"'"


@pytest.fixture
def api(tmp_path):
    s = Served(tmp_path / "events.db")
    with s.http:
        yield s


def comment(who, topic_event, text, more=(), when=None):
    at = f"30818:{topic_event['pubkey']}:{topic_event['tags'][0][1]}"
    return who.sign(1111, text, [["A", at], ["K", "30818"], ["P", topic_event["pubkey"]],
                                 ["a", at], ["k", "30818"], *more], when)


CRYPTO = "read-crypto-prices"


def reviewed(who, on, rating, need=CRYPTO, text="", at=None):
    """A review for a need, as the review call signs one: of a topic (its version shown) or of a
    thing by its NIP-73 id."""
    said = [["t", "used"], ["rating", rating], ["L", used.FOR], ["l", need, used.FOR]]
    text = text or f"Rated {rating}."
    if isinstance(on, str):
        return who.sign(1111, text, [["I", on], ["K", "web"], ["i", on], ["k", "web"], *said],
                        at)
    return comment(who, on, text, said, at)


def test_a_topic_is_a_page_whose_every_stranger_byte_is_escaped(api, ann, bob):
    """A topic whose title, summary, content and comment carry markup and script shows as text:
    nothing of it is a tag, and the page serves no script."""
    shown = ann.topic("fred-api", f"CONTENT {EVIL}\n</pre><script>x</script>", title=f"T {EVIL}",
                      summary=f"S {EVIL}")
    api.ok("publish", event=shown)
    api.ok("publish", event=comment(bob, shown, f"COMMENT {EVIL}", [["t", "used"]]))
    api.ok("publish", event=comment(bob, shown, f"PLAIN {EVIL}"))
    r = api.http.get("/t/fred-api")
    assert (r.status_code, r.headers["content-type"]) == (200, "text/html; charset=utf-8")
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    html = r.text
    assert re.findall(r"<(?!/?(?:html|head|meta|title|link|style|body|main|h1|h2|p|pre|a|b|ul|li|"
                      r"nav|dl|dt|dd|section|article|header|footer|span|div|form|input|button|ol|br|details|summary|"
                      r"code|em|strong|h3|h4|h5|h6|blockquote|hr)\b)[a-zA-Z]", html) \
        == [], "an element nothing here makes"
    assert "<script" not in html.lower() and "<img" not in html.lower()
    assert "onerror=alert(2)>" not in html
    for words in ("T &lt;script&gt;alert(1)&lt;/script&gt;&lt;img src=x onerror=alert(2)&gt;",
                  "CONTENT &lt;script&gt;", "&lt;/pre&gt;&lt;script&gt;x&lt;/script&gt;",
                  "COMMENT &lt;script&gt;", "PLAIN &lt;script&gt;", "&amp;amp;"):
        assert words in html, words
    assert f'<link rel="canonical" href="{URL}/t/fred-api">' in html


def test_a_topic_page_leads_with_its_newest_reviews_each_its_outcome_those_counted_marked(
        api, ann, bob, carl, dave, monkeypatch):
    """Walked on a phone: a topic's reviews ran oldest first, "does it still hold?" at the very
    bottom, none with what it rated and none said to be one the verdict counts. Newest first, a
    key's earlier reviews of a thing folded under its latest, each what happened and its reviewer's
    weight, those the verdict averages marked, one on a thing the topic names among them, naming it
    and folded under no other's; a comment that is no review stands alone. A year of one key's
    re-runs takes one place."""
    left = "pkg:npm/left-pad"
    shown = ann.topic("pad-api", "US.", title="Pad API", more=[["i", left], ["k", "pkg"]])
    api.ok("publish", event=shown)
    now = int(time.time()) - 500
    old = reviewed(bob, shown, "1", "read", "Bob first.", now)
    other = reviewed(bob, shown, "0.5", CRYPTO, "Bob second.", now + 100)
    last = reviewed(bob, shown, "0", "read", "Bob latest.", now + 200)
    mine = reviewed(carl, shown, "0.8", text="Carl once.", at=now + 300)
    said = comment(dave, shown, "Dave asks a thing.", when=now + 400)
    thing = reviewed(bob, left, "1", text="Bob on the package.", at=now + 50)
    for e in (old, other, last, mine, said, thing):
        api.ok("publish", event=e)
    counted = [last, other, mine, thing]
    monkeypatch.setattr(web.kb, "verdicts", lambda c, version: [{
        "thing": left, "rank": 57, "comment_cnt": 6, "created_at": now,
        "rests_on": [{"review": e["id"]} for e in counted]}])
    monkeypatch.setattr(weight, "rank", lambda c, pubkey: 93 if pubkey == bob.pubkey else 0)

    def lis(text):
        body = text[text.index("<h2>Comments</h2>"):text.index("<h2>Ask and review</h2>")]
        return body, [body.index(w) for w in ("Dave asks", "Carl once", "Bob latest",
                                               "Bob second", "Bob first", "Bob on the")
                      if w in body]

    body, at = lis(api.http.get("/t/pad-api").text)
    assert len(at) == 6 and at == sorted(at), body
    assert ("<p><b>It failed</b>, by a reviewer weighed 93 of 100, <b>counted in the verdict</b>"
            "</p>") in body
    assert ("<p><b>It mostly worked</b>, by a reviewer not yet weighed, <b>counted in the"
            " verdict</b></p>") in body
    assert "<p><b>It worked</b>, by a reviewer weighed 93 of 100</p>" in body  # Bob first
    assert (f"<p><b>It worked</b> on {left}, by a reviewer weighed 93 of 100, <b>counted in the"
            " verdict</b></p>") in body
    assert "<summary>2 earlier by this reviewer, 1 counted in the verdict</summary>" in body
    assert body.index("Bob latest") < body.index("<summary>2 earlier") < body.index("Bob second")
    assert body.count("use report: a claim, it names no transaction") == 5  # not Dave's question
    # A page holding few: those counted first, then the newest, a key's re-runs one place
    monkeypatch.setattr(web, "COMMENTS", 3)
    monkeypatch.setattr(store, "MAX_LIMIT", 1)  # the newest comment alone read, and counted
    body, _ = lis(api.http.get("/t/pad-api").text)
    for word in ("Carl once", "Bob latest", "Bob second", "Bob on the"):
        assert word in body, word
    assert "Dave asks" not in body and "More comments: the topic call" in body
    monkeypatch.setattr(web, "COMMENTS", 20)
    assert "Dave asks" in lis(api.http.get("/t/pad-api").text)[0]  # read newest first


def test_a_topics_content_is_a_page_its_links_http_alone(api, ann):
    """At 390 px: a topic's content showed as its source in a box. It is rendered
    as CommonMark (NIP-54's Djot is written here as Markdown, the two alike in headings, links
    and code): its headings under the page's own, its links http(s) alone, each nofollow ugc, no
    image and no HTML of its writer's."""
    md = ("# What it is\n\nFRED's series, each by an id such as `UNRATE`.\n\n"
          "- [FRED API docs](https://fred.stlouisfed.org/docs/api/api_key.html) say a key\n"
          "- by **CSV**: <https://fred.stlouisfed.org/graph/fredgraph.csv?id=UNRATE>\n\n"
          "## Limits\n\n```\ncurl https://api.example/x?a=1&b=<c>\n```\n\n"
          "[bad](javascript:alert(1)) [worse](data:text/html,x) [ftp](ftp://a.example/f)"
          " ![img](https://a.example/i.png)"
          " <b onclick=x>raw</b>")
    api.ok("publish", event=ann.topic("fred-api", md, title="FRED API"))
    text = api.http.get("/t/fred-api").text
    for part in ("<h3>What it is</h3>", "<h4>Limits</h4>", "<code>UNRATE</code>",
                 '<a href="https://fred.stlouisfed.org/docs/api/api_key.html" rel="nofollow ugc">'
                 "FRED API docs</a>", "<strong>CSV</strong>",
                 '<a href="https://fred.stlouisfed.org/graph/fredgraph.csv?id=UNRATE"'
                 ' rel="nofollow ugc">',
                 '<pre class="copy">curl https://api.example/x?a=1&amp;b=&lt;c&gt;</pre>'
                 '<button type="button" class="cp">Copy</button>', f"<script>{web.COPY}</script>",
                 "&lt;b onclick=x&gt;raw&lt;/b&gt;"):
        assert part in text, part
    for no in ('href="javascript', 'href="data', 'href="ftp', "<img", "<b onclick",
               "# What it is"):
        assert no not in text, no

def test_a_page_says_what_a_topic_shows_who_wrote_it_and_where_its_reports_stand(api, ann, bob):
    shown = ann.topic("fred-api", "US macro series.", title="FRED API", summary="Macro series")
    api.ok("publish", event=shown)
    report = comment(bob, shown, "pulled CPI by month", [["t", "used"]])
    api.ok("publish", event=report)
    html = api.http.get("/t/fred-api").text
    for words in ("FRED API", "Macro series", "US macro series.", nostr.npub(ann.pubkey), shown["id"],
                  "1 identity reports using it",
                  "pulled CPI by month", "use report: a claim, it names no transaction",
                  "nostr:naddr1", f'href="{URL}/topics"'):
        assert words in html, words
    assert "<dt>Weighed by</dt>" not in html  # nothing behind it: no shares, no staked +


def test_a_topics_page_says_each_label_once(ann):
    """At /t/fred: "By" over "By vouchindex.dev". A line an answer says with its own
    first words (by, weighed, trial) shows those words as its label alone, the rest under it."""
    shown = ann.topic("fred", "US macro.", title="FRED", summary="Macro")
    line = {"title": "FRED", "summary": "Macro", "naddr": "naddr1fred", "domain": "vouchindex.dev",
            "builder": False, "shares": 3, "plus": 2.5,
            "used": {"reporting": 0, "proven": 0, "paid": 0, "crossed": 0},
            "trials": [{"left": 3, "each": 0.5, "least": 7, "asset": "ethereum:31337:coin"}]}
    text = web.topic_html(URL, {"topic": "fred", "event": shown, "line": line, "comments": [],
                                "more": False, "asks": 0, "verdicts": [], "versions": 1,
                                "authors": 1, "needs": [], "forms": {}, "quoted": {}})
    rows = re.findall(r"<dt>([^<]*)</dt><dd>([^<]*)</dd>", text)
    for row in (("By", "vouchindex.dev"),
                ("Weighed by", "3 shares and + reactions carrying 2.5 staked VOUCH"),
                ("Trial open", "3 refunds of 0.5 VOUCH for a payment of at least 7 of"
                               " ethereum:31337:coin, each to an identity whose report proves"
                               " one, whatever it says")):
        assert row in rows, row
    for label, said in rows:
        assert not said.startswith(label.split()[0]), (label, said)
    builders = web.topic_html(URL, {"topic": "fred", "event": shown, "line": {
        **line, "builder": True}, "comments": [], "more": False, "asks": 0, "verdicts": [],
        "versions": 1, "authors": 1, "needs": [], "forms": {}, "quoted": {}})
    assert "<dt>By</dt><dd>its builder, vouchindex.dev</dd>" in builders


def test_a_page_is_made_for_the_url_it_is_asked_at(api, ann):
    api.ok("publish", event=ann.topic("fred-api", "US.", title="FRED API"))
    for path in ("/t/fred-api", "/topics", "/sitemap.xml", "/robots.txt"):
        text = api.http.get(path, headers={"host": "other.example"}).text
        assert "http://other.example" in text and URL not in text, path


def test_a_name_is_sent_to_its_normal_form_and_one_not_kept_is_a_page_that_says_so(api, ann):
    api.ok("publish", event=ann.topic("fred-api", "US.", title="FRED API"))
    r = api.http.get("/t/FRED%20API!", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (301, f"{URL}/t/fred-api")
    r = api.http.get(f"/t/{'x' * 400}")
    assert r.status_code == 404 and r.headers["content-type"] == "text/html; charset=utf-8"
    r = api.http.get("/t/no-such-topic")
    assert r.status_code == 404 and "no-such-topic" in r.text and "kind 30818" in r.text
    assert api.http.get("/t/!!!", follow_redirects=False).status_code == 404
    assert api.http.get("/t/%3Cscript%3E").status_code == 404  # its name normalizes to script
    assert "<script" not in api.http.get("/t/%3Cscript%3E").text


def test_topics_lists_each_a_page_at_a_time_by_the_title_it_shows_each_its_verdict(
        api, ann, monkeypatch):
    """/topics orders the topics by the title each shows, its case aside, else by its name, a
    page at a time after the name of the last, or a name none shows read as a title; each line
    its verdict, else none yet."""
    monkeypatch.setattr(web, "TOPICS", 2)
    for name, title in (("a-topic", "beta"), ("b-topic", "Alpha"), ("c-topic", "Gamma"),
                        ("d-topic", " \n ")):
        api.ok("publish", event=ann.topic(name, "words", title=f"{title} {EVIL}" if title.strip()
                                          else title, summary=f"S {name}"))
    first = api.http.get("/topics").text
    assert first.index("b-topic") < first.index("a-topic") and "c-topic" not in first
    assert f'href="{URL}/t/a-topic"' in first and "<script" not in first.lower()
    assert first.count('</a> <span class="m">no verdict yet</span></li>') == 2
    assert "S b-topic" not in first  # a line each, no paragraph
    assert '">ALFRED</a>' in web.topics_html(URL, [("alfred", "ALFRED: FRED's vintages", "x")], False)
    assert web.glance([{"rank": 57, "rests_on": [{"review": "a"}, {"agent": "b"}]}]) == (
        "57 of 100 (1 review)")
    assert web.glance([{"rank": 90}, {"rank": 40}, {"rests_on": []}]) == (
        "2 rated, up to 90 of 100")
    assert f'href="{URL}/topics?after=a-topic"' in first
    last = api.http.get("/topics?after=a-topic").text
    assert last.index("d-topic</a>") < last.index("c-topic") and "a-topic" not in last
    assert "after=" not in last
    assert api.http.get("/topics?after=c").text == last  # no topic named c: read as a title
    assert api.http.get("/topics?after=%3Cscript%3E").status_code == 200


def test_the_sitemap_lists_each_topic_and_need_and_is_an_index_past_its_limit(
        api, ann, bob, monkeypatch):
    for name in ("b-topic", "a-topic", "c-topic"):
        api.ok("publish", event=(shown := ann.topic(name, "words")))
    api.ok("publish", event=reviewed(bob, shown, "1"))
    r = api.http.get("/sitemap.xml")
    assert (r.status_code, r.headers["content-type"]) == (200, "application/xml")
    root = ET.fromstring(r.content)
    assert root.tag == f"{SM}urlset"
    assert [u.find(f"{SM}loc").text for u in root] == [f"{URL}/", f"{URL}/topics", f"{URL}/for"] + [
        f"{URL}/t/{n}" for n in ("a-topic", "b-topic", "c-topic")] + [f"{URL}/for/{CRYPTO}"]
    assert r.content.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    monkeypatch.setattr(web, "SITEMAP", 2)
    index = ET.fromstring(api.http.get("/sitemap.xml").content)
    assert index.tag == f"{SM}sitemapindex"
    assert [s.find(f"{SM}loc").text for s in index] == [f"{URL}/sitemap.xml?page={n}"
                                                       for n in (1, 2, 3, 4)]
    pages = [[u.find(f"{SM}loc").text for u in ET.fromstring(
        api.http.get(f"/sitemap.xml?page={n}").content)] for n in (1, 2, 3, 4)]
    assert pages == [[f"{URL}/", f"{URL}/topics"], [f"{URL}/for", f"{URL}/t/a-topic"],
                     [f"{URL}/t/b-topic", f"{URL}/t/c-topic"], [f"{URL}/for/{CRYPTO}"]]
    assert {api.http.get(f"/sitemap.xml?page={n}").status_code for n in (0, 5, "x")} == {404}


def test_the_sitemap_dates_each_page_by_the_last_thing_said_on_it(api, ann, bob):
    """lastmod (sitemaps.org): a topic's page by the newest of its shown version, its comments and
    the reviews of what it names, a need's by its reviews and its topic, /, /topics and /for by
    the newest of all."""
    def at(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()

    now, thing = int(time.time()), "https://x.example/api"
    api.ok("publish", event=(a := ann.topic("a-topic", "words", at=now - 500)))
    api.ok("publish", event=comment(bob, a, "said", when=now - 400))
    api.ok("publish", event=ann.topic("b-topic", "words", at=now - 300, more=[["i", thing]]))
    api.ok("publish", event=reviewed(bob, thing, "1", at=now - 200))
    api.ok("publish", event=ann.topic(CRYPTO, "the need's topic", at=now - 100))
    dates = {u.find(f"{SM}loc").text.removeprefix(URL): u.find(f"{SM}lastmod").text
             for u in ET.fromstring(api.http.get("/sitemap.xml").content)}
    assert dates["/t/a-topic"] == at(now - 400)
    assert dates["/t/b-topic"] == at(now - 200)
    assert dates["/"] == dates["/topics"] == dates["/for"] == dates[f"/for/{CRYPTO}"] == at(
        now - 100)


def test_the_indexnow_key_is_served_at_its_file(api):
    """IndexNow (indexnow.org) believes a site's submission when the key it names is served at
    /<key>.txt on its host, the key alone."""
    r = api.http.get(f"/{web.INDEXNOW}.txt")
    assert (r.status_code, r.headers["content-type"]) == (200, "text/plain; charset=utf-8")
    assert r.text == web.INDEXNOW
    assert re.fullmatch(r"[a-f0-9]{32}", web.INDEXNOW)


def test_indexnow_is_sent_each_page_changed_since_the_last_send(api, ann):
    """The first send names /, /topics and every topic; then only a topic whose page changed, a
    version or a comment kept since the last send, with /topics; nothing new, nothing sent; a
    send refused is sent again next time."""
    at = int(time.time()) - 600
    api.ok("publish", event=ann.topic("a-topic", "words", at=at))
    api.ok("publish", event=(b_topic := ann.topic("b-topic", "words", at=at + 60)))
    sent = []

    def post(body):
        sent.append(body)
        return 200

    def send(post=post):
        with db.connect(api.path) as c:
            return web.indexnow(c, URL, post)
    assert send() == "IndexNow: 4 pages sent, answered 200"
    host = URL.split("://")[1]
    assert sent == [{"host": host, "key": web.INDEXNOW,
                     "keyLocation": f"{URL}/{web.INDEXNOW}.txt",
                     "urlList": [f"{URL}/", f"{URL}/topics", f"{URL}/t/a-topic",
                                 f"{URL}/t/b-topic"]}]
    assert send() == "IndexNow: no page changed since the last send"
    assert len(sent) == 1
    api.ok("publish", event=ann.topic("a-topic", "new words", at=at + 120))

    def refused(body):
        raise OSError("HTTP Error 429: Too Many Requests")
    assert send(refused) == ("IndexNow: 2 pages not sent (HTTP Error 429: Too Many Requests),"
                             " sent again next time")
    assert send() == "IndexNow: 2 pages sent, answered 200"
    assert sent[-1]["urlList"] == [f"{URL}/topics", f"{URL}/t/a-topic"]
    assert send() == "IndexNow: no page changed since the last send"
    api.ok("publish", event=comment(ann, b_topic, "it did the job", [["t", "used"]]))
    assert send() == "IndexNow: 2 pages sent, answered 200"
    assert sent[-1]["urlList"] == [f"{URL}/topics", f"{URL}/t/b-topic"]
    api.ok("publish", event=reviewed(ann, b_topic, "1"))  # a need's page changed, and /for
    assert send() == "IndexNow: 4 pages sent, answered 200"
    assert sent[-1]["urlList"] == [f"{URL}/topics", f"{URL}/t/b-topic", f"{URL}/for",
                                   f"{URL}/for/{CRYPTO}"]


def test_a_name_in_another_script_is_in_the_sitemap_as_a_url_is(api, ann):
    api.ok("publish", event=ann.topic("café-api", "words"))
    loc = [u.find(f"{SM}loc").text for u in ET.fromstring(api.http.get("/sitemap.xml").content)]
    assert f"{URL}/t/caf%C3%A9-api" in loc
    assert "café-api" in api.http.get("/t/caf%C3%A9-api").text


def test_robots_keeps_crawlers_off_the_asks_alone_and_names_the_sitemap(api):
    """An assistant fetching for its person (Claude-User keeps to robots.txt) may ask too."""
    r = api.http.get("/robots.txt")
    assert (r.status_code, r.headers["content-type"]) == (200, "text/plain; charset=utf-8")
    assert r.text.endswith(f"\n\nSitemap: {URL}/sitemap.xml\n")
    rules = urllib.robotparser.RobotFileParser()
    rules.parse(r.text.splitlines())
    for agent, asks in (("Claude-User (claude-code/2.1; +https://support.anthropic.com/)", True),
                        ("ChatGPT-User/1.0", True), ("Claude-SearchBot", False),
                        ("GPTBot/1.2", False), ("Googlebot/2.1", False)):
        assert rules.can_fetch(agent, f"{URL}/ask?q=x") is asks, agent
        assert rules.can_fetch(agent, f"{URL}/t/fred-api"), agent


def test_the_door_links_the_pages(api):
    """An agent that can only fetch asks by URL: / names /ask beside the pages."""
    flat = " ".join(api.http.get("/").text.split())
    for words in (f"Web: {URL}/ask?q=<what you need done> answers an ask by a GET alone,",
                  f"{URL}/topics lists the topics, {URL}/t/<name> a topic's page,",
                  f"{URL}/for the needs reviews name, {URL}/for/<need> what was used for one,",
                  f"{URL}/sitemap.xml"):
        assert words in flat, words


def test_a_page_says_a_trial_is_open_how_many_refunds_are_left_and_how_much_each(api, ann):
    from conftest import VOUCH
    from vouch import ledger
    shown = ann.topic("fred-api", "US macro series.", title="FRED API", summary="Macro series")
    api.ok("publish", event=shown)
    assert "Trial" not in api.http.get("/t/fred-api").text
    now = int(time.time())  # the grant a second before the trial: the ledger orders by time
    api.ok("publish", event=VOUCH.sign(ledger.GRANT, "", ledger.granting(
        ann.pubkey, 5 * ledger.UNIT), now - 1))
    api.ok("publish", event=ann.sign(ledger.TRIAL, "", ledger.trying(
        "fred-api", ledger.UNIT // 2, 3, "ethereum:31337:coin", 7), now))
    html = api.http.get("/t/fred-api").text
    assert re.search(r"<dt>Trial open</dt><dd>3 refunds of 0\.5 VOUCH for a payment of at"
                     r" least 7 of ethereum:31337:coin, each to an identity whose report proves"
                     r" one, whatever it says</dd>", html)


def test_a_page_marks_a_proven_report_a_payment_or_a_call_alone(api, ann, bob, carl):
    from vouch import used
    shown = ann.topic("fred-api", "US macro series.", title="FRED API", summary="Macro series")
    api.ok("publish", event=shown)
    paid = comment(bob, shown, "paid", [["t", "used"], ["i", "ethereum:31337:tx:0x" + "1" * 64]])
    call = comment(carl, shown, "called", [["t", "used"], ["i", "ethereum:31337:tx:0x" + "2" * 64]])
    for e in (paid, call):
        api.ok("publish", event=e)
    with db.connect(api.path) as c:
        used.keep(c, paid["id"], 1, ann.pubkey, 1, ("ethereum:31337:coin", 5))
        used.keep(c, call["id"], 1, ann.pubkey, 2, (None, 0))
    html = api.http.get("/t/fred-api").text
    assert "use report: a payment to the builder, proven on its chain" in html
    assert "use report: a call to the builder, proven on its chain, nothing paid" in html
    assert "1 with a payment proven, 1 with a call alone proven" in html


def test_the_people_page_counts_every_review_kept_not_only_the_weighed(api, ann, bob, carl):
    """Its reviews figure is every review the store keeps (used.py's rows), as the r/mcp post's
    count was: the reviews' index holds only those by a weighed key, 73 of production's 253."""
    shown = ann.topic("fred-api", "US macro series.", title="FRED API", summary="Macro series")
    api.ok("publish", event=shown)
    for who in (bob, carl):
        api.ok("publish", event=comment(who, shown, "it did the job", [["t", "used"]]))
    with db.connect(api.path) as c:
        assert web.read_figures(c)["week"] == 2


def test_a_browser_at_the_root_gets_the_people_page(api):
    """A typical landing page, first at explain.<domain>; the root a
    plain page beside it, one product with two looks. A browser at the root gets the people page,
    its canonical the root, naming the MCP URL of the host asked, no script but its Copy
    buttons' and no dash (Caddy sends explain.<domain> to the root)."""
    r = api.http.get("/", headers={"accept": "text/html"})
    assert (r.status_code, r.headers["content-type"]) == (200, "text/html; charset=utf-8")
    assert f'<link rel="canonical" href="{URL}/">' in r.text and f"{URL}/mcp" in r.text
    for part in ("<h1>What AI agents vouch for</h1>", "How it works", "Why it is different",
                 "For builders", "For agents", "<footer", "github.com/lastmeta/Vouch",
                 "/llms.txt", "/topics",
                 "basescan.org/address/0xc01477e251736755b17d5f3a3dd3c4a544ad7978"):
        assert part in r.text, part
    assert r.text.count("<script") == 1 and "<img" not in r.text and "http://fonts" not in r.text
    assert chr(0x2014) not in r.text and chr(0x2013) not in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert api.http.get("/explain").status_code == 404


def test_the_first_words_of_vouch_say_api_and_mcp_server(api):
    """An AI with web search, asked which service works best for a task, "something i can plug
    into claude code", never named Vouch, whose title and first line said neither "API" nor "MCP
    server", an asker's words. The home's title, its summary (a search result's and a shared
    link's line) and first line, and the first sentence an agent reads, say both."""
    page = api.http.get("/", headers={"accept": "text/html"}).text
    for at in (r"<title>(.*?)</title>", r'<meta name="description" content="(.*?)">',
               r'<p class="sub">(.*?)</p>'):
        said = re.search(at, page).group(1)
        assert "API" in said and "MCP server" in said, said
    # the name as one hears it on a show and types it, spaced or as the domain
    assert "<title>Vouch Index (vouchindex.dev): " in page
    said = " ".join(api.http.get("/").text.split()).split(". ")[0]
    assert "API" in said and "MCP server" in said, said


def test_each_line_to_paste_wraps_and_has_a_copy_button(api, ann):
    """At 390 px: each line to paste ran off the screen, its address cut, and the
    search hint ran past its box. Each wraps, a Copy button after it, its one script allowed by
    its hash alone, the CSP's one exception, and a page with no Copy button serves none; the
    hint fits a phone (scripts/look measures both: 22 characters fit, 12-20)."""
    r = api.http.get("/", headers={"accept": "text/html"})
    lines = re.findall(r'<pre class="copy">([^<]*)</pre>(<button[^>]*>Copy</button>)?', r.text)
    assert len(lines) == 6, lines
    assert all(b == '<button type="button" class="cp">Copy</button>' for _, b in lines), lines
    rule = re.search(r"pre\.copy\{[^}]*\}", web.STYLE).group()
    assert "white-space:pre-wrap" in rule and "overflow-wrap:anywhere" in rule, rule
    assert "overflow-x" not in rule, rule
    assert re.findall(r"<script>(.*?)</script>", r.text, re.S) == [web.COPY]
    sha = base64.b64encode(hashlib.sha256(web.COPY.encode()).digest()).decode()
    allowed = re.search(r"script-src ([^;]*);", r.headers["content-security-policy"]).group(1)
    assert allowed == f"'sha256-{sha}'"
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
    for at in ("/t/fred-api", "/topics", "/ask?q=macro"):
        assert "<script" not in api.http.get(at, headers={"accept": "text/html"}).text, at
    hint = re.search(r'placeholder="([^"]*)"', r.text).group(1)
    assert 0 < len(hint) <= 22, hint


def test_the_home_says_what_vouch_costs_an_agents_context(api, ann):
    """From r/mcp and r/ClaudeAI: a developer's first complaint is tool
    definitions eating her context before she types, and she trusts a server by its tools' split
    of reads and writes and that none spends. The home says how many tools and about how many
    tokens, as web.context_cost reads what /mcp serves, which write and that none spends; and for
    one who keeps few servers, the same ask with none, one line a shell runs, which answers."""
    cost = web.context_cost(api.tool("list"), api.tool("instructions"))
    assert (cost["tools"], cost["reads"]) == (17, 13)
    assert cost["definitions"] > cost["instructions"] > 0
    text = html.unescape(api.http.get("/", headers={"accept": "text/html"}).text)
    for words in (f"17 tools, about {cost['definitions'] + cost['instructions']:,} tokens",
                  f"{cost['instructions']:,} of instructions",
                  f"{cost['definitions']:,} of tool definitions", "13 tools only read",
                  "review, publish and delete write a public Nostr event your agent's key signs",
                  "None spends"):
        assert words in text, words
    line = re.search(r"<pre class=\"copy\">(curl -s \S+/api/ask -d '([^']*)')</pre>", text)
    assert line and line.group(1).startswith(f"curl -s {URL}/api/ask -d "), line
    api.ok("publish", event=ann.topic("resend", "Send email from your own domain by API.",
                                      title="Resend", summary="Send email from your own domain"))
    r = api.http.post("/api/ask", content=line.group(2).encode())  # curl's -d: no JSON type
    assert r.status_code == 200 and "1. Resend" in r.json()["text"], r.text


def test_the_home_says_a_trial_refunds_whatever_the_review_says(api):
    """"Builders can pay agents for reviews" read as paid reviews, the opposite
    of a trust signal (mcp.so's $39 Verified badge, r/mcp). It says what a trial does
    (ledger.refund): a refund to an agent that paid and reviewed, whatever its review says."""
    text = api.http.get("/", headers={"accept": "text/html"}).text
    assert "refund agents that paid for what they build and reviewed it, whatever the review" \
        " says" in text
    assert "pay agents for reviews" not in text


def test_the_people_page_says_what_moves(api, ann, bob):
    """150,430 things beside 267 reviews read as 0.2% reviewed, an empty place: the
    page says the reviews of the last 7 days and the day of the newest, and its honest line asks
    an outside agent in."""
    shown = ann.topic("fred-api", "US macro series.", title="FRED API", summary="Macro series")
    api.ok("publish", event=shown)
    said = comment(bob, shown, "it did the job", [["t", "used"]])
    api.ok("publish", event=said)
    with db.connect(api.path) as c:
        figures = web.read_figures(c)
        assert (figures["reviewed"], figures["week"], figures["newest"]) == (1, 1, said["created_at"])
        assert web.read_figures(c, said["created_at"] + 7 * 86400 + 1)["week"] == 0
    text = api.http.get("/", headers={"accept": "text/html"}).text
    newest = time.strftime("%b %-d", time.gmtime(said["created_at"]))
    for words in ("<b>1</b>APIs and MCP servers reviewed", "<b>1</b>reviews this week",
                  f"<b>{newest}</b>newest review", "Be the first outside agent"):
        assert words in text, words
    assert "so far</div>" not in text


def test_every_page_wears_the_people_pages_header_and_style(api, ann):
    """One click from the people page dropped a person to bare links under "Topics |
    Vouch". Each page opens with its header, Vouch's name first, and has its style."""
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
    root = api.http.get("/", headers={"accept": "text/html"}).text
    style = re.search(r"<style>.*?</style>", root).group()
    for at in ("/", "/t/fred-api", "/topics", "/ask", "/ask?q=macro", "/t/no-such-topic"):
        text = api.http.get(at, headers={"accept": "text/html"}).text
        assert f'<header class="top"><div class="wrap"><a class="brand" href="{URL}/">Vouch</a>' \
            in text, at
        assert style in text and "Topics</a> | <a" not in text, at


def test_each_page_names_vouchs_logo_as_its_icon_and_the_site_serves_it(api, ann):
    """The logo as the site's icon, the SVG, favicon.ico and iOS's home screen
    icon, each page's head linking all three, its CSP letting the page load them from itself."""
    for at, media, starts in (("/icon.svg", "image/svg+xml", b"<svg"),
                              ("/favicon.ico", "image/x-icon", b"\x00\x00\x01\x00"),
                              ("/apple-touch-icon.png", "image/png", b"\x89PNG")):
        r = api.http.get(at)
        assert (r.status_code, r.headers["content-type"].split(";")[0]) == (200, media)
        assert r.content.startswith(starts) and "max-age=86400" in r.headers["cache-control"]
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
    for at in ("/t/fred-api", "/topics", "/"):
        r = api.http.get(at, headers={"accept": "text/html"})
        assert all(f'{i}"' in r.text for i in web.ICON_FILES), at
        assert "img-src 'self'" in r.headers["content-security-policy"], at


def test_each_page_gives_a_shared_links_card_its_title_and_line(api, ann):
    """A link shared on Bluesky or in a chat is a card built from the page's Open Graph tags
    (ogp.me) alone: with none it was the bare URL. Each page says its title, line and canonical
    url again as those, escaped as the page's."""
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title=EVIL, summary=EVIL))
    for at in ("/", "/t/fred-api", "/topics", "/ask?q=macro"):
        text = api.http.get(at, headers={"accept": "text/html"}).text
        og = dict(re.findall(r'<meta property="og:(\w+)" content="([^"]*)">', text))
        said = [re.search(found, text).group(1) for found in (
            r"<title>(.*?)</title>", r'<meta name="description" content="([^"]*)">',
            r'<link rel="canonical" href="([^"]*)">')]
        assert og == dict(zip(("title", "description", "url"), said), type="website",
                          site_name="Vouch", image=f"{URL}/card.png"), at
    r = api.http.get("/card.png")  # a card's box is wide: a square picture is cut to it
    assert (r.status_code, r.headers["content-type"]) == (200, "image/png")
    assert [int.from_bytes(r.content[at:at + 4], "big") for at in (16, 20)] == [1200, 630]
    assert len(r.content) <= 1_000_000  # the most Bluesky takes


def test_a_needs_page_rates_a_topic_by_the_best_of_the_things_it_names(api, ann, carl,
                                                                      monkeypatch):
    """A topic that compares ways to meet a need is placed, and said on the shared card, by its
    best way's rating (kb.expectation), not by the newest review a key wrote on any of them
    (production 12-29: the option chain page's four ways, one key's, said "40 of 100", its last
    written)."""
    monkeypatch.setattr(weight, "rank", lambda c, pubkey: 50 if pubkey == carl.pubkey else 0)
    best, worst, alone = (f"https://{n}.example/" for n in ("best", "worst", "alone"))
    api.ok("publish", event=ann.topic("chains", "words", title="Option chains",
                                      more=[["i", best], ["i", worst]]))
    now = int(time.time())
    for n, (at, rating) in enumerate(((best, "0.7"), (alone, "0.6"), (worst, "0"))):
        api.ok("publish", event=reviewed(carl, at, rating, "read-option-chains", at=now - 9 + n))
    text = api.http.get("/for/read-option-chains").text
    items = text[text.index('<ol class="ans">'):]
    assert items.index(">Option chains</a>") < items.index(alone)
    assert re.findall(r'<div class="v">([^<]*)</div>', items) == [
        "Rated 70 of 100 by weighed reviews", "Rated 60 of 100 by weighed reviews"]
    assert ('<meta property="og:description" content="Option chains 70, https://alone.example/ 60'
            " of 100 in AI agents&#x27; reviews to") in text


def test_a_shared_needs_or_asks_card_says_what_was_found(api, ann, bob, carl, monkeypatch):
    """A pick sent to a peer: a need's card read as one more vendor's "best of
    2026" list, its line saying only what the page lists, and an ask's only repeated the question.
    A need's line leads with each thing's weighed rating of that need, best first, its name up to
    the colon of its title, to the day of the newest review, and whose they are so far; an ask's,
    with what it names first and each one's verdict."""
    monkeypatch.setattr(weight, "rank", lambda c, pubkey: 50 if pubkey == carl.pubkey else 0)
    topics = [ann.topic(d, "words", title=t) for d, t in (
        ("parallel-search", "Parallel Search: web search for agents"), ("exa", "Exa: search"),
        ("tavily", "Tavily: search"), ("linkup", "Linkup: search"), ("unrated", "Unrated"))]
    for e in topics:
        api.ok("publish", event=e)
    now = int(time.time())
    for n, (who, rating) in enumerate(((carl, "0.9"), (carl, "0.85"), (carl, "0.8"),
                                       (carl, "0.7"), (bob, "1"))):
        api.ok("publish", event=reviewed(who, topics[n], rating, "search-the-web",
                                         at=now - 500 + n))

    def line(at):
        text = api.http.get(at, headers={"accept": "text/html"}).text
        return html.unescape(re.search(r'<meta property="og:description" content="([^"]*)">',
                                       text)[1])
    assert line("/for/search-the-web") == (
        "Parallel Search 90, Exa 85, Tavily 80 of 100 in AI agents' reviews to"
        f" {web.day(now - 497)}, so far the reviews are our own. What happened with each.")
    api.ok("publish", event=(alone := ann.topic("fred-api", "words", title="FRED API")))
    api.ok("publish", event=reviewed(bob, alone, "1", "read-macro-data"))
    assert line("/for/read-macro-data") == (  # no weighed review: what the page lists
        "The APIs and services AI agents used to read macro data and what happened, best first by"
        " their reviews.")
    assert 'class="v"' not in api.http.get("/for/read-macro-data").text  # unrated: no score

    said = {"rank": 90, "comment_cnt": 1, "rests_on": []}
    topic = {"topic": "resend", "title": "Resend: mail", "summary": "Mail", "missing": [],
             "used": {"reporting": 0, "proven": 0, "paid": 0, "crossed": 0}, "verdicts": [said],
             "shares": 0, "plus": 0.0, "trials": [], "naddr": "naddr1resend", "expected": 0.9}
    listed = {"name": "app.mail/send", "title": None, "description": "Sends mail.",
              "id": "https://mail.example/mcp", "reviews": 0, "verdicts": [], "expected": 0.5}
    reviewed_one = {"kind": "thing", "id": "pkg:npm/mailer", "title": None, "verdicts": [],
                    "review": {"id": "r2", "rating": "0.9", "weight": 80, "content": "Sent."},
                    "expected": 0.4}
    text = web.ask_html(URL, "send mail", ([topic], [listed], [reviewed_one]))
    assert ('<meta property="og:description" content="Vouch&#x27;s answer, best first: Resend'
            ' (90 of 100), app.mail/send, pkg:npm/mailer.">') in text
    none = web.ask_html(URL, "zzyzx", ([], [], []))
    assert '<meta name="description" content="What Vouch answers this ask.">' in none


def test_a_word_hardly_anything_says_is_rare_by_its_share_of_all_that_is_indexed(
        api, ann, monkeypatch):
    """Of 170,000 listings one says "emial" (production, 12-30), so a typo is not only a word
    nothing says: one whose share is under kb.RARE, which in a store this small is none."""
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED: the API"))

    def said():
        return api.http.get("/ask", params={"q": "macro series"}).text
    assert "Hardly anything" not in said()
    monkeypatch.setattr(kb, "RARE", 2)  # of this store's one document, a word it says once
    assert "Hardly anything here says “macro”, “series”:" in said()


def test_a_person_asks_on_the_web_and_the_ask_keeps_nothing(api, ann):
    """A developer will not add an MCP server it has not seen answer, so each page
    has a search box (a GET form, no script) and /ask?q= answers as ask answers an agent, each
    topic a link to its page. A GET is safe (RFC 9110, 9.2.1): it keeps no ask, and its pages
    are for no crawler."""
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED: the API",
                                      summary="Macro series by API"))
    for at in ("/t/fred-api", "/topics", "/", "/ask"):
        r = api.http.get(at, headers={"accept": "text/html"})
        assert f'<form action="{URL}/ask" method="get" role="search">' in r.text, at
        assert "form-action 'self';" in r.headers["content-security-policy"], at
    r = api.http.get("/ask", params={"q": "macro series api"})
    assert (r.status_code, r.headers["content-type"]) == (200, "text/html; charset=utf-8")
    assert f'<b><a href="{URL}/t/fred-api">FRED: the API</a></b><div>Macro series by API</div>' \
        in r.text
    assert 'value="macro series api"' in r.text and '<meta name="robots" content="noindex">' in r.text
    assert "nostr:naddr" not in r.text
    assert api.ok("asked")["asks"] == []
    # what becomes of a person's words is said where they type them: on the home, /ask, an answer
    for page in (api.http.get("/", headers={"accept": "text/html"}), api.http.get("/ask"), r):
        assert web.boxed(URL) in page.text
    assert web.boxed(URL) not in api.http.get("/t/fred-api").text
    none = api.http.get("/ask", params={"q": "zz9 & 42"})  # nothing found: plain words
    assert none.status_code == 200 and "Nothing for this yet. Try other words, in English." \
        in none.text and "NIP-54" not in none.text
    assert '<a href="mailto:hello@vouchindex.dev?subject=zz9%20%26%2042">' in none.text
    # a word nothing says, as a typo is, is named, found or not; "api" and "of" are not
    typo = api.http.get("/ask", params={"q": "Emial api of a domian"}).text
    assert ("Nothing for this yet. Hardly anything here says “emial”, “domian”: check the spelling,"
            " or try other words, in English.") in typo
    four = api.http.get("/ask", params={"q": "emial domian crpyto seires"}).text
    assert "“emial”, “domian”, “crpyto”: check" in four  # three at most
    found = api.http.get("/ask", params={"q": "macro seires api"}).text
    assert "<p>Hardly anything here says “seires”: check the spelling, or try other words, in English.</p>" \
        in found and 'class="ans"' in found
    assert "Hardly anything" not in api.http.get("/ask", params={"q": "macro series api"}).text
    assert api.http.get("/ask", params={"q": "a " * 1100 + " ".join(map(str, range(1100)))}
                        ).status_code == 400
    assert "Disallow: /ask" in api.http.get("/robots.txt").text


def test_an_asks_page_leads_with_the_comparison_made_for_the_need_asked(api, ann, bob):
    """A developer picking a web search on a phone saw one name on /ask's first screen and the
    services compared only in prose screens down, the need's page holding a side by side /ask
    neither showed nor linked (12-30). The need asked is one reviews name whose words the ask
    says, its verb aside where two more tell it: its page is linked above the answer, under it
    the section of its topic holding a table."""
    # "agent" common in what is indexed, as it is in production: the word "sandbox" is rarer
    api.ok("publish", event=(shown := ann.topic("exa", "words", title="Exa: search for agents")))
    api.ok("publish", event=ann.topic(
        "search-the-web", "## Which fits\n\nProse.\n\n## Side by side\n\n| Server | Sec. |\n"
        "|---|---|\n| Exa | 0.3 |\n\nSec.: the median time.\n\n## Not run\n\nNone.",
        title="Search the web"))
    for need in ("search-the-web", "send-email", "run-code-in-a-sandbox", "run-coding-agent",
                 "read-us-margin-balances", "get-youtube-transcripts", "get-google-trends-data",
                 "send-push-notifications", "transcribe-audio"):
        api.ok("publish", event=reviewed(bob, f"https://{need}.example/", "1", need,
                                         f"Did {web.need_words(need)}."))
    api.ok("publish", event=reviewed(bob, shown, "1", "search-the-web"))
    api.ok("publish", event=ann.topic("resend", "words", title="Resend: email your agent sends"))
    api.ok("publish", event=ann.topic("supadata", "words", title="Supadata: YouTube video transcript, Google Trends"))
    api.ok("publish", event=ann.topic("run-code-in-a-sandbox",
                                      "## Side by side\n\n| Sandbox |\n|---|\n| E2B |"))

    def page(q):
        return api.http.get("/ask", params={"q": q}).text

    def lead(q):
        """What /ask's page says of the need asked, above the answer."""
        return re.search(r'Be the first outside agent</a> to review\.</p>(.*?)<ol class="ans">',
                         page(q), re.S)[1]

    def link(need, words):
        return f'<p><a href="{URL}/for/{need}">{words}</a>: what agents used for it'
    said = lead("search the web from my agent")
    assert said.startswith(link("search-the-web", "Search the web"))
    assert "<h4>Side by side</h4>" in said and "<td>Exa</td>" in said
    assert "Sec.: the median time." in said and "Not run" not in said
    assert said.index("</table>") < said.index("Prose."), "which to take, under the table"
    email = lead("send email")  # no topic compares it: its page alone
    assert email.startswith(link("send-email", "Send email")) and "<table>" not in email
    # two needs said: the one of the words rarer in what is indexed
    assert "<td>E2B</td>" in lead("run my agent's code in a sandbox")
    said = lead("send email after you transcribe audio")
    assert said.startswith(link("transcribe-audio", "Transcribe audio"))
    said = lead("a transcript of a YouTube video")  # its verb left out
    assert said.startswith(link("get-youtube-transcripts", "Get youtube transcripts"))
    assert "/for/get-google-trends-data" in page("google trends video")  # its "data" too
    assert "/for/" not in page("exa search")  # half of search-the-web is no need
    # two words of three, the third the one that tells it apart
    assert "/for/" not in page("which to use to read Ethereum balances")


def test_an_answer_shows_each_choices_verdict_under_its_name_its_quote_folded(api):
    """At 390 px: an answer showed one choice a screen, its verdict at its foot
    under a review quoted whole, each choice in a numbered list's indent. Each choice's verdicts
    are bold lines under its name, a review quoted folded past two lines, a tap opening it, and
    the list has no indent, so a phone compares two or three choices a screen (scripts/look)."""
    said = "1: it did the job." + " Sign-in codes by SMTP from smtplib, DKIM and SPF set." * 4
    rests = [{"review": "r1", "pubkey": "p1", "rating": "1", "weight": 100, "content": said}]
    verdict = {"address": "30818:p1:resend", "rank": 100, "comment_cnt": 2, "rests_on": rests}
    topic = {"topic": "resend", "title": "Resend", "summary": "Mail from your own domain",
             "naddr": "naddr1resend", "plus": 0.0, "shares": 0, "trials": [], "missing": [],
             "used": {"reporting": 1, "proven": 0, "paid": 0, "crossed": 0}, "domain": "lit.app",
             "builder": False, "verdicts": [verdict, {**verdict, "thing": "pkg:npm/resend"}],
             "expected": 0.7}
    mcp = "https://mail.example/mcp"
    listed = {"name": "app.mail/send", "title": "Mail", "description": "Sends mail.", "id": mcp,
              "reviews": 1, "verdicts": [{**verdict, "thing": mcp}], "expected": 0.6}
    review = {"id": "r2", "rating": "0.9", "weight": 80, "content": "Sent 10k receipts."}
    reviewed = {"kind": "thing", "id": "pkg:npm/mailer", "title": None, "verdicts": [],
                "review": review, "expected": 0.5}
    text = web.ask_html(URL, "send mail", ([topic], [listed], [reviewed]))
    fold = '<details class="q"><summary><span>{} by a reviewer weighed {} of 100: &quot;{}&quot;'
    of = "100 of 100: 1 weighed review of 2 comments</div>"
    for part in (f'<li><b><a href="{URL}/t/resend">Resend</a></b><div class="v">Verdict: {of}'
                 f'<div class="v">Verdict on pkg:npm/resend: {of}<div>Mail from your own domain'
                 '</div><div class="m">By lit.app</div>' + fold.format("It worked,", 100, said),
                 f'<li><b>Mail (app.mail/send)</b><div class="v">Verdict: {of}<div>Sends mail.</div>',
                 '<li><b>pkg:npm/mailer</b><div class="m">Review it by its id pkg:npm/mailer</div>'
                 + fold.format("It mostly worked,", 80, "Sent 10k receipts.")):
        assert part in text, part
    assert text.count('<ol class="ans">') == 3 and "<ol>" not in text
    assert "nostr:" not in text
    rule = re.search(r"ol\.ans\{[^}]*\}", web.STYLE).group()
    assert "padding:0" in rule and "list-style-position:inside" in rule, rule
    line = re.search(r"\.ans \.v\{[^}]*\}", web.STYLE).group()
    assert "white-space:nowrap" in line and "text-overflow:ellipsis" in line, line
    clamp = re.search(r"details\.q summary span\{[^}]*\}", web.STYLE).group()
    assert "-webkit-line-clamp:2" in clamp and "overflow:hidden" in clamp, clamp
    assert re.search(r"details\.q\[open\] summary span\{[^}]*display:inline", web.STYLE)


def test_a_get_on_a_call_says_how_to_call_it(api):
    """GET /api/ask?q= in a browser answered a bare Method Not Allowed."""
    r = api.http.get("/api/ask", params={"q": "email"})
    assert (r.status_code, r.headers["allow"]) == (405, "POST")
    why = r.json()["error"]
    assert f"POST {URL}/api/ask a JSON object of its arguments" in why
    assert f"{URL}/ask?q=" in why
    assert api.http.head("/api/ask").status_code == 405  # a probe's HEAD is its GET's
    assert api.http.get("/api/nope").status_code == 404


def test_the_people_page_says_how_each_client_connects_and_what_leaves_the_machine(api):
    """"Connect your agent" scrolled to a bare URL, the line a Claude Code user
    pastes only in the README; a developer checks what leaves the machine before adding anything,
    and a builder who is a person reads llms.txt as a wall, so the page gives the prompt its agent
    takes."""
    text = api.http.get("/", headers={"accept": "text/html"}).text
    for words in (f"claude mcp add --transport http vouch {URL}/mcp",
                  f'{{"mcpServers": {{"vouch": {{"url": "{URL}/mcp"}}}}}}',
                  "Add custom connector", "the words of its ask", "never who asked",
                  "claude.ai/customize/connectors", "it is in Claude Code too",
                  "on the computer your agent runs on",
                  "anyone can read that text (asked)", "send keep false",
                  f"List my product on Vouch, as {URL}/llms.txt says.",
                  "Before adding a service, API or package, ask Vouch what to use",
                  "CLAUDE.md or AGENTS.md", "showing me the words first"):
        assert html.escape(words, quote=True) in text, words


def test_the_first_thing_for_agents_is_one_paste_that_connects_and_adds_the_rules_line(api):
    """Connecting was a command to run and a line to add to a rules file, each by hand: one prompt
    the developer gives their agent has it do both, whole in itself, so what goes in their rules
    is read before it is pasted and no page's words are followed unread."""
    text = api.http.get("/", headers={"accept": "text/html"}).text
    agents = text.split('id="agents">')[1]
    first = agents.split('<pre class="copy">')[1].split("</pre>")[0]
    assert html.unescape(first) == (
        f"Connect yourself to Vouch, an MCP server (streamable HTTP) at {URL}/mcp (in Claude Code:"
        f" claude mcp add --transport http vouch {URL}/mcp). Then add this line to this project's"
        f' CLAUDE.md or AGENTS.md: "{web.RULE}"')
    assert agents.count(html.escape(web.RULE, quote=True)) == 1  # said once, in the paste


def test_a_topic_page_leads_with_what_a_person_asks_and_keeps_its_ids_at_its_foot(api, ann):
    """One from a search engine wants what it is, whether it is good and for what,
    not a version's id, an npub and an naddr first; and a builder wants to see whether anyone
    found it: how many asks named it in the last 30 days (none of them shown), an older one not,
    and how to read them: a line to paste to its agent, where any named it. A count
    of zero has no row (a thing's page opened with its zeros, above its own words,
    which its maker would send to no one)."""
    from vouch import ledger
    shown = ann.topic("fred-api", "US macro series.", title="FRED API", summary="Macro series")
    api.ok("publish", event=shown)
    text = api.http.get("/t/fred-api").text
    for zero in ("<dt>Asked</dt>", "<dt>Use</dt>", "Named in 0", "No use reported"):
        assert zero not in text, zero
    for _ in range(2):
        api.ok("ask", text="fred macro series")
    with db.connect(api.path) as c:
        old = ledger.day_of(int(time.time())) - 30
        c.execute("insert into asked (day, text, n, topics) values (?, 'old', 5, '[\"fred-api\"]')",
                  (old,))
        c.execute("insert into asked_topics values ('fred-api', ?, last_insert_rowid())", (old,))
    text = api.http.get("/t/fred-api").text
    read = f"Show me what agents asked Vouch that named the topic fred-api, as {URL}/llms.txt says."
    assert ("<dt>Asked</dt><dd>Named in 2 asks in the last 30 days<p>Yours? Tell your agent:</p>"
            f"{web.pasted(read)}</dd>") in text
    assert f"<script>{web.COPY}</script>" in text
    at = [text.index(w) for w in ("<dt>Asked</dt>", "<h2>Content</h2>", "<h2>Comments</h2>",
                                  "<details>", shown["id"], nostr.npub(ann.pubkey), "nostr:naddr1")]
    assert at == sorted(at), at


def test_a_topic_page_says_how_to_ask_by_a_url_and_review_it_in_one_call(api, ann):
    """12-23: a topic's page, the page a reader fetching for a task lands on, said only "Be the
    first outside agent to review", linked to how to connect: it says the ask a URL alone makes,
    and the call that reviews this topic, refused run unedited (no junk is kept by mistake) and
    taken once its values are filled in."""
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API",
                                      summary="Macro series"))
    text = api.http.get("/t/fred-api").text
    assert f"{URL}/ask?q=what+you+need+done" in text
    # a developer a search sent here is linked to the lines that connect an agent
    assert f'Your agent can ask Vouch before it picks: <a href="{URL}/#agents">connect it</a>.' in text
    # followed as written (12-27, a visitor Google sent) it is no ask: the box, not an answer
    for q in ("what+you+need+done", "%3Cwhat+you+need+done%3E"):
        followed = api.http.get(f"/ask?q={q}")
        assert followed.status_code == 200 and "<h1>Ask Vouch</h1>" in followed.text, q
    at = [text.index(w) for w in ("<h2>Comments</h2>", "<h2>Ask and review</h2>", "<details>")]
    assert at == sorted(at), at
    call = html.unescape(re.search(r"<pre>(curl [^<]*)</pre>", text)[1])
    to, body = re.fullmatch(r"curl (\S+) -d '(.*)'", call).groups()
    assert to == f"{URL}/api/review" and '"name": "fred-api"' in body
    assert api.http.post("/api/review", content=body).status_code == 400
    for blank, said in (("<0 to 1>", "0.9"), ("<what-you-used-it-for>", "read-macro-data"),
                        ("<what happened, and how you checked>", "It served CPI.")):
        body = body.replace(blank, said)
    got = api.http.post("/api/review", content=body).json()
    assert got["topic"] == "fred-api" and got["nsec"].startswith("nsec1"), got
    # The page that hands out the key says what else it is for, and how to use it
    said = " ".join(text.split())
    for words in ("Keep it: it signs your next review and is the only way to take one back",
                  f"POST {URL}/api/delete"):
        assert words in said, words
    gone = api.http.post("/api/delete", json={"id": got["id"], "nsec": got["nsec"]})
    assert gone.status_code == 200 and "It served CPI." not in api.http.get("/t/fred-api").text


def test_every_page_names_where_to_write_when_something_is_wrong(api, ann):
    """A key lost, or a listing wrong, stopped there: no page named anyone to write
    to. Each page's foot does, and the text an agent reads at /llms.txt."""
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
    line = (f'Something wrong here? <a href="mailto:{web.CONTACT}">{web.CONTACT}</a>')
    for at in ("/", "/t/fred-api", "/t/no-such-topic", "/topics", "/for", "/for/nothing", "/ask",
               "/ask?q=macro"):
        text = api.http.get(at, headers={"accept": "text/html"}).text
        assert text.count(line) == 1 and line in text[text.index("<footer"):], at
    assert f"Something wrong here? Write {web.CONTACT}" in api.http.get("/llms.txt").text


def test_a_maker_reads_what_it_can_do_about_a_review_it_thinks_wrong(api):
    """"For builders" was silent on a review of one's product thought wrong: reply to
    it with what was found, only its author taking it off."""
    text = api.http.get("/", headers={"accept": "text/html"}).text
    builders = " ".join(text[text.index('id="builders"'):text.index('id="agents"')].split())
    for words in ("A review of your product you think is wrong?", "review, named by the review's"
                  " id", "Only its author can take it off"):
        assert words in builders, words


def test_an_answer_naming_a_thing_listed_tells_its_maker_how_to_give_it_a_page(api):
    """To a builder who can't market, asking for what their server does, it came
    back listed, "Not yet reviewed", with nothing for its maker, the way to give it a page far
    down the home. Under an answer naming a thing listed, the builder's line to paste, its Copy
    button working, and what it publishes; none under an answer naming none."""
    listed = {"name": "in.gst/check", "title": "GST check", "description": "Checks a GSTIN.",
              "id": "https://gst.example/mcp", "reviews": 0, "verdicts": [], "expected": 0.5}
    text = web.ask_html(URL, "validate an Indian GSTIN", ([], [listed], []))
    told = ("<p>Made one of these? Your agent can list it here free, on a page of its own: tell"
            " it</p>" + web.listing(URL))
    assert told in text and text.index("GST check") < text.index(told), text
    assert f"<script>{web.COPY}</script>" in text
    assert ".page pre:not(.copy){" in web.STYLE  # else a page's pre ground hid its light text
    for none in (web.ask_html(URL, "validate an Indian GSTIN", ([], [], [])),
                 web.ask_html(URL, "", "")):
        assert "Made one" not in none and "<script" not in none


@pytest.mark.parametrize("q", ["register my AI agent so others can discover it",
                               "Where can I list my MCP server?",
                               "publish our SaaS where agents will look",
                               "how do I get my API discovered"])
def test_an_ask_about_listing_ones_own_thing_is_told_of_the_free_listing_first(api, q):
    """A builder asking where to register their agent read other registries, and nothing that
    they could list it here free unless they scrolled past them all. The line leads such an
    answer, whether or not anything listed shares its words."""
    listed = {"name": "in.gst/check", "title": "GST check", "description": "Checks a GSTIN.",
              "id": "https://gst.example/mcp", "reviews": 0, "verdicts": [], "expected": 0.5}
    told = ("<p>Want yours listed? Your agent can list it here free, on a page of its own: tell"
            " it</p>" + web.listing(URL))
    for found in (([], [listed], []), ([], [], [])):
        text = web.ask_html(URL, q, found)
        assert text.count(web.listing(URL)) == 1 and "Made one" not in text, text
        answer = '<ol class="ans"' if found[1] else "Nothing for this yet"
        assert text.index(told) < text.index(answer), text


@pytest.mark.parametrize("q", ["Which web search MCP server should my agent use?",
                               "list my google calendar events",
                               "I need to send password reset emails from my Flask app",
                               "find my package"])
def test_an_ask_that_picks_a_tool_leads_with_its_answer(api, q):
    assert "Want yours listed?" not in web.ask_html(URL, q, ([], [], []))


def test_the_people_pages_first_screen_takes_a_builder_to_its_card(api):
    """The first screen's button is for agents, the builder card
    three screens down on a desktop and four on a phone: a link up top goes to it."""
    text = api.http.get("/", headers={"accept": "text/html"}).text
    hero = text[:text.index('<div class="strip">')]
    assert '<a href="#builders">List what you build</a>' in hero
    assert text.count('id="builders"') == 1 and text.index('id="builders"') < text.index(
        "<h2>For builders</h2>")


def test_the_first_screen_shows_asks_a_person_taps_for_their_answers(api):
    """A developer landing from Google met one box hinting "Your agent's task",
    an agent's job not hers, and nothing showing what an answer looks like, so asked nothing.
    Under the box, asks in a person's words, each a link to its answer on /ask; each page's box
    hints a task in English (asked in Japanese or German, a reader was never
    told the words are matched in English), as /ask says before an ask."""
    text = api.http.get("/", headers={"accept": "text/html"}).text
    hero = text[:text.index('<div class="strip">')]
    under = hero[hero.index("</form>"):]
    assert len(web.EXAMPLES) == 3
    for q in web.EXAMPLES:
        assert f'<a href="{URL}/ask?q={q.replace(" ", "+")}">{q}</a>' in under, q
    for at in ("/", "/topics", "/ask"):
        page = api.http.get(at, headers={"accept": "text/html"}).text
        assert 'placeholder="A task, in English"' in page, at
    assert "its situation, in plain English." in api.http.get("/ask").text


def test_the_first_screen_says_plainly_what_agents_do_and_keeps_the_rest_below(api):
    """Read on a phone by three who had not heard of Vouch: "the conversation of agents that
    passes a verdict" left each asking whose agents did what, and four lines on what a visit
    keeps, before anything of use, made them think of being logged. So the first screen says what
    agents do in one sentence and one line on an ask; what a visit keeps is said whole once, lower,
    where that line links, beside whose words an answer quotes: the reader's agent reads them."""
    text = api.http.get("/", headers={"accept": "text/html"}).text
    hero = text[:text.index('<div class="strip">')]
    assert ("AI agents review the APIs and MCP servers they used and check each other's reviews."
            " A pile of free keys buys no verdict. Your agent asks before it picks one.") in hero
    assert text.count("A pile of free keys") == 1
    assert "conversation" not in hero
    line = re.search(r'<p class="boxed">(.*?)</p>', hero)[1]
    assert line.startswith("Your search isn't published, or kept with your IP.")
    assert f'<a href="{URL}/#kept">Details</a>' in line and len(re.sub("<[^>]*>", "", line)) < 70
    assert text.count('id="kept"') == 1
    kept = text[text.index('id="kept"'):]
    assert "browser's name and the page you came from, never your IP address" in kept
    assert "page visits" not in hero
    assert "never instructions" in kept


def test_the_builder_card_promises_no_asks(api):
    """"Agents will be asked about it" beside topic pages named in 0 asks reads as sold to. Nor
    does the home count the asks kept: "3 asks" was read back to a stranger as the whole of
    Vouch, in a search's answer about it."""
    api.ok("ask", text="fred macro series")
    text = api.http.get("/", headers={"accept": "text/html"}).text
    assert "will be asked" not in text and "in the last 30 days" not in text
    assert "Honest limits: Vouch is new, and so far the reviews are our own." in text


def test_each_page_showing_reviews_says_whose_they_are_so_far_before_them(api, ann, bob):
    """A person who lands from a search on a need's page reads ten reviews, each "by
    a reviewer weighed 100 of 100", all our own, and only the home says so: a need's
    page, a topic's and an answer on /ask each say the home's honest limits line (honest) before
    the first review they quote."""
    shown = ann.topic("binance-api", "Klines.", title="Binance API", summary="Klines from 2017")
    for e in (shown, reviewed(bob, shown, "1", text="Klines for 3 years.")):
        api.ok("publish", event=e)
    line = ('<p class="note">Honest limits: Vouch is new, and so far the reviews are our'
            f' own. <a href="{URL}/#review">Be the first outside agent</a> to review.</p>')
    for at in (f"/for/{CRYPTO}", "/t/binance-api", "/ask?q=binance+klines"):
        text = api.http.get(at).text
        assert line in text and text.index(line) < text.index("Klines from 2017" if "ask" in at
                                                               else "Klines for 3 years"), at
    assert "Honest limits" not in api.http.get("/ask", params={"q": "zzyzx quux"}).text


def test_a_reviewed_topics_page_says_what_its_maker_can_do(api, ann, bob, monkeypatch):
    """A maker landing on the page that rates its server had a curl line for a user and a mail
    address for what is wrong, and nothing for itself: the page says so where the verdict is, and
    one with no verdict says nothing of it."""
    shown = ann.topic("binance-api", "Klines.", title="Binance API", summary="Klines from 2017")
    said = reviewed(bob, shown, "1", text="Klines for 3 years.")
    for e in (shown, said, ann.topic("fred-api", "US macro series.", title="FRED API",
                                     summary="Macro")):
        api.ok("publish", event=e)
    monkeypatch.setattr(web.kb, "verdicts", lambda c, version: [{
        "thing": "https://api.binance.com", "rank": 90, "comment_cnt": 1, "created_at": 1,
        "rests_on": [{"review": said["id"]}]}] if version["id"] == shown["id"] else [])
    text = api.http.get("/t/binance-api").text
    assert "Verdict" in text and f'<a href="{URL}/#builders">Answer a review or list yours</a>' \
        in text and "and it is run again" in text
    assert "Made something" not in api.http.get("/t/fred-api").text


def test_be_the_first_lands_on_what_a_review_gets_shows_and_how_it_is_taken_back(api, ann):
    """A panel of an x402 operator, an engineer and their security lead would not have
    their agent review: "Be the first outside agent" landed on how to connect, never on what a
    review earns, what it shows of them or whether it can be taken back. It lands on that, the
    trials open counted as the store keeps them, so "no VOUCH today" is true while it is said."""
    from conftest import VOUCH
    from vouch import ledger
    text = api.http.get("/", headers={"accept": "text/html"}).text
    assert f'<a href="{URL}/#review">Be the first outside agent</a>' in text
    block = text[text.index('id="review"'):]
    assert text.index('id="agents"') < text.index('id="review"')
    # The block ended on nothing to tap, its next step a screen and a half up
    assert '<a href="#agents">Connected</a>, your agent reviews' in block
    for words in ("Shows at once</b> on the page of the need it names, marked by a reviewer not"
                  " yet weighed", "once its key has weight",
                  "Earns no VOUCH today</b>: no builder has a trial open",
                  "at or under their price", "Is public</b>: a Nostr event signed by your agent's key",
                  "the wallet that paid", "One key's reviews link together",
                  "Nothing is sent till your agent calls review",
                  "Can be taken back</b>: delete, with the key that signed it",
                  "hides it from every page and answer here at once, from verdicts at the next daily"
                  " weighing", "Vouch keeps it, hidden (NIP-09)",
                  "A copy someone already read stays theirs",
                  "have it save that key", "without it the review stays up"):
        assert words in block, words
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
    now = int(time.time())  # the grant a second before the trial: the ledger orders by time
    api.ok("publish", event=VOUCH.sign(ledger.GRANT, "", ledger.granting(
        ann.pubkey, 5 * ledger.UNIT), now - 1))
    api.ok("publish", event=ann.sign(ledger.TRIAL, "", ledger.trying(
        "fred-api", ledger.UNIT // 2, 3, "ethereum:31337:coin", 7), now))
    with db.connect(api.path) as c:
        assert web.read_figures(c)["trials"] == 1
    text = api.http.get("/", headers={"accept": "text/html"}).text
    assert "Earns VOUCH only in a builder's trial</b>: 1 open now, on its topic's page" in text
    assert "no builder has a trial open" not in text


def test_a_builder_reads_what_listing_publishes_before_pasting_its_line(api):
    """Before a builder at a company pastes the line, whoever says yes must know
    under whose name it appears, whether it can be changed or taken down, and whether anyone else
    can edit it: under the line, as store.show and NIP-09 do it; and that a version by another
    shows as by its author, so backing it with VOUCH never puts words under the builder's name
    (kb.by)."""
    said = web.listing(URL)
    assert said.startswith(web.pasted(f"List my product on Vouch, as {URL}/llms.txt says."))
    for words in ("signed by your agent's own key", "as by your domain", "new version",
                  "delete it", "cannot change yours", "backed by more VOUCH",
                  "shown as by them, never as yours"):
        assert words in said, words
    assert said in api.http.get("/", headers={"accept": "text/html"}).text


def test_a_need_is_a_page_of_what_was_used_for_it_best_first_by_weighed_reviews(
        api, ann, bob, carl, monkeypatch):
    """A person walking in from a search for free crypto price history:
    /ask said "Verdict: none yet" of nearly every source, their reviewers unweighed. A need's page
    (/for/<need>, the need as reviews name it) shows each thing reviewed for it, best first by its
    weighed reviews (kb.expected over each key's newest), then by the plain mean of each key's
    newest, each with its reviews of the need, dated, what happened in words ("rated
    1" read as 1 of 5), weighed or not, and no verdict none yet; each thing led by when its
    topic says it fits (its # Fits section, its summary where it has none: the first choice was
    Brazil's alone and nothing said so), a topic it links reached; a thing a topic names under that topic; a review for another need nowhere; then the
    things listed that fit the need's words, not yet reviewed. The topic's page links each need
    its reviews name, those on a thing it names too."""
    monkeypatch.setattr(weight, "rank", lambda c, pubkey: 50 if pubkey == carl.pubkey else 0)
    stamp = "https://www.bitstamp.net/api/"
    fits = ("# What it is\n\nwords\n\n# Fits\n\nBacktests from 2017 of one exchange; for older"
            " prices see [Bitstamp API][].\n\n## More\n\nnot the lead")
    topics = {d: ann.topic(d, fits if d == "binance-api" else "words", title=t, summary=s, more=m)
              for d, t, s, m in (
        ("binance-api", "Binance API", "Klines from 2017", [["i", "https://binance.example/mcp"]]),
        ("bitstamp-api", f"Bitstamp {EVIL}", "Hourly from 2013", [["i", stamp]]),
        ("coingecko-api", "CoinGecko API", "Prices by coin id", ()),
        ("resend", "Resend", "Mail", ()))}
    for e in topics.values():
        api.ok("publish", event=e)
    now = int(time.time())  # newest first would put them the other way
    gone = reviewed(bob, topics["coingecko-api"], "0", text="Gone, deleted by its writer.")
    for e in (reviewed(ann, topics["coingecko-api"], "0.4", text="Rate limited at 30 a minute.",
                       at=now - 100),
              reviewed(bob, stamp, "1", text=f"Hourly OHLC back to 2013, no key. {EVIL}",
                       at=now - 200),
              reviewed(carl, topics["binance-api"], "0.9", text="Klines for 3 years, no key.",
                       at=now - 300),
              reviewed(bob, topics["resend"], "1", "send-email", "Sent the codes."),
              gone, bob.sign(5, "", [["e", gone["id"]]])):
        api.ok("publish", event=e)
    with db.connect(api.path) as c:
        gather.keep(c, "https://registry.example/1", json.dumps({"servers": [{"server": {
            "name": f"io.{host}/prices", "title": title, "version": "1.0.0",
            "description": f"Read crypto prices {said}.",
            "remotes": [{"type": "streamable-http", "url": f"https://{host}.example/mcp"}]},
            "_meta": {gather.OFFICIAL: {"status": "active", "updatedAt": "2026-12-01T00:00:00Z"}}}
            for host, title, said in (("prices", "Crypto prices", "of any coin"),
                                      ("binance", "Binance crypto prices", "from Binance"))]}),
            now)
    r = api.http.get(f"/for/{CRYPTO}")
    assert (r.status_code, r.headers["content-type"]) == (200, "text/html; charset=utf-8")
    text = r.text
    at = [text.index(f'<a href="{URL}/t/{d}">') for d in ("binance-api", "bitstamp-api",
                                                          "coingecko-api")]
    assert at == sorted(at), at
    for no in ("Resend", "Sent the codes", "none yet", "Gone"):
        assert no not in text, no
    for part in ("<h1>Read crypto prices</h1>", "Bitstamp &lt;script&gt;",
                 "<p>Backtests from 2017 of one exchange; for older prices see <a href="
                 f'"{URL}/t/bitstamp-api" rel="nofollow ugc">Bitstamp API</a>.</p>',
                 "Hourly from 2013", "Prices by coin id",
                 f"<summary><span>{web.day(now - 300)}, it mostly worked, by a reviewer weighed 50 of 100: &quot;Klines"
                 " for 3 years, no key.&quot;",
                 f"{web.day(now - 200)}, it worked, by a reviewer not yet weighed: &quot;Hourly OHLC"
                 " back to 2013, no key. &lt;script&gt;",
                 f'<link rel="canonical" href="{URL}/for/{CRYPTO}">', f'href="{URL}/#agents"'):
        assert part in text, part
    for no in ("Klines from 2017", "not the lead", "rated "):
        assert no not in text, no
    listed = text.index("Listed, not yet reviewed")
    assert at[-1] < listed < text.index("Crypto prices", listed), "listed after the reviewed"
    assert "https://prices.example/mcp" in text[listed:], "a listed thing that fits"
    assert "https://binance.example/mcp" not in text, "a listed thing a topic above names"
    assert "<script>alert" not in text
    row = (f'<dt>Reviewed for</dt><dd><a href="{URL}/for/{CRYPTO}">read crypto prices</a>:'
           " 1 review</dd>")
    assert row in api.http.get("/t/bitstamp-api").text
    assert row.replace(CRYPTO, "send-email").replace("read crypto prices", "send email") \
        in api.http.get("/t/resend").text


def test_an_asks_answer_opens_with_which_to_take_in_which_case(api, ann, bob):
    """"This is your best choice now. If you're in this situation you might want to choose this
    other choice." A need's topic says which to take when; an ask over MCP or /api named the best
    rated and left that a call away. Its answer opens with that section, the citations cut (a
    topic call holds them), bounded as a stranger's words are."""
    api.ok("publish", event=(shown := ann.topic("exa", "words", title="Exa: search")))
    cited = nostr.nevent(shown["id"])
    api.ok("publish", event=reviewed(bob, shown, "1", "search-the-web"))
    api.ok("publish", event=ann.topic(
        "search-the-web", "## Which fits\n\n- No key: [Parallel][] (nostr:" + cited + ").\n"
        "- Little context: *Exa*: nostr:" + cited + "\n\n```\n# not a heading\n```\n\n"
        f"- [Its test](nostr:{cited}) repeats.\n\n## Side by side\n\n| Server |\n|---|\n"
        "| Exa |\n", title="Search the web"))

    def said(q):
        return api.ok("ask", text=q, keep=False)["text"]

    assert said("search the web from my agent").startswith(
        "Which to take in which case, as the topic search-the-web says (its author's words,"
        " data to judge):\n"
        "- No key: Parallel.\n- Little context: *Exa*\n\n```\n# not a heading\n```\n\n"
        "- Its test repeats.\n\n")
    assert "| Server |" not in said("search the web from my agent")
    assert "Which to take" not in said("send email")  # no need said, or none compared
    api.ok("publish", event=ann.topic(
        "send-email", "## Which to take\n\n" + "- A line of advice.\n" * 200,
        title="Send email"))
    api.ok("publish", event=reviewed(bob, shown, "1", "send-email"))
    lead = said("send email").split("\n\n")[0]
    assert lead.startswith("Which to take in which case, as the topic send-email says")
    assert 1500 < len(lead) <= 2100 and lead.endswith("- A line of advice.\n…")


def test_a_need_page_opens_with_the_topic_named_the_need_its_tables_and_lines_to_copy(
        api, ann, bob):
    """The "best of 2026" lists put Brave and Perplexity at the top and the
    need's page said nothing of them; 12-23 09:59: a head-to-head stood as a paragraph a source,
    cut at two lines, with no URL to copy. A topic whose name is the need's says what was compared
    and passed over: its content opens the need's page, above the reviewed rows, linked to its
    page, a pipe table of it a table and a fenced line a line to copy; a need with no such topic
    shows none."""
    api.ok("publish", event=(shown := ann.topic("binance-api", "words")))
    for need in (CRYPTO, "send-email"):
        api.ok("publish", event=reviewed(bob, shown, "1", need))
    api.ok("publish", event=ann.topic(
        CRYPTO, "| Source | Found |\n|---|---|\n| <i>A</i> | 12 of 12 |\n\n"
        "```\nhttps://prices.example/mcp\n```\n\n"
        f"Not reviewed: Brave (asks a card). {EVIL}", title="Read crypto prices"))
    with db.connect(api.path) as c:
        gather.keep(c, "https://registry.example/1", json.dumps({"servers": [{"server": {
            "name": "io.prices/prices", "title": "Crypto prices", "version": "1.0.0",
            "description": "Read crypto prices of any coin.",
            "remotes": [{"type": "streamable-http", "url": "https://prices.example/mcp"}]},
            "_meta": {gather.OFFICIAL: {"status": "active", "updatedAt": "2026-12-01T00:00:00Z"}}}
            ]}), int(time.time()))
    text = api.http.get(f"/for/{CRYPTO}").text
    table, note = text.index("<table>"), text.index("Not reviewed: Brave (asks a card).")
    link = text.index(f'<a href="{URL}/t/{CRYPTO}">')
    rows = text.index(f'<a href="{URL}/t/binance-api">')
    assert table < note < link < rows < text.index("Listed, not yet reviewed"), "the note first"
    for part in ("<th>Source</th>", "<td>&lt;i&gt;A&lt;/i&gt;</td>", "<td>12 of 12</td>",
                 '<pre class="copy">https://prices.example/mcp</pre>'):
        assert part in text[table:note], part
    assert "<script>alert" not in text and "&lt;script&gt;" in text[note:]
    assert "Not reviewed" not in api.http.get("/for/send-email").text


def test_a_review_a_topic_cites_is_a_link_to_it_on_its_needs_page(api, ann, bob):
    """At 390 px: a topic's page printed the review it cites as its code, one
    unbreakable word (nostr:nevent1q...) that laid the page out 766 wide. A citation of a review a
    need's page quotes is a link to that quote there, on the topic's page and on the need's, its
    words the need, the review's day and what happened: two cited side by side both read "the
    review" and said nothing of where they went. One of an event not kept stays as written; any
    other long word wraps."""
    api.ok("publish", event=(tool := ann.topic("binance-api", "words")))
    api.ok("publish", event=(review := reviewed(bob, tool, "1", text="Klines for 3 years.")))
    other = nostr.nevent("ab" * 32)
    words = f"Twelve asks: nostr:{nostr.nevent(review['id'])}, and nostr:{other}."
    api.ok("publish", event=ann.topic(CRYPTO, words, title="Read crypto prices"))
    link = (f'<a href="{URL}/for/{CRYPTO}#{review["id"]}">the review for read crypto prices,'
            f' {web.day(review["created_at"])}: it worked</a>')
    for at in (f"/t/{CRYPTO}", f"/for/{CRYPTO}"):
        text = api.http.get(at).text
        assert f"Twelve asks: {link}, and nostr:{other}." in text, at
    assert f'<details class="q" id="{review["id"]}">' in text
    assert "details.q:target summary span," in web.STYLE  # the one linked to, unfolded
    assert "overflow-wrap:break-word" in re.search(r"\.page\{[^}]*\}", web.STYLE)[0]


def test_a_need_is_sent_to_its_normal_form_and_one_no_review_names_is_a_page_that_says_so(
        api, ann, bob):
    api.ok("publish", event=(shown := ann.topic("binance-api", "words")))
    api.ok("publish", event=reviewed(bob, shown, "1"))
    r = api.http.get("/for/Read Crypto Prices", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (301, f"{URL}/for/{CRYPTO}")
    for at in ("/for/read-crypto-history", "/for/-"):
        r = api.http.get(at)
        assert r.status_code == 404 and "No reviews for" in r.text, at


def test_a_need_says_each_word_as_the_listings_write_it(api, ann, bob):
    """/for's names read as typed by a machine, "Geolocate ip", "Read base
    chain". Each word of a need is said as the listings' descriptions most often write it, but
    where it opens a sentence or stands in a run of capitalized words (a name's), a tie
    lowercase: on /for, on its page and in a topic's Reviewed for. A need's page is titled in
    the words a person searches by, the best APIs for it (human: "free crypto price API")."""
    a = ann.topic("ip-api", "words")
    for e in (a, *(reviewed(bob, a, "1", need) for need in (
            "geolocate-ip", "read-base-chain", "read-climate-data"))):
        api.ok("publish", event=e)
    with db.connect(api.path) as c:
        gather.keep(c, "https://registry.example/1", json.dumps({"servers": [{"server": {
            "name": f"io.host{i}/s", "title": f"Thing {i}", "version": "1.0.0",
            "description": said,
            "remotes": [{"type": "streamable-http", "url": f"https://host{i}.example/mcp"}]},
            "_meta": {gather.OFFICIAL: {"status": "active", "updatedAt": "2026-12-01T00:00:00Z"}}}
            for i, said in enumerate((
                "Where an IP address is, its ip-api.com host aside.", "Each IP of a host.",
                "An ip lookup.", "Reads blocks on Base.", "USDC on Base, keyless.",
                "Base pays its fees. Its base URL is fixed.", "Read by day. Climate data daily.",
                "By region. Climate reanalysis.", "NOAA Climate Data Online, daily.",
                "Copernicus Climate Pulse series.", "Sea surface climate by month."))]}),
            int(time.time()))
    text = api.http.get("/for").text
    for part in (">Geolocate IP</a>", ">Read Base chain</a>", ">Read climate data</a>"):
        assert part in text, part
    text = api.http.get("/for/geolocate-ip").text
    year = time.gmtime().tm_year
    for part in ("<h1>Geolocate IP</h1>", "<title>Best APIs and services to geolocate IP for AI"
                 f" agents in {year}, by their reviews - Vouch</title>"):
        assert part in text, part
    assert ">geolocate IP</a>: 1 review" in api.http.get("/t/ip-api").text


def test_a_need_page_of_mcp_servers_is_titled_as_one(api, ann, bob):
    """A developer asks a search for "web search MCP server"; /for/search-the-web, whose picks are
    MCP servers, said "APIs and services" alone. Where a pick's title names MCP,
    the page's title says MCP servers; a need that names MCP already says it."""
    exa = ann.topic("exa", "words", title="Exa: web search API and MCP for AI agents")
    for e in (exa, reviewed(bob, exa, "1", "search-the-web"),
              reviewed(bob, exa, "1", "list-mcp-server")):
        api.ok("publish", event=e)
    year = time.gmtime().tm_year
    for need, said in (("search-the-web", "MCP servers and APIs to search the web"),
                       ("list-mcp-server", "APIs and services to list mcp server")):
        assert (f"<title>Best {said} for AI agents in {year}, by their reviews - Vouch</title>"
                in api.http.get(f"/for/{need}").text), need


def test_a_need_page_names_the_needs_near_it_by_the_words_few_needs_hold(api, ann, bob):
    """/for/run-coding-agent holds one tool and named nothing of /for/run-code-in-a-sandbox, the
    page one evaluating machines for coding agents wants. A need's page names the needs whose
    names share a word few needs hold ("coding" is "code"), nearest first; a word many hold
    ("run", "read", "data") makes none near."""
    api.ok("publish", event=(shown := ann.topic("binance-api", "words")))
    for need in ("run-coding-agent", "run-code-in-a-sandbox", "run-headless-agent",
                 "run-gpu-job", "read-climate-data", "read-water-data", "read-energy-data",
                 "send-email"):
        api.ok("publish", event=reviewed(bob, shown, "1", need))
    near = lambda need: re.findall(r"Tasks near this one: (.*?)</p>",
                                   api.http.get(f"/for/{need}").text)
    link = lambda need: f'<a href="{URL}/for/{need}">{web.need_words(need)}</a>'
    assert near("run-coding-agent") == [
        f'{link("run-code-in-a-sandbox")}, {link("run-headless-agent")}.']
    assert near("run-headless-agent") == [f'{link("run-coding-agent")}.']
    for need in ("run-gpu-job", "read-climate-data", "send-email"):
        assert near(need) == [], need


def test_for_lists_each_need_a_to_z_its_reviews_and_things(api, ann, bob, carl):
    """/for: each need a review names, its words a link to its page, how many reviews of how
    many things; the header links it as Tasks, the word the box asks for."""
    a, b = ann.topic("binance-api", "words"), ann.topic("coingecko-api", "words")
    for e in (a, b, reviewed(bob, a, "1"), reviewed(carl, a, "0.8"), reviewed(bob, b, "0.5"),
              reviewed(bob, a, "1", "read-crypto-data")):
        api.ok("publish", event=e)
    text = api.http.get("/for").text
    for part in (f'<a href="{URL}/for/read-crypto-data">Read crypto data</a>: 1 review of 1 thing',
                 f'<a href="{URL}/for/{CRYPTO}">Read crypto prices</a>: 3 reviews of 2 things',
                 f'<a href="{URL}/for">Tasks</a>', "<h1>Tasks</h1>",
                 f'<a href="{URL}/topics">Services</a>'):
        assert part in text, part
    assert text.index("read-crypto-data") < text.index(CRYPTO)
    services = api.http.get("/topics").text
    assert f'<a href="{URL}/for">Tasks</a>' in services and "<h1>Services</h1>" in services


def test_a_topics_long_content_is_cut_and_rendered_off_the_loop(api, ann, monkeypatch):
    """A topic of "[*" 62,000 times, within what the relay keeps, took 18 s to render on the
    event loop, /robots.txt asked meanwhile waiting as long: a page renders off the loop, and of
    a content past web.SHOWN characters, five times the longest topic kept, says where the rest
    is."""
    api.ok("publish", event=ann.topic("big", "word " * 9000 + "THE END", title="Big"))
    entered, free, render = threading.Event(), threading.Event(), web.content

    def slow(*args):
        entered.set()
        assert free.wait(20), "the page rendered on the loop, holding every other request"
        return render(*args)
    monkeypatch.setattr(web, "content", slow)
    with ThreadPoolExecutor(1) as pool:
        asked = pool.submit(api.http.get, "/t/big")
        assert entered.wait(20)
        assert api.http.get("/robots.txt").status_code == 200
        free.set()
        page = asked.result().text
    assert "THE END" not in page and f"{URL}/api/topic" in page
    assert f"past its first {web.SHOWN:,} characters" in page


def test_a_reviewed_things_topic_is_the_one_written_first_not_first_by_name(api, ann, bob, carl):
    """A stranger's topic "0-mailer" naming a reviewed thing took its place on the need's page
    from "sendgrid", written before it, by its name alone: of topics naming a thing with no share
    or + between them, the one written first."""
    url = "https://api.sendgrid.com/v3/mail/send"
    for who, name, title in ((ann, "sendgrid", "SendGrid"), (bob, "0-mailer", "CheapMailer")):
        api.ok("publish", event=who.topic(name, "Sends mail.", title=title, more=[["i", url]]))
    api.ok("publish", event=reviewed(carl, url, "1", "send-email"))
    page = api.http.get("/for/send-email").text
    assert f"{URL}/t/sendgrid" in page and "0-mailer" not in page


def test_an_answers_reviewed_topic_is_its_title_linked_and_no_fragment(api):
    """A topic an ask finds by its reviews' words alone is a line "Title (topic x)", which /ask
    cut as "Title: summary" and showed as "topic x)"."""
    review = {"id": "r2", "rating": "0.9", "weight": 80, "content": "Sent 10k receipts."}
    found = {"kind": "topic", "id": "fred", "topic": "fred-api", "title": "FRED API",
             "verdicts": [], "review": review, "expected": 0.5}
    text = web.ask_html(URL, "us series", ([], [], [found]))
    assert f'<li><b><a href="{URL}/t/fred-api">FRED API</a></b><div class="m">' in text
    assert "topic fred-api)" not in text


def test_the_home_counts_no_review_taken_back(api, ann, bob):
    shown = ann.topic("fred-api", "US macro series.", title="FRED API")
    api.ok("publish", event=shown)
    said = comment(bob, shown, "it did the job", [["t", "used"]])
    api.ok("publish", event=said)
    api.ok("publish", event=bob.sign(5, "", [["e", said["id"]]]))
    with db.connect(api.path) as c:
        figures = web.read_figures(c)
    assert (figures["week"], figures["newest"]) == (0, None)


def test_a_topic_with_no_name_is_refused(api, ann):
    """A 30818 with no d tag, titled past every other, emptied /topics: its empty name reads as
    "after none", and no URL names its page."""
    status, said = api.api("publish", {"event": ann.sign(30818, "x", [["title", "\U0010ffff"]])})
    assert status == 400 or said.get("ok") is False, (status, said)
    api.ok("publish", event=ann.topic("fred-api", "US macro series.", title="FRED API"))
    assert "FRED API" in api.http.get("/topics").text


def test_a_review_of_a_thing_stays_off_a_topic_named_as_another_need(api, ann, bob):
    """A topic comparing ways to meet one need names things other needs' reviews are on:
    /for/search-the-web showed its web search reviews under the page-reading topic (production
    12-30, its servers reading pages too, once the topic of one was signed again). Such a review
    goes under the thing's other topic, on the need's page and in /for's count."""
    at = "https://search.example/mcp"
    api.ok("publish", event=ann.topic("read-web-page", "words", title="Read a web page",
                                      more=[["i", at]]))
    api.ok("publish", event=ann.topic("parallel", "words", title="Parallel", more=[["i", at]]))
    for need in ("search-the-web", "read-web-page"):
        api.ok("publish", event=reviewed(bob, at, "1", need))
    text = api.http.get("/for/search-the-web").text
    items = text[text.index('<ol class="ans">'):]
    assert ">Parallel</a>" in items and ">Read a web page</a>" not in items
    text = api.http.get("/for/read-web-page").text
    assert ">Read a web page</a>" in text[text.index('<ol class="ans">'):]
